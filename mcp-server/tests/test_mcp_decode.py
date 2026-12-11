from __future__ import annotations

import pytest

from vfd_mcp.obdlink import ObdLink
from vfd_mcp.service import (
    DiagnosticService,
    bitmap_pids,
    decode_pid,
    decode_status,
    dtc_from_bytes,
    mode6_can_records,
)
from vfd_mcp.sim import SimulatedElm327, can_frames, j1850_crc, load_scenario


def svc(name: str) -> DiagnosticService:
    link = ObdLink(SimulatedElm327(load_scenario(name)))
    link.open()
    return DiagnosticService(link, f"simulator:{name}")


def test_dtc_bytes() -> None:
    assert dtc_from_bytes(0x01, 0x71) == "P0171"
    assert dtc_from_bytes(0xC1, 0x01) == "U0101"
    assert dtc_from_bytes(0x41, 0x23) == "C0123"
    assert dtc_from_bytes(0x9A, 0x00) == "B1A00"


def test_bitmap() -> None:
    assert bitmap_pids(0, [0x80, 0, 0, 0x01]) == [0x01, 0x20]


def test_status_diesel_vs_spark() -> None:
    d = decode_status([0x81, 0x0F, 0x65, 0x00])
    assert d["mil_on"] and d["dtc_count"] == 1 and d["ignition"] == "compression"
    s = decode_status([0x00, 0x07, 0x65, 0x01])
    assert s["ignition"] == "spark" and s["monitors"]["catalyst"] == "incomplete"
    assert s["monitors"]["evap"] == "complete"
    assert s["monitors"]["heated_catalyst"] == "not supported"


def test_pid_decode_keeps_raw() -> None:
    assert decode_pid(0x0C, [0x0B, 0xA0]) == {
        "pid": "0C",
        "name": "ENGINE_SPEED",
        "raw": "0b a0",
        "value": 744.0,
        "unit": "rpm",
    }
    unknown = decode_pid(0xA6, [1, 2, 3, 4])
    assert unknown["raw"] == "01 02 03 04"


def test_mode6_signed_and_fail() -> None:
    recs = mode6_can_records(0x01, [0x85, 0x81, 0xFF, 0xF0, 0xFF, 0xE0, 0x00, 0x10])
    assert recs[0]["value_raw"] == -16 and recs[0]["min_raw"] == -32
    assert recs[0]["result"] == "pass"


def test_j1850_crc_check_value() -> None:
    # Standard catalogue check value for CRC-8/SAE-J1850 over ASCII "123456789".
    assert j1850_crc(list(b"123456789")) == 0x4B


def test_can_multiframe_roundtrip() -> None:
    msg = list(range(0x49, 0x49 + 20))
    lines = can_frames("7E8", msg)
    assert lines[0].startswith("7E8 10 14") and lines[1].startswith("7E8 21")


@pytest.mark.parametrize(
    ("name", "codes"),
    [
        (
            "sequoia_can_lean",
            {("P0171", "confirmed"), ("P0174", "confirmed"), ("P0300", "pending")},
        ),
        ("silverado_j1850_p0087", {("P0087", "confirmed")}),
        ("atlas_can_low_voltage", {("P0562", "confirmed"), ("U0101", "confirmed")}),
    ],
)
def test_read_dtcs_scenarios(name: str, codes: set[tuple[str, str]]) -> None:
    out = svc(name).read_dtcs()
    assert out["schema"] == "vfd.scan/1"
    assert {(f["code"], f["status"][0]) for f in out["faults"]} == codes
    assert any("SIMULATOR" in w for w in out["warnings"])


def test_vin_multiframe() -> None:
    assert svc("sequoia_can_lean").vin() == "5TDXX00X08S000001"
    assert svc("silverado_j1850_p0087").vin() is None


def test_freeze_frame_and_mode6() -> None:
    s = svc("sequoia_can_lean")
    ff = s.freeze_frame()["frames"]["7E8"]
    assert ff["trigger_dtc"] == "P0171"
    assert {p["name"] for p in ff["pids"]} >= {"LONG_FUEL_TRIM_BANK_1", "ENGINE_SPEED"}
    m6 = s.mode6()
    assert m6["failed"] == ["7E8 MID 01 TID 05"]
    j = svc("silverado_j1850_p0087").mode6()
    assert j["format"] == "non-CAN" and j["raw"]["10"]


def test_read_pids_by_name_and_hex() -> None:
    s = svc("atlas_can_low_voltage")
    out = s.read_pids(["VEHICLE_VOLTAGE", "0C", "FUEL_RAIL_GAUGE_PRESSURE"])
    pids = {p["name"]: p for p in out["values"]["7E8"]["pids"]}
    assert pids["VEHICLE_VOLTAGE"]["value"] == pytest.approx(11.9, abs=0.01)
    assert out["not_supported"] == ["23 FUEL_RAIL_GAUGE_PRESSURE"]
    with pytest.raises(ValueError):
        s.read_pids(["NOT_A_PID"])
    with pytest.raises(ValueError):
        s.read_pids(["20"])  # bitmap PID, not data
