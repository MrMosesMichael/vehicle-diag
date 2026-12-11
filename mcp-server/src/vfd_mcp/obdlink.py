"""Adapter link: py-obdii for transport, init and protocol detection; our own message assembly.

py-obdii (0.10.5b0) handles the ELM327 conversation, protocol auto-detection, line splitting,
CAN header parsing and the J1850 CRC check. Message assembly is done here because:

* its J1850 multi-frame merge sorts frames by a sequence byte that J1850 service $03/$09 replies
  don't have, which corrupts multi-frame replies;
* its ``DTC.parse`` expects the CAN count byte, so it misreads non-CAN service $03 replies;
* it strips the response service byte before we can check it, so a negative response
  (``7F <svc> <NRC>``) would be decoded as data;
* its ``Mode`` enum labels $06 as "PENDING_DTC" and $07 as "CONTROL_MODULE"; per SAE J1979
  $06 is on-board monitoring results and $07 is pending DTCs. Services are addressed by number
  here, never by those names.

Every request goes through :class:`~vfd_mcp.policy.GuardedTransport`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from obdii import Connection, Protocol
from obdii.command import Command
from obdii.errors import ResponseBaseError
from obdii.mode import Mode
from obdii.modes import ModeAT
from obdii.protocols.protocol_can import FrameKind
from obdii.response import Context
from obdii.transports.transport_base import TransportBase

from .policy import CLEAR_SERVICE, READ_SERVICES, GuardedTransport, ReadOnlyViolation

_log = logging.getLogger(__name__)

CAN_PROTOCOLS = {6, 7, 8, 9, 10, 11, 12}
PROTOCOL_NAMES = {
    1: "SAE J1850 PWM (41.6 kbaud)",
    2: "SAE J1850 VPW (10.4 kbaud)",
    3: "ISO 9141-2",
    4: "ISO 14230-4 KWP (5 baud init)",
    5: "ISO 14230-4 KWP (fast init)",
    6: "ISO 15765-4 CAN (11 bit, 500 kbaud)",
    7: "ISO 15765-4 CAN (29 bit, 500 kbaud)",
    8: "ISO 15765-4 CAN (11 bit, 250 kbaud)",
    9: "ISO 15765-4 CAN (29 bit, 250 kbaud)",
    10: "SAE J1939 CAN",
    11: "USER1 CAN",
    12: "USER2 CAN",
}


class LinkError(RuntimeError):
    pass


@dataclass
class Reply:
    """Per-ECU replies to one request. Each message still starts with the response service byte."""

    service: int
    pid: str
    messages: dict[str, list[list[int]]] = field(default_factory=dict)
    negative: dict[str, int] = field(default_factory=dict)  # ECU -> NRC
    no_data: bool = False

    def data(self, ecu: str) -> list[list[int]]:
        """Messages for an ECU with service byte and PID/frame bytes stripped."""
        strip = 1 + len(self.pid) // 2
        return [m[strip:] for m in self.messages.get(ecu, [])]


class ObdLink:
    def __init__(self, transport: TransportBase, protocol: int = 0) -> None:
        self.guard = GuardedTransport(transport)
        self.conn = Connection(
            self.guard,
            protocol=Protocol(protocol),
            auto_connect=False,
            early_return=False,
            log_handler=None,  # otherwise py-obdii adds an INFO handler to the root logger
        )
        self.adapter_id: str | None = None

    # -------------------------------------------------------------- lifecycle
    def open(self) -> None:
        try:
            self.conn.connect()
        except ConnectionError as e:
            raise LinkError(f"adapter connection failed: {e}") from e
        if self.protocol_number <= 0:
            raise LinkError(
                "adapter connected but no vehicle protocol was found (ignition on? "
                "adapter firmly seated?)"
            )
        self.adapter_id = self._at(ModeAT.VERSION_ID)

    def close(self) -> None:
        self.conn.close()

    @property
    def protocol_number(self) -> int:
        return int(self.conn.protocol.value)

    @property
    def protocol_name(self) -> str:
        return PROTOCOL_NAMES.get(self.protocol_number, f"unknown ({self.protocol_number})")

    @property
    def is_can(self) -> bool:
        return self.protocol_number in CAN_PROTOCOLS

    def adapter_voltage(self) -> str | None:
        """ELM327 AT RV: voltage at DLC pin 16 as the adapter measures it."""
        return self._at(ModeAT.READ_VOLTAGE)

    def _at(self, cmd: Command) -> str | None:
        try:
            v = self.conn.query(cmd).value
        except ResponseBaseError:
            return None
        return str(v).strip() or None if v is not None else None

    # ---------------------------------------------------------------- request
    def request(self, service: int, pid: str = "") -> Reply:
        if service not in READ_SERVICES and service != CLEAR_SERVICE:
            # The transport guard would refuse it too; fail early with the same error.
            raise ReadOnlyViolation(f"service ${service:02X} is not a read-only OBD-II service")
        cmd: Command = Command(Mode(service), pid)
        reply = Reply(service=service, pid=pid)
        try:
            resp = self.conn.query(cmd)
        except ResponseBaseError as e:  # NO DATA, CAN ERROR, BUS INIT... from the adapter
            _log.debug("service %02X %s: %s", service, pid, e)
            reply.no_data = True
            return reply
        handler = self.conn.protocol_handler
        lines = handler.to_lines(resp.raw)
        frames = handler.to_frames(lines, Context(cmd, self.conn.protocol))
        by_ecu: dict[str, list] = {}
        for f in frames:
            by_ecu.setdefault(f.ecu.decode("ascii"), []).append(f)
        for ecu, fs in by_ecu.items():
            msgs = self._assemble_can(fs) if self.is_can else [list(f.payload) for f in fs]
            for m in msgs:
                if m and m[0] == 0x7F:
                    reply.negative[ecu] = m[2] if len(m) > 2 else -1
                elif m and m[0] == (service | 0x40):
                    reply.messages.setdefault(ecu, []).append(m)
        if not reply.messages and not reply.negative:
            reply.no_data = True
        return reply

    @staticmethod
    def _assemble_can(frames: list) -> list[list[int]]:
        out: list[list[int]] = []
        current: list[int] | None = None
        need = 0
        for f in frames:
            if f.kind == FrameKind.SINGLE:
                out.append(list(f.payload))
            elif f.kind == FrameKind.FIRST:
                current, need = list(f.payload), f.dlc
            elif f.kind == FrameKind.CONSECUTIVE and current is not None:
                current.extend(f.payload)
                if len(current) >= need:
                    out.append(current[:need])
                    current = None
        if current is not None:
            _log.warning("incomplete multi-frame message dropped (%d/%d bytes)", len(current), need)
        return out
