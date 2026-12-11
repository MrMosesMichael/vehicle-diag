from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import FIXTURES, load

cl = load("case_log")
ps = load("parse_scan")

RANK = [
    {
        "cause": "Fuel supply restriction",
        "likelihood": "high",
        "cost": "$",
        "difficulty": "easy",
        "evidence_for": [
            {"text": "P0087 current", "class": "measured", "source": "scan 1"},
            {
                "text": "TSB lists P0087 with low power",
                "class": "documented",
                "source": "manual: TSB > Fuel System - MIL ON/DTC P0087",
            },
        ],
        "evidence_against": [],
    },
    {
        "cause": "FRP sensor circuit",
        "likelihood": "low",
        "evidence_for": [{"text": "P0191 history", "class": "measured"}],
    },
]


@pytest.fixture
def case(tmp_path: Path) -> str:
    scan = tmp_path / "scan.json"
    scan.write_text(json.dumps(ps.parse((FIXTURES / "scans/silverado_plain.txt").read_text())))
    out = cl.run(
        [
            "new",
            "--vehicle",
            "2006 Silverado 2500HD LBZ",
            "--odometer",
            "212000 mi",
            "--complaint",
            "Low power under load",
            "--scan",
            str(scan),
        ]
    )
    return out["id"]


def test_full_lifecycle(case: str, tmp_path: Path) -> None:
    rank = tmp_path / "rank.json"
    rank.write_text(json.dumps(RANK))
    cl.run(["rank", case, str(rank)])
    cl.run(
        [
            "next",
            case,
            "--test",
            "Fuel filter restriction gauge",
            "--why",
            "cheapest split",
            "--if",
            "above limit => filter/supply moves up",
        ]
    )
    cl.run(
        [
            "add-test",
            case,
            "--test",
            "Fuel filter restriction gauge",
            "--conditions",
            "loaded road test",
            "--result",
            "over limit",
            "--supports",
            "Fuel supply restriction",
        ]
    )
    cl.run(
        [
            "resolve",
            case,
            "--cause",
            "Fuel supply restriction",
            "--repair",
            "filter",
            "--verification",
            "no codes after 2 drive cycles",
        ]
    )

    c = cl.run(["show", case, "--json"])
    assert c["status"] == "resolved"
    assert c["next_test"] is None  # consumed by the matching test
    assert c["tests"][0]["supports"] == ["Fuel supply restriction"]
    assert len(c["scans"][0]["faults"]) == 3
    md = (Path(cl.cases_root(None)) / case / "case.md").read_text()
    for s in (
        "## Codes",
        "P0087",
        "[D] TSB lists P0087",
        "## Tests done",
        "## Resolution",
        "over limit",
    ):
        assert s in md


def test_rerank_keeps_history(case: str, tmp_path: Path) -> None:
    rank = tmp_path / "r.json"
    rank.write_text(json.dumps(RANK))
    cl.run(["rank", case, str(rank)])
    rank.write_text(json.dumps(list(reversed(RANK))))
    cl.run(["rank", case, str(rank)])
    c = cl.run(["show", case, "--json"])
    assert c["ranking"][0]["cause"] == "FRP sensor circuit"
    assert c["ranking_history"][0]["ranking"][0]["cause"] == "Fuel supply restriction"


@pytest.mark.parametrize(
    "bad, msg",
    [
        ([{"cause": "X", "likelihood": "high", "evidence_for": ["just a string"]}], "no class"),
        (
            [
                {
                    "cause": "X",
                    "likelihood": "high",
                    "evidence_for": [{"text": "forum says", "class": "pattern"}],
                }
            ],
            "needs a source",
        ),
        ([{"cause": "X", "likelihood": "high", "evidence_for": []}], "no evidence_for"),
        (
            [
                {
                    "cause": "X",
                    "likelihood": "certain",
                    "evidence_for": [{"text": "t", "class": "measured"}],
                }
            ],
            "likelihood",
        ),
    ],
)
def test_ranking_validation(
    case: str, tmp_path: Path, bad: list, msg: str, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad))
    assert cl.main(["rank", case, str(f)]) == 2
    assert msg in capsys.readouterr().err


def test_note_requires_source_for_documented(case: str) -> None:
    with pytest.raises(cl.CaseError):
        cl.run(["note", case, "TSB says so", "--class", "documented"])
    cl.run(["note", case, "TSB says so", "--class", "documented", "--source", "TSB 03-08-50-014A"])


def test_find_case_by_substring_and_list(case: str) -> None:
    assert cl.run(["show", "silverado"])["id"] == case
    assert cl.run(["list"])["cases"][0]["id"] == case


def test_reject_non_scan_json(case: str, tmp_path: Path) -> None:
    f = tmp_path / "x.json"
    f.write_text("{}")
    with pytest.raises(cl.CaseError):
        cl.run(["add-scan", case, str(f)])


def test_supports_resolves_to_ranked_cause(case: str, tmp_path: Path) -> None:
    rank = tmp_path / "r.json"
    rank.write_text(json.dumps(RANK))
    cl.run(["rank", case, str(rank)])
    cl.run(
        [
            "add-test",
            case,
            "--test",
            "t",
            "--result",
            "r",
            "--supports",
            "fuel supply",
            "--refutes",
            "FRP",
        ]
    )
    t = cl.run(["show", case, "--json"])["tests"][0]
    assert t["supports"] == ["Fuel supply restriction"]
    assert t["refutes"] == ["FRP sensor circuit"]
    with pytest.raises(cl.CaseError, match="doesn't match"):
        cl.run(["add-test", case, "--test", "t", "--result", "r", "--supports", "turbo"])
