"""HTTP-реестр проектов: shell добавляет, переключает и чинит проекты."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from nu.gamma.public import HttpResolver
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    return HttpResolver().make_http_api(product)


def call(
    target: Any, method: str, path: str, payload: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload).encode() if payload is not None else None
    result = asyncio.run(target.handle(method, path, body))
    assert isinstance(result[1], dict)
    return result[0], result[1]


def folder(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    target.mkdir()
    (target / "note.md").write_text("x", encoding="utf-8")
    return target


def test_projects_lifecycle(api: Any, tmp_path: Path) -> None:
    notes = folder(tmp_path, "notes")
    status, created = call(api, "POST", "/api/v1/projects", {"path": str(notes)})
    assert status == 201 and created["exists"] is True
    assert created["data_dir"].startswith(str(tmp_path / "data"))
    assert sorted(item.name for item in notes.iterdir()) == ["note.md"]

    status, listing = call(api, "GET", "/api/v1/projects")
    assert status == 200 and [item["id"] for item in listing["projects"]] == [created["id"]]

    status, found = call(api, "GET", f"/api/v1/projects/{created['id']}")
    assert status == 200 and found["path"] == str(notes.resolve())

    status, touched = call(api, "POST", f"/api/v1/projects/{created['id']}/touch")
    assert status == 200 and touched["last_opened"] is not None

    moved = tmp_path / "moved"
    notes.rename(moved)
    status, relinked = call(
        api, "POST", f"/api/v1/projects/{created['id']}/relink", {"path": str(moved)}
    )
    assert status == 200 and relinked["path"] == str(moved.resolve())

    status, removed = call(api, "DELETE", f"/api/v1/projects/{created['id']}")
    assert status == 200 and removed["data_deleted"] is False
    assert call(api, "GET", "/api/v1/projects")[1]["projects"] == []


def test_projects_validation(api: Any, tmp_path: Path) -> None:
    status, payload = call(api, "POST", "/api/v1/projects", {})
    assert status == 400 and payload["error"]["code"] == "invalid_path"

    status, payload = call(api, "POST", "/api/v1/projects", {"path": "/nope/never"})
    assert status == 422 and payload["error"]["code"] == "invalid_project"

    status, payload = call(api, "GET", "/api/v1/projects/nope")
    assert status == 404 and payload["error"]["code"] == "not_found"

    notes = folder(tmp_path, "notes")
    status, created = call(api, "POST", "/api/v1/projects", {"path": str(notes)})
    assert status == 201
    status, payload = call(api, "POST", f"/api/v1/projects/{created['id']}/relink", {})
    assert status == 400 and payload["error"]["code"] == "invalid_path"
    status, payload = call(api, "DELETE", "/api/v1/projects/nope")
    assert status == 404 and payload["error"]["code"] == "not_found"
