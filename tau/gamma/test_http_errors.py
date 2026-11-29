"""API v1: понятные ошибки на плохой ввод и недоступные ресурсы (долг 6)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from axislar_core.contracts import Entity, EntityId

from nu.gamma.public import HttpResolver
from nu.gamma.public.http_api import HttpApi
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


@pytest.fixture
def api(tmp_path: Path) -> HttpApi:
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    target = HttpResolver().make_http_api(product)
    assert asyncio.run(product.core.storage.upsert(Entity(id=EntityId("e1"), kind="note"))) == []
    return target


def call(api: HttpApi, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
    raw = json.dumps(body).encode() if body is not None else None
    result = asyncio.run(api.handle(method, path, raw))
    assert isinstance(result[1], dict), "эти маршруты отвечают JSON"
    return result[0], result[1]


def test_objects_filters_and_pagination(api: HttpApi) -> None:
    status, payload = call(api, "GET", "/api/v1/objects?filter=broken")
    assert status == 400 and payload["error"]["code"] == "invalid_filter"

    status, payload = call(api, "GET", "/api/v1/objects?limit=0")
    assert status == 400 and payload["error"]["code"] == "invalid_pagination"

    status, payload = call(api, "GET", "/api/v1/objects?filter=nope:exists")
    assert status == 400 and payload["error"]["code"] == "unknown_axis"


def test_create_and_put_validate_bodies(api: HttpApi) -> None:
    status, payload = call(api, "POST", "/api/v1/objects", None)
    assert status == 400 and payload["error"]["code"] == "invalid_body"

    status, payload = call(api, "POST", "/api/v1/objects", {"kind": 5})
    assert status == 400 and payload["error"]["code"] == "invalid_entity"

    status, payload = call(api, "PUT", "/api/v1/objects/e1", {"kind": 5})
    assert status == 400 and payload["error"]["code"] == "invalid_entity"


def test_patch_validates_ops_and_targets(api: HttpApi) -> None:
    status, payload = call(api, "POST", "/api/v1/patch", {})
    assert status == 400 and payload["error"]["code"] == "invalid_ops"

    ops = [{"axis": "theme", "mode": "set", "values": ["noir"]}]
    status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops})
    assert status == 400 and payload["error"]["code"] == "invalid_target"

    status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops, "ids": [], "filter": []})
    assert status == 400 and "either ids or filter" in payload["error"]["message"]

    status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops, "ids": []})
    assert status == 400 and payload["error"]["code"] == "invalid_target"

    status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops, "filter": "x"})
    assert status == 400 and payload["error"]["code"] == "invalid_target"

    status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops, "filter": ["nope:eq=x"]})
    assert status == 400 and payload["error"]["code"] == "invalid_target"

    status, payload = call(
        api, "POST", "/api/v1/patch", {"ops": ops, "ids": ["e1"], "expected_revs": "x"}
    )
    assert status == 400 and payload["error"]["code"] == "invalid_expected_revs"

    status, payload = call(
        api, "POST", "/api/v1/patch", {"ops": ops, "ids": ["e1"], "expected_revs": {"e1": "x"}}
    )
    assert status == 400 and payload["error"]["code"] == "invalid_expected_revs"


def test_patch_rejects_bad_ops(api: HttpApi) -> None:
    for ops in ([], ["x"], [{"axis": "", "mode": "set", "values": []}]):
        status, payload = call(api, "POST", "/api/v1/patch", {"ops": ops, "ids": ["e1"]})
        assert status == 400 and payload["error"]["code"] == "invalid_ops"


def test_sync_rejects_bad_sources(api: HttpApi) -> None:
    status, payload = call(api, "POST", "/api/v1/sync", {})
    assert status == 400 and payload["error"]["code"] == "invalid_source"

    status, payload = call(api, "POST", "/api/v1/sync", {"source": "missing"})
    assert status == 404 and payload["error"]["code"] == "unknown_plugin"

    status, payload = call(api, "POST", "/api/v1/sync", {"source": "json"})
    assert status == 400 and payload["error"]["code"] == "invalid_source"


def test_setup_rejects_bad_templates(api: HttpApi) -> None:
    status, payload = call(api, "POST", "/api/v1/setup/preview", {})
    assert status == 400 and payload["error"]["code"] == "invalid_template"

    status, payload = call(api, "POST", "/api/v1/setup/preview", {"template": "nope"})
    assert status == 400 and payload["error"]["code"] == "unknown_template"

    status, payload = call(api, "POST", "/api/v1/setup/apply", {"template": "nope"})
    assert status == 400 and payload["error"]["code"] == "unknown_template"


def test_jobs_and_undo_report_missing_state(api: HttpApi) -> None:
    status, payload = call(api, "GET", "/api/v1/jobs/nope")
    assert status == 404 and payload["error"]["code"] == "job_not_found"

    status, payload = call(api, "POST", "/api/v1/jobs/nope/cancel")
    assert status == 404 and payload["error"]["code"] == "job_not_found"

    status, payload = call(api, "POST", "/api/v1/undo")
    assert status == 404 and payload["error"]["code"] == "journal_empty"


def test_graph_requires_ids(api: HttpApi) -> None:
    status, payload = call(api, "GET", "/api/v1/graph")
    assert status == 400 and payload["error"]["code"] == "invalid_ids"


def test_analyze_invalid_result_is_422(api: HttpApi, monkeypatch: pytest.MonkeyPatch) -> None:
    class BadAnalyzer:
        version = "1"

        def describe(self) -> str:
            return "bad"

        def accepts(self, media_type: str) -> bool:
            return True

        def analyze(self, data: bytes, media_type: str) -> tuple[str, bytes, str]:
            del data, media_type
            return "", b"", ""

    from axislar_core.contracts import ArtifactRef, EntityId, make_artifact

    artifact = make_artifact(b"text", "text/plain")
    assert asyncio.run(api.product.core.put_artifact(artifact)) == []
    entity = Entity(
        id=EntityId("e1"),
        kind="note",
        artifacts={
            "body": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
    )
    assert asyncio.run(api.product.core.upsert(entity)) == []

    monkeypatch.setattr(api.product.registry, "create", lambda name, options: BadAnalyzer())
    status, payload = call(
        api, "POST", "/api/v1/objects/e1/analyze", {"analyzer": "bad", "input_role": "body"}
    )
    assert status == 422 and payload["error"]["code"] == "analyze_failed"


def test_external_ui_asset_is_served_only_from_build_root(tmp_path: Path) -> None:
    root = tmp_path / "ui"
    root.mkdir()
    (root / "index.html").write_text("ui", encoding="utf-8")
    (root / "app.js").write_text("x", encoding="utf-8")

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    target = HttpResolver().make_http_api(product, ui_dir=root)
    assert target.static_asset("/") is not None
    assert target.static_asset("/app.js") is not None
    assert target.static_asset("/../secret") is None
    assert target.static_asset("/nope.bin") is None
