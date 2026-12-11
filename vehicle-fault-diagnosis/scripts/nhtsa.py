#!/usr/bin/env python3
"""NHTSA lookups for diagnosis: VIN decode, recalls, complaints. Stdlib only. Prints JSON.

Examples:
  nhtsa.py vin 1GCHK23D06F100001
  nhtsa.py recalls --vin 1GCHK23D06F100001
  nhtsa.py recalls --make toyota --model sequoia --year 2008
  nhtsa.py complaints --make chevrolet --model silverado --year 2006 \
      --component "FUEL SYSTEM, DIESEL" --keyword stall --keyword "no start"
  nhtsa.py models --make chevrolet --year 2006

Data sources (free, no key):
  https://vpic.nhtsa.dot.gov/api/  (DecodeVinValues)
  https://api.nhtsa.gov/recalls/recallsByVehicle
  https://api.nhtsa.gov/complaints/complaintsByVehicle
  https://api.nhtsa.gov/products/vehicle/models

Responses are cached on disk (default ~/.cache/vehicle-fault-diagnosis/nhtsa, override with
--cache-dir or VFD_CACHE_DIR). --offline uses only the cache and never touches the network.

NHTSA quirks handled here:
  * A model name NHTSA doesn't know returns HTTP 400, not an empty list.
  * NHTSA's model names often differ from the VIN decode ("Silverado" + series "2500" is filed
    under "SILVERADO"), and the base model lumps every series/payload rating together.
  * The products/models endpoint returns 8 results unless `max` is passed.
  * vPIC may return several engines in one field (e.g. EngineModel "L61/LBZ") with a displacement
    that matches only one of them; that is reported as a warning, not trusted.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles"
API = "https://api.nhtsa.gov"
USER_AGENT = "vehicle-fault-diagnosis/0.1 (+https://github.com/)"
DEFAULT_TTL_S = 7 * 24 * 3600

VIN_FIELDS = [
    "Make",
    "Model",
    "ModelYear",
    "Series",
    "Trim",
    "BodyClass",
    "DriveType",
    "EngineModel",
    "EngineConfiguration",
    "EngineCylinders",
    "DisplacementL",
    "FuelTypePrimary",
    "TransmissionStyle",
    "TransmissionSpeeds",
    "GVWR",
    "PlantCountry",
    "Manufacturer",
    "ErrorCode",
    "ErrorText",
]


class NotFound(Exception):
    """NHTSA answered 400/404: the make/model/year combination is unknown to it."""


class OfflineMiss(Exception):
    """--offline was set and the response is not in the cache."""


class Client:
    def __init__(
        self,
        cache_dir: Path,
        offline: bool = False,
        refresh: bool = False,
        ttl_s: int = DEFAULT_TTL_S,
    ) -> None:
        self.cache_dir = cache_dir
        self.offline = offline
        self.refresh = refresh
        self.ttl_s = ttl_s

    @staticmethod
    def cache_name(url: str) -> str:
        """Readable, filesystem-safe cache key, so recorded fixtures are reviewable."""
        u = urllib.parse.urlsplit(url)
        path = u.path.strip("/").replace("api/vehicles/", "vpic/").replace("/", "_")
        q = urllib.parse.parse_qsl(u.query)
        q = sorted((k, v.upper() if k in ("make", "model") else v) for k, v in q if k != "format")
        qs = "&".join(f"{k}={v}" for k, v in q)
        name = f"{path}__{qs}" if qs else path
        return re.sub(r"[^A-Za-z0-9_.=&-]+", "-", name)[:180] + ".json"

    def get(self, url: str) -> Any:
        path = self.cache_dir / self.cache_name(url)
        if path.exists() and not self.refresh:
            entry = json.loads(path.read_text())
            if self.offline or time.time() - entry.get("fetched_at", 0) < self.ttl_s:
                if entry.get("status") == 400:
                    raise NotFound(url)
                return entry["data"]
        if self.offline:
            raise OfflineMiss(url)
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        status, data = 200, None
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404):
                raise
            status = 400
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"url": url, "fetched_at": int(time.time()), "status": status, "data": data},
                indent=1,
            )
        )
        if status == 400:
            raise NotFound(url)
        return data


def _q(**params: Any) -> str:
    return urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


# ---------------------------------------------------------------- VIN decode


def decode_vin(c: Client, vin: str) -> dict[str, Any]:
    vin = vin.strip().upper()
    data = c.get(f"{VPIC}/DecodeVinValues/{urllib.parse.quote(vin)}?format=json")
    row = data["Results"][0]
    out = {k: (row.get(k) or None) for k in VIN_FIELDS}
    warnings: list[str] = []
    if str(row.get("ErrorCode", "0")).split(",")[0].strip() != "0":
        warnings.append(f"vPIC reported: {row.get('ErrorText')}")
    if re.search(r"[A-Z0-9]\s*/\s*[A-Z0-9]", row.get("EngineModel") or ""):
        warnings.append(
            f"EngineModel '{row['EngineModel']}' lists several engines for this VIN pattern; "
            f"DisplacementL={row.get('DisplacementL')} / Fuel={row.get('FuelTypePrimary')} may "
            "belong to a different one. Confirm the engine from the RPO sticker or the owner."
        )
    return {
        "vin": vin,
        "source": f"{VPIC}/DecodeVinValues/{vin}?format=json",
        "vehicle": out,
        "warnings": warnings,
    }


# ------------------------------------------------------- model name resolution


def list_models(c: Client, make: str, year: int, issue_type: str = "c") -> list[str]:
    url = f"{API}/products/vehicle/models?" + _q(
        modelYear=year, make=make.upper(), issueType=issue_type, max=500
    )
    try:
        res = c.get(url)
    except NotFound:
        return []
    return sorted({r["model"] for r in res.get("results", [])})


def model_candidates(model: str, series: str | None, known: list[str]) -> list[str]:
    """Order of names to try. NHTSA spelling first if we can match it."""
    base = model.strip().upper()
    raw: list[str] = []
    ser = (series or "").upper()
    num = re.search(r"\b(\d{3,4})\b", ser)
    if num:
        raw += [f"{base} {num.group(1)}", f"{base} {num.group(1)} HD", f"{base} {num.group(1)}HD"]
    raw.append(base)
    first = base.split()[0]
    raw += [m for m in known if m == base or m.startswith(first)]
    # Known names go first, in the order above; unknown spellings after (cheap 400s).
    seen: list[str] = []
    for m in [m for m in raw if m in known] + raw:
        if m not in seen:
            seen.append(m)
    return seen


def resolve(c: Client, args: argparse.Namespace) -> dict[str, Any]:
    info: dict[str, Any] = {"warnings": []}
    series = None
    if args.vin:
        d = decode_vin(c, args.vin)
        v = d["vehicle"]
        info["vin_decode"] = d
        info["warnings"] += d["warnings"]
        make, model, year, series = v["Make"], v["Model"], v["ModelYear"], v["Series"]
        if not (make and model and year):
            raise SystemExit(f"VIN decode incomplete: {d}")
    else:
        if not (args.make and args.model and args.year):
            raise SystemExit("give --vin, or all of --make --model --year")
        make, model, year = args.make, args.model, args.year
    info.update(make=make.upper(), model=model, year=int(year), series=series)
    return info


def _lookup(
    c: Client, endpoint: str, info: dict[str, Any], issue_type: str
) -> tuple[str | None, list[str], Any]:
    known = list_models(c, info["make"], info["year"], issue_type)
    tried: list[str] = []
    for name in model_candidates(info["model"], info.get("series"), known):
        tried.append(name)
        url = f"{API}/{endpoint}?" + _q(make=info["make"], model=name, modelYear=info["year"])
        try:
            data = c.get(url)
        except NotFound:
            continue
        if (data.get("Count") or data.get("count") or 0) > 0:
            return name, tried, data
    return None, tried, None


def _model_note(info: dict[str, Any], used: str | None) -> list[str]:
    notes = []
    if used and info.get("series") and used == info["model"].upper():
        notes.append(
            f"NHTSA files these under '{used}', which mixes every series "
            f"(VIN series is '{info['series']}'). Counts are for all of them."
        )
    return notes


# -------------------------------------------------------------------- recalls


def recalls(c: Client, args: argparse.Namespace) -> dict[str, Any]:
    info = resolve(c, args)
    used, tried, data = _lookup(c, "recalls/recallsByVehicle", info, "r")
    items = (data or {}).get("results", [])
    out = [
        {
            "campaign": r.get("NHTSACampaignNumber"),
            "date": r.get("ReportReceivedDate"),
            "component": r.get("Component"),
            "summary": r.get("Summary"),
            "consequence": r.get("Consequence"),
            "remedy": r.get("Remedy"),
            "source": f"https://www.nhtsa.gov/recalls?nhtsaId={r.get('NHTSACampaignNumber')}",
        }
        for r in items
    ]
    if args.component:
        out = [r for r in out if _match_any(r["component"], args.component)]
    return {
        "query": _query(info, used, tried),
        "count": len(out),
        "recalls": out,
        "warnings": info["warnings"] + _model_note(info, used),
        "evidence_class": "documented",
    }


# ----------------------------------------------------------------- complaints


def _match_any(text: str | None, needles: list[str]) -> bool:
    t = (text or "").upper()
    return any(n.upper() in t for n in needles)


def complaints(c: Client, args: argparse.Namespace) -> dict[str, Any]:
    info = resolve(c, args)
    used, tried, data = _lookup(c, "complaints/complaintsByVehicle", info, "c")
    items = (data or {}).get("results", [])
    by_component: Counter[str] = Counter()
    for r in items:
        for comp in (r.get("components") or "").split(","):
            if comp.strip():
                by_component[comp.strip()] += 1

    by_product: Counter[str] = Counter(_product_model(r) for r in items)

    sel = items
    vds = None
    if args.same_config:
        if not args.vin:
            raise SystemExit("--same-config needs --vin")
        # Complaint records carry an 11-char partial VIN. Positions 4-8 (the VDS, before the
        # check digit) encode series/cab/engine on most makes, e.g. GM truck pos 8 = engine.
        vds = args.vin.strip().upper()[3:8]
        sel = [r for r in sel if (r.get("vin") or "")[3:8].upper() == vds]
    if args.product_model:
        sel = [r for r in sel if _product_model(r).upper() == args.product_model.upper()]
    if args.component:
        sel = [r for r in sel if _match_any(r.get("components"), args.component)]
    kw_counts: dict[str, int] = {}
    if args.keyword:
        for k in args.keyword:
            kw_counts[k] = sum(1 for r in sel if k.upper() in (r.get("summary") or "").upper())
        sel = [r for r in sel if _match_any(r.get("summary"), args.keyword)]
    if args.since:
        sel = [r for r in sel if _iso(r.get("dateComplaintFiled")) >= args.since]

    def row(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "odi_number": r.get("odiNumber"),
            "product_model": _product_model(r),
            "partial_vin": r.get("vin"),
            "filed": _iso(r.get("dateComplaintFiled")),
            "incident": _iso(r.get("dateOfIncident")),
            "components": r.get("components"),
            "crash": r.get("crash"),
            "fire": r.get("fire"),
            "injuries": r.get("numberOfInjuries"),
            "summary": r.get("summary"),
        }

    return {
        "query": _query(info, used, tried),
        "total_complaints": len(items),
        "by_component": dict(by_component.most_common()),
        "by_product_model": dict(by_product.most_common()),
        "filters": {
            "component": args.component,
            "keyword": args.keyword,
            "since": args.since,
            "same_config_vds": vds,
            "product_model": args.product_model,
        },
        "matched": len(sel),
        "keyword_counts": kw_counts,
        "complaints": [row(r) for r in sel[: args.limit]],
        "warnings": info["warnings"] + _model_note(info, used),
        "evidence_class": "pattern",
        "note": "Owner complaints are unverified reports. Many similar ones is a pattern "
        "signal, not proof of cause.",
    }


def _product_model(r: dict[str, Any]) -> str:
    for p in r.get("products") or []:
        if p.get("type") == "Vehicle" and p.get("productModel"):
            return str(p["productModel"])
    return ""


def _iso(d: str | None) -> str:
    """NHTSA uses MM/DD/YYYY; normalise to YYYY-MM-DD so filtering and sorting work."""
    if not d:
        return ""
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", d)
    return f"{m.group(3)}-{m.group(1)}-{m.group(2)}" if m else d[:10]


def _query(info: dict[str, Any], used: str | None, tried: list[str]) -> dict[str, Any]:
    return {
        "make": info["make"],
        "model": info["model"],
        "series": info.get("series"),
        "year": info["year"],
        "nhtsa_model_used": used,
        "models_tried": tried,
    }


# ------------------------------------------------------------------------ CLI


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    default_cache = (
        Path(os.environ.get("VFD_CACHE_DIR", Path.home() / ".cache" / "vehicle-fault-diagnosis"))
        / "nhtsa"
    )
    common = argparse.ArgumentParser(add_help=False)
    # Accepted before or after the subcommand.
    for target, sup in ((p, False), (common, True)):
        target.add_argument(
            "--cache-dir", type=Path, default=argparse.SUPPRESS if sup else default_cache
        )
        target.add_argument(
            "--offline",
            action="store_true",
            default=argparse.SUPPRESS if sup else False,
            help="cache only, no network",
        )
        target.add_argument(
            "--refresh",
            action="store_true",
            default=argparse.SUPPRESS if sup else False,
            help="ignore cache, refetch",
        )
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("vin", help="decode a VIN", parents=[common])
    v.add_argument("vin")

    def vehicle(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--vin")
        sp.add_argument("--make")
        sp.add_argument("--model")
        sp.add_argument("--year", type=int)
        sp.add_argument(
            "--component", action="append", help="substring match on NHTSA component (repeatable)"
        )

    r = sub.add_parser("recalls", parents=[common])
    vehicle(r)
    cp = sub.add_parser("complaints", parents=[common])
    vehicle(cp)
    cp.add_argument("--keyword", action="append", help="substring in summary (repeatable)")
    cp.add_argument("--since", help="filed on/after YYYY-MM-DD")
    cp.add_argument(
        "--same-config",
        action="store_true",
        help="only complaints whose partial VIN matches positions 4-8 of --vin",
    )
    cp.add_argument("--product-model", help="exact NHTSA productModel, e.g. 'SILVERADO 2500'")
    cp.add_argument(
        "--limit",
        type=int,
        default=25,
        help="max complaints listed (counts are always over all matches)",
    )
    m = sub.add_parser(
        "models", help="NHTSA's spelling of models for a make/year", parents=[common]
    )
    m.add_argument("--make", required=True)
    m.add_argument("--year", type=int, required=True)
    m.add_argument("--type", choices=["c", "r"], default="c", help="complaints or recalls")
    return p


def run(argv: list[str] | None = None) -> dict[str, Any]:
    args = build_parser().parse_args(argv)
    c = Client(args.cache_dir, offline=args.offline, refresh=args.refresh)
    if args.cmd == "vin":
        return decode_vin(c, args.vin)
    if args.cmd == "recalls":
        return recalls(c, args)
    if args.cmd == "complaints":
        return complaints(c, args)
    return {
        "make": args.make.upper(),
        "year": args.year,
        "models": list_models(c, args.make, args.year, args.type),
    }


def main(argv: list[str] | None = None) -> int:
    try:
        out = run(argv)
    except OfflineMiss as e:
        print(json.dumps({"error": "not in cache (offline)", "url": str(e)}), file=sys.stderr)
        return 2
    except urllib.error.URLError as e:
        print(json.dumps({"error": f"network: {e}"}), file=sys.stderr)
        return 3
    json.dump(out, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
