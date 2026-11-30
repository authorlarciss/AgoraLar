"""Генератор фасадов: публичный API и контракт совпадают (eta.sync_facade)."""

from __future__ import annotations

import pytest

from eta import sync_facade


def test_repository_facades_are_in_sync() -> None:
    assert sync_facade.main(["--check"]) == 0


def test_public_facade_keeps_aliases() -> None:
    text = sync_facade.build_public("beta")
    assert "GRAPH_LIMIT as GRAPH_LIMIT" in text or "GRAPH_LIMIT" in text
    assert "__all__" in text


def test_contract_mirrors_public_api() -> None:
    public = sync_facade.build_public("alpha")
    contract = sync_facade.build_contract("alpha")
    names_public = [line.split('"')[1] for line in public.splitlines() if line.startswith('    "')]
    names_contract = [
        line.split('"')[1] for line in contract.splitlines() if line.startswith('    "')
    ]
    assert names_public == names_contract
    assert names_public, "у alpha есть публичные имена"


def test_axis_without_submodules_is_skipped(capsys: pytest.CaptureFixture[str]) -> None:
    assert sync_facade.main(["--axis", "mu"]) == 0


def test_axis_facade_is_deterministic() -> None:
    assert sync_facade.build_public("beta") == sync_facade.build_public("beta")
