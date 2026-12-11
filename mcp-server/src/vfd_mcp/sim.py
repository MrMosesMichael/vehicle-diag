"""A scripted ELM327 that speaks bytes, so simulation runs the same code path as real hardware.

Scenario files (``scenarios/*.json``) describe what each ECU answers. The simulator does the
framing itself:

* CAN (protocols 6-9): give each ECU's full response message (including the response service
  byte, e.g. ``"43 02 01 71 01 74"``). It's split into ISO 15765-2 single/first/consecutive
  frames as an ELM327 prints them with headers on.
* J1850 / ISO 9141 / KWP (protocols 1-5): give a list of frame payloads per ECU. Each gets a
  3-byte header and, for J1850, a CRC-8/SAE-J1850 byte so py-obdii's CRC check passes.

Requests not in the scenario get ``NO DATA``. Service $04 swaps in the scenario's
``after_clear`` responses. Permanent DTCs ($0A) survive, as on a real vehicle.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

from obdii.transports.transport_base import TransportBase

CAN_PROTOCOLS = {6, 7, 8, 9}
PROMPT = b"\r\r>"


def scenario_names() -> list[str]:
    return sorted(
        p.name.removesuffix(".json")
        for p in resources.files("vfd_mcp.scenarios").iterdir()
        if p.name.endswith(".json")
    )


def load_scenario(name_or_path: str) -> dict[str, Any]:
    p = Path(name_or_path)
    if p.suffix == ".json" and p.exists():
        return json.loads(p.read_text())
    try:
        text = resources.files("vfd_mcp.scenarios").joinpath(f"{name_or_path}.json").read_text()
    except FileNotFoundError:
        raise ValueError(
            f"unknown scenario {name_or_path!r}; built-in: {', '.join(scenario_names())}"
        ) from None
    return json.loads(text)


def j1850_crc(data: list[int]) -> int:
    """CRC-8/SAE-J1850 (poly 0x1D, init 0xFF, final xor 0xFF)."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1D) if crc & 0x80 else (crc << 1)
            crc &= 0xFF
    return crc ^ 0xFF


def _hx(b: list[int]) -> str:
    return " ".join(f"{x:02X}" for x in b)


def _bytes(s: str) -> list[int]:
    return [int(x, 16) for x in s.split()]


def can_frames(ecu: str, message: list[int]) -> list[str]:
    if len(message) <= 7:
        data = [len(message), *message]
        return [f"{ecu} {_hx(data + [0] * (8 - len(data)))}"]
    n = len(message)
    lines = [f"{ecu} {_hx([0x10 | (n >> 8), n & 0xFF, *message[:6]])}"]
    rest, sn = message[6:], 1
    while rest:
        chunk, rest = rest[:7], rest[7:]
        data = [0x20 | (sn & 0x0F), *chunk]
        lines.append(f"{ecu} {_hx(data + [0] * (8 - len(data)))}")
        sn += 1
    return lines


class SimulatedElm327(TransportBase):
    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = scenario
        self.protocol = int(scenario["protocol"])
        self.responses: dict[str, Any] = dict(scenario["responses"])
        self.selected = 0  # ATSP value; 0 = automatic
        self._out = b""
        self._open = False
        self.cleared = False
        self.log: list[str] = []

    # TransportBase ------------------------------------------------------------
    def connect(self, **_kwargs: object) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def is_connected(self) -> bool:
        return self._open

    def write_bytes(self, query: bytes) -> None:
        if not self._open:
            raise RuntimeError("simulated adapter not connected")
        q = query.decode("ascii").strip().upper().replace(" ", "")
        self.log.append(q)
        self._out = self._answer(q).encode("ascii") + PROMPT

    def read_bytes(self) -> bytes:
        out, self._out = self._out, b""
        return out

    # behaviour ----------------------------------------------------------------
    def _answer(self, q: str) -> str:
        if q.startswith("AT"):
            return self._at(q[2:])
        if self.selected not in (0, self.protocol):
            return "NO DATA"
        if q == "04":
            return self._clear()
        r = self.responses.get(q)
        if r is None:
            return "NO DATA"
        return "\r".join(self._frames(r))

    def _at(self, cmd: str) -> str:
        if cmd == "Z":
            return "\rELM327 v1.5"
        if cmd.startswith("SP"):
            self.selected = int(cmd[2:] or "0", 16)
            return "OK"
        if cmd == "DPN":
            return f"A{self.protocol:X}" if self.selected == 0 else f"{self.selected:X}"
        if cmd == "RV":
            return str(self.scenario.get("adapter_voltage", "12.6V"))
        if cmd in ("I", "@1"):
            return "ELM327 v1.5"
        return "OK"

    def _frames(self, r: dict[str, Any]) -> list[str]:
        lines: list[str] = []
        for ecu, payload in r.items():
            if self.protocol in CAN_PROTOCOLS:
                lines += can_frames(ecu, _bytes(payload))
            else:
                header = [0x48, 0x6B, int(ecu, 16)]
                for frame in payload:
                    data = header + _bytes(frame)
                    if self.protocol in (1, 2):
                        data.append(j1850_crc(data))
                    else:  # ISO 9141 / KWP: simple additive checksum
                        data.append(sum(data) & 0xFF)
                    lines.append(_hx(data))
        return lines

    def _clear(self) -> str:
        self.cleared = True
        for k, v in self.scenario.get("after_clear", {}).items():
            if v is None:
                self.responses.pop(k, None)
            else:
                self.responses[k] = v
        ecus = list(self.responses.get("0100", {}) or {"7E8": None})
        ok = {e: ("44" if self.protocol in CAN_PROTOCOLS else ["44"]) for e in ecus}
        return "\r".join(self._frames(ok))
