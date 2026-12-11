#!/usr/bin/env python3
"""Diagnostic case file: codes, tests, ranking, resolution. Resumable across sessions. Stdlib only.

Each case is a folder holding case.json (source of truth) and case.md (rendered after every
change). Cases live in --dir, else $VFD_CASES_DIR, else ~/vehicle-cases.

  case_log.py new --vehicle "2006 Silverado 2500HD LBZ" --odometer "212000 mi" \
      --complaint "Loss of power under load, MIL on" [--vin VIN] [--scan scan.json]
  case_log.py list
  case_log.py show CASE [--json]
  case_log.py add-scan CASE scan.json             # output of parse_scan.py
  case_log.py note CASE "text" --class documented --source "manual: ... > P0087"
  case_log.py rank CASE ranking.json              # or - for stdin, see RANKING FORMAT
  case_log.py next CASE --test "..." --why "..." --if "X=cause A up" --if "Y=rule out A"
  case_log.py add-test CASE --test "..." --conditions "KOEO" --result "11.9 V" \
      [--supports "cause"] [--refutes "cause"]
  case_log.py resolve CASE --cause "..." --repair "..." --verification "..."
  case_log.py reopen CASE --why "code returned after 40 mi"

CASE may be the full id or any unique prefix/substring.

RANKING FORMAT (JSON list, best first):
  [{"cause": "Fuel filter restriction",
    "likelihood": "high|medium|low",
    "cost": "$", "difficulty": "easy|moderate|hard|shop",
    "evidence_for":     [{"text": "...", "class": "measured|documented|pattern", "source": "..."}],
    "evidence_against": [ ...same shape... ]}]

Every evidence item needs a class. documented and pattern items need a source (TSB/recall
number, manual page, URL); measured items may cite the test or scan they came from.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "vfd.case/1"
CLASSES = ("measured", "documented", "pattern")
LIKELIHOOD = ("high", "medium", "low", "ruled out")


class CaseError(Exception):
    pass


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def cases_root(arg: str | None) -> Path:
    return Path(
        arg or os.environ.get("VFD_CASES_DIR") or Path.home() / "vehicle-cases"
    ).expanduser()


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40]


def find_case(root: Path, ref: str) -> Path:
    if (root / ref / "case.json").exists():
        return root / ref
    hits = [p for p in root.glob("*/case.json") if ref.lower() in p.parent.name.lower()]
    if len(hits) == 1:
        return hits[0].parent
    if not hits:
        raise CaseError(f"no case matching '{ref}' in {root}")
    raise CaseError(f"'{ref}' is ambiguous: {sorted(h.parent.name for h in hits)}")


def load(d: Path) -> dict[str, Any]:
    return json.loads((d / "case.json").read_text())


def save(d: Path, case: dict[str, Any], event: str) -> None:
    case["updated"] = now()
    case["history"].append({"at": case["updated"], "event": event})
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "case.json.tmp"
    tmp.write_text(json.dumps(case, indent=2))
    tmp.replace(d / "case.json")
    (d / "case.md").write_text(render(case))


def validate_evidence(items: Any, where: str) -> list[dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise CaseError(f"{where}: must be a list")
    out = []
    for i, e in enumerate(items):
        if isinstance(e, str):
            raise CaseError(
                f"{where}[{i}]: '{e[:40]}' has no class; use "
                '{"text":..., "class": "measured|documented|pattern", "source":...}'
            )
        cls = e.get("class")
        if cls not in CLASSES:
            raise CaseError(f"{where}[{i}]: class must be one of {CLASSES}, got {cls!r}")
        if cls in ("documented", "pattern") and not e.get("source"):
            raise CaseError(
                f"{where}[{i}]: {cls} evidence needs a source (TSB/recall no., manual page, URL)"
            )
        if not e.get("text"):
            raise CaseError(f"{where}[{i}]: empty text")
        out.append({"text": e["text"], "class": cls, "source": e.get("source")})
    return out


def validate_ranking(r: Any) -> list[dict[str, Any]]:
    if not isinstance(r, list) or not r:
        raise CaseError("ranking must be a non-empty JSON list")
    out = []
    for i, c in enumerate(r):
        if not c.get("cause"):
            raise CaseError(f"ranking[{i}]: missing cause")
        lk = (c.get("likelihood") or "").lower()
        if lk not in LIKELIHOOD:
            raise CaseError(f"ranking[{i}]: likelihood must be one of {LIKELIHOOD}")
        ev_for = validate_evidence(c.get("evidence_for"), f"ranking[{i}].evidence_for")
        if not ev_for and lk != "ruled out":
            raise CaseError(
                f"ranking[{i}] '{c['cause']}': no evidence_for. A cause with no "
                "evidence doesn't belong in the ranking."
            )
        out.append(
            {
                "cause": c["cause"],
                "likelihood": lk,
                "cost": c.get("cost"),
                "difficulty": c.get("difficulty"),
                "evidence_for": ev_for,
                "evidence_against": validate_evidence(
                    c.get("evidence_against"), f"ranking[{i}].evidence_against"
                ),
            }
        )
    return out


def match_cause(case: dict[str, Any], ref: str) -> str:
    """Resolve a --supports/--refutes reference to a ranked cause (exact, prefix or substring)."""
    causes = [r["cause"] for r in case["ranking"]]
    if not causes:
        return ref  # nothing ranked yet; keep the user's words
    low = ref.lower()
    for test in (
        lambda c: c.lower() == low,
        lambda c: c.lower().startswith(low),
        lambda c: low in c.lower(),
    ):
        hits = [c for c in causes if test(c)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise CaseError(f"'{ref}' matches several ranked causes: {hits}")
    raise CaseError(f"'{ref}' doesn't match a ranked cause. Ranked: {causes}")


# ----------------------------------------------------------------- rendering


def _ev(items: list[dict[str, Any]]) -> str:
    if not items:
        return "-"
    parts = []
    for e in items:
        src = f" ({e['source']})" if e.get("source") else ""
        parts.append(f"[{e['class'][0].upper()}] {e['text']}{src}")
    return "<br>".join(p.replace("|", "\\|") for p in parts)


def render(c: dict[str, Any]) -> str:
    v = c["vehicle"]
    L = [
        f"# Case {c['id']}",
        "",
        f"- **Vehicle:** {v.get('description') or '?'}"
        + (f" · VIN {v['vin']}" if v.get("vin") else "")
        + (f" · {v['odometer']}" if v.get("odometer") else ""),
        f"- **Complaint:** {c['complaint']}",
        f"- **Status:** {c['status']}  ·  opened {c['created']}  ·  updated {c['updated']}",
        "",
        "Evidence classes: [M] measured, [D] documented, [P] pattern.",
        "",
    ]

    L += ["## Codes", ""]
    if c["scans"]:
        L += [
            "| Scan | Module | Code | Description / failure type | Status | Odometer |",
            "|---|---|---|---|---|---|",
        ]
        for si, s in enumerate(c["scans"], 1):
            for f in s["faults"]:
                desc = " / ".join(x for x in (f.get("description"), f.get("failure_type")) if x)
                odo = f.get("odometer") or {}
                L.append(
                    f"| {si} | {f.get('module') or '-'} | {f['code']} | {desc or '-'} | "
                    f"{', '.join(f.get('status') or []) or '?'} | "
                    f"{odo.get('value', '')} {odo.get('unit', '')} |"
                )
            unreachable = [
                m["name"] for m in s.get("modules", []) if m.get("status") == "unreachable"
            ]
            if unreachable:
                L.append(f"\nScan {si} unreachable modules: {', '.join(unreachable)}")
        ff = [
            (f["code"], f["freeze_frame"])
            for s in c["scans"]
            for f in s["faults"]
            if f.get("freeze_frame")
        ]
        if ff:
            L += ["", "### Freeze frame", ""]
            for code, d in ff:
                L.append(f"- **{code}:** " + "; ".join(f"{k} {v}" for k, v in d.items()))
    else:
        L.append("_No scan attached._")

    L += ["", "## Tests done", ""]
    if c["tests"]:
        L += ["| # | When | Test | Conditions | Result | Moves |", "|---|---|---|---|---|---|"]
        for i, t in enumerate(c["tests"], 1):
            moves = (
                "; ".join(
                    [f"+ {x}" for x in t.get("supports", [])]
                    + [f"- {x}" for x in t.get("refutes", [])]
                )
                or "-"
            )
            L.append(
                f"| {i} | {t['at'][:16]} | {t['test']} | {t.get('conditions') or '-'} | "
                f"{t['result']} | {moves} |"
            )
    else:
        L.append("_None yet._")

    if c["notes"]:
        L += ["", "## Research notes", ""]
        L += [
            f"- [{n['class'][0].upper()}] {n['text']}"
            + (f" ({n['source']})" if n.get("source") else "")
            for n in c["notes"]
        ]

    L += ["", "## Current ranking", ""]
    if c["ranking"]:
        L += [
            "| # | Cause | Evidence for | Evidence against | Likelihood | Cost | Difficulty |",
            "|---|---|---|---|---|---|---|",
        ]
        for i, r in enumerate(c["ranking"], 1):
            L.append(
                f"| {i} | {r['cause']} | {_ev(r['evidence_for'])} | "
                f"{_ev(r['evidence_against'])} | {r['likelihood']} | {r.get('cost') or '-'} "
                f"| {r.get('difficulty') or '-'} |"
            )
    else:
        L.append("_Not ranked yet._")

    L += ["", "## Next test", ""]
    n = c.get("next_test")
    if n:
        L.append(f"**{n['test']}**" + (f" — {n['why']}" if n.get("why") else ""))
        L += [f"- If {o}" for o in n.get("outcomes", [])]
    else:
        L.append("_None set._")

    if c.get("resolution"):
        r = c["resolution"]
        L += [
            "",
            "## Resolution",
            "",
            f"- **Cause:** {r['cause']}",
            f"- **Repair:** {r['repair']}",
            f"- **Verification:** {r.get('verification') or 'pending'}",
            f"- **Closed:** {r['at']}",
        ]
    L += ["", "## History", ""] + [f"- {h['at']} {h['event']}" for h in c["history"]]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------- commands


def cmd_new(a: argparse.Namespace, root: Path) -> dict[str, Any]:
    created = now()
    cid = f"{created[:10]}-{slug(a.vehicle)}"
    n, base = 2, cid
    while (root / cid).exists():
        cid, n = f"{base}-{n}", n + 1
    case = {
        "schema": SCHEMA,
        "id": cid,
        "created": created,
        "updated": created,
        "status": "open",
        "vehicle": {"description": a.vehicle, "vin": a.vin, "odometer": a.odometer},
        "complaint": a.complaint,
        "symptoms": a.symptom or [],
        "recent_work": a.recent_work,
        "scans": [],
        "tests": [],
        "notes": [],
        "ranking": [],
        "ranking_history": [],
        "next_test": None,
        "resolution": None,
        "history": [],
    }
    if a.scan:
        case["scans"].append(_read_scan(a.scan))
    save(root / cid, case, "case opened")
    return {"id": cid, "dir": str(root / cid)}


def _read_scan(path: str) -> dict[str, Any]:
    data = json.loads(sys.stdin.read() if path == "-" else Path(path).read_text())
    if data.get("schema") != "vfd.scan/1":
        raise CaseError("scan must be parse_scan.py output (schema vfd.scan/1)")
    data["attached_at"] = now()
    return data


def run(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", help="cases root folder")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("new")
    p.add_argument("--vehicle", required=True)
    p.add_argument("--complaint", required=True)
    p.add_argument("--vin")
    p.add_argument("--odometer")
    p.add_argument("--symptom", action="append")
    p.add_argument("--recent-work")
    p.add_argument("--scan")
    sub.add_parser("list")
    p = sub.add_parser("show")
    p.add_argument("case")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("add-scan")
    p.add_argument("case")
    p.add_argument("scan")
    p = sub.add_parser("note")
    p.add_argument("case")
    p.add_argument("text")
    p.add_argument("--class", dest="cls", required=True, choices=CLASSES)
    p.add_argument("--source")
    p = sub.add_parser("rank")
    p.add_argument("case")
    p.add_argument("ranking", help="JSON file or -")
    p = sub.add_parser("next")
    p.add_argument("case")
    p.add_argument("--test", required=True)
    p.add_argument("--why")
    p.add_argument(
        "--if",
        dest="outcomes",
        action="append",
        default=[],
        help="'outcome => meaning' (repeatable)",
    )
    p = sub.add_parser("add-test")
    p.add_argument("case")
    p.add_argument("--test", required=True)
    p.add_argument("--result", required=True)
    p.add_argument("--conditions")
    p.add_argument("--supports", action="append", default=[])
    p.add_argument("--refutes", action="append", default=[])
    p = sub.add_parser("resolve")
    p.add_argument("case")
    p.add_argument("--cause", required=True)
    p.add_argument("--repair", required=True)
    p.add_argument("--verification")
    p = sub.add_parser("reopen")
    p.add_argument("case")
    p.add_argument("--why", required=True)
    a = ap.parse_args(argv)
    root = cases_root(a.dir)

    if a.cmd == "new":
        return cmd_new(a, root)
    if a.cmd == "list":
        out = []
        for f in sorted(root.glob("*/case.json")):
            c = json.loads(f.read_text())
            out.append(
                {
                    "id": c["id"],
                    "status": c["status"],
                    "updated": c["updated"],
                    "vehicle": c["vehicle"]["description"],
                    "complaint": c["complaint"],
                }
            )
        return {"root": str(root), "cases": out}

    d = find_case(root, a.case)
    case = load(d)
    if a.cmd == "show":
        return case if a.json else {"id": case["id"], "markdown": render(case)}
    if a.cmd == "add-scan":
        case["scans"].append(_read_scan(a.scan))
        save(d, case, f"scan attached ({len(case['scans'][-1]['faults'])} faults)")
    elif a.cmd == "note":
        ev = validate_evidence([{"text": a.text, "class": a.cls, "source": a.source}], "note")
        case["notes"].append({**ev[0], "at": now()})
        save(d, case, f"note ({a.cls})")
    elif a.cmd == "rank":
        raw = sys.stdin.read() if a.ranking == "-" else Path(a.ranking).read_text()
        ranking = validate_ranking(json.loads(raw))
        if case["ranking"]:
            case["ranking_history"].append({"at": now(), "ranking": case["ranking"]})
        case["ranking"] = ranking
        save(d, case, "ranking: " + " > ".join(r["cause"] for r in ranking[:4]))
    elif a.cmd == "next":
        case["next_test"] = {"test": a.test, "why": a.why, "outcomes": a.outcomes, "at": now()}
        save(d, case, f"next test: {a.test}")
    elif a.cmd == "add-test":
        case["tests"].append(
            {
                "at": now(),
                "test": a.test,
                "conditions": a.conditions,
                "result": a.result,
                "supports": [match_cause(case, x) for x in a.supports],
                "refutes": [match_cause(case, x) for x in a.refutes],
                "class": "measured",
            }
        )
        if case["next_test"] and case["next_test"]["test"] == a.test:
            case["next_test"] = None
        save(d, case, f"test: {a.test} -> {a.result}")
    elif a.cmd == "resolve":
        case["resolution"] = {
            "cause": a.cause,
            "repair": a.repair,
            "verification": a.verification,
            "at": now(),
        }
        case["status"] = "resolved" if a.verification else "repaired, verifying"
        save(d, case, f"resolved: {a.cause}")
    elif a.cmd == "reopen":
        case["status"] = "open"
        save(d, case, f"reopened: {a.why}")
    return {
        "id": case["id"],
        "dir": str(d),
        "status": case["status"],
        "event": case["history"][-1]["event"],
    }


def main(argv: list[str] | None = None) -> int:
    try:
        out = run(argv)
    except CaseError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2
    json.dump(out, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
