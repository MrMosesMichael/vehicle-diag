#!/usr/bin/env python3
"""Normalize scan-tool exports into one JSON schema. Stdlib only.

  parse_scan.py FILE [--format auto|vcds|obdeleven|carscanner|python-obd|plain]
                [--vehicle "2018 VW Atlas"]
  cat codes.txt | parse_scan.py -

Supported inputs
  vcds        VCDS Auto-Scan text (Save/Copy output), UDS and KWP-2000 fault blocks.
  obdeleven   OBDeleven text export (PROVISIONAL: built against a synthetic sample until
              real exports are added to tests/fixtures/scans/).
  carscanner  Car Scanner ELM OBD2 "DTC report" text (Share > as text). Built from one real
              2006 GM (Class 2) report; other makes/sections may differ.
  python-obd  JSON from scripts/capture snippet in README, or the repr of
              `connection.query(obd.commands.GET_DTC).value`.
  plain       Anything else: one or more codes per line, optional module/status words.

Output schema ("vfd.scan/1"):
{
  "schema": "vfd.scan/1",
  "source": {"format": str, "tool": str|null, "file": str|null},
  "vehicle": {"vin": str|null, "description": str|null,
              "odometer": {"value": int, "unit": "km"|"mi"}|null},
  "timestamp": "YYYY-MM-DDTHH:MM:SS"|null,          # when the scan ran
  "modules": [{"address": str|null, "name": str, "status": "ok"|"faults"|"unreachable"|"unknown",
               "fault_count": int}],
  "faults": [{
      "module": str|null,            # "01 Engine"
      "code": str,                   # SAE-style code (P0544) when present, else the tool's code
      "manufacturer_code": str|null, # VAG 5-digit / hex code
      "description": str|null,
      "failure_type": str|null,      # "Electrical Malfunction", "open circuit", GM FTB, UDS FTB
      "failure_type_byte": str|null, # e.g. "00" from "P0544 00"
      "status": [str],               # normalized: active, pending, confirmed, permanent,
                                     #   intermittent, history, tested_since_clear,
                                     #   not_tested_since_clear, mil_on,
                                     #   failure_record (GM: listed in failure records)
      "status_byte": str|null,       # raw UDS status (binary as shown by tool)
      "uds_status": {flag: bool}|null,
      "freeze_frame": {str: str}|null,
      "odometer": {"value": int, "unit": str}|null,  # when the fault was stored
      "timestamp": str|null,
      "raw": str                      # original lines, for traceability
  }],
  "warnings": [str]
}
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "vfd.scan/1"

# ISO 14229-1 DTC status bits, bit0..bit7 (same order as udsoncan.Dtc.Status's fields).
UDS_STATUS_BITS = [
    "test_failed",
    "test_failed_this_operation_cycle",
    "pending",
    "confirmed",
    "test_not_completed_since_last_clear",
    "test_failed_since_last_clear",
    "test_not_completed_this_operation_cycle",
    "warning_indicator_requested",
]

SAE_CODE = re.compile(r"\b([PCBU][0-9A-F]{4})\b")
STATUS_WORDS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bfailure records?\b", re.I), "failure_record"),
    (re.compile(r"\bnot tested since memory clear\b", re.I), "not_tested_since_clear"),
    (re.compile(r"\btested since memory clear\b", re.I), "tested_since_clear"),
    (re.compile(r"\bnot confirmed\b", re.I), "_not_confirmed"),
    (re.compile(r"\bconfirmed\b", re.I), "confirmed"),
    (re.compile(r"\bintermittent\b|\bsporadic\b", re.I), "intermittent"),
    (re.compile(r"\bpending\b", re.I), "pending"),
    (re.compile(r"\bpermanent\b", re.I), "permanent"),
    (re.compile(r"\b(active|current|static|present)\b", re.I), "active"),
    (re.compile(r"\b(history|historic|stored|passive|inactive)\b", re.I), "history"),
    (
        re.compile(
            r"\bMIL( on|: on|\s+lamp on)\b|\bwarning (lamp|indicator) (on|requested)\b", re.I
        ),
        "mil_on",
    ),
]


def normalize_status(text: str) -> list[str]:
    found: list[str] = []
    rest = text
    for pat, name in STATUS_WORDS:
        if pat.search(rest):
            found.append(name)
            rest = pat.sub(" ", rest)  # so "not confirmed" doesn't also count as "confirmed"
    return [s for s in found if not s.startswith("_")]


def decode_uds_status(bits: str) -> dict[str, bool] | None:
    """VCDS/ODIS print the status byte as 8 binary digits, MSB first ("00000001")."""
    bits = bits.strip()
    if re.fullmatch(r"[01]{8}", bits):
        value = int(bits, 2)
    elif re.fullmatch(r"(0x)?[0-9A-Fa-f]{2}", bits):
        value = int(bits, 16)
    else:
        return None
    return {name: bool(value >> i & 1) for i, name in enumerate(UDS_STATUS_BITS)}


def status_from_uds(flags: dict[str, bool]) -> list[str]:
    out = []
    if flags["test_failed"]:
        out.append("active")
    if flags["pending"]:
        out.append("pending")
    if flags["confirmed"]:
        out.append("confirmed")
    if flags["warning_indicator_requested"]:
        out.append("mil_on")
    return out


def parse_odometer(text: str) -> dict[str, Any] | None:
    m = re.search(r"([\d,.\s]+?)\s*(km|mi|miles)\b", text, re.I)
    if not m:
        return None
    digits = re.sub(r"[^\d]", "", m.group(1))
    if not digits:
        return None
    return {"value": int(digits), "unit": "km" if m.group(2).lower() == "km" else "mi"}


def new_fault(**kw: Any) -> dict[str, Any]:
    f: dict[str, Any] = {
        "module": None,
        "code": None,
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
        "raw": "",
    }
    f.update(kw)
    return f


def result(fmt: str, tool: str | None = None) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "source": {"format": fmt, "tool": tool, "file": None},
        "vehicle": {"vin": None, "description": None, "odometer": None},
        "timestamp": None,
        "modules": [],
        "faults": [],
        "warnings": [],
    }


def _merge_status(f: dict[str, Any], extra: list[str]) -> None:
    for s in extra:
        if s not in f["status"]:
            f["status"].append(s)


# --------------------------------------------------------------------- VCDS

VCDS_ADDR = re.compile(r"^Address\s+([0-9A-F]{2}):\s*(.+?)(?:\s{2,}Labels:.*)?$")
VCDS_DATE = re.compile(r"^\w+,(\d{1,2}),(\w+),(\d{4}),(\d{1,2}):(\d{2}):(\d{2})")
# Fault header: VAG hex/decimal code, or an SAE code with its failure-type byte ("U0101 00").
VCDS_FAULT_HEAD = re.compile(
    r"^\s{0,4}([0-9A-F]{4,6}|\d{5}|[PCBU][0-9A-F]{4}\s[0-9A-F]{2})\s+-\s+(.*)$"
)
VCDS_SAE = re.compile(
    r"^\s*([PCBU][0-9A-F]{4})\s*(?:([0-9A-F]{2})\s*)?(?:\[(\d{3})\]\s*)?-\s*(.*)$"
)
VCDS_KWP = re.compile(r"^\s*([PCBU][0-9A-F]{4})\s*-\s*(\d{3})\s*-\s*(.*?)\s*(?:-\s*(.*))?$")


def parse_vcds(text: str) -> dict[str, Any]:
    out = result("vcds", "VCDS")
    lines = text.splitlines()
    module: dict[str, Any] | None = None
    fault: dict[str, Any] | None = None
    in_ff = False

    def close_fault() -> None:
        nonlocal fault, in_ff
        if fault:
            out["faults"].append(fault)
            if module:
                module["fault_count"] += 1
        fault, in_ff = None, False

    for line in lines:
        s = line.strip()
        if m := re.match(r"VCDS Version:\s*(.+)", s):
            out["source"]["tool"] = f"VCDS {m.group(1).strip()}"
        elif m := re.match(r"VIN:\s*([A-HJ-NPR-Z0-9]{17})", s):
            out["vehicle"]["vin"] = m.group(1)
        elif s.startswith("Mileage:") and out["vehicle"]["odometer"] is None and not module:
            out["vehicle"]["odometer"] = parse_odometer(s)
        elif (m := VCDS_DATE.match(s)) and out["timestamp"] is None:
            try:
                dt = datetime.strptime(
                    f"{m.group(1)} {m.group(2)} {m.group(3)} "
                    f"{m.group(4)}:{m.group(5)}:{m.group(6)}",
                    "%d %B %Y %H:%M:%S",
                )
                out["timestamp"] = dt.isoformat()
            except ValueError:
                pass
        elif s.startswith("Chassis Type:") and not out["vehicle"]["description"]:
            out["vehicle"]["description"] = s.split(":", 1)[1].strip()
        elif m := VCDS_ADDR.match(s):
            close_fault()
            module = {
                "address": m.group(1),
                "name": m.group(2).strip(),
                "status": "ok",
                "fault_count": 0,
            }
            out["modules"].append(module)
        elif module is None:
            continue
        elif re.match(r"^-{10,}$", s):
            close_fault()
        elif re.search(r"cannot be reached", s, re.I):
            module["status"] = "unreachable"
        elif re.match(r"^No fault code", s, re.I):
            module["status"] = "ok"
        elif re.match(r"^\d+\s+Faults?\s+Found", s, re.I):
            module["status"] = "faults"
        elif (m := VCDS_FAULT_HEAD.match(line)) and not line.startswith(" " * 6):
            close_fault()
            fault = new_fault(
                module=f"{module['address']} {module['name']}",
                manufacturer_code=m.group(1),
                description=m.group(2).strip(),
                raw=line.rstrip(),
            )
        elif fault is None:
            continue
        else:
            fault["raw"] += "\n" + line.rstrip()
            if s.lower().startswith("freeze frame"):
                in_ff = True
                fault["freeze_frame"] = {}
            elif in_ff and ":" in s:
                k, v = (p.strip() for p in s.split(":", 1))
                fault["freeze_frame"][k] = v
                if k == "Fault Status":
                    fault["status_byte"] = v
                    fault["uds_status"] = decode_uds_status(v)
                elif k == "Mileage":
                    fault["odometer"] = parse_odometer(v)
                elif k == "Date":
                    fault["timestamp"] = v.replace(".", "-")
                elif k == "Time" and fault["timestamp"]:
                    fault["timestamp"] += "T" + v
            elif fault["code"] is None and (m := VCDS_KWP.match(s)) and m.group(2):
                # KWP: "P1570 - 008 - Implausible Signal - Intermittent"
                fault.update(
                    code=m.group(1), failure_type=m.group(3) or None, failure_type_byte=m.group(2)
                )
                _merge_status(fault, normalize_status(m.group(4) or ""))
            elif fault["code"] is None and (m := VCDS_SAE.match(s)):
                fault.update(
                    code=m.group(1),
                    failure_type_byte=m.group(2),
                    failure_type=m.group(4).strip(" -") or None,
                )
            elif not in_ff:
                _merge_status(fault, normalize_status(s))
    close_fault()
    for f in out["faults"]:
        if f["code"] is None:
            f["code"] = f["manufacturer_code"]
        if f["uds_status"]:
            derived = status_from_uds(f["uds_status"])
            if "intermittent" in f["status"] and "active" in derived:
                # The tool's own text wins; keep the disagreement visible.
                derived.remove("active")
                out["warnings"].append(
                    f"{f['module']} {f['code']}: status byte says test "
                    "failed now, text says intermittent; kept the text"
                )
            _merge_status(f, derived)
    return out


# ----------------------------------------------------------- OBDeleven (provisional)

OBDE_MODULE = re.compile(
    r"^(?:Control unit:?\s*)?([0-9A-F]{2})\s*(?:[-\u2013:]\s*|\s+)([A-Za-z][\w /&().,+-]*?)\s*$"
)


def parse_obdeleven(text: str) -> dict[str, Any]:
    out = result("obdeleven", "OBDeleven")
    out["warnings"].append(
        "OBDeleven parser is provisional (built from a synthetic sample); "
        "check the output against the original export."
    )
    module: dict[str, Any] | None = None
    fault: dict[str, Any] | None = None
    in_ff = False

    def close() -> None:
        nonlocal fault, in_ff
        if fault:
            out["faults"].append(fault)
            if module:
                module["fault_count"] += 1
                module["status"] = "faults"
        fault, in_ff = None, False

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if m := re.match(r"VIN:?\s*([A-HJ-NPR-Z0-9]{17})", s, re.I):
            out["vehicle"]["vin"] = m.group(1).upper()
        elif m := re.match(r"(?:Car|Vehicle|Model):\s*(.+)", s, re.I):
            out["vehicle"]["description"] = m.group(1).strip()
        elif re.match(r"(Mileage|Odometer):", s, re.I) and not module:
            out["vehicle"]["odometer"] = parse_odometer(s)
        elif (m := re.match(r"Date:\s*(.+)", s, re.I)) and not module:
            out["timestamp"] = _loose_date(m.group(1))
        elif (m := OBDE_MODULE.match(s)) and not SAE_CODE.search(s) and len(s) < 60:
            close()
            module = {
                "address": m.group(1),
                "name": m.group(2).strip(),
                "status": "ok",
                "fault_count": 0,
            }
            out["modules"].append(module)
        elif re.search(r"no faults|no fault codes|0 faults", s, re.I):
            if module:
                module["status"] = "ok"
        elif re.search(r"not (available|responding|reachable)|no response", s, re.I):
            if module:
                module["status"] = "unreachable"
        elif m := re.match(
            r"^([PCBU][0-9A-F]{4})(?:[\s-]?([0-9A-F]{2}))?\s*(?:[-\u2013:]\s*)?(.*)$", s
        ):
            close()
            desc, ftype = m.group(3), None
            if " - " in desc:
                desc, ftype = (p.strip() for p in desc.rsplit(" - ", 1))
            fault = new_fault(
                module=f"{module['address']} {module['name']}" if module else None,
                code=m.group(1),
                failure_type_byte=m.group(2),
                description=desc.strip() or None,
                failure_type=ftype,
                raw=s,
            )
        elif fault is not None:
            fault["raw"] += "\n" + s
            if s.lower().startswith("freeze frame"):
                in_ff, fault["freeze_frame"] = True, {}
            elif (m := re.match(r"(?:Fault )?Status:\s*(.+)", s, re.I)) and not in_ff:
                _merge_status(fault, normalize_status(m.group(1)))
                if u := decode_uds_status(m.group(1).split()[0]):
                    fault["status_byte"], fault["uds_status"] = m.group(1).split()[0], u
                    _merge_status(fault, status_from_uds(u))
            elif in_ff and ":" in s:
                k, v = (p.strip() for p in s.split(":", 1))
                fault["freeze_frame"][k] = v
                if re.match(r"mileage|odometer", k, re.I):
                    fault["odometer"] = parse_odometer(v)
                elif re.match(r"date", k, re.I):
                    fault["timestamp"] = _loose_date(v)
            else:
                _merge_status(fault, normalize_status(s))
    close()
    return out


def _loose_date(s: str) -> str | None:
    s = s.strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d",
        "%d.%m.%Y %H:%M",
        "%d.%m.%Y",
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y",
    ):
        try:
            return datetime.strptime(s, fmt).isoformat()
        except ValueError:
            continue
    return s or None


# ------------------------------------------------------------------ python-OBD


def parse_python_obd(text: str) -> dict[str, Any]:
    out = result("python-obd", "python-OBD")
    t = text.strip()
    data: Any
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        try:
            data = ast.literal_eval(t)  # repr of a list of (code, description) tuples
        except (ValueError, SyntaxError) as e:
            raise ValueError(f"not python-OBD output: {e}") from e

    if isinstance(data, list):
        data = {"dtcs": data}
    out["vehicle"]["vin"] = data.get("vin")
    out["timestamp"] = data.get("timestamp")
    if data.get("protocol"):
        out["source"]["tool"] = f"python-OBD ({data['protocol']})"
    groups = [
        ("dtcs", ["confirmed"]),
        ("GET_DTC", ["confirmed"]),
        ("pending", ["pending"]),
        ("GET_CURRENT_DTC", ["pending"]),
        ("permanent", ["permanent"]),
    ]
    seen = set()
    for key, status in groups:
        for item in data.get(key) or []:
            code, desc = (item[0], item[1]) if isinstance(item, list | tuple) else (item, None)
            k = (code, tuple(status))
            if k in seen:
                continue
            seen.add(k)
            out["faults"].append(
                new_fault(
                    module="OBD-II (generic)",
                    code=code,
                    description=desc or None,
                    status=list(status),
                    raw=json.dumps(item),
                )
            )
    ff = data.get("freeze_frame")
    if ff:
        trigger = ff.get("DTC") or ff.get("FREEZE_DTC")
        for f in out["faults"]:
            if f["code"] == (trigger[0] if isinstance(trigger, list | tuple) else trigger):
                f["freeze_frame"] = {k: str(v) for k, v in ff.items()}
        if not any(f["freeze_frame"] for f in out["faults"]):
            out["warnings"].append("freeze frame present but its DTC matched no stored code")
    if data.get("mil"):
        for f in out["faults"]:
            if "confirmed" in f["status"]:
                _merge_status(f, ["mil_on"])
    out["modules"] = [
        {
            "address": None,
            "name": "OBD-II (generic)",
            "status": "faults" if out["faults"] else "ok",
            "fault_count": len(out["faults"]),
        }
    ]
    return out


# ----------------------------------------------------------------------- plain


def parse_plain(text: str) -> dict[str, Any]:
    out = result("plain")
    module: str | None = None
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        codes = list(SAE_CODE.finditer(s))
        if not codes:
            # A bare heading like "ECM:" or "TCM" sets the module for following lines.
            if re.fullmatch(r"[A-Za-z][\w /()-]{0,40}:?", s):
                module = s.rstrip(":")
            continue
        prefix = s[: codes[0].start()].strip(" :-")
        mod = prefix or module
        for idx, m in enumerate(codes):
            end = codes[idx + 1].start() if idx + 1 < len(codes) else len(s)
            tail = s[m.end() : end].strip(" ,;:-")
            ftb = None
            if fm := re.match(r"^([0-9A-F]{2})\b\s*", tail):
                ftb, tail = fm.group(1), tail[fm.end() :]
            status = normalize_status(tail)
            desc = re.sub(
                r"\(?\b(pending|permanent|confirmed|current|active|history|"
                r"intermittent|stored)\b\)?",
                "",
                tail,
                flags=re.I,
            ).strip(" ,;:-()")
            out["faults"].append(
                new_fault(
                    module=mod,
                    code=m.group(1),
                    failure_type_byte=ftb,
                    description=desc or None,
                    status=status,
                    raw=s,
                )
            )
    mods = sorted({f["module"] for f in out["faults"] if f["module"]})
    out["modules"] = [
        {
            "address": None,
            "name": m,
            "status": "faults",
            "fault_count": sum(f["module"] == m for f in out["faults"]),
        }
        for m in mods
    ]
    if not out["faults"]:
        out["warnings"].append("no DTCs found in input")
    if any(not f["status"] for f in out["faults"]):
        out["warnings"].append(
            "some codes have no status; ask whether they are current, pending, permanent or history"
        )
    return out


# ------------------------------------------------------------- Car Scanner

CS_RULE = re.compile(r"^(=+|-+)$")
CS_CODE = re.compile(r"^([PCBU][0-9A-F]{4})\s*\[0x([0-9A-F]{4})\]\s*$", re.I)
CS_DETAIL = re.compile(r"^(.+?):\s*(.+?)\s*\[0x([0-9A-F]{2})\]\s*$", re.I)


def _undouble(name: str) -> str:
    """Car Scanner's text export repeats section titles ("OBD-IIOBD-II")."""
    half = len(name) // 2
    return name[:half] if len(name) % 2 == 0 and name[:half] == name[half:] else name


def parse_carscanner(text: str) -> dict[str, Any]:
    out = result("carscanner", "Car Scanner ELM OBD2")
    module: dict[str, Any] | None = None
    fault: dict[str, Any] | None = None
    expect_heading = False
    gm_records = False
    ftb_seen = False

    def close() -> None:
        nonlocal fault
        if fault:
            out["faults"].append(fault)
            if module:
                module["fault_count"] += 1
                module["status"] = "faults"
        fault = None

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if m := re.match(r"Version:\s*(\S+)", s):
            out["source"]["tool"] = f"Car Scanner ELM OBD2 {m.group(1).split('/')[0]}"
            continue
        if m := re.search(r"Date:\s*(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}:\d{2})\s*([AP]M)?", s):
            try:
                stamp = f"{m.group(1)} {m.group(2)} {m.group(3) or ''}".strip()
                fmt = "%m/%d/%Y %I:%M:%S %p" if m.group(3) else "%m/%d/%Y %H:%M:%S"
                out["timestamp"] = datetime.strptime(stamp, fmt).isoformat()
            except ValueError:
                out["timestamp"] = m.group(0)
        if m := re.search(r"Connection profile:\s*(.+?)(?:Date:|$)", s):
            out["warnings"].append(
                f"app connection profile: {m.group(1).strip()!r}. The profile name is the "
                "app's, not a statement of the vehicle's bus."
            )
            continue
        if m := re.match(r"VIN:\s*([A-HJ-NPR-Z0-9*]{11,17})\s*$", s, re.I):
            out["vehicle"]["vin"] = m.group(1).upper()  # fixtures mask the serial with *
            continue
        if CS_RULE.match(s):
            close()
            expect_heading = s.startswith("=")
            continue
        if expect_heading:
            expect_heading = False
            module = {"address": None, "name": _undouble(s), "status": "unknown", "fault_count": 0}
            out["modules"].append(module)
            continue
        if re.match(r"No DTCs? found", s, re.I):
            if module:
                module["status"] = "ok"
            continue
        if re.match(r"DTCs:\s*\d+", s):
            continue
        if m := CS_CODE.match(s):
            close()
            fault = new_fault(
                module=module["name"] if module else None,
                code=m.group(1).upper(),
                manufacturer_code=f"0x{m.group(2).upper()}",
                raw=s,
            )
            continue
        if fault is None:
            continue
        fault["raw"] += "\n" + s
        if m := re.match(r"Status:\s*(.+)", s, re.I):
            words = normalize_status(m.group(1))
            _merge_status(fault, words or [m.group(1).strip().lower()])
            gm_records = gm_records or "failure_record" in words
        elif m := CS_DETAIL.match(s):
            fault["failure_type"] = f"{m.group(1)}: {m.group(2)}"
            fault["failure_type_byte"] = m.group(3).upper()
            ftb_seen = True
        elif fault["description"] is None:
            fault["description"] = s
    close()

    if gm_records:
        out["warnings"].append(
            "'GM failure record' is Car Scanner's own status label; what it read to produce "
            "it isn't documented. It is not the OBD-II 'confirmed' status. Where a code has "
            "both, 'confirmed' in the generic OBD-II section is the one that lights the MIL."
        )
    if ftb_seen:
        out["warnings"].append(
            "failure_type text ('short to battery' etc.) is the app's reading of a byte it "
            "received. Unverified for this vehicle/bus; don't treat it as a circuit "
            "measurement, and check it against the DTC's own definition."
        )
    seen: dict[str, list[str]] = {}
    for f in out["faults"]:
        seen.setdefault(f["code"], []).append(f["module"] or "?")
    dupes = [c for c, mods in seen.items() if len(mods) > 1]
    if dupes:
        out["warnings"].append(
            f"same code listed in more than one section ({', '.join(dupes)}): usually one "
            "ECU seen through generic OBD-II and enhanced reads, not separate faults."
        )
    return out


# ------------------------------------------------------------------------ main

PARSERS = {
    "vcds": parse_vcds,
    "obdeleven": parse_obdeleven,
    "carscanner": parse_carscanner,
    "python-obd": parse_python_obd,
    "plain": parse_plain,
}


def detect(text: str) -> str:
    head = text[:3000]
    if "VCDS" in head and "Address" in text:
        return "vcds"
    if re.search(r"OBDeleven", head, re.I):
        return "obdeleven"
    if re.search(r"^Car Scanner", head, re.M) and "DTC report" in head:
        return "carscanner"
    stripped = head.lstrip()
    if stripped.startswith(("{", "[(", "[[", "[]")):
        return "python-obd"
    return "plain"


def parse(text: str, fmt: str = "auto") -> dict[str, Any]:
    fmt = detect(text) if fmt == "auto" else fmt
    return PARSERS[fmt](text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file", help="export file, or - for stdin")
    ap.add_argument("--format", default="auto", choices=["auto", *PARSERS])
    ap.add_argument("--vehicle", help="description to use if the export has none")
    a = ap.parse_args(argv)
    text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(errors="replace")
    out = parse(text, a.format)
    if a.file != "-":
        out["source"]["file"] = str(Path(a.file).name)
    if a.vehicle and not out["vehicle"]["description"]:
        out["vehicle"]["description"] = a.vehicle
    json.dump(out, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
