"""The only path that can send service $04 (clear DTCs). Exists only with --allow-clear.

Order of operations:
1. Preflight: engine speed and vehicle speed must read 0 (key on, engine off, stationary).
   If either can't be read, refuse: "can't verify" isn't "safe".
2. Confirmation from a person, by either
   a. MCP elicitation: the client shows a form and the user types the exact phrase
      (``CLEAR <n> CODES``). Clients may let an agent answer elicitations; it's still the
      strongest signal available to a server.
   b. Fallback when the client can't elicit: a single-use token, valid 5 minutes, bound to the
      exact set of codes present. The model must show the user what will be erased, ask in
      the conversation, and pass back the phrase the user typed.
3. Snapshot (DTCs, freeze frame, monitor status) written to disk *before* clearing.
4. One $04 request through the armed guard, then a re-read to show the result.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .service import DiagnosticService

TOKEN_TTL_S = 300

CONSEQUENCES = (
    "Clearing erases stored, pending and freeze-frame data in the emissions ECUs, turns off the "
    "MIL, and resets readiness monitors to 'incomplete' until the drive cycles finish (the "
    "vehicle can fail an emissions inspection until then). Permanent DTCs are not cleared by "
    "this; they clear themselves after the ECU sees the fault pass. A snapshot is saved first."
)


@dataclass
class _Pending:
    phrase: str
    codes_hash: str
    expires: float


class ClearGate:
    def __init__(self, service: DiagnosticService, snapshot_dir: Path) -> None:
        self.service = service
        self.snapshot_dir = snapshot_dir
        self._pending: dict[str, _Pending] = {}

    # ----------------------------------------------------------------- checks
    def preflight(self) -> dict[str, Any]:
        reasons = []
        r = self.service.read_pids(["0C", "0D"])
        seen: dict[str, float] = {}
        for ecu in r["values"].values():
            for p in ecu["pids"]:
                if isinstance(p.get("value"), int | float):
                    seen[p["name"]] = max(seen.get(p["name"], 0), float(p["value"]))
        rpm, speed = seen.get("ENGINE_SPEED"), seen.get("VEHICLE_SPEED")
        if rpm is None:
            reasons.append("engine speed could not be read, so engine-off can't be verified")
        elif rpm > 0:
            reasons.append(f"engine is running ({rpm:.0f} rpm): switch it off, key on, then retry")
        if speed is None:
            reasons.append("vehicle speed could not be read")
        elif speed > 0:
            reasons.append(f"vehicle is moving ({speed:.0f} km/h)")
        dtcs = self.service.read_dtcs(["stored", "pending"])
        codes = sorted(f"{f['module']}:{f['code']}" for f in dtcs["faults"])
        n = len(dtcs["faults"])
        return {
            "ok": not reasons,
            "reasons": reasons,
            "codes": [
                f"{f['code']} ({', '.join(f['status'])}) from {f['module']}" for f in dtcs["faults"]
            ],
            "phrase": f"CLEAR {n} CODES" if n else "CLEAR MIL",
            "codes_hash": hashlib.sha256("|".join(codes).encode()).hexdigest()[:16],
            "consequences": CONSEQUENCES,
        }

    # ----------------------------------------------------------------- tokens
    def issue_token(self, pre: dict[str, Any]) -> str:
        self._expire()
        token = secrets.token_hex(4)
        self._pending[token] = _Pending(pre["phrase"], pre["codes_hash"], time.time() + TOKEN_TTL_S)
        return token

    def redeem(self, token: str, phrase: str, pre: dict[str, Any]) -> str | None:
        """Return None if OK, else the reason it's refused. Tokens are single use either way."""
        self._expire()
        p = self._pending.pop(token, None)
        if p is None:
            return "unknown or expired confirmation token; start again without a token"
        if p.codes_hash != pre["codes_hash"]:
            return "the stored codes changed since confirmation was requested; start again"
        if phrase.strip().upper() != p.phrase:
            return f"confirmation phrase doesn't match; the user must type exactly '{p.phrase}'"
        return None

    def _expire(self) -> None:
        now = time.time()
        for t in [t for t, p in self._pending.items() if p.expires < now]:
            del self._pending[t]

    # ---------------------------------------------------------------- execute
    def execute(self) -> dict[str, Any]:
        snap = self.service.snapshot()
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.snapshot_dir / f"pre-clear-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(snap, indent=2, default=str))
        link = self.service.link
        with link.guard.armed_for_clear():
            reply = link.request(0x04)
        self.service._supported = None
        after = self.service.read_dtcs()
        return {
            "cleared": bool(reply.messages),
            "acknowledged_by": sorted(reply.messages),
            "refused_by": {e: f"NRC {n:02X}" for e, n in reply.negative.items()},
            "snapshot_file": str(path),
            "dtcs_after": after,
            "next": "Run the conditions that set the fault (freeze-frame conditions / drive "
            "cycle), then re-read DTCs and readiness monitors to verify the repair.",
        }
