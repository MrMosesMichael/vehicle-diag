"""Fixtures for the MCP server tests. Everything runs against the simulator; no network."""

from __future__ import annotations

import copy
import socket
from collections.abc import Callable
from typing import Any

import pytest

from vfd_mcp.obdlink import ObdLink
from vfd_mcp.server import Session
from vfd_mcp.sim import SimulatedElm327, load_scenario


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def guard(*_a: object, **_k: object) -> None:
        raise AssertionError("network access attempted in a test")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "create_connection", guard)


class SimRig:
    """A session over a simulator, keeping a handle on the simulator to inspect traffic."""

    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = scenario
        self.sim: SimulatedElm327 | None = None

        def make() -> ObdLink:
            self.sim = SimulatedElm327(copy.deepcopy(self.scenario))
            return ObdLink(self.sim)

        self.session = Session(make, f"simulator:{scenario['name']}")


@pytest.fixture
def rig() -> Callable[..., SimRig]:
    def make(name: str, **overrides: Any) -> SimRig:
        sc = load_scenario(name)
        for k, v in overrides.items():
            sc["responses"][k] = v
        return SimRig(sc)

    return make
