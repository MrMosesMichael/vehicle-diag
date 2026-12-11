"""Shared fixtures for the skill-script tests."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tests never touch the network, and never write to the real cache."""

    def guard(*_a: object, **_k: object) -> None:
        raise AssertionError("network access attempted in a test")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setenv("VFD_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VFD_CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setenv("VFD_MANUALS_CONFIG", str(tmp_path / "manuals.json"))
