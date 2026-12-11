"""Read-only diagnostic operations over an :class:`ObdLink`. Synchronous; the server runs these in a
worker thread one at a time.

DTC reads return the skill's scan schema (``vfd.scan/1``, see
``vehicle-fault-diagnosis/scripts/parse_scan.py``) so a live read can go straight into
``case_log.py add-scan``.

Decoding references: SAE J1979 / ISO 15031-5 message layouts for services $01-$0A (DTC byte
layout, PID 01 status, PID 00/20/40 support bitmaps, CAN Mode 6 9-byte test records). PID values
are decoded by py-obdii's Mode 01 formulas where it has one; otherwise the raw bytes are returned.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from obdii.basetypes import MISSING
from obdii.command import Command
from obdii.modes import Mode01

from .obdlink import ObdLink, Reply

SCHEMA = "vfd.scan/1"
MAX_PIDS_PER_CALL = 16

PID_COMMANDS: dict[int, tuple[str, Command]] = {
    int(c.pid): (name, c)
    for name, c in vars(Mode01).items()
    if isinstance(c, Command) and isinstance(c.pid, int)
}
PID_BY_NAME: dict[str, int] = {name: pid for pid, (name, _c) in PID_COMMANDS.items()}

_CATEGORY = "PCBU"


# ----------------------------------------------------------------------- decoding


def dtc_from_bytes(hi: int, lo: int) -> str:
    return f"{_CATEGORY[hi >> 6]}{(hi >> 4) & 0x3:X}{hi & 0xF:X}{lo:02X}"


def decode_dtcs(link: ObdLink, reply: Reply, ecu: str) -> list[str]:
    codes: list[str] = []
    for data in reply.data(ecu):
        if link.is_can:
            # CAN: first byte is the number of DTCs, then 2 bytes each.
            count, body = (data[0], data[1:]) if data else (0, [])
            pairs = [(body[i], body[i + 1]) for i in range(0, min(len(body), count * 2) - 1, 2)]
        else:
            # Non-CAN: up to 3 DTCs per frame, zero-padded.
            pairs = [(data[i], data[i + 1]) for i in range(0, len(data) - 1, 2)]
        codes += [dtc_from_bytes(h, lo) for h, lo in pairs if (h, lo) != (0, 0)]
    return codes


def bitmap_pids(base: int, data: list[int]) -> list[int]:
    if len(data) < 4:
        return []
    v = int.from_bytes(bytes(data[:4]), "big")
    return [base + i for i in range(1, 33) if v >> (32 - i) & 1]


def ecu_label(link: ObdLink, ecu: str) -> str:
    """Conventional meaning of the responder address. A convention, not a guarantee."""
    if link.is_can and len(ecu) == 3 and ecu.upper().startswith("7E"):
        n = int(ecu[2], 16) - 7  # 7E8 -> 1
        role = {1: "usually engine", 2: "often transmission"}.get(n, "other emissions ECU")
        return f"ECU {ecu} (ISO 15765-4 responder #{n}, {role})"
    if not link.is_can:
        role = {"10": "engine controller", "18": "transmission controller"}.get(ecu.upper())
        return f"ECU {ecu}" + (f" (conventionally {role}, SAE J2178)" if role else "")
    return f"ECU {ecu}"


def decode_status(data: list[int]) -> dict[str, Any]:
    """PID 01 (monitor status since DTCs cleared): MIL, DTC count, readiness."""
    if len(data) < 4:
        return {"raw": bytes(data).hex(" ")}
    a, b, c, d = data[:4]
    compression = bool(b & 0x08)
    common = {
        "misfire": (b & 0x01, b & 0x10),
        "fuel_system": (b & 0x02, b & 0x20),
        "components": (b & 0x04, b & 0x40),
    }
    names = (
        [
            "nmhc_catalyst",
            "nox_scr",
            "reserved_2",
            "boost_pressure",
            "reserved_4",
            "exhaust_gas_sensor",
            "pm_filter",
            "egr_vvt",
        ]
        if compression
        else [
            "catalyst",
            "heated_catalyst",
            "evap",
            "secondary_air",
            "ac_refrigerant",
            "oxygen_sensor",
            "oxygen_sensor_heater",
            "egr_vvt",
        ]
    )
    specific = {n: (c & (1 << i), d & (1 << i)) for i, n in enumerate(names)}
    monitors = {
        n: ("not supported" if not sup else ("incomplete" if inc else "complete"))
        for n, (sup, inc) in {**common, **specific}.items()
        if not n.startswith("reserved")
    }
    return {
        "mil_on": bool(a & 0x80),
        "dtc_count": a & 0x7F,
        "ignition": "compression" if compression else "spark",
        "monitors": monitors,
        "raw": bytes(data[:4]).hex(" "),
    }


def decode_pid(pid: int, data: list[int]) -> dict[str, Any]:
    name, cmd = PID_COMMANDS.get(pid, (f"PID_{pid:02X}", None))
    out: dict[str, Any] = {"pid": f"{pid:02X}", "name": name, "raw": bytes(data).hex(" ")}
    if pid == 0x01:
        out["value"] = decode_status(data)
        return out
    if pid == 0x02:
        out["value"] = dtc_from_bytes(data[0], data[1]) if len(data) >= 2 else None
        return out
    if cmd is not None and callable(cmd.resolver) and cmd.resolver is not MISSING:
        n = cmd.expected_bytes if isinstance(cmd.expected_bytes, int) and cmd.expected_bytes else 0
        try:
            value = cmd.resolver(data[:n] if n else data)
        except Exception:  # resolver gaps in a beta library; raw bytes are still returned
            value = None
        if value is not None:
            out["value"] = value if isinstance(value, int | float | str) else repr(value)
            if cmd.units not in (None, MISSING):
                out["unit"] = cmd.units
    return out


def mode6_can_records(mid: int, data: list[int]) -> list[dict[str, Any]]:
    """CAN Mode 6: repeated 9-byte records MID, TID, UASID, value, min, max (16-bit each).

    Reply data starts after the first MID (stripped as the "PID"), so it's put back first.
    Values are left raw with the UASID: scaling tables are in SAE J1979 Appendix E and the
    manufacturer's TID list. Pass/fail is computed on raw values; UASIDs 0x80 and above are
    signed scalings, compared as signed 16-bit.
    """
    buf = [mid, *data]
    out = []
    for i in range(0, len(buf) - 8, 9):
        m, tid, uas = buf[i], buf[i + 1], buf[i + 2]
        signed = uas >= 0x80
        val, lo, hi = (
            int.from_bytes(bytes(buf[i + j : i + j + 2]), "big", signed=signed) for j in (3, 5, 7)
        )
        out.append(
            {
                "mid": f"{m:02X}",
                "tid": f"{tid:02X}",
                "uasid": f"{uas:02X}",
                "value_raw": val,
                "min_raw": lo,
                "max_raw": hi,
                "result": "pass" if lo <= val <= hi else "FAIL",
            }
        )
    return out


# ---------------------------------------------------------------------- service


class DiagnosticService:
    def __init__(self, link: ObdLink, source: str) -> None:
        self.link = link
        self.source = source  # "simulator:<scenario>" or "elm327:<port>"
        self._supported: dict[str, list[int]] | None = None

    # ---------------------------------------------------------------- basics
    def info(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "adapter": self.link.adapter_id,
            "protocol": self.link.protocol_name,
            "protocol_number": self.link.protocol_number,
            "is_can": self.link.is_can,
            "adapter_voltage": self.link.adapter_voltage(),
            "vin": self.vin(),
            "read_only": True,
            "notes": self._notes(),
        }

    def _notes(self) -> list[str]:
        n = [
            "Generic OBD-II (SAE J1979) only: emissions-related ECUs, generic services. "
            "Body/chassis modules and manufacturer-enhanced data need an OEM-capable tool.",
            "adapter_voltage is the ELM327's reading at DLC pin 16, not a battery test.",
        ]
        if self.link.protocol_number in (1, 2):
            n.append(
                "J1850 vehicle: on GM Class 2 trucks this reaches generic OBD-II from the "
                "emissions ECUs only; enhanced codes in other modules need a GM-capable tool."
            )
        if self.source.startswith("simulator"):
            n.append("SIMULATOR: data is synthetic, not from a vehicle.")
        return n

    def vin(self) -> str | None:
        r = self.link.request(0x09, "02")
        for ecu in r.messages:
            raw = b"".join(bytes(d) for d in self._vin_chunks(r, ecu))
            text = bytes(b for b in raw if 0x20 < b < 0x7F).decode("ascii")
            if len(text) >= 17:
                return text[-17:]
        return None

    def _vin_chunks(self, r: Reply, ecu: str) -> list[list[int]]:
        if self.link.is_can:
            return [d[1:] for d in r.data(ecu)]  # drop "number of data items"
        # Non-CAN: one message per frame, [message number, 4 data bytes]
        return [d[1:] for d in sorted(r.data(ecu), key=lambda d: d[0] if d else 0)]

    def supported_pids(self, service: int = 0x01) -> dict[str, list[int]]:
        """ECU -> supported PIDs, following the 00/20/40... bitmap chain."""
        if service == 0x01 and self._supported is not None:
            return self._supported
        out: dict[str, list[int]] = {}
        base = 0
        pending: set[str] | None = None
        while base <= 0xE0:
            pid = f"{base:02X}" + ("00" if service == 0x02 else "")
            r = self.link.request(service, pid)
            more: set[str] = set()
            for ecu in r.messages:
                if pending is not None and ecu not in pending:
                    continue
                for d in r.data(ecu):
                    pids = bitmap_pids(base, d)
                    out.setdefault(ecu, []).extend(p for p in pids if p % 0x20)
                    if base + 0x20 in pids:
                        more.add(ecu)
            if not more:
                break
            pending, base = more, base + 0x20
        if service == 0x01:
            self._supported = out
        return out

    # ------------------------------------------------------------------ tools
    def list_modules(self) -> dict[str, Any]:
        sup = self.supported_pids()
        status = self.link.request(0x01, "01")
        mods = []
        for ecu in sorted(sup):
            st = status.data(ecu)
            mods.append(
                {
                    "address": ecu,
                    "name": ecu_label(self.link, ecu),
                    "supported_pid_count": len(sup[ecu]),
                    "status": decode_status(st[0]) if st else None,
                }
            )
        return {"protocol": self.link.protocol_name, "modules": mods, "notes": self._notes()}

    def read_dtcs(self, kinds: list[str] | None = None) -> dict[str, Any]:
        kinds = kinds or ["stored", "pending", "permanent"]
        services = {
            "stored": (0x03, "confirmed"),
            "pending": (0x07, "pending"),
            "permanent": (0x0A, "permanent"),
        }
        bad = [k for k in kinds if k not in services]
        if bad:
            raise ValueError(f"unknown DTC kind(s) {bad}; use stored, pending, permanent")
        status = self.link.request(0x01, "01")
        faults: dict[tuple[str, str], dict[str, Any]] = {}
        modules: dict[str, dict[str, Any]] = {}
        unsupported: list[str] = []
        for kind in kinds:
            svc, label = services[kind]
            r = self.link.request(svc)
            if r.no_data:
                unsupported.append(kind)
            for ecu in r.messages:
                mod = modules.setdefault(
                    ecu,
                    {
                        "address": ecu,
                        "name": ecu_label(self.link, ecu),
                        "status": "ok",
                        "fault_count": 0,
                    },
                )
                st = status.data(ecu)
                mil = bool(st and decode_status(st[0]).get("mil_on"))
                for code in decode_dtcs(self.link, r, ecu):
                    key = (ecu, code)
                    f = faults.get(key)
                    if f is None:
                        f = faults[key] = {
                            "module": mod["name"],
                            "code": code,
                            "manufacturer_code": None,
                            "description": None,
                            "failure_type": None,
                            "failure_type_byte": None,
                            "status": [],
                            "status_byte": None,
                            "uds_status": None,
                            "freeze_frame": None,
                            "odometer": None,
                            "timestamp": None,
                            "raw": f"service ${svc:02X} from {ecu}",
                        }
                        mod["fault_count"] += 1
                        mod["status"] = "faults"
                    else:
                        f["raw"] += f", ${svc:02X}"
                    if label not in f["status"]:
                        f["status"].append(label)
                    if mil and label == "confirmed" and "mil_on" not in f["status"]:
                        f["status"].append("mil_on")
            for ecu, nrc in r.negative.items():
                modules.setdefault(
                    ecu,
                    {
                        "address": ecu,
                        "name": ecu_label(self.link, ecu),
                        "status": "ok",
                        "fault_count": 0,
                    },
                )
                unsupported.append(f"{kind} (ECU {ecu} NRC {nrc:02X})")
        warnings = [
            f"no reply for {k} DTCs (service not supported or no ECU answered)" for k in unsupported
        ]
        if "permanent" in unsupported and not self.link.is_can:
            warnings.append("permanent DTCs ($0A) are a CAN-era service; not expected here")
        return {
            "schema": SCHEMA,
            "source": {"format": "live-obd", "tool": f"vfd-obd-mcp ({self.source})", "file": None},
            "vehicle": {"vin": self.vin(), "description": None, "odometer": None},
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "modules": list(modules.values()),
            "faults": list(faults.values()),
            "warnings": warnings + [n for n in self._notes() if "SIMULATOR" in n],
        }

    def freeze_frame(self, max_pids: int = 24) -> dict[str, Any]:
        """Freeze frame #0 from every ECU that has one (service $02)."""
        sup = self.supported_pids(0x02)
        ecus: dict[str, Any] = {}
        for ecu, pids in sup.items():
            frame: dict[str, Any] = {"frame": 0, "trigger_dtc": None, "pids": []}
            trig = self.link.request(0x02, "0200").data(ecu)
            if trig and len(trig[0]) >= 2:
                code = dtc_from_bytes(trig[0][0], trig[0][1])
                frame["trigger_dtc"] = None if code == "P0000" else code
            if frame["trigger_dtc"] is None:
                continue  # no stored freeze frame in this ECU
            for pid in [p for p in pids if p != 0x02][:max_pids]:
                d = self.link.request(0x02, f"{pid:02X}00").data(ecu)
                if d:
                    frame["pids"].append(decode_pid(pid, d[0]))
            ecus[ecu] = {"name": ecu_label(self.link, ecu), **frame}
        return {
            "frames": ecus,
            "notes": [
                "Service $02 frame 0 only (generic freeze frame). GM 'Failure Records' and "
                "manufacturer snapshots need an OEM-capable tool."
            ]
            + [n for n in self._notes() if "SIMULATOR" in n],
        }

    def resolve_pid(self, p: str) -> int:
        key = p.strip().upper()
        if key in PID_BY_NAME:
            return PID_BY_NAME[key]
        try:
            v = int(key.removeprefix("0X"), 16)
        except ValueError:
            raise ValueError(
                f"unknown PID {p!r}; use a hex PID (e.g. 0C) or a name like "
                f"ENGINE_SPEED (see list_supported_pids)"
            ) from None
        if not 0 < v <= 0xFF or (v % 0x20 == 0 and v):
            raise ValueError(f"PID {p!r} is not a data PID")
        return v

    def read_pids(self, pids: list[str]) -> dict[str, Any]:
        if not pids:
            raise ValueError("give at least one PID")
        if len(pids) > MAX_PIDS_PER_CALL:
            raise ValueError(f"at most {MAX_PIDS_PER_CALL} PIDs per call")
        wanted = [self.resolve_pid(p) for p in pids]
        sup = self.supported_pids()
        t0 = time.time()
        out: dict[str, list[dict[str, Any]]] = {}
        skipped = []
        for pid in wanted:
            if not any(pid in s for s in sup.values()):
                skipped.append(f"{pid:02X} {PID_COMMANDS.get(pid, ('?',))[0]}")
                continue
            r = self.link.request(0x01, f"{pid:02X}")
            for ecu in r.messages:
                for d in r.data(ecu):
                    out.setdefault(ecu, []).append(decode_pid(pid, d))
        return {
            "read_at": datetime.now().isoformat(timespec="seconds"),
            "duration_s": round(time.time() - t0, 3),
            "values": {e: {"name": ecu_label(self.link, e), "pids": v} for e, v in out.items()},
            "not_supported": skipped,
            "notes": [n for n in self._notes() if "SIMULATOR" in n],
        }

    def list_supported_pids(self) -> dict[str, Any]:
        sup = self.supported_pids()
        return {
            ecu: {
                "name": ecu_label(self.link, ecu),
                "pids": [
                    {"pid": f"{p:02X}", "name": PID_COMMANDS.get(p, (f"PID_{p:02X}",))[0]}
                    for p in pids
                ],
            }
            for ecu, pids in sup.items()
        }

    def mode6(self, mids: list[str] | None = None) -> dict[str, Any]:
        if not self.link.is_can:
            raw: dict[str, list[str]] = {}
            for mid in mids or ["00"]:
                r = self.link.request(0x06, f"{int(mid, 16):02X}")
                for e, ms in r.messages.items():
                    raw.setdefault(e, []).extend(bytes(m).hex(" ") for m in ms)
            return {
                "format": "non-CAN",
                "raw": raw,
                "notes": [
                    "Non-CAN Mode 6 uses a different, manufacturer-defined layout (test IDs, "
                    "component IDs, limit types). Raw bytes only: decode with the vehicle's "
                    "Mode $06 table (e.g. the GM manual's 'Mode $06 Data Vehicles With Class 2 "
                    "Diagnostic Data Link')."
                ]
                + [n for n in self._notes() if "SIMULATOR" in n],
            }
        if mids:
            wanted = {ecu: [int(m, 16) for m in mids] for ecu in self.supported_pids()}
        else:
            wanted = {}
            base = 0
            while base <= 0xE0:
                r = self.link.request(0x06, f"{base:02X}")
                more = False
                for ecu in r.messages:
                    for d in r.data(ecu):
                        found = bitmap_pids(base, d)
                        wanted.setdefault(ecu, []).extend(m for m in found if m % 0x20)
                        more = more or (base + 0x20) in found
                if not more:
                    break
                base += 0x20
        results: dict[str, Any] = {}
        for ecu, mid_list in wanted.items():
            recs = []
            for mid in mid_list:
                r = self.link.request(0x06, f"{mid:02X}")
                for d in r.data(ecu):
                    recs += mode6_can_records(mid, d)
            if recs:
                results[ecu] = {"name": ecu_label(self.link, ecu), "tests": recs}
        return {
            "format": "CAN (SAE J1979 9-byte test records)",
            "results": results,
            "failed": [
                f"{e} MID {t['mid']} TID {t['tid']}"
                for e, v in results.items()
                for t in v["tests"]
                if t["result"] == "FAIL"
            ],
            "notes": [
                "Values are raw with their unit/scaling ID (UASID); scale with SAE J1979 "
                "Appendix E. MID/TID meanings for manufacturer TIDs come from the "
                "vehicle's service information."
            ]
            + [n for n in self._notes() if "SIMULATOR" in n],
        }

    def snapshot(self) -> dict[str, Any]:
        """Everything worth keeping before a clear."""
        return {
            "taken_at": datetime.now().isoformat(timespec="seconds"),
            "info": self.info(),
            "dtcs": self.read_dtcs(),
            "freeze_frame": self.freeze_frame(),
            "modules": self.list_modules(),
        }
