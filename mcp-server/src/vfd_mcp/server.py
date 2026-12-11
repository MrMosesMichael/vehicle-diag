"""MCP server: read-only OBD-II tools; clear_dtcs is registered only with --allow-clear."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .clear import ClearGate
from .obdlink import LinkError, ObdLink
from .policy import ReadOnlyViolation
from .service import DiagnosticService

INSTRUCTIONS = """\
Read-only generic OBD-II (SAE J1979) access through an ELM327-compatible adapter, or a simulator.
Results from read_dtcs use the vfd.scan/1 schema: save them to a file and add them to a case
with the vehicle-fault-diagnosis skill (case_log.py add-scan). Everything read here is
measured evidence for that case. Generic OBD-II reaches emissions ECUs only; say so when a
fault likely lives in a body/chassis module. This server never writes, codes, adapts or
flashes anything."""

READ = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


class ClearConfirmation(BaseModel):
    phrase: str = Field(description="Type the confirmation phrase exactly as shown to clear codes")


class Session:
    """One adapter link, opened on first use, used by one tool call at a time."""

    def __init__(self, make_link: Callable[[], ObdLink], source: str) -> None:
        self._make_link = make_link
        self.source = source
        self._svc: DiagnosticService | None = None
        self._lock = threading.Lock()

    def service(self) -> DiagnosticService:
        if self._svc is None:
            link = self._make_link()
            link.open()
            self._svc = DiagnosticService(link, self.source)
        return self._svc

    async def run(self, fn: Callable[[DiagnosticService], Any]) -> Any:
        def call() -> Any:
            with self._lock:
                try:
                    return fn(self.service())
                except LinkError:
                    self._svc = None  # retry the connection next call
                    raise

        try:
            return await anyio.to_thread.run_sync(call)
        except ReadOnlyViolation as e:
            raise RuntimeError(f"blocked by read-only policy: {e}") from e

    def close(self) -> None:
        if self._svc is not None:
            self._svc.link.close()
            self._svc = None


def build_server(
    session: Session, allow_clear: bool = False, snapshot_dir: Path | None = None
) -> MCPServer:
    srv = MCPServer(name="vfd-obd", instructions=INSTRUCTIONS)

    @srv.tool(title="Connection info", annotations=READ)
    async def connection_info() -> dict[str, Any]:
        """Adapter, detected protocol, VIN (if the vehicle reports one), adapter voltage at the
        DLC, and what this connection can and can't reach. Call this first."""
        info = await session.run(lambda s: s.info())
        info["clear_enabled"] = allow_clear
        return info

    @srv.tool(title="List responding ECUs", annotations=READ)
    async def list_modules() -> dict[str, Any]:
        """ECUs that answer generic OBD-II, with MIL state, DTC count and readiness monitors
        (PID $01). Only emissions-related ECUs answer generic OBD-II."""
        return await session.run(lambda s: s.list_modules())

    @srv.tool(title="Read DTCs", annotations=READ)
    async def read_dtcs(
        kinds: list[str] | None = None,
    ) -> dict[str, Any]:
        """Read stored ($03), pending ($07) and permanent ($0A) DTCs from every responding ECU.
        kinds: any of "stored", "pending", "permanent" (default: all three).
        Returns the vfd.scan/1 schema used by the vehicle-fault-diagnosis skill."""
        return await session.run(lambda s: s.read_dtcs(kinds))

    @srv.tool(title="Freeze frame", annotations=READ)
    async def freeze_frame() -> dict[str, Any]:
        """Generic freeze frame (service $02, frame 0): the conditions when the triggering DTC
        was stored. Each value includes raw bytes."""
        return await session.run(lambda s: s.freeze_frame())

    @srv.tool(title="List supported PIDs", annotations=READ)
    async def list_supported_pids() -> dict[str, Any]:
        """Mode $01 PIDs each ECU says it supports, with names usable in read_pids."""
        return await session.run(lambda s: s.list_supported_pids())

    @srv.tool(title="Read live data (PIDs)", annotations=READ)
    async def read_pids(pids: list[str]) -> dict[str, Any]:
        """One snapshot of Mode $01 live data. pids: hex PIDs ("0C") or names ("ENGINE_SPEED"),
        at most 16. Unsupported PIDs are listed, not requested. Repeat the call for trends."""
        return await session.run(lambda s: s.read_pids(pids))

    @srv.tool(title="Mode 6 test results", annotations=READ)
    async def mode6(mids: list[str] | None = None) -> dict[str, Any]:
        """On-board monitor test results (service $06): value vs limits per test, with FAIL
        flags. mids: optional hex monitor IDs; default is every supported MID. CAN vehicles
        are decoded; older protocols return raw bytes and a note."""
        return await session.run(lambda s: s.mode6(mids))

    if not allow_clear:
        return srv

    gate_holder: dict[str, ClearGate] = {}
    snap_dir = snapshot_dir or Path.home() / "vehicle-cases" / "snapshots"

    def gate(s: DiagnosticService) -> ClearGate:
        if "g" not in gate_holder or gate_holder["g"].service is not s:
            gate_holder["g"] = ClearGate(s, snap_dir)
        return gate_holder["g"]

    @srv.tool(
        title="Clear DTCs (needs user confirmation)",
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
        ),
    )
    async def clear_dtcs(
        ctx: Context,
        confirmation_token: str | None = None,
        confirmation_phrase: str | None = None,
    ) -> dict[str, Any]:
        """Clear emission DTCs and the MIL (service $04) after the person confirms.
        Only after a repair, never to hide a fault. Engine must be off, vehicle stopped.
        Call with no arguments first. If the client can show a confirmation form it will;
        otherwise this returns the codes, a token and a phrase: show the person the codes and
        consequences, ask them to type the phrase themselves, then call again with the token
        and exactly what they typed. Never type the phrase on the person's behalf."""
        pre = await session.run(lambda s: gate(s).preflight())
        if not pre["ok"]:
            return {"cleared": False, "refused": pre["reasons"], "codes": pre["codes"]}

        if confirmation_token:
            err = await session.run(
                lambda s: gate(s).redeem(confirmation_token, confirmation_phrase or "", pre)
            )
            if err:
                return {"cleared": False, "refused": [err]}
            return await session.run(lambda s: gate(s).execute())

        message = (
            "Clear these codes?\n  "
            + "\n  ".join(pre["codes"] or ["(none stored; MIL only)"])
            + f"\n\n{pre['consequences']}\n\nType exactly: {pre['phrase']}"
        )
        try:
            answer = await ctx.elicit(message, ClearConfirmation)
        except Exception:  # client can't elicit: fall back to an in-conversation token
            token = await session.run(lambda s: gate(s).issue_token(pre))
            return {
                "cleared": False,
                "confirmation_required": True,
                "codes": pre["codes"],
                "consequences": pre["consequences"],
                "phrase": pre["phrase"],
                "confirmation_token": token,
                "expires_in_s": 300,
                "instructions": "Show the person the codes and consequences. Ask them to type "
                f"'{pre['phrase']}' themselves. Then call clear_dtcs with "
                "confirmation_token and confirmation_phrase set to what they typed.",
            }
        if answer.action != "accept" or answer.data is None:
            return {"cleared": False, "refused": [f"user chose {answer.action}"]}
        if answer.data.phrase.strip().upper() != pre["phrase"]:
            return {
                "cleared": False,
                "refused": [f"phrase didn't match '{pre['phrase']}'; nothing was cleared"],
            }
        return await session.run(lambda s: gate(s).execute())

    return srv
