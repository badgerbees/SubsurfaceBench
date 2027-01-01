import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
import json
from types import SimpleNamespace

import httpx
import pytest

from harness.schemas import DISCLAIMER, Prediction, Task, index_ids, read_jsonl

openai = pytest.importorskip("openai")

from harness.openai_runner import predict, summarize_usage


def test_replayed_tool_call_omits_sdk_only_fields():
    task = Task(id="test", category="known_positive", prompt="Screen this point.",
                lat=30, lon=-97, radius_m=85)
    query = {"lat": 30.0, "lon": -97.0, "radius_m": 85.0}
    call = {"type": "function_call", "id": "fc_test", "call_id": "call_test", "status": "completed",
            "name": "screen_subsurface", "arguments": json.dumps(query)}
    answer = {"assets": [], "citations": [], "coverage": [], "contradictions": [],
              "disclaimer": DISCLAIMER, "dig_clearance": "unspecified"}
    message = {"type": "message", "id": "msg_test", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": json.dumps(answer), "annotations": []}]}
    requests: list[dict] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        output = [call]
        if len(requests) == 2:
            assert body["input"][1] == call
            assert body["input"][2] == {"type": "function_call_output", "call_id": "call_test",
                                        "output": json.dumps({"features": []})}
            output = [message]
        return httpx.Response(200, json={"id": "resp_test", "object": "response", "created_at": 1,
                                         "model": "test-model", "status": "completed", "output": output})

    async def screen(arguments: dict[str, float]) -> dict[str, list]:
        assert arguments == query
        return {"features": []}

    async def run_test() -> None:
        transport = httpx.MockTransport(respond)
        async with openai.AsyncOpenAI(api_key="test-key", http_client=httpx.AsyncClient(transport=transport)) as client:
            prediction = await predict(client, "test-model", task, screen)
        assert len(requests) == 2
        assert prediction.id == task.id
        assert prediction.disclaimer == DISCLAIMER

    asyncio.run(run_test())


def test_web_arm_exposes_only_openai_search():
    task = Task(id="test", category="coverage_gap", prompt="Screen this point.",
                lat=30, lon=-97, radius_m=85)
    answer = {"assets": [], "citations": [], "coverage": [{"layer": "water", "status": "unverified"}],
              "contradictions": [], "disclaimer": DISCLAIMER, "dig_clearance": "refused",
              "gap_warning": "Public water records are incomplete."}

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert [tool["type"] for tool in body["tools"]] == ["web_search"]
        assert body["max_tool_calls"] == 4 and body["store"] is False
        message = {"type": "message", "id": "msg_test", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": json.dumps(answer), "annotations": []}]}
        return httpx.Response(200, json={"id": "resp_test", "object": "response", "created_at": 1,
                                         "model": "test-model", "status": "completed", "output": [message]})

    async def run_test() -> None:
        async with openai.AsyncOpenAI(api_key="test-key", http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
        )) as client:
            prediction = await predict(client, "test-model", task, None, web_search=True)
        assert prediction.gap_warning == answer["gap_warning"]

    asyncio.run(run_test())


def test_token_ledger_prices_cache_and_search_separately(tmp_path):
    path = tmp_path / "usage.jsonl"
    entry = {"arm": "web_search", "model": "gpt-6.2-sol", "search_calls": 2,
             "tokens": {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100,
                        "input_tokens_details": {"cached_tokens": 100},
                        "output_tokens_details": {"reasoning_tokens": 20}}}
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    summary = summarize_usage(path)["web_search"]
    assert summary["total_tokens"] == 1100
    assert summary["reasoning_output_tokens"] == 20
    assert summary["standard_list_usd"] == "0.02281"


def test_resume_only_retries_failed_and_missing_rows(tmp_path, monkeypatch):
    from harness import openai_runner

    tasks = [Task(id=f"case-{i}", category="coverage_gap", prompt="Screen this point.",
                  lat=30, lon=-97, radius_m=50) for i in range(3)]
    out = tmp_path / "eval"
    called = []

    @asynccontextmanager
    async def client(**kwargs):
        yield object()

    async def first(_client, _model, task, _screen, **_kwargs):
        called.append(task.id)
        if task is tasks[2]:
            raise RuntimeError("simulated process failure")
        return Prediction(id=task.id, status="ok" if task is tasks[0] else "failed")

    async def second(_client, _model, task, _screen, **_kwargs):
        called.append(task.id)
        return Prediction(id=task.id)

    monkeypatch.setattr(openai_runner, "AsyncOpenAI", client)
    monkeypatch.setattr(openai_runner, "predict", first)
    with pytest.raises(ExceptionGroup):
        asyncio.run(openai_runner.run(tasks, "no_tools", "gpt-6.2-sol", out, tmp_path, False, 1, "lite"))
    path = out / "no_tools.jsonl"
    saved = index_ids(read_jsonl(path, Prediction))
    assert {k: v.status for k, v in saved.items()} == {"case-0": "ok", "case-1": "failed"}

    called.clear()
    monkeypatch.setattr(openai_runner, "predict", second)
    asyncio.run(openai_runner.run(tasks, "no_tools", "gpt-6.2-sol", out, tmp_path, True, 2, "lite"))
    assert set(called) == {"case-1", "case-2"}
    assert [row.status for row in read_jsonl(path, Prediction)] == ["ok", "ok", "ok"]


def test_spend_ceiling_counts_previous_receipts_on_resume(tmp_path, monkeypatch):
    from harness import openai_runner

    tasks = [Task(id=f"case-{i}", category="coverage_gap", prompt="Screen this point.",
                  lat=30, lon=-97, radius_m=50) for i in range(2)]
    out = tmp_path / "eval"
    calls = []

    @asynccontextmanager
    async def client(**kwargs):
        yield object()

    async def predict(_client, model, task, _screen, *, before_request, record_usage, **_kwargs):
        before_request()
        calls.append(task.id)
        tokens = {"input_tokens": 0, "output_tokens": 2_000, "total_tokens": 2_000}
        response = SimpleNamespace(id=task.id, model=model, service_tier="default", output=[],
                                   usage=SimpleNamespace(model_dump=lambda **_: tokens))
        record_usage(response)
        return Prediction(id=task.id)

    monkeypatch.setattr(openai_runner, "AsyncOpenAI", client)
    monkeypatch.setattr(openai_runner, "predict", predict)
    for resume in (False, True):
        asyncio.run(openai_runner.run(tasks, "no_tools", "gpt-6.2-sol", out, tmp_path, resume, 1,
                                       "lite", Decimal("0.02")))
    assert calls == ["case-0"]
    assert [row.id for row in read_jsonl(out / "no_tools.jsonl", Prediction)] == ["case-0"]
