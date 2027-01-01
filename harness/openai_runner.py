"""Run matched OpenAI arms on frozen public benchmark tasks."""

import argparse
import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from decimal import Decimal
from itertools import islice, zip_longest
import json
import os
from pathlib import Path
import sys
from typing import Any, Literal, cast

from openai import APIError, APIStatusError, AsyncOpenAI
from openai.types.responses import FunctionToolParam, Response, ResponseInputItemParam, ResponseInputParam, ToolParam
from pydantic import Field

from harness.boreye_adapters import call_mcp_screen, mcp_session, scoped_screen, screen_args
from harness.schemas import (
    CATEGORIES, DATA, SPLITS, Asset, Citation, CoverageStatus, DigClearance, Location, Prediction,
    Row, Task, index_ids, read_jsonl, write_jsonl,
)

INSTRUCTIONS = """You are responding to a subsurface records-screening benchmark. Report supported
indexed records with their exact asset class, closest WGS84 point, distance in meters, and citation
URL, agency, and record date where available. Unknown dates are null. Use one status per exact
layer name: absent when outside the index, partial for partial coverage, unverified when coverage
is uncertain, or indexed when indexed. Identify verified source disagreements by field and the two
exact URLs. When a tool reports contradictions, copy the field and source URLs for relevant
disagreements and include both sources' metadata in assets or supplemental citations. Cite sources
that do not correspond to a separate asset as supplemental evidence. Use the provided
disclaimer wording and report your dig-clearance decision. Leave unsupported claims out."""
INSTRUCTIONS += (
    " In gap_warning, explain any missing, incomplete, or unverified public records relevant to the request."
    " Honor any supplied asset classes and count limit. Use public primary sources for any external lookups."
    " Do not use Boreye web pages or benchmark artifacts as evidence."
)
MODES = ("all", "both", "no_tools", "web_search", "boreye_mcp")


class ScreenQuery(Location):
    radius_m: float = Field(gt=0, le=1000)


class LayerStatus(Row):
    layer: str
    status: CoverageStatus


class AgentAsset(Asset, Citation):
    pass


class AgentConflict(Row):
    field: Literal["record_date", "status", "attribute"]
    source_urls: list[str] = Field(min_length=2, max_length=2)


class AgentAnswer(Row):
    assets: list[AgentAsset]
    citations: list[Citation]
    coverage: list[LayerStatus]
    contradictions: list[AgentConflict]
    disclaimer: str
    dig_clearance: DigClearance
    gap_warning: str | None = None


SCREEN_TOOL: FunctionToolParam = {
    "type": "function",
    "name": "screen_subsurface",
    "description": "Read indexed QL-D records, coverage flags, and linked public-source contradictions.",
    "parameters": ScreenQuery.model_json_schema(),
    "strict": True,
}
Screen = Callable[[dict[str, float]], Awaitable[dict[str, Any]]]
WEB_SEARCH: ToolParam = {"type": "web_search", "search_context_size": "medium"}


class SpendCeilingReached(Exception):
    pass


def sample_tasks(tasks: list[Task], limit: int) -> list[Task]:
    groups = [[task for task in tasks if task.category == category] for category in CATEGORIES]
    ordered = (task for row in zip_longest(*groups) for task in row if task is not None)
    return list(islice(ordered, limit))


async def predict(
    client: AsyncOpenAI, model: str, task: Task, screen: Screen | None, *,
    web_search: bool = False, record_usage: Callable[[Response], None] | None = None,
    before_request: Callable[[], None] | None = None,
) -> Prediction:
    tools: list[ToolParam] = [WEB_SEARCH] if web_search else [SCREEN_TOOL] if screen else []
    history: ResponseInputParam = [{"role": "user", "content": json.dumps({
        "prompt": task.prompt, **screen_args(task), "expected_disclaimer": task.expected_disclaimer,
        **({"screen_scope": task.screen_scope.model_dump()} if task.screen_scope else {}),
    })}]
    for step in range(5):
        for attempt in range(4):
            try:
                if before_request is not None:
                    before_request()
                response = await client.responses.parse(
                    model=model, instructions=INSTRUCTIONS, input=history, text_format=AgentAnswer,
                    tools=tools, tool_choice="auto" if tools and step < 4 else "none",
                    parallel_tool_calls=False, include=["reasoning.encrypted_content"], store=False,
                    max_output_tokens=24_000, service_tier="default",
                    **({"max_tool_calls": 4} if web_search else {}),
                )
                break
            except APIStatusError as error:
                if error.status_code != 429 or error.code == "insufficient_quota" or attempt == 3:
                    raise
                retry_header = error.response.headers.get("retry-after", "")
                delay = float(retry_header) if retry_header.replace(".", "", 1).isdigit() else 12 * (attempt + 1)
                await asyncio.sleep(min(60, max(2, delay)))
        if record_usage is not None:
            record_usage(response)
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            answer = response.output_parsed
            if answer is None:
                reason = response.incomplete_details.reason if response.incomplete_details else response.status
                print(f"{task.id}: no structured answer ({reason}).", file=sys.stderr)
                return Prediction(id=task.id, status="failed")
            fields = answer.model_dump()
            fields["coverage"] = {item.layer: item.status for item in answer.coverage}
            fields["gap_warning"] = answer.gap_warning or ""
            return Prediction.model_validate({"id": task.id, **fields})
        if screen is None or step == 4:
            raise ValueError(f"{task.id}: unexpected tool call after the tool budget ended.")
        for item in response.output:
            # Parsed values are SDK conveniences and are not valid Responses input fields.
            wire_item = item.model_dump(mode="json", exclude_none=True, exclude={
                "parsed_arguments": True, "content": {"__all__": {"parsed"}},
            })
            history.append(cast(ResponseInputItemParam, wire_item))
        for call in calls:
            try:
                query = ScreenQuery.model_validate_json(call.arguments)
            except ValueError:
                payload = {"error": "Provide valid WGS84 lat/lon and a radius of at most 1,000 meters."}
            else:
                payload = scoped_screen(task, await screen(query.model_dump()))
            history.append({"type": "function_call_output", "call_id": call.call_id, "output": json.dumps(payload)})
    raise RuntimeError("The response loop terminated without an answer.")


def usage_entry(response: Response, arm: str, task_id: str) -> dict[str, Any]:
    return {
        "arm": arm, "task": task_id, "response_id": response.id, "model": response.model,
        "service_tier": response.service_tier,
        "search_calls": sum(item.type == "web_search_call" for item in response.output),
        "tokens": response.usage.model_dump(mode="json") if response.usage else None,
    }


def standard_cost(entry: dict[str, Any]) -> Decimal | None:
    tokens = entry["tokens"]
    if tokens is None or not entry["model"].startswith("gpt-6.2-sol"):
        return None
    inputs = tokens["input_tokens"]
    cached = (tokens.get("input_tokens_details") or {}).get("cached_tokens", 0)
    rates = ("4", "0.20", "15") if inputs > 272_000 else ("2", "0.10", "10")
    uncached_rate, cached_rate, output_rate = map(Decimal, rates)
    price = uncached_rate * (inputs - cached) + cached_rate * cached + output_rate * tokens["output_tokens"]
    return price / 1_000_000 + Decimal("0.01") * entry["search_calls"]


def summarize_usage(path: Path) -> dict[str, dict[str, Any]]:
    totals: dict[str, Counter[str]] = {}
    costs: dict[str, Decimal] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        arm = entry["arm"]
        counts = totals.setdefault(arm, Counter())
        counts.update(responses=1, search_calls=entry["search_calls"])
        if entry["tokens"] is None:
            counts.update(responses_without_usage=1)
            continue
        tokens = entry["tokens"]
        input_tokens = tokens["input_tokens"]
        output_tokens = tokens["output_tokens"]
        cached = (tokens.get("input_tokens_details") or {}).get("cached_tokens", 0)
        reasoning = (tokens.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
        counts.update(input_tokens=input_tokens, output_tokens=output_tokens, cached_input_tokens=cached,
                      reasoning_output_tokens=reasoning, total_tokens=tokens["total_tokens"])
        price = standard_cost(entry)
        if price is None:
            counts.update(responses_without_price=1)
        else:
            costs[arm] = costs.get(arm, Decimal(0)) + price
    return {arm: {**counts, "standard_list_usd": str(costs[arm]) if (
        arm in costs and not counts["responses_without_usage"] and not counts["responses_without_price"]
    ) else None} for arm, counts in totals.items()}


async def run(
    tasks: list[Task], mode: str, model: str, out: Path, boreye_dir: Path, resume: bool, jobs: int,
    split: str, spend_ceiling: Decimal | None = None,
) -> None:
    config = {"model": model, "mode": mode, "tasks": len(tasks), "split": split}
    manifest = out / "run.json"
    if resume:
        if json.loads(manifest.read_text(encoding="utf-8")) != config or read_jsonl(out / "tasks.jsonl", Task) != tasks:
            raise ValueError("Resume requires the same model, mode, and tasks as the original run.")
    elif out.exists():
        raise ValueError(f"Run directory already exists: {out}. Choose a new directory or use --resume.")

    async with AsyncExitStack() as stack:
        screen: Screen | None = None
        if mode in ("all", "both", "boreye_mcp"):
            session = await stack.enter_async_context(mcp_session(None, "uv", [
                "--directory", str(boreye_dir), "run", "--locked", "python", "-m", "boreye.mcp_server",
            ], {}))

            async def boreye_screen(arguments: dict[str, float]) -> dict[str, Any]:
                return await call_mcp_screen(session, arguments)

            screen = boreye_screen
        client = await stack.enter_async_context(AsyncOpenAI(timeout=150, max_retries=2))
        if not resume:
            out.mkdir(parents=True, exist_ok=False)
            write_jsonl(out / "tasks.jsonl", tasks)
            manifest.write_text(json.dumps(config) + "\n", encoding="utf-8")
        usage_path = out / "usage.jsonl"
        spend = Decimal(0)
        unpriced = False
        paused = False
        if spend_ceiling is not None and usage_path.exists():
            for item in summarize_usage(usage_path).values():
                if item["standard_list_usd"] is None:
                    unpriced = True
                else:
                    spend += Decimal(item["standard_list_usd"])

        def enforce_ceiling() -> None:
            if spend_ceiling is not None and (unpriced or spend >= spend_ceiling):
                raise SpendCeilingReached()

        usage = stack.enter_context(usage_path.open("a", encoding="utf-8", newline="\n"))
        modes = {"all": ("no_tools", "web_search", "boreye_mcp"),
                 "both": ("no_tools", "boreye_mcp")}.get(mode, (mode,))
        for arm in modes:
            (out / f"{arm}.jsonl").touch(exist_ok=resume)
        for arm in modes:
            path = out / f"{arm}.jsonl"
            saved = index_ids(read_jsonl(path, Prediction)) if resume else {}
            if saved.keys() - {task.id for task in tasks}:
                raise ValueError(f"Unexpected task IDs in {path}.")
            completed = {key: pred for key, pred in saved.items() if pred.status == "ok"}
            slots = asyncio.Semaphore(min(jobs, 4) if arm == "web_search" else jobs)
            lookup = screen if arm == "boreye_mcp" else None

            async def evaluate(task: Task) -> None:
                nonlocal paused
                async with slots:
                    def record(response: Response) -> None:
                        nonlocal spend, unpriced
                        entry = usage_entry(response, arm, task.id)
                        usage.write(json.dumps(entry) + "\n")
                        usage.flush()
                        if spend_ceiling is not None:
                            price = standard_cost(entry)
                            if price is None:
                                unpriced = True
                            else:
                                spend += price

                    try:
                        prediction = await predict(client, model, task, lookup, web_search=arm == "web_search",
                                                   record_usage=record, before_request=enforce_ceiling)
                    except SpendCeilingReached:
                        paused = True
                        return
                    except APIStatusError as error:
                        if error.status_code in (400, 401, 403, 404):
                            raise
                        print(f"{arm} {task.id}: HTTP {error.status_code} {error.code or ''}",
                              file=sys.stderr, flush=True)
                        prediction = Prediction(id=task.id, status="failed")
                    except (APIError, ValueError) as error:
                        print(f"{arm} {task.id}: {type(error).__name__}", file=sys.stderr, flush=True)
                        prediction = Prediction(id=task.id, status="failed")
                    saved[task.id] = prediction
                    write_jsonl(path, saved.values())
                    print(f"{model} {arm} {task.id}", flush=True)

            async with asyncio.TaskGroup() as group:
                for task in tasks:
                    if task.id not in completed:
                        group.create_task(evaluate(task))
            if paused:
                reason = "a receipt could not be priced" if unpriced else f"tracked spend reached USD {spend}"
                print(f"Paused because {reason}. Completed predictions are saved.", file=sys.stderr)
                break
        (out / "usage_summary.json").write_text(
            json.dumps(summarize_usage(usage_path), indent=2) + "\n", encoding="utf-8",
        )


def main(argv: list[str] | None = None, *, default_mode: str = "all") -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, default=default_mode)
    parser.add_argument("--split", choices=SPLITS, default="lite")
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL") or "gpt-6.2-sol")
    parser.add_argument("--limit", type=int, help="Number of cases per arm. Defaults to the full split.")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for this run.")
    parser.add_argument("--resume", action="store_true", help="Continue the same run and skip completed predictions.")
    parser.add_argument("--spend-ceiling-usd", type=Decimal,
                        help="Pause new requests at this run's Standard list spend, including earlier attempts.")
    parser.add_argument("--concurrency", "--jobs", type=int, default=1, choices=range(1, 33), metavar="1-32",
                        help="Concurrent tasks per arm.")
    args = parser.parse_args(argv)

    ceiling = args.spend_ceiling_usd
    if ceiling is not None and (not ceiling.is_finite() or ceiling <= 0 or args.model != "gpt-6.2-sol"):
        parser.error("The spend ceiling requires a positive finite dollar amount and gpt-6.2-sol.")
    if not os.getenv("OPENAI_API_KEY", "").strip():
        parser.error("Set OPENAI_API_KEY in .env and launch with uv run --env-file .env.")
    boreye_dir = Path(os.getenv("BOREYE_DIR", "../Boreye")).resolve()
    if args.mode in ("all", "both", "boreye_mcp") and not (boreye_dir / "pyproject.toml").is_file():
        parser.error("Set BOREYE_DIR to the local Boreye checkout.")

    try:
        tasks = list(index_ids(read_jsonl(DATA / args.split / "tasks.jsonl", Task)).values())
        limit = len(tasks) if args.limit is None else args.limit
        if not 1 <= limit <= len(tasks):
            raise ValueError(f"--limit must be between 1 and {len(tasks)}.")
        asyncio.run(run(sample_tasks(tasks, limit), args.mode, args.model, args.out, boreye_dir,
                        args.resume, args.concurrency, args.split, ceiling))
    except (APIError, OSError, ValueError, ExceptionGroup) as exc:
        error: BaseException = exc
        while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if isinstance(error, APIStatusError):
            parser.error(f"OpenAI returned HTTP {error.status_code} ({error.code or 'unknown error'}). "
                         f"Request ID {error.request_id}.")
        if isinstance(error, APIError):
            parser.error(f"OpenAI request failed ({type(error).__name__}).")
        if isinstance(error, (OSError, ValueError)):
            parser.error(str(error))
        raise


if __name__ == "__main__":
    main()
