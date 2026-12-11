#!/usr/bin/env python3
"""Look things up in a locally owned service manual export (Operation CHARM / LEMON HTML layout).

Nothing from the manual is bundled with this project. Point it at your own copy:

  manual_lookup.py --manual "/path/to/2006 Chevrolet Silverado ... Turbo" dtc P0087 --text
  manual_lookup.py --vehicle silverado tsb "no communication"
  manual_lookup.py --vehicle silverado search "data link connector"
  manual_lookup.py --vehicle silverado show "Repair and Diagnosis/.../index.html"
  manual_lookup.py list-vehicles

Manual selection, first match wins: --manual DIR; --vehicle KEY looked up in
~/.config/vehicle-fault-diagnosis/manuals.json ({"silverado": "/path", ...}, override the file
with VFD_MANUALS_CONFIG); the VFD_MANUAL env var.

Every hit carries `cite`: a breadcrumb plus a file:// URL, so a claim can point at the page.
Output is JSON. Evidence class for anything returned here: "documented".
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

INDEX_VERSION = 2
TSB_ROOT = ("Repair and Diagnosis", "Technical Service Bulletins")


def config_path() -> Path:
    default = Path.home() / ".config" / "vehicle-fault-diagnosis" / "manuals.json"
    return Path(os.environ.get("VFD_MANUALS_CONFIG", default))


def load_config() -> dict[str, str]:
    p = config_path()
    return json.loads(p.read_text()) if p.exists() else {}


def pick_manual(manual: str | None, vehicle: str | None) -> Path:
    if manual:
        return Path(manual).expanduser()
    if vehicle:
        cfg = load_config()
        key = next((k for k in cfg if k.lower() == vehicle.lower()), None)
        key = key or next((k for k in cfg if vehicle.lower() in k.lower()), None)
        if key is None:
            raise SystemExit(
                f"no manual configured for '{vehicle}' in {config_path()} (have: {sorted(cfg)})"
            )
        return Path(cfg[key]).expanduser()
    if env := os.environ.get("VFD_MANUAL"):
        return Path(env).expanduser()
    raise SystemExit("no manual: pass --manual DIR or --vehicle KEY, or set VFD_MANUAL")


# ------------------------------------------------------------------ indexing


def _decode(part: str) -> str:
    return urllib.parse.unquote(part)


def build_index(root: Path) -> list[dict[str, Any]]:
    pages = []
    for dirpath, _dirs, files in os.walk(root):
        if "index.html" not in files:
            continue
        rel = Path(dirpath).relative_to(root)
        crumbs = [_decode(p) for p in rel.parts]
        if not crumbs:
            continue
        pages.append({"rel": str(rel / "index.html"), "crumbs": crumbs})
    pages.sort(key=lambda p: p["rel"])
    return pages


def cache_file(root: Path) -> Path:
    base = (
        Path(os.environ.get("VFD_CACHE_DIR", Path.home() / ".cache" / "vehicle-fault-diagnosis"))
        / "manuals"
    )
    h = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
    return base / f"{h}.json"


def load_index(root: Path, rebuild: bool = False) -> list[dict[str, Any]]:
    if not root.is_dir():
        raise SystemExit(f"manual folder not found: {root}")
    cf = cache_file(root)
    stamp = int(root.stat().st_mtime)
    if cf.exists() and not rebuild:
        data = json.loads(cf.read_text())
        if data.get("version") == INDEX_VERSION and data.get("stamp") == stamp:
            return data["pages"]
    pages = build_index(root)
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text(
        json.dumps({"version": INDEX_VERSION, "root": str(root), "stamp": stamp, "pages": pages})
    )
    return pages


# ---------------------------------------------------------------- extraction

_BANNER = re.compile(r"Manuals through \d{4} now available!.*?(permanently|$)", re.S)


def page_text(path: Path, max_chars: int | None = None) -> str:
    t = path.read_text(encoding="utf-8", errors="ignore")
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</p>|</tr>|</li>|</h\d>|</div>", "\n", t, flags=re.I)
    t = re.sub(r"<td[^>]*>", " | ", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = _BANNER.sub("", t)
    t = re.sub(r"[ \t\xa0]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    # Drop the site breadcrumb line ("Home >> Make >> ...") and footer.
    lines = [
        ln
        for ln in t.splitlines()
        if not ln.strip().startswith("Home >>")
        and "Operation CHARM" not in ln
        and not ln.strip().startswith("Or, hide this message")
    ]
    t = "\n".join(lines).strip()
    if max_chars and len(t) > max_chars:
        t = t[:max_chars] + f"\n[... truncated, {len(t) - max_chars} more chars]"
    return t


def cite(root: Path, page: dict[str, Any]) -> dict[str, str]:
    full = root / page["rel"]
    return {
        "breadcrumb": " > ".join(page["crumbs"]),
        "path": page["rel"],
        "url": full.resolve().as_uri(),
        "manual": root.name,
    }


def _hit(root: Path, page: dict[str, Any], text: bool, max_chars: int) -> dict[str, Any]:
    h: dict[str, Any] = {"title": page["crumbs"][-1], "cite": cite(root, page)}
    if text:
        h["text"] = page_text(root / page["rel"], max_chars)
    return h


# ------------------------------------------------------------------- queries


def _tsb_parts(crumbs: list[str]) -> tuple[str, str, list[str]] | None:
    """(category, bulletin title, subpage crumbs) for a page inside a TSB section."""
    if "Technical Service Bulletins" not in crumbs:
        return None
    i = len(crumbs) - 1 - crumbs[::-1].index("Technical Service Bulletins")
    rest = crumbs[i + 1 :]
    if len(rest) < 2:
        return None
    # Some sections nest one more level ("By Symptom > Customer Interest > <title>").
    j = 1
    while j < len(rest) - 1 and rest[j] in ("Customer Interest", "All Technical Service Bulletins"):
        j += 1
    return " > ".join(rest[:j]), rest[j], rest[j + 1 :]


def find_dtc(pages: list[dict[str, Any]], code: str) -> list[dict[str, Any]]:
    """DTC chart pages. Bulletins are left to find_tsb so each appears once, grouped."""
    code = code.upper()
    pages = [p for p in pages if _tsb_parts(p["crumbs"]) is None]
    exact = [p for p in pages if p["crumbs"][-1].upper() == code]
    titled = [
        p
        for p in pages
        if p not in exact and re.search(rf"\b{re.escape(code)}\b", p["crumbs"][-1], re.I)
    ]

    def rank(p: dict[str, Any]) -> tuple[int, int]:
        # Prefer the consolidated DTC chart section, then shortest path.
        in_all = any("Diagnostic Trouble Codes" in c for c in p["crumbs"][:3])
        return (0 if in_all else 1, len(p["crumbs"]))

    return sorted(exact, key=rank) + sorted(titled, key=rank)


def find_tsb(pages: list[dict[str, Any]], words: list[str]) -> list[dict[str, Any]]:
    """Bulletins whose title/category match all words, one group per (status, title).

    The same bulletin is filed under several sections, sometimes as a title-only stub at the
    top level and in full (split into Overview/Correction/... subpages) under a system section.
    Each group keeps every copy so the caller can pick one with content.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for p in pages:
        parts = _tsb_parts(p["crumbs"])
        if parts is None:
            continue
        category, title, sub = parts
        if not all(w.lower() in f"{category} {title}".lower() for w in words):
            continue
        status = (
            "superseded"
            if "Superceded" in category or "Superseded" in category
            else ("recall" if "Recall" in category else "current")
        )
        g = groups.setdefault((status, title), {"title": title, "status": status, "copies": {}})
        base = " > ".join(p["crumbs"][: len(p["crumbs"]) - len(sub)])
        copy = g["copies"].setdefault(base, {"page": None, "subpages": []})
        if sub:
            copy["subpages"].append((sub, p))
        else:
            copy["page"] = p
    out = list(groups.values())
    order = {"current": 0, "recall": 1, "superseded": 2}
    return sorted(out, key=lambda g: (order[g["status"]], g["title"]))


def tsb_hit(root: Path, g: dict[str, Any], text: bool, max_chars: int) -> dict[str, Any]:
    """Summarize one bulletin group, reading content from whichever copy actually has it."""
    copies = sorted(
        g["copies"].values(), key=lambda c: len((c["page"] or c["subpages"][0][1])["crumbs"])
    )
    tops = [c["page"] for c in copies if c["page"]]
    cite_page = tops[0] if tops else copies[0]["subpages"][0][1]

    best_body, best_src, any_title_only = "", None, False
    for c in copies:
        parts: list[str] = []
        src = None
        items = [([], c["page"])] if c["page"] else []
        items += sorted(c["subpages"], key=lambda sp: (sp[0][0] != "Overview", sp[0]))
        for sub, pg in items:
            t = page_text(root / pg["rel"])
            if TITLE_ONLY.search(t):
                any_title_only = True
                continue
            parts.append((f"## {' > '.join(sub)}\n" if sub else "") + t)
            src = src or pg
        body = "\n".join(parts)
        if len(body) > len(best_body):
            best_body, best_src = body, src

    h: dict[str, Any] = {
        "title": g["title"],
        "status": g["status"],
        "cite": cite(root, cite_page),
        "copies": len(copies),
    }
    if best_src is not None and best_src is not cite_page:
        h["content_cite"] = cite(root, best_src)
    h.update(tsb_meta(best_body if best_body else "subscription is required to view"))
    if any_title_only and not h["title_only"]:
        h["note"] = "Some copies are title-only; content taken from content_cite."
    if text and best_body:
        h["text"] = (
            best_body
            if len(best_body) <= max_chars
            else best_body[:max_chars]
            + f"\n[... truncated, {len(best_body) - max_chars} more chars]"
        )
    return h


def find_title(
    pages: list[dict[str, Any]], words: list[str], section: str | None
) -> list[dict[str, Any]]:
    out = []
    seen: set[str] = set()
    for p in pages:
        if section and not any(section.lower() in c.lower() for c in p["crumbs"]):
            continue
        hay = " ".join(p["crumbs"][-2:]).lower()
        if all(w.lower() in hay for w in words):
            key = " > ".join(p["crumbs"][-2:])
            if key not in seen:
                seen.add(key)
                out.append(p)
    return sorted(out, key=lambda p: len(p["crumbs"]))


TITLE_ONLY = re.compile(r"subscription is required to view", re.I)
SUPERSEDED = re.compile(
    r"TSB number\s+([0-9A-Z-]+)\s*,?\s*dated\s+([0-9/]+)\s+has been supercee?ded by TSB number"
    r"\s+([0-9A-Z-]+)\s*,?\s*dated\s+([0-9/]+)",
    re.I,
)


def tsb_meta(text: str) -> dict[str, Any]:
    if m := SUPERSEDED.search(text):
        return {
            "bulletin": m.group(1),
            "date": m.group(2),
            "models": None,
            "title_only": False,
            "superseded_by": m.group(3),
            "superseded_by_date": m.group(4),
        }
    if TITLE_ONLY.search(text):
        return {
            "bulletin": None,
            "date": None,
            "models": None,
            "title_only": True,
            "warning": "Only the title is in this manual export. Cite it as a title; get "
            "the bulletin itself (dealer, NHTSA manufacturer communications) before "
            "relying on its content.",
        }
    num = re.search(r"Bulletin No\.?:?\s*([0-9A-Z-]+)", text)
    date = re.search(r"\bDate:?\s*([A-Z][a-z]+ \d{1,2}, \d{4})", text)
    models = re.search(r"Models?:\s*\n(.*?)(?:\n\s*[A-Z][a-z]+:|\n\s*Condition)", text, re.S)
    return {
        "bulletin": num.group(1) if num else None,
        "date": date.group(1) if date else None,
        "models": models.group(1).strip()[:400] if models else None,
        "title_only": False,
    }


# ----------------------------------------------------------------------- CLI


def run(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    # Options are accepted before or after the subcommand (agents put them anywhere).
    for target, dflt in (
        (ap, None),
        (common := argparse.ArgumentParser(add_help=False), argparse.SUPPRESS),
    ):
        target.add_argument("--manual", default=dflt)
        target.add_argument("--vehicle", default=dflt)
        target.add_argument(
            "--rebuild",
            action="store_true",
            default=dflt if dflt else False,
            help="rebuild the page index",
        )
        target.add_argument("--limit", type=int, default=dflt or 10)
        target.add_argument("--max-chars", type=int, default=dflt or 6000)
    d = sub.add_parser("dtc", help="DTC chart pages", parents=[common])
    d.add_argument("code")
    d.add_argument("--text", action="store_true", help="include text of the best hit")
    t = sub.add_parser(
        "tsb", help="service bulletins whose title/category match all words", parents=[common]
    )
    t.add_argument("words", nargs="+")
    t.add_argument("--text", action="store_true")
    s = sub.add_parser("search", help="page titles matching all words", parents=[common])
    s.add_argument("words", nargs="+")
    s.add_argument("--section", help="only pages under a breadcrumb containing this")
    sh = sub.add_parser(
        "show", help="text of one page (path from a previous hit)", parents=[common]
    )
    sh.add_argument("path")
    sub.add_parser("list-vehicles", help="configured manuals")
    a = ap.parse_args(argv)

    if a.cmd == "list-vehicles":
        return {"config": str(config_path()), "manuals": load_config()}

    root = pick_manual(a.manual, a.vehicle)
    pages = load_index(root, a.rebuild)
    base = {
        "manual": root.name,
        "evidence_class": "documented",
        "note": "Local copy of copyrighted service information: quote briefly, cite the "
        "page, do not redistribute.",
    }

    if a.cmd == "dtc":
        hits = find_dtc(pages, a.code)
        res = [_hit(root, p, a.text and i == 0, a.max_chars) for i, p in enumerate(hits[: a.limit])]
        tsbs = [tsb_hit(root, g, False, a.max_chars) for g in find_tsb(pages, [a.code])]
        return {
            **base,
            "query": {"dtc": a.code.upper()},
            "count": len(hits),
            "hits": res,
            "tsbs": tsbs[: a.limit],
        }
    if a.cmd == "tsb":
        groups = find_tsb(pages, a.words)
        res = [tsb_hit(root, g, a.text, a.max_chars) for g in groups[: a.limit]]
        return {**base, "query": {"tsb": a.words}, "count": len(groups), "hits": res}
    if a.cmd == "search":
        hits = find_title(pages, a.words, a.section)
        return {
            **base,
            "query": {"title": a.words, "section": a.section},
            "count": len(hits),
            "hits": [_hit(root, p, False, a.max_chars) for p in hits[: a.limit]],
        }
    # show
    rel = a.path
    match = next((p for p in pages if p["rel"] == rel or " > ".join(p["crumbs"]) == rel), None)
    if match is None:
        raise SystemExit(f"page not in index: {rel}")
    return {**base, **_hit(root, match, True, a.max_chars)}


def main(argv: list[str] | None = None) -> int:
    json.dump(run(argv), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
