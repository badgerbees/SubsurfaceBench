"""Boreye REST and MCP clients and conversion to benchmark predictions."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
import json
import os
from typing import TYPE_CHECKING, Any

import httpx

from harness.schemas import Prediction, Task

if TYPE_CHECKING:
    from mcp import ClientSession

COVERAGE_STATUS = {
    "not_publicly_indexed": "absent",
    "no_live_source_indexed": "absent",
    "no_public_import_at_query_center": "absent",
    "partial_bbox_at_query_center": "partial",
    "local_coverage_unverified": "unverified",
}


def screen_args(task: Task) -> dict[str, float]:
    return {"lat": task.lat, "lon": task.lon, "radius_m": task.radius_m}


def scoped_screen(task: Task, payload: dict[str, Any]) -> dict[str, Any]:
    if task.screen_scope is None:
        return payload
    scope = task.screen_scope
    features = (hit for hit in payload["features"]
                if hit["asset_type"] in scope.asset_types and hit["source_agency"] != "DEMO_SEED")
    return {**payload, "features": sorted(
        features, key=lambda hit: (hit["distance_m"], hit["source_url"], hit["id"]),
    )[:scope.max_assets]}


def from_boreye(task: Task, payload: Mapping[str, Any]) -> Prediction:
    payload = scoped_screen(task, dict(payload))
    asset_fields = ("asset_type", "distance_m", "source_url", "source_agency", "record_date")
    citation_fields = ("source_url", "source_agency", "record_date")
    assets = [{**hit["location"], **{field: hit[field] for field in asset_fields}}
              for hit in payload["features"]]
    conflicts = payload.get("contradictions", [])
    asset_sources = {tuple(asset[field] for field in citation_fields) for asset in assets}
    extra_sources = {
        tuple(source[field] for field in citation_fields)
        for conflict in conflicts for source in conflict["sources"]
    } - asset_sources
    return Prediction.model_validate({
        "id": task.id,
        "assets": assets,
        "citations": [dict(zip(citation_fields, source, strict=True))
                      for source in sorted(extra_sources, key=lambda item: tuple(str(value) for value in item))],
        "contradictions": [{"field": entry["field"], "source_urls": entry["source_urls"]} for entry in conflicts],
        "coverage": {layer: COVERAGE_STATUS.get(status, "unverified")
                     for layer, status in payload["coverage_gap_flag"].items()},
        "disclaimer": payload["disclaimer"],
    })


def run_rest(tasks: list[Task], endpoint: str, headers: dict[str, str]) -> list[Prediction]:
    predictions = []
    with httpx.Client(headers=headers, timeout=30) as client:
        for task in tasks:
            response = client.post(endpoint, json=screen_args(task))
            response.raise_for_status()
            predictions.append(from_boreye(task, response.json()))
    return predictions


@asynccontextmanager
async def mcp_session(
    url: str | None, command: str | None, arguments: list[str], headers: dict[str, str],
) -> AsyncIterator[ClientSession]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    async with AsyncExitStack() as stack:
        if url:
            http = await stack.enter_async_context(httpx.AsyncClient(headers=headers, timeout=30))
            reader, writer, _ = await stack.enter_async_context(streamable_http_client(url, http_client=http))
        elif command:
            # The MCP SDK inherits system configuration. Pass only Boreye settings
            # to avoid carrying a parent virtual environment into the server.
            names = ("DATABASE_URL", "BOREYE_API_KEY", "BOREYE_ENV")
            server_env = {name: os.environ[name] for name in names if name in os.environ}
            params = StdioServerParameters(command=command, args=arguments, env=server_env)
            reader, writer = await stack.enter_async_context(stdio_client(params))
        else:
            raise ValueError("MCP requires --mcp-url or --mcp-command.")
        session = await stack.enter_async_context(ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=30)))
        await session.initialize()
        yield session


async def call_mcp_screen(session: ClientSession, arguments: dict[str, float]) -> dict[str, Any]:
    result = await session.call_tool("screen_subsurface", arguments=arguments)
    if result.isError:
        raise ValueError(f"Boreye screen error: {result.content}")
    payload = result.structuredContent
    if payload is None:
        text = next((part.text for part in result.content if part.type == "text"), None)
        if text is None:
            raise ValueError("Missing Boreye screen payload.")
        payload = json.loads(text)
    return payload.get("result", payload)


async def run_mcp(
    tasks: list[Task], url: str | None, command: str | None, arguments: list[str], headers: dict[str, str],
) -> list[Prediction]:
    async with mcp_session(url, command, arguments, headers) as session:
        return [from_boreye(task, await call_mcp_screen(session, screen_args(task))) for task in tasks]
