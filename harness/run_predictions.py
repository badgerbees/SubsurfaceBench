"""Run an agent or import existing answers to generate prediction JSONL."""

import argparse
import asyncio
import os
from pathlib import Path

import httpx

from harness.boreye_adapters import run_mcp, run_rest
from harness.schemas import DATA, SPLITS, Prediction, Task, index_ids, read_jsonl, write_jsonl


def main() -> None:
    model_modes = {"no_tools": "no_tools", "web_search": "web_search", "openai_mcp": "boreye_mcp", "all": "all"}
    entry = argparse.ArgumentParser(add_help=False)
    entry.add_argument("--mode")
    selected, rest = entry.parse_known_args()
    if selected.mode in model_modes:
        from harness.openai_runner import main as model_main

        model_main(rest, default_mode=model_modes[selected.mode])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("raw_json", "boreye_rest", "boreye_mcp", *model_modes), required=True)
    parser.add_argument("--split", choices=SPLITS, default="lite")
    parser.add_argument("--tasks", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--input", type=Path, help="External agent predictions in the raw_json mode.")
    parser.add_argument("--endpoint", default=os.getenv("BOREYE_REST_URL", "http://127.0.0.1:8000/v1/screen"))
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--mcp-url")
    transport.add_argument("--mcp-command")
    parser.add_argument("--mcp-args", nargs=argparse.REMAINDER, default=[], help="Command arguments. Pass last.")
    args = parser.parse_args()

    try:
        tasks = index_ids(read_jsonl(args.tasks or DATA / args.split / "tasks.jsonl", Task))
        if not tasks:
            raise ValueError("The task split is empty.")
        key = os.getenv("BOREYE_API_KEY")
        headers = {"X-API-Key": key} if key else {}
        if args.mode == "raw_json":
            if args.input is None:
                raise ValueError("raw_json requires --input.")
            submitted = index_ids(read_jsonl(args.input, Prediction))
            if unknown := submitted.keys() - tasks.keys():
                raise ValueError(f"Unknown prediction IDs: {', '.join(sorted(unknown))}")
            predictions = [submitted[key] for key in tasks if key in submitted]
        elif args.mode == "boreye_rest":
            predictions = run_rest(list(tasks.values()), args.endpoint, headers)
        else:
            predictions = asyncio.run(run_mcp(
                list(tasks.values()), args.mcp_url, args.mcp_command, args.mcp_args, headers,
            ))
        write_jsonl(args.out, predictions)
    except ModuleNotFoundError as exc:
        if exc.name == "mcp":
            parser.error("Install the MCP adapter with uv sync --extra mcp.")
        raise
    except (OSError, ValueError, KeyError, httpx.HTTPError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
