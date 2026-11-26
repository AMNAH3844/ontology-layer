"""Tests for the MCP server.

The end-to-end test starts the real server as a separate process and talks to it
over stdio, the same way Claude Desktop does.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mcp_server.server import build_server, build_service, parse_args

ROOT = Path(__file__).resolve().parents[1]
FINVANTAGE = ROOT / "examples" / "finvantage"
ONTOLOGY = FINVANTAGE / "ontology.yaml"
DATA = FINVANTAGE / "sample_data"
METRICS = FINVANTAGE / "metrics.py"

EXPECTED_TOOLS = {
    "check_readiness",
    "check_answerable",
    "search_terms",
    "get_entity",
    "get_relationships",
    "get_metric",
    "evaluate_metric",
    "get_node",
    "find_nodes",
    "get_neighbors",
}


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


# --- building the server in-process ----------------------------------------


def test_build_service_loads_everything():
    service = build_service(ONTOLOGY, DATA, METRICS, today=date(2026, 11, 23))
    assert service.overview()["ready"] is True
    assert set(service.metrics) == {
        "ActiveLease",
        "OverdueLease",
        "MileageOverage",
        "DrivingRiskScore",
        "ServiceDue",
    }


def test_build_service_without_data_is_an_empty_graph():
    service = build_service(ONTOLOGY)
    assert service.overview()["ready"] is False


def test_server_registers_all_tools():
    server = build_server(build_service(ONTOLOGY, DATA, METRICS))
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS


def test_every_tool_has_a_description():
    server = build_server(build_service(ONTOLOGY, DATA, METRICS))
    for tool in asyncio.run(server.list_tools()):
        assert tool.description and len(tool.description) > 20, tool.name


def test_every_tool_is_read_only_by_name():
    """No tool should suggest changing data."""
    for name in EXPECTED_TOOLS:
        assert not name.startswith(("add_", "delete_", "update_", "set_", "write_"))


def test_arguments_are_parsed():
    args = parse_args(["--ontology", "o.yaml", "--data", "d", "--today", "2026-11-23"])
    assert args.ontology == Path("o.yaml")
    assert args.today == date(2026, 11, 23)
    assert args.transport == "stdio"


# --- the real server over stdio ---------------------------------------------


def _text(result) -> str:
    return "".join(block.text for block in result.content if getattr(block, "type", "") == "text")


def _json(result) -> dict:
    return json.loads(_text(result))


@pytest.mark.anyio
async def test_server_works_end_to_end_over_stdio():
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m", "mcp_server.server",
            "--ontology", str(ONTOLOGY),
            "--data", str(DATA),
            "--metrics", str(METRICS),
            "--today", "2026-11-23",
        ],  # fmt: skip
        env=env,
        cwd=str(ROOT),
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            listed = await session.list_tools()
            assert {t.name for t in listed.tools} == EXPECTED_TOOLS

            ready = _json(await session.call_tool("check_readiness", {}))
            assert ready["ready"] is True
            assert ready["entities"]["Lease"] == 40

            covered = _json(
                await session.call_tool(
                    "check_answerable",
                    {"question": "Which customers are over their mileage allowance "
                                 "and have a missed payment?"},
                )
            )
            assert covered["verdict"] == "answerable"

            missing = _json(
                await session.call_tool(
                    "check_answerable", {"question": "What is each customer's credit score?"}
                )
            )
            assert missing["answerable"] is False
            assert "credit" in missing["unmatched_words"]

            metric = _json(await session.call_tool("get_metric", {"name": "OverdueLease"}))
            assert metric["computable"] is True

            overdue = _json(
                await session.call_tool(
                    "evaluate_metric", {"name": "OverdueLease", "only_true": True}
                )
            )
            assert overdue["true_count"] > 0
            first = overdue["results"][0]["key"]

            leases = _json(
                await session.call_tool(
                    "get_neighbors",
                    {"entity": "Lease", "key": first, "relationship": "HAS_PAYMENT"},
                )
            )
            assert any(p["status"] in ("late", "missed") for p in leases["nodes"])

            found = _json(
                await session.call_tool(
                    "find_nodes", {"entity": "Payment", "filters": {"status": "missed"}}
                )
            )
            assert found["total"] > 0

            # Errors come back as tool errors, not as a crashed server.
            bad = await session.call_tool("get_entity", {"name": "Spaceship"})
            # the flag is called is_error in mcp 2.x and isError in mcp 1.x
            assert getattr(bad, "is_error", getattr(bad, "isError", False)) is True
            assert "Unknown entity" in _text(bad)

            still_alive = _json(await session.call_tool("check_readiness", {}))
            assert still_alive["ready"] is True


def test_server_exits_with_a_clear_error_for_a_bad_ontology(tmp_path):
    import subprocess

    bad = tmp_path / "bad.yaml"
    bad.write_text("entities: {}\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "mcp_server.server", "--ontology", str(bad)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        timeout=60,
    )
    assert result.returncode == 1
    assert "error:" in result.stderr
    assert result.stdout == ""  # stdout is reserved for the MCP protocol
