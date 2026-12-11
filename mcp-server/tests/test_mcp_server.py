"""End-to-end through an in-process MCP client (legacy mode, so elicitation has a back channel)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from mcp import Client, types

from vfd_mcp.server import build_server


def call(srv: Any, tool: str, args: dict[str, Any] | None = None, elicit: Any = None) -> Any:
    async def go() -> Any:
        async with Client(srv, elicitation_callback=elicit, mode="legacy") as c:
            r = await c.call_tool(tool, args or {})
            if r.is_error:
                return {"error": r.content[0].text}
            return (
                r.structured_content
                if r.structured_content is not None
                else json.loads(r.content[0].text)
            )

    return asyncio.run(go())


def tools(srv: Any) -> dict[str, types.Tool]:
    async def go() -> Any:
        async with Client(srv, mode="legacy") as c:
            return {t.name: t for t in (await c.list_tools()).tools}

    return asyncio.run(go())


def answer(phrase: str | None, action: str = "accept") -> Any:
    seen: list[str] = []

    async def cb(_context: Any, params: Any) -> types.ElicitResult:
        seen.append(params.message)
        return types.ElicitResult(action=action, content={"phrase": phrase} if phrase else None)

    cb.seen = seen  # type: ignore[attr-defined]
    return cb


def test_read_only_by_default(rig: Any) -> None:
    t = tools(build_server(rig("sequoia_can_lean").session))
    assert "clear_dtcs" not in t
    assert {
        "connection_info",
        "list_modules",
        "read_dtcs",
        "freeze_frame",
        "read_pids",
        "mode6",
        "list_supported_pids",
    } <= set(t)
    assert all(x.annotations and x.annotations.read_only_hint for x in t.values())


def test_read_tools(rig: Any) -> None:
    srv = build_server(rig("sequoia_can_lean").session)
    info = call(srv, "connection_info")
    assert info["protocol_number"] == 6 and info["clear_enabled"] is False
    dtcs = call(srv, "read_dtcs", {"kinds": ["stored"]})
    assert [f["code"] for f in dtcs["faults"]] == ["P0171", "P0174"]
    pids = call(srv, "read_pids", {"pids": ["LONG_FUEL_TRIM_BANK_1"]})
    assert pids["values"]["7E8"]["pids"][0]["value"] > 20
    bad = call(srv, "read_dtcs", {"kinds": ["everything"]})
    assert "error" in bad


def test_clear_confirmed_by_elicitation(rig: Any, tmp_path: Path) -> None:
    r = rig("atlas_can_low_voltage")
    srv = build_server(r.session, allow_clear=True, snapshot_dir=tmp_path)
    cb = answer("clear 2 codes")
    out = call(srv, "clear_dtcs", elicit=cb)
    assert out["cleared"] is True, out
    assert "P0562" in cb.seen[0] and "Type exactly: CLEAR 2 CODES" in cb.seen[0]
    assert out["dtcs_after"]["faults"] == []
    snap = json.loads(Path(out["snapshot_file"]).read_text())
    assert {f["code"] for f in snap["dtcs"]["faults"]} == {"P0562", "U0101"}
    assert r.sim is not None and r.sim.log.count("04") == 1


def test_clear_wrong_phrase_or_decline(rig: Any, tmp_path: Path) -> None:
    for cb in (answer("yes"), answer(None, action="decline")):
        r = rig("atlas_can_low_voltage")
        out = call(
            build_server(r.session, allow_clear=True, snapshot_dir=tmp_path),
            "clear_dtcs",
            elicit=cb,
        )
        assert out["cleared"] is False and out["refused"]
        assert r.sim is not None and "04" not in r.sim.log
    assert not list(tmp_path.iterdir())  # no snapshot unless actually clearing


def test_clear_refused_with_engine_running(rig: Any, tmp_path: Path) -> None:
    r = rig("sequoia_can_lean")  # idling at 744 rpm
    cb = answer("CLEAR 3 CODES")
    out = call(
        build_server(r.session, allow_clear=True, snapshot_dir=tmp_path), "clear_dtcs", elicit=cb
    )
    assert out["cleared"] is False and "engine is running" in out["refused"][0]
    assert cb.seen == [] and r.sim is not None and "04" not in r.sim.log


def test_clear_refused_when_rpm_unreadable(rig: Any, tmp_path: Path) -> None:
    r = rig("atlas_can_low_voltage", **{"010C": {}})
    out = call(
        build_server(r.session, allow_clear=True, snapshot_dir=tmp_path),
        "clear_dtcs",
        elicit=answer("CLEAR 2 CODES"),
    )
    assert out["cleared"] is False and "could not be read" in out["refused"][0]


def test_clear_token_fallback(rig: Any, tmp_path: Path) -> None:
    r = rig("atlas_can_low_voltage")
    srv = build_server(r.session, allow_clear=True, snapshot_dir=tmp_path)

    async def go() -> list[Any]:
        out = []
        async with Client(srv, mode="legacy") as c:  # no elicitation support

            async def tool(args: dict[str, Any]) -> Any:
                res = await c.call_tool("clear_dtcs", args)
                return res.structured_content

            first = await tool({})
            out.append(first)
            tok = first["confirmation_token"]
            out.append(await tool({"confirmation_token": tok, "confirmation_phrase": "ok"}))
            out.append(
                await tool({"confirmation_token": tok, "confirmation_phrase": first["phrase"]})
            )  # token spent
            second = await tool({})
            out.append(
                await tool(
                    {
                        "confirmation_token": second["confirmation_token"],
                        "confirmation_phrase": second["phrase"],
                    }
                )
            )
        return out

    first, wrong, reused, ok = asyncio.run(go())
    assert first["confirmation_required"] and first["phrase"] == "CLEAR 2 CODES"
    assert wrong["cleared"] is False and "doesn't match" in wrong["refused"][0]
    assert reused["cleared"] is False and "unknown or expired" in reused["refused"][0]
    assert ok["cleared"] is True
    assert r.sim is not None and r.sim.log.count("04") == 1
