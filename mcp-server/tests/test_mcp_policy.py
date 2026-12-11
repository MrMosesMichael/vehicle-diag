from __future__ import annotations

import pytest

from vfd_mcp.obdlink import ObdLink
from vfd_mcp.policy import GuardedTransport, ReadOnlyViolation, classify
from vfd_mcp.sim import SimulatedElm327, load_scenario


@pytest.mark.parametrize(
    "q",
    [
        b"03\r",
        b"07\r",
        b"0A\r",
        b"01 0C\r",
        b"02 0C00\r",
        b"06 01\r",
        b"09 02\r",
        b"AT Z\r",
        b"AT SP 0\r",
        b"AT DPN\r",
        b"AT RV\r",
    ],
)
def test_allowed(q: bytes) -> None:
    classify(q)


@pytest.mark.parametrize(
    "q",
    [
        b"04\r",  # clear: allowed only when armed (checked by GuardedTransport, see below)
    ],
)
def test_clear_is_obd(q: bytes) -> None:
    assert classify(q) == ("obd", 4)


@pytest.mark.parametrize(
    "q",
    [
        b"08 01\r",  # on-board actuator test
        b"10 03\r",  # UDS diagnostic session control
        b"27 01\r",  # security access
        b"2E F1 90 00\r",  # write data by identifier
        b"31 01 FF 00\r",  # routine control
        b"34 00 44\r",  # request download
        b"3B 90 01\r",  # KWP write data by local id
        b"AT SH 7E0\r",  # custom header = physical addressing
        b"AT CRA 7E8\r",
        b"AT CV 1250\r",  # rewrites adapter calibration
        b"AT PP 0C SV 23\r",  # programmable parameters
        b"AT MA\r",
        b"STPX H:7E0\r",  # STN extension
        b"0\r",  # odd length
    ],
)
def test_refused(q: bytes) -> None:
    sim = SimulatedElm327(load_scenario("atlas_can_low_voltage"))
    sim.connect()
    g = GuardedTransport(sim)
    with pytest.raises(ReadOnlyViolation):
        g.write_bytes(q)
    assert sim.log == []  # nothing reached the adapter


def test_clear_needs_arming_and_is_one_shot() -> None:
    sim = SimulatedElm327(load_scenario("atlas_can_low_voltage"))
    sim.connect()
    g = GuardedTransport(sim)
    with pytest.raises(ReadOnlyViolation):
        g.write_bytes(b"04\r")
    with g.armed_for_clear():
        g.write_bytes(b"04\r")
        with pytest.raises(ReadOnlyViolation):
            g.write_bytes(b"04\r")
    with pytest.raises(ReadOnlyViolation):
        g.write_bytes(b"04\r")
    assert sim.log.count("04") == 1


def test_link_request_cannot_clear() -> None:
    link = ObdLink(SimulatedElm327(load_scenario("atlas_can_low_voltage")))
    link.open()
    with pytest.raises(ReadOnlyViolation):
        link.request(0x04)
    assert not link.guard.inner.cleared


@pytest.mark.parametrize("service", [0x08, 0x10, 0x27, 0x2E, 0x31, 0x3B])
def test_link_refuses_non_read_services(service: int) -> None:
    link = ObdLink(SimulatedElm327(load_scenario("atlas_can_low_voltage")))
    link.open()
    before = list(link.guard.sent)
    with pytest.raises(ReadOnlyViolation):
        link.request(service, "01")
    assert link.guard.sent == before
