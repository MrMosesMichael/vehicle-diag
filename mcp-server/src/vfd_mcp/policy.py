"""Read-only enforcement at the lowest layer: every byte sent to the adapter passes through here.

The guard wraps the transport, not the high-level API, so a bug or a new code path above it
still can't send a write. Rules:

* ELM327 ``AT`` commands configure the adapter and never reach an ECU. Even so, only the
  ones this server needs are allowed (reset, echo/headers/spaces, protocol select/describe,
  identify, read voltage). Not allowed: ``AT SH``/``AT CRA`` (custom headers, i.e. physical
  addressing of arbitrary modules), ``AT CV`` (rewrites the adapter's voltage calibration),
  ``AT WM``/``AT MA``, programmable parameters (``AT PP``) and the rest.
* OBD-II requests are allowed only for the read services below (SAE J1979 service numbers).
* Service $04 (clear DTCs / reset MIL and monitors) is refused unless the guard was armed for
  exactly one request by :meth:`GuardedTransport.armed_for_clear`, which only the confirmed
  clear workflow calls.
* Everything else is refused, including $08 (on-board actuator tests) and every
  UDS/KWP service ($10+: sessions, security access, writes, routines, downloads).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from obdii.transports.transport_base import TransportBase

READ_SERVICES: dict[int, str] = {
    0x01: "current powertrain data",
    0x02: "freeze frame data",
    0x03: "stored (confirmed) DTCs",
    0x05: "oxygen sensor test results (non-CAN)",
    0x06: "on-board monitoring test results (Mode 6)",
    0x07: "pending DTCs",
    0x09: "vehicle information",
    0x0A: "permanent DTCs",
}
CLEAR_SERVICE = 0x04

_HEX = re.compile(r"^[0-9A-F]+$")
# ELM327 commands (after "AT") this server may send; see ELM327 datasheet AT command summary.
AT_ALLOWED = re.compile(r"^(Z|WS|D|I|@1|E[01]|H[01]|S[01]|L[01]|SPA?[0-9A-C]|DPN?|RV|AT[0-2])$")


class ReadOnlyViolation(PermissionError):
    """A request that isn't on the read-only allowlist was about to be sent."""


def classify(query: bytes) -> tuple[str, int | None]:
    """Return ("at", None) or ("obd", service). Raises ReadOnlyViolation for anything else."""
    text = query.decode("ascii", errors="replace").strip().upper().replace(" ", "")
    if text.startswith("AT"):
        if not AT_ALLOWED.match(text[2:]):
            raise ReadOnlyViolation(f"adapter command {text!r} is not on the allowlist")
        return "at", None
    if not text or not _HEX.match(text) or len(text) % 2:
        raise ReadOnlyViolation(f"refusing non-hex request {text!r}")
    return "obd", int(text[:2], 16)


class GuardedTransport(TransportBase):
    def __init__(self, inner: TransportBase) -> None:
        self.inner = inner
        self._clear_armed = False
        self._lock = threading.Lock()
        self.sent: list[bytes] = []  # audit trail of everything written, for logs/tests

    @contextmanager
    def armed_for_clear(self) -> Iterator[None]:
        """Allow exactly one service $04 request inside this block."""
        with self._lock:
            self._clear_armed = True
        try:
            yield
        finally:
            with self._lock:
                self._clear_armed = False

    def write_bytes(self, query: bytes) -> None:
        kind, service = classify(query)
        if kind == "obd":
            if service == CLEAR_SERVICE:
                with self._lock:
                    if not self._clear_armed:
                        raise ReadOnlyViolation(
                            "service $04 (clear DTCs) is only sent by the confirmed clear workflow"
                        )
                    self._clear_armed = False  # one shot
            elif service not in READ_SERVICES:
                raise ReadOnlyViolation(
                    f"service ${service:02X} is not a read-only OBD-II service; refused"
                )
        self.sent.append(query)
        self.inner.write_bytes(query)

    def read_bytes(self) -> bytes:
        return self.inner.read_bytes()

    def connect(self, **kwargs: object) -> None:
        self.inner.connect(**kwargs)

    def close(self) -> None:
        self.inner.close()

    def is_connected(self) -> bool:
        return self.inner.is_connected()

    def __repr__(self) -> str:
        return f"<GuardedTransport {self.inner!r}>"
