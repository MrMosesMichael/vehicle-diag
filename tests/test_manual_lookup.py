from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import FIXTURES, load

ml = load("manual_lookup")
MAN = FIXTURES / "manual" / "Example Truck Manual"


def run(*args: str) -> dict:
    return ml.run([*args, "--manual", str(MAN)])


def test_dtc_prefers_consolidated_chart_and_lists_tsbs() -> None:
    out = run("dtc", "p0087", "--text")
    assert out["evidence_class"] == "documented"
    first = out["hits"][0]
    assert first["cite"]["breadcrumb"].endswith("P Code Charts > P0087")
    assert first["cite"]["url"].startswith("file://")
    assert "Example fuel pressure low chart" in first["text"]
    assert "Operation CHARM" not in first["text"] and "banner" not in first["text"]
    assert "Example step & check" in first["text"]
    assert all("Technical Service Bulletins" not in h["cite"]["breadcrumb"] for h in out["hits"])
    assert "text" not in out["hits"][1]
    assert [t["bulletin"] for t in out["tsbs"]] == ["99-99-99-001B", "99-99-99-001A"]


def test_tsb_groups_copies_and_reads_content_from_subpages() -> None:
    out = run("tsb", "p0087", "--text")
    assert out["count"] == 2
    cur, old = out["hits"]
    assert cur["status"] == "current" and cur["copies"] == 3
    assert (cur["bulletin"], cur["date"]) == ("99-99-99-001B", "July 1, 2009")
    assert cur["title_only"] is False
    assert (
        "Technical Service Bulletins > All Technical Service Bulletins" in cur["cite"]["breadcrumb"]
    )
    assert "Powertrain Management" in cur["content_cite"]["breadcrumb"]
    assert "SYNTHETIC correction steps" in cur["text"]
    assert "subscription" not in cur["text"]
    assert old["status"] == "superseded"
    assert (old["bulletin"], old["superseded_by"]) == ("99-99-99-001A", "99-99-99-001B")


def test_search_and_show() -> None:
    out = run("search", "data", "link")
    assert out["count"] == 1
    page = run("show", out["hits"][0]["cite"]["path"])
    assert "SYNTHETIC description" in page["text"]


def test_vehicle_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "m.json"
    cfg.write_text(json.dumps({"2006 Silverado 2500HD": str(MAN)}))
    monkeypatch.setenv("VFD_MANUALS_CONFIG", str(cfg))
    out = ml.run(["dtc", "U0100", "--vehicle", "silverado"])
    assert out["hits"][0]["title"] == "U0100"
    assert ml.run(["list-vehicles"])["manuals"] == {"2006 Silverado 2500HD": str(MAN)}


def test_index_is_cached() -> None:
    run("dtc", "P0087")
    assert ml.cache_file(MAN).exists()
    assert ml.load_index(MAN) == ml.build_index(MAN)


def test_missing_manual() -> None:
    with pytest.raises(SystemExit):
        ml.run(["dtc", "P0087", "--manual", "/nonexistent"])


def test_title_only_tsb_is_flagged() -> None:
    h = run("tsb", "title", "only")["hits"][0]
    assert h["title_only"] is True and h["bulletin"] is None
    assert "Only the title" in h["warning"]
    assert run("tsb", "p0087")["hits"][0]["title_only"] is False  # content found elsewhere
