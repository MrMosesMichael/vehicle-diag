from __future__ import annotations

from helpers import FIXTURES, load

ps = load("parse_scan")
SCANS = FIXTURES / "scans"


def parse(name: str, fmt: str = "auto") -> dict:
    return ps.parse((SCANS / name).read_text(), fmt)


def by_code(out: dict) -> dict[str, list[dict]]:
    d: dict[str, list[dict]] = {}
    for f in out["faults"]:
        d.setdefault(f["code"], []).append(f)
    return d


def test_detect() -> None:
    assert ps.detect((SCANS / "atlas_vcds_autoscan.txt").read_text()) == "vcds"
    assert ps.detect((SCANS / "atlas_obdeleven.txt").read_text()) == "obdeleven"
    assert ps.detect((SCANS / "sequoia_python_obd.json").read_text()) == "python-obd"
    assert ps.detect((SCANS / "sequoia_python_obd_repr.txt").read_text()) == "python-obd"
    assert ps.detect((SCANS / "silverado_plain.txt").read_text()) == "plain"


def test_vcds_autoscan() -> None:
    out = parse("atlas_vcds_autoscan.txt")
    assert out["schema"] == "vfd.scan/1"
    assert out["source"]["tool"] == "VCDS Release 25.3.0 (x64)"
    assert out["vehicle"]["vin"] == "1V2XX2CA0JC000001"
    assert out["vehicle"]["odometer"] == {"value": 96540, "unit": "km"}
    assert out["timestamp"] == "2026-12-03T08:14:52"
    mods = {m["address"]: m for m in out["modules"]}
    assert mods["5F"]["status"] == "unreachable"
    assert mods["08"]["status"] == "ok"
    assert sum(m["fault_count"] for m in out["modules"]) == len(out["faults"]) == 6

    codes = by_code(out)
    p0562 = codes["P0562"][0]
    assert p0562["module"] == "01 Engine (J623-CDVC)"
    assert p0562["manufacturer_code"] == "0B9A"
    assert p0562["failure_type"] == "Too Low"
    assert p0562["failure_type_byte"] == "00"
    assert {"intermittent", "confirmed", "tested_since_clear"} <= set(p0562["status"])
    assert "active" not in p0562["status"]
    assert p0562["odometer"] == {"value": 96512, "unit": "km"}
    assert p0562["timestamp"] == "2026-12-01T07:02:11"
    assert p0562["freeze_frame"]["Voltage terminal 30"] == "10.8 V"
    assert p0562["uds_status"]["confirmed"] and not p0562["uds_status"]["test_failed"]

    p2c80 = codes["P2C80"][0]
    assert "confirmed" not in p2c80["status"]  # "Not Confirmed" must not count as confirmed
    assert "pending" in p2c80["status"]  # from status byte 00000100

    assert codes["U1300"][0]["failure_type"] is None  # "-" means none
    assert "active" in codes["U1300"][0]["status"]
    # SAE code used as the fault header line (modules 17, 19)
    assert codes["U0101"][0]["module"].startswith("17 ")
    assert {f["module"][:2] for f in codes["U3003"]} == {"03", "19"}


def test_uds_status_bits() -> None:
    flags = ps.decode_uds_status("10001001")
    assert flags["test_failed"] and flags["confirmed"] and flags["warning_indicator_requested"]
    assert not flags["pending"]
    assert ps.decode_uds_status("0x2F")["test_failed_since_last_clear"]
    assert ps.decode_uds_status("garbage") is None


def test_status_words() -> None:
    assert ps.normalize_status("Intermittent - Not Confirmed - Not Tested Since Memory Clear") == [
        "not_tested_since_clear",
        "intermittent",
    ]
    assert "permanent" in ps.normalize_status("Permanent")


def test_obdeleven_provisional() -> None:
    out = parse("atlas_obdeleven.txt")
    assert out["warnings"] and "provisional" in out["warnings"][0]
    assert out["vehicle"]["description"] == "Volkswagen Atlas 2018 2.0 TSI"
    mods = {m["address"]: m for m in out["modules"]}
    assert mods["5F"]["status"] == "unreachable"
    assert mods["08"]["status"] == "ok"
    p = by_code(out)["P0562"][0]
    assert p["module"] == "01 Engine"
    assert (p["description"], p["failure_type"]) == ("System voltage", "Too low")
    assert set(p["status"]) == {"intermittent", "confirmed"}
    assert p["freeze_frame"]["Voltage terminal 30"] == "10.8 V"
    assert p["odometer"] == {"value": 96512, "unit": "km"}


def test_python_obd_json() -> None:
    out = parse("sequoia_python_obd.json")
    codes = by_code(out)
    assert codes["P0171"][0]["status"] == ["confirmed", "mil_on"]
    assert codes["P0300"][0]["status"] == ["pending"]
    assert codes["P0171"][0]["freeze_frame"]["LONG_FUEL_TRIM_1"] == "24.2 percent"
    assert out["source"]["tool"] == "python-OBD (ISO 15765-4 (CAN 11/500))"


def test_python_obd_repr() -> None:
    out = parse("sequoia_python_obd_repr.txt")
    assert [f["code"] for f in out["faults"]] == ["P0171", "P0174"]


def test_plain_list() -> None:
    out = parse("silverado_plain.txt")
    rows = [(f["module"], f["code"], f["status"]) for f in out["faults"]]
    assert rows == [
        ("ECM", "P0087", ["active"]),
        ("ECM", "P0191", ["history"]),
        ("TCM", "U0100", ["history"]),
    ]


def test_plain_inline_and_missing_status() -> None:
    out = ps.parse("BCM: B1000 00, U0140 pending\nP0300", "plain")
    assert [(f["module"], f["code"]) for f in out["faults"]] == [
        ("BCM", "B1000"),
        ("BCM", "U0140"),
        (None, "P0300"),
    ]
    assert out["faults"][0]["failure_type_byte"] == "00"
    assert out["faults"][1]["status"] == ["pending"]
    assert any("no status" in w for w in out["warnings"])


def test_cli_stdin(monkeypatch, capsys) -> None:
    import io
    import json

    monkeypatch.setattr("sys.stdin", io.StringIO("P0420 pending"))
    assert ps.main(["-"]) == 0
    assert json.loads(capsys.readouterr().out)["faults"][0]["status"] == ["pending"]


def test_carscanner_real_silverado() -> None:
    text = (FIXTURES / "scans/real/silverado_carscanner_2026-12-10.txt").read_text()
    assert ps.detect(text) == "carscanner"
    out = ps.parse(text)
    assert out["vehicle"]["vin"] == "1GCHK23D36F******"
    assert out["timestamp"] == "2026-12-10T11:39:11"
    mods = {m["name"]: m for m in out["modules"]}
    assert set(mods) == {"OBD-II", "Engine control unit", "Transmission control unit #2"}
    assert mods["Transmission control unit #2"]["status"] == "ok"
    assert mods["Engine control unit"]["fault_count"] == 4
    generic = {f["code"]: f for f in out["faults"] if f["module"] == "OBD-II"}
    assert {c for c, f in generic.items() if f["status"] == ["confirmed"]} == {
        "U0106",
        "P2563",
        "P003A",
    }
    assert generic["P0522"]["status"] == ["failure_record"]
    assert generic["P0522"]["failure_type_byte"] == "02"
    assert generic["U0106"]["manufacturer_code"] == "0xC106"
    assert generic["P2563"]["description"].startswith("Turbocharger (TC) boost control position")
    joined = " ".join(out["warnings"])
    assert "same code listed in more than one section" in joined
    assert "Unverified" in joined
