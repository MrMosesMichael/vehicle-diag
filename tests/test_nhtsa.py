from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from helpers import FIXTURES, load

nhtsa = load("nhtsa")
VIN = "1GCHK23D06F100001"  # synthetic, see fixtures/README.md


def run(*args: str) -> dict:
    return nhtsa.run(["--offline", "--cache-dir", str(FIXTURES / "nhtsa"), *args])


def test_vin_decode_flags_ambiguous_engine() -> None:
    out = run("vin", VIN)
    assert out["vehicle"]["Make"] == "CHEVROLET"
    assert out["vehicle"]["Series"] == "2500 (3/4 ton)"
    assert out["vehicle"]["EngineModel"] == "L61/LBZ"
    assert any("several engines" in w for w in out["warnings"])


def test_recalls_resolve_model_from_vin() -> None:
    out = run("recalls", "--vin", VIN)
    assert out["query"]["nhtsa_model_used"] == "SILVERADO"
    assert out["count"] == 10
    assert all(
        r["campaign"] and r["source"].startswith("https://www.nhtsa.gov/") for r in out["recalls"]
    )
    assert any("mixes every series" in w for w in out["warnings"])
    assert out["evidence_class"] == "documented"


def test_recalls_component_filter() -> None:
    out = run("recalls", "--vin", VIN, "--component", "lighting")
    assert out["count"] >= 1
    assert all("LIGHTING" in r["component"] for r in out["recalls"])


def test_options_accepted_after_subcommand() -> None:
    out = nhtsa.run(
        [
            "recalls",
            "--make",
            "toyota",
            "--model",
            "sequoia",
            "--year",
            "2008",
            "--offline",
            "--cache-dir",
            str(FIXTURES / "nhtsa"),
        ]
    )
    assert out["query"]["nhtsa_model_used"] == "SEQUOIA"
    assert out["count"] == 9


def test_complaints_counts_and_filters() -> None:
    out = run("complaints", "--vin", VIN, "--limit", "3")
    assert out["total_complaints"] == 130  # trimmed fixture
    assert sum(out["by_product_model"].values()) == 130
    assert out["evidence_class"] == "pattern"
    assert len(out["complaints"]) == 3

    same = run("complaints", "--vin", VIN, "--same-config")
    assert same["filters"]["same_config_vds"] == "HK23D"
    assert 0 < same["matched"] < out["total_complaints"]
    assert all(c["partial_vin"][3:8] == "HK23D" for c in same["complaints"])

    kw = run("complaints", "--vin", VIN, "--component", "service brakes", "--keyword", "pedal")
    assert kw["keyword_counts"]["pedal"] == kw["matched"]
    assert all("SERVICE BRAKES" in c["components"] for c in kw["complaints"])


def test_model_candidates_prefers_known_spelling() -> None:
    cands = nhtsa.model_candidates(
        "Silverado", "2500 (3/4 ton)", ["SILVERADO", "SILVERADO 2500", "AVALANCHE"]
    )
    assert cands[:2] == ["SILVERADO 2500", "SILVERADO"]
    assert "SILVERADO 2500 HD" in cands


def test_400_is_cached_as_not_found(tmp_path: Path) -> None:
    cache = tmp_path / "c"
    shutil.copytree(FIXTURES / "nhtsa", cache)
    url = f"{nhtsa.API}/recalls/recallsByVehicle?make=CHEVROLET&model=NOPE&modelYear=2006"
    (cache / nhtsa.Client.cache_name(url)).write_text(
        json.dumps({"url": url, "fetched_at": 0, "status": 400, "data": None})
    )
    with pytest.raises(nhtsa.NotFound):
        nhtsa.Client(cache, offline=True).get(url)


def test_offline_miss_exits_nonzero(capsys: pytest.CaptureFixture[str]) -> None:
    rc = nhtsa.main(
        ["--offline", "--cache-dir", str(FIXTURES / "nhtsa"), "vin", "1FTFW1ET5DFA00000"]
    )
    assert rc == 2
    assert "not in cache" in capsys.readouterr().err


def test_date_normalisation() -> None:
    assert nhtsa._iso("10/09/2026") == "2026-10-09"
    assert nhtsa._iso(None) == ""
