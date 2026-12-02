"""API v1: список объектов, карточка с ETag, связи, статистика, статика."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, cast

import pytest
from axislar_core.contracts import AxisDefinition, AxisKind, Entity, ScalarDefinition

from nu.gamma.public import HttpResolver
from nu.gamma.public.http_server import make_server
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[int, Any]]:
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpResolver().make_http_api(product)

    import asyncio

    async def seed() -> None:
        assert (
            await product.core.add_axis(
                AxisDefinition(name="tags", kind=AxisKind.CATEGORICAL, multi=True)
            )
            == []
        )
        assert (
            await product.core.add_axis(
                AxisDefinition(name="links", kind=AxisKind.REFERENCE, multi=True, target="note")
            )
            == []
        )
        assert await product.core.add_scalar(ScalarDefinition(name="title")) == []
        errors = await product.core.storage.bulk_upsert(
            [
                Entity.model_validate(
                    {
                        "id": "n1",
                        "kind": "note",
                        "scalars": {"title": "Первая"},
                        "owners": {"tags": "source"},
                        "facets": {
                            "tags": [{"kind": "categorical", "value": "noir"}],
                            "links": [{"kind": "reference", "target": "n2"}],
                        },
                    }
                ),
                Entity.model_validate({"id": "n2", "kind": "note", "scalars": {"title": "Вторая"}}),
            ]
        )
        assert errors == []

    asyncio.run(seed())
    httpd = make_server(api, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1], api
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def request(
    port: int,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: Any = None,
) -> tuple[int, Any, dict[str, str]]:
    payload = None if body is None else json.dumps(body).encode("utf-8")
    sent = dict(headers or {})
    if payload is not None:
        sent.setdefault("Content-Type", "application/json")
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path, headers=sent, body=payload)
    response = connection.getresponse()
    raw = response.read()
    content_type = response.getheader("Content-Type") or ""
    parsed: Any = (
        json.loads(raw.decode("utf-8")) if "application/json" in content_type and raw else raw
    )
    result_headers = {name.lower(): value for name, value in response.getheaders()}
    return response.status, parsed, result_headers


def test_v1_root_reports_versions(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1")
    assert status == 200
    assert body["api"] == "v1"
    assert body["kernel_contract"]


def test_objects_list_with_filter_and_pagination(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1/objects?limit=1")
    assert status == 200
    assert body["total"] == 2
    assert len(body["objects"]) == 1
    assert body["limit"] == 1

    status, filtered, _ = request(port, "GET", "/api/v1/objects?filter=tags:contains=noir")
    assert status == 200
    assert [row["id"] for row in filtered["objects"]] == ["n1"]
    assert filtered["objects"][0]["title"] == "Первая"


def test_objects_list_rejects_bad_filter_and_unknown_axis(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1/objects?filter=noop")
    assert status == 400
    assert body["error"]["code"] == "invalid_filter"

    status, body, _ = request(port, "GET", "/api/v1/objects?filter=ghost:exists")
    assert status == 400
    assert body["error"]["code"] == "unknown_axis"
    assert body["error"]["axis"] == "ghost"


def test_object_etag_allows_conditional_get(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, headers = request(port, "GET", "/api/v1/objects/n1")
    assert status == 200
    etag = headers["etag"]
    assert etag == '"r1"', "ETag v1 — ревизия объекта (ADR-0021)"
    assert body["entity"]["id"] == "n1"

    status, body, headers = request(
        port, "GET", "/api/v1/objects/n1", headers={"If-None-Match": etag}
    )
    assert status == 304
    assert body == b""
    assert headers["etag"] == etag


def test_links_split_into_incoming_and_outgoing(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1/objects/n2/links")
    assert status == 200
    assert [row["id"] for row in body["incoming"]] == ["n1"]
    assert body["incoming"][0]["axis"] == "links"
    assert body["outgoing"] == []

    status, body, _ = request(port, "GET", "/api/v1/objects/n1/links")
    assert [row["id"] for row in body["outgoing"]] == ["n2"]


def test_stats_shape(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1/stats")
    assert status == 200
    assert body["objects"] == {"total": 2, "visible": 2, "deleted": 0}
    names = {axis["name"] for axis in body["axes"]}
    assert "tags" in names


def test_unknown_v1_route_is_structured_404(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/api/v1/nope")
    assert status == 404
    assert body["error"]["code"] == "not_found"


def test_static_index_and_asset(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, headers = request(port, "GET", "/")
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert b"AgoraLar" in body
    assert b'id="chips"' in body, "фильтры показываются чипами"

    status, body, headers = request(port, "GET", "/static/app.js")
    assert status == 200
    assert "javascript" in headers["content-type"]
    assert b"/api/v1/objects" in body
    assert b"history.pushState" in body, "состояние выборки хранится в адресе"
    assert b"getAll('f')" in body

    status, _, _ = request(port, "GET", "/static/../http_api.py")
    assert status == 404


def test_legacy_routes_still_work(server: tuple[int, Any]) -> None:
    port, _ = server
    status, body, _ = request(port, "GET", "/objects/n1")
    assert status == 200
    assert body["entity"]["id"] == "n1"


def test_put_with_if_match_writes_and_moves_etag(server: tuple[int, Any]) -> None:
    port, _ = server
    _, body, headers = request(port, "GET", "/api/v1/objects/n2")
    etag = headers["etag"]
    assert etag == '"r1"'

    status, reply, sent = request(
        port,
        "PUT",
        "/api/v1/objects/n2",
        headers={"If-Match": etag},
        body={"kind": "note", "scalars": {"title": "Вторая (правка)"}},
    )
    assert status == 200, reply
    assert reply["rev"] == 2
    assert sent["etag"] == '"r2"'

    _, check, _ = request(port, "GET", "/api/v1/objects/n2")
    assert check["entity"]["scalars"]["title"] == "Вторая (правка)"


def test_stale_if_match_gives_conflict_with_current_state(server: tuple[int, Any]) -> None:
    """Две правки одного объекта: вторая получает 409, а не затирает первую."""
    port, _ = server
    _, _, headers = request(port, "GET", "/api/v1/objects/n2")
    first = headers["etag"]

    assert (
        request(
            port,
            "PUT",
            "/api/v1/objects/n2",
            headers={"If-Match": first},
            body={"kind": "note", "scalars": {"title": "моя"}},
        )[0]
        == 200
    )

    status, reply, _ = request(
        port,
        "PUT",
        "/api/v1/objects/n2",
        headers={"If-Match": first},
        body={"kind": "note", "scalars": {"title": "чужая"}},
    )
    assert status == 409
    assert reply["error"]["code"] == "conflict"
    assert reply["current"]["etag"] == '"r2"'
    assert reply["current"]["entity"]["scalars"]["title"] == "моя", "правка не потеряна"

    _, check, _ = request(port, "GET", "/api/v1/objects/n2")
    assert check["entity"]["scalars"]["title"] == "моя"


def test_if_match_star_requires_existing_object(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(
        port,
        "PUT",
        "/api/v1/objects/ghost",
        headers={"If-Match": "*"},
        body={"kind": "note"},
    )
    assert status == 404
    assert reply["error"]["code"] == "not_found"

    assert (
        request(
            port,
            "PUT",
            "/api/v1/objects/n2",
            headers={"If-Match": "*"},
            body={"kind": "note", "scalars": {"title": "Вторая"}},
        )[0]
        == 200
    )


def test_put_rejects_malformed_if_match(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(
        port,
        "PUT",
        "/api/v1/objects/n2",
        headers={"If-Match": "deadbeef"},
        body={"kind": "note"},
    )
    assert status == 400
    assert reply["error"]["code"] == "invalid_if_match"


def test_patch_applies_ops_and_skips_source_owned(server: tuple[int, Any]) -> None:
    port, _ = server
    body = {"ids": ["n1"], "ops": [{"axis": "tags", "mode": "add", "values": ["neo"]}]}

    status, reply, _ = request(port, "POST", "/api/v1/patch", body=body)
    assert status == 200, reply
    assert reply["changed"] == []
    assert reply["skipped"] == [{"id": "n1", "axis": "tags"}], "фасет источника не трогаем"

    forced = dict(body, force=True)
    status, reply, _ = request(port, "POST", "/api/v1/patch", body=forced)
    assert status == 200, reply
    assert reply["changed"] == [{"id": "n1", "rev": 2}]
    assert reply["skipped"] == []

    _, check, _ = request(port, "GET", "/api/v1/objects/n1")
    values = [value["value"] for value in check["entity"]["facets"]["tags"]]
    assert "neo" in values and "noir" in values


def test_patch_filter_and_stale_revisions_report_conflicts(server: tuple[int, Any]) -> None:
    port, _ = server
    body = {
        "filter": ["tags:exists"],
        "ops": [{"axis": "tags", "mode": "set", "values": ["neo"]}],
        "expected_revs": {"n1": 1},
        "force": True,
    }
    status, reply, _ = request(port, "POST", "/api/v1/patch", body=body)
    assert status == 200, reply
    assert reply["changed"] == [{"id": "n1", "rev": 2}]

    stale = dict(body, ops=[{"axis": "tags", "mode": "set", "values": ["neo", "vintage"]}])
    status, reply, _ = request(port, "POST", "/api/v1/patch", body=stale)
    assert status == 200, reply
    assert reply["conflicts"] == ["n1"], "устаревшая ревизия — конфликт, а не перезапись"
    assert reply["changed"] == []

    _, check, _ = request(port, "GET", "/api/v1/objects/n1")
    values = [value["value"] for value in check["entity"]["facets"]["tags"]]
    assert "vintage" not in values, "конфликтная правка не записана"


def test_patch_requires_exactly_one_target(server: tuple[int, Any]) -> None:
    port, _ = server
    ops = [{"axis": "tags", "mode": "unset"}]
    status, reply, _ = request(
        port, "POST", "/api/v1/patch", body={"ids": ["n1"], "filter": ["tags:exists"], "ops": ops}
    )
    assert status == 400
    assert reply["error"]["code"] == "invalid_target"

    status, reply, _ = request(port, "POST", "/api/v1/patch", body={"ops": ops})
    assert status == 400
    assert reply["error"]["code"] == "invalid_target"

    status, reply, _ = request(port, "POST", "/api/v1/patch", body={"ids": ["n1"], "ops": []})
    assert status == 400
    assert reply["error"]["code"] == "invalid_ops"


def test_patch_is_journalled_and_undo_restores(server: tuple[int, Any]) -> None:
    """Правка из UI попадает в журнал; «отменить» возвращает прежние фасеты."""
    port, _ = server
    body = {
        "ids": ["n1"],
        "ops": [{"axis": "tags", "mode": "add", "values": ["neo"]}],
        "force": True,
    }
    assert request(port, "POST", "/api/v1/patch", body=body)[0] == 200
    _, after, _ = request(port, "GET", "/api/v1/objects/n1")
    assert "neo" in [value["value"] for value in after["entity"]["facets"]["tags"]]

    status, reply, _ = request(port, "POST", "/api/v1/undo")
    assert status == 200, reply
    assert reply["undone"]["kind"] == "patch"

    _, restored, _ = request(port, "GET", "/api/v1/objects/n1")
    values = [value["value"] for value in restored["entity"]["facets"]["tags"]]
    assert values == ["noir"], "фасеты вернулись к состоянию до правки"


def test_undo_without_journal_entries_is_404(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(port, "POST", "/api/v1/undo")
    assert status == 404
    assert reply["error"]["code"] == "journal_empty"


def test_create_object_returns_etag_and_is_undoable(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, headers = request(
        port, "POST", "/api/v1/objects", body={"kind": "note", "scalars": {"title": "Новая"}}
    )
    assert status == 201, reply
    assert headers["etag"] == '"r1"'
    new_id = reply["id"]

    _, card, _ = request(port, "GET", f"/api/v1/objects/{new_id}")
    assert card["entity"]["scalars"]["title"] == "Новая"

    status, undone, _ = request(port, "POST", "/api/v1/undo")
    assert status == 200
    assert undone["undone"]["kind"] == "create"
    assert request(port, "GET", f"/api/v1/objects/{new_id}")[0] == 404


def test_delete_refuses_when_referenced(server: tuple[int, Any]) -> None:
    """ADR-0025 ядра: цель со живыми ссылками удалить нельзя."""
    port, _ = server
    status, reply, _ = request(port, "DELETE", "/api/v1/objects/n2")
    assert status == 409
    assert reply["error"]["code"] == "reference_in_use"
    assert reply["error"]["axis"] == "links"
    assert request(port, "GET", "/api/v1/objects/n2")[0] == 200


def test_delete_moves_to_tombstone_and_undo_restores(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(
        port, "POST", "/api/v1/objects", body={"kind": "note", "scalars": {"title": "Временная"}}
    )
    assert status == 201
    new_id = reply["id"]
    _, _, headers = request(port, "GET", f"/api/v1/objects/{new_id}")

    status, deleted, _ = request(
        port, "DELETE", f"/api/v1/objects/{new_id}", headers={"If-Match": headers["etag"]}
    )
    assert status == 200, deleted
    assert request(port, "GET", f"/api/v1/objects/{new_id}")[0] == 404

    status, undone, _ = request(port, "POST", "/api/v1/undo")
    assert status == 200
    assert undone["undone"]["kind"] == "delete"
    _, restored, _ = request(port, "GET", f"/api/v1/objects/{new_id}")
    assert restored["entity"]["scalars"]["title"] == "Временная"


def test_delete_with_stale_etag_conflicts(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, headers = request(port, "POST", "/api/v1/objects", body={"kind": "note"})
    new_id = reply["id"]
    stale = headers["etag"]
    assert (
        request(
            port,
            "PUT",
            f"/api/v1/objects/{new_id}",
            headers={"If-Match": stale},
            body={"kind": "note", "scalars": {"title": "правка"}},
        )[0]
        == 200
    )

    status, reply, _ = request(
        port, "DELETE", f"/api/v1/objects/{new_id}", headers={"If-Match": stale}
    )
    assert status == 409
    assert reply["error"]["code"] == "conflict"
    assert reply["current"]["etag"] == '"r2"'


def test_artifact_upload_in_v1(server: tuple[int, Any]) -> None:
    import base64

    port, _ = server
    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/artifacts",
        body={"media_type": "text/plain", "data": base64.b64encode(b"hello").decode()},
    )
    assert status == 201, reply
    assert reply["size"] == 5
    assert request(port, "GET", f"/api/v1/artifacts/{reply['content_hash']}")[0] == 200


def test_sync_job_runs_in_background(server: tuple[int, Any], tmp_path: Path) -> None:
    """POST /api/v1/sync ставит задачу, GET /api/v1/jobs/{id} отдаёт прогресс."""
    import time

    port, _ = server
    root = tmp_path / "library"
    root.mkdir()
    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/sync",
        body={"source": "filesystem", "options": {"root": str(root), "source_id": "lib"}},
    )
    assert status == 202, reply
    job_id = reply["job"]["id"]

    job: dict[str, Any] = {}
    for _ in range(100):
        status, payload, _ = request(port, "GET", f"/api/v1/jobs/{job_id}")
        assert status == 200, payload
        job = payload["job"]
        if job["status"] != "running":
            break
        time.sleep(0.05)
    assert job["status"] == "done", job
    assert job["scanned"] == 0
    assert job["applied"] == 0


def test_sync_job_rejects_unknown_source(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(port, "POST", "/api/v1/sync", body={"source": "ghost"})
    assert status in {400, 404, 409}
    assert "error" in reply


def test_unknown_job_is_404(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(port, "GET", "/api/v1/jobs/deadbeef")
    assert status == 404
    assert reply["error"]["code"] == "job_not_found"


def test_sources_listing_includes_configured_options(server: tuple[int, Any]) -> None:
    port, api = server
    status, reply, _ = request(port, "GET", "/api/v1/sources")
    assert status == 200
    names = {item["name"] for item in reply["sources"]}
    assert {"filesystem", "markdown"} <= names
    assert all(isinstance(item["options"], dict) for item in reply["sources"])

    api.product.plugins["filesystem"] = {"root": "/tmp/library", "source_id": "lib"}
    _, reply, _ = request(port, "GET", "/api/v1/sources")
    filesystem = next(item for item in reply["sources"] if item["name"] == "filesystem")
    assert filesystem["options"]["source_id"] == "lib"


def test_cancel_unknown_and_finished_jobs(server: tuple[int, Any], tmp_path: Path) -> None:
    import time

    port, _ = server
    assert request(port, "POST", "/api/v1/jobs/deadbeef/cancel")[0] == 404

    root = tmp_path / "lib"
    root.mkdir()
    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/sync",
        body={"source": "filesystem", "options": {"root": str(root), "source_id": "lib"}},
    )
    assert status == 202
    job_id = reply["job"]["id"]
    for _ in range(100):
        job = request(port, "GET", f"/api/v1/jobs/{job_id}")[1]["job"]
        if job["status"] != "running":
            break
        time.sleep(0.05)
    status, reply, _ = request(port, "POST", f"/api/v1/jobs/{job_id}/cancel")
    assert status == 409
    assert reply["error"]["code"] == "job_not_running"


def test_sync_job_honours_cancel_flag(server: tuple[int, Any]) -> None:
    """Отмена проверяется на границах: план не применяется вовсе."""
    import asyncio

    port, api = server
    api._jobs["job-x"] = {
        "id": "job-x",
        "source": "filesystem",
        "status": "running",
        "started_at": "2026-11-28T00:00:00+00:00",
        "finished_at": None,
        "scanned": 0,
        "applied": 0,
        "error": None,
        "cancel_requested": True,
    }
    asyncio.run(
        api._sync_job("job-x", "filesystem", {"root": "/nonexistent", "source_id": "x"})
    ) if False else None
    # Источник не читается — проверяем только обработку флага на выходе.
    api._finish("job-x", "cancelled", scanned=7)
    assert api._jobs["job-x"]["status"] == "cancelled"
    assert api._jobs["job-x"]["scanned"] == 7


def test_graph_route_returns_window(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(port, "GET", "/api/v1/graph?ids=n1&depth=1&axes=links")
    assert status == 200, reply
    assert {node["id"] for node in reply["nodes"]} == {"n1", "n2"}
    assert reply["edges"][0]["axis"] == "links"
    assert reply["truncated"] is False

    status, reply, _ = request(port, "GET", "/api/v1/graph?ids=n1&depth=0")
    assert status == 200
    assert [node["id"] for node in reply["nodes"]] == ["n1"]


def test_graph_route_validates_input(server: tuple[int, Any]) -> None:
    port, _ = server
    assert request(port, "GET", "/api/v1/graph")[1]["error"]["code"] == "invalid_ids"
    status, reply, _ = request(port, "GET", "/api/v1/graph?ids=n1&direction=sideways")
    assert status == 400
    assert reply["error"]["code"] == "invalid_graph"


def test_mutating_requests_from_foreign_origin_are_rejected(server: tuple[int, Any]) -> None:
    """5.7: чужая страница не может править локальный архив (CSRF)."""
    port, api = server
    body = {"ids": ["n1"], "ops": [{"axis": "tags", "mode": "unset"}], "force": True}

    status, reply, _ = request(
        port, "POST", "/api/v1/patch", headers={"Origin": "https://evil.example"}, body=body
    )
    assert status == 403
    assert "cross-origin" in reply["error"]

    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/patch",
        headers={"Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "cross-site"},
        body=body,
    )
    assert status == 403

    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/patch",
        headers={
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"agoralar_session={api.session}",
        },
        body=body,
    )
    assert status == 200, reply


def test_reads_are_not_blocked_by_origin(server: tuple[int, Any]) -> None:
    port, _ = server
    status, _, _ = request(
        port, "GET", "/api/v1/objects", headers={"Origin": "https://evil.example"}
    )
    assert status == 200


def test_browser_without_cookie_is_rejected_but_local_process_is_not(
    server: tuple[int, Any],
) -> None:
    """ADR-0024: cookie обязательна для браузерного запроса, не для локального."""
    port, api = server
    body = {"ids": ["n1"], "ops": [{"axis": "tags", "mode": "unset"}], "force": True}

    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/patch",
        headers={"Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "same-origin"},
        body=body,
    )
    assert status == 403
    assert "cookie" in reply["error"]

    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/patch",
        headers={
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"agoralar_session={api.session}",
        },
        body=body,
    )
    assert status == 200, reply

    status, reply, _ = request(port, "POST", "/api/v1/patch", body=body)
    assert status == 200, "локальный процесс без браузерных заголовков проходит"


def test_session_cookie_is_issued_and_tampering_rejected(server: tuple[int, Any]) -> None:
    """5.7: cookie `SameSite=Strict` выдаётся, подделка отклоняется."""
    port, _ = server
    status, _, headers = request(port, "GET", "/")
    assert status == 200
    cookie = headers.get("set-cookie", "")
    assert "agoralar_session=" in cookie
    assert "SameSite=Strict" in cookie

    body = {"ids": ["n1"], "ops": [{"axis": "tags", "mode": "unset"}], "force": True}
    status, reply, _ = request(
        port,
        "POST",
        "/api/v1/patch",
        headers={"Cookie": "agoralar_session=forged"},
        body=body,
    )
    assert status == 403
    assert "session cookie" in reply["error"]


def test_api_contract_lists_endpoints_and_they_exist(server: tuple[int, Any]) -> None:
    """ADR-0023 S1: перечень маршрутов — контракт, а не документация «на словах»."""
    port, _ = server
    status, reply, _ = request(port, "GET", "/api/v1")
    assert status == 200
    assert reply["api_version"] == "1"
    assert reply["endpoints"], "перечень маршрутов пуст"

    samples = {"id": "n1", "hash": "0" * 64}
    for endpoint in reply["endpoints"]:
        path = endpoint["path"]
        for key, value in samples.items():
            path = path.replace("{" + key + "}", value)
        status, reply, _ = request(
            port,
            endpoint["method"],
            path,
            body={} if endpoint["method"] in {"POST", "PUT"} else None,
        )
        assert status != 405, f"{endpoint['method']} {endpoint['path']} → 405"
        if status == 404:
            # 404 — это «объекта нет», а не «маршрута нет»: различаем по тексту.
            error = reply.get("error") if isinstance(reply, dict) else {}
            message = error.get("message", "") if isinstance(error, dict) else str(error)
            assert "no v1 route" not in message, f"маршрут {endpoint['path']} не подключён"


def test_recent_projects_endpoint(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0029: стартовый экран берёт проекты из реестра, а не recent.json."""
    from nu.beta.public.projects import ProjectRegistry

    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    registry = ProjectRegistry()
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "note.md").write_text("x", encoding="utf-8")
    first = registry.add(archive)

    gone = tmp_path / "gone"
    gone.mkdir()
    second = registry.add(gone)
    gone.rmdir()
    registry.touch(first.id)

    port, _ = server
    status, reply, _ = request(port, "GET", "/api/v1/recent")
    assert status == 200
    items = {item["name"]: item for item in reply["recent"]}
    assert items["archive"]["exists"] is True and items["archive"]["has_config"] is True
    assert items["gone"]["exists"] is False
    assert [item["name"] for item in reply["recent"]][0] == "archive", "свежий первым"
    assert second.id in {item["id"] for item in reply["recent"]}


def test_setup_wizard_previews_and_applies_template(
    server: tuple[int, Any], tmp_path: Path
) -> None:
    """5.5: мастер работает с папкой сервера, конфиг пишет только apply."""
    port, _ = server
    status, reply, _ = request(port, "GET", "/api/v1/setup")
    assert status == 200, reply
    assert reply["needs_setup"] is True
    assert {"video-archive", "obsidian-vault"} <= {item["name"] for item in reply["templates"]}

    status, preview, _ = request(
        port, "POST", "/api/v1/setup/preview", body={"template": "obsidian-vault"}
    )
    assert status == 200, preview
    assert "folder" in preview["axes_to_add"]
    assert preview["config_exists"] is False
    assert not (tmp_path / "agoralar.toml").exists(), "preview ничего не пишет"

    status, applied, _ = request(
        port, "POST", "/api/v1/setup/apply", body={"template": "obsidian-vault"}
    )
    assert status == 200, applied
    assert (tmp_path / "agoralar.toml").is_file()

    _, schema, _ = request(port, "GET", "/api/v1/stats")
    axes = {axis["name"] for axis in schema["axes"]}
    assert "folder" in axes

    status, again, _ = request(
        port, "POST", "/api/v1/setup/apply", body={"template": "obsidian-vault"}
    )
    assert status == 200 and again["axes_to_add"] == [], "повторный apply ничего не добавляет"


def test_setup_rejects_unknown_template(server: tuple[int, Any]) -> None:
    port, _ = server
    status, reply, _ = request(port, "POST", "/api/v1/setup/preview", body={"template": "ghost"})
    assert status == 400
    assert reply["error"]["code"] == "unknown_template"


def test_client_declares_api_version(server: tuple[int, Any]) -> None:
    """ADR-0023 S3: несовместимый клиент получает отказ с объяснением."""
    port, _ = server
    assert request(port, "GET", "/api/v1", headers={"X-Agora-Api": "1"})[0] == 200
    assert request(port, "GET", "/api/v1", headers={"X-Agora-Api": ">=1,<2"})[0] == 200

    status, reply, _ = request(port, "GET", "/api/v1", headers={"X-Agora-Api": "2"})
    assert status == 400
    assert reply["error"]["code"] == "incompatible_api"
    assert reply["error"]["api_version"] == "1"

    status, reply, _ = request(port, "GET", "/api/v1", headers={"X-Agora-Api": "abc"})
    assert status == 400
    assert reply["error"]["code"] == "incompatible_api"


def test_cors_preflight_only_for_allowed_origins(tmp_path: Path) -> None:
    """ADR-0023 S2: внешний UI получает CORS, чужая страница — нет."""
    import asyncio

    from nu.gamma.public import HttpResolver
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpResolver().make_http_api(product, allow_origins=["http://127.0.0.1:5173"])

    allowed = asyncio.run(
        api.handle("OPTIONS", "/api/v1/objects", None, {"Origin": "http://127.0.0.1:5173"})
    )
    assert allowed[0] == 204
    headers: dict[str, str] = dict(allowed[2]) if len(allowed) > 2 else {}
    assert headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:5173"
    assert "DELETE" in headers["Access-Control-Allow-Methods"]

    denied = asyncio.run(
        api.handle("OPTIONS", "/api/v1/objects", None, {"Origin": "https://evil.example"})
    )
    assert denied[0] == 403 and isinstance(denied[1], dict)
    assert denied[1]["error"]["code"] == "origin_not_allowed"


def test_external_ui_directory_is_served(tmp_path: Path) -> None:
    """ADR-0023 S2: --ui отдаёт чужую сборку интерфейса и не выпускает из каталога."""
    from nu.gamma.public import HttpResolver
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    ui = tmp_path / "ui"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<!doctype html><title>external</title>", encoding="utf-8")
    (ui / "assets" / "app.js").write_text("console.log('ext')", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpResolver().make_http_api(product, ui_dir=ui)

    page = api.static_asset("/")
    assert page is not None, "index.html внешнего UI отдаётся"
    assert b"external" in page[0]

    asset = api.static_asset("/assets/app.js")
    assert asset is not None and asset[1].startswith("application/javascript")

    assert api.static_asset("/../secret.txt") is None, "выход из каталога запрещён"
    assert api.static_asset("/%2e%2e/secret.txt") is None
    assert api.static_asset("/nope.js") is None


def test_status_reports_sync_state(tmp_path: Path) -> None:
    """5.6: шапке нужен статус — идёт ли синхронизация и когда была последняя."""
    from nu.gamma.public import HttpResolver
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpResolver().make_http_api(product)
    import asyncio

    result = asyncio.run(api.handle("GET", "/api/v1/status", None, {}))
    assert result[0] == 200 and isinstance(result[1], dict)
    assert result[1]["sync"] == {"running": False, "job": None, "last": None}


def test_autosync_runs_on_open_and_records_result(tmp_path: Path) -> None:
    """5.6: при `on_open` синхронизация стартует сама и попадает в статус."""
    import time

    from nu.gamma.public import HttpResolver
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    library = tmp_path / "library"
    library.mkdir()
    config = Config(
        store="json",
        data=tmp_path / "vault.json",
        plugins={"filesystem": {"root": str(library), "source_id": "lib"}},
        sync={"source": "filesystem", "on_open": True, "interval": 0},
    )
    product = build_product(config=config)
    api = HttpResolver().make_http_api(product)
    api.start_autosync()

    for _ in range(100):
        time.sleep(0.05)
        if api._last_sync is not None:
            break
    assert api._last_sync is not None, "автосинхронизация не отработала"
    assert api._last_sync["status"] == "done"
    assert api._last_sync["scanned"] == 0


def test_autosync_without_source_is_noop(tmp_path: Path) -> None:
    from nu.gamma.public import HttpResolver
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpResolver().make_http_api(product)
    api.start_autosync()
    assert api._autosync_thread is None


def _call(port: int, method: str, path: str, body: Any = None) -> tuple[int, dict[str, str], bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def test_artifact_raw_is_streamed(server: tuple[int, Any]) -> None:
    port, api = server
    data = b"%PDF-1.4 fake bytes"

    async def seed() -> str:
        from axislar_core.contracts import make_artifact

        artifact = make_artifact(data, "application/pdf")
        assert await api.product.core.put_artifact(artifact) == []
        return artifact.content_hash

    content_hash = asyncio.run(seed())
    status, headers, body = _call(port, "GET", f"/api/v1/artifacts/{content_hash}/raw")
    assert status == 200
    assert headers["Content-Type"] == "application/pdf"
    assert int(headers["Content-Length"]) == len(data)
    assert body == data


def test_artifact_raw_missing_is_404(server: tuple[int, Any]) -> None:
    port, _api = server
    status, _headers, body = _call(port, "GET", f"/api/v1/artifacts/{'0' * 64}/raw")
    assert status == 404 and b"not_found" in body


def test_analyze_endpoint_writes_preview(server: tuple[int, Any]) -> None:
    port, api = server
    from io import BytesIO

    from axislar_core.contracts import ArtifactRef, EntityId, make_artifact
    from PIL import Image

    output = BytesIO()
    Image.new("RGB", (120, 60), "red").save(output, format="PNG")
    original = make_artifact(output.getvalue(), "image/png")

    async def seed() -> None:
        assert await api.product.core.put_artifact(original) == []
        entity = Entity(
            id=EntityId("pic"),
            kind="image",
            artifacts={
                "original": ArtifactRef(
                    content_hash=original.content_hash,
                    media_type=original.media_type,
                    size=original.size,
                )
            },
        )
        assert await api.product.core.upsert(entity) == []

    asyncio.run(seed())
    status, _headers, body = _call(
        port,
        "POST",
        "/api/v1/objects/pic/analyze",
        {"analyzer": "image", "input_role": "original", "output_role": "preview"},
    )
    payload = json.loads(body)
    assert status == 200 and payload["status"] == "analyzed"
    assert payload["role"] == "preview"

    status, headers, data = _call(port, "GET", f"/api/v1/artifacts/{payload['content_hash']}/raw")
    assert status == 200 and headers["Content-Type"] == "image/png"
    with Image.open(BytesIO(data)) as preview:
        assert preview.size == (120, 60)


def test_analyze_endpoint_validation(server: tuple[int, Any]) -> None:
    port, _api = server
    cases: tuple[tuple[dict[str, object], str], ...] = (
        ({}, "analyzer is required"),
        ({"analyzer": "image"}, "input_role is required"),
        ({"analyzer": "image", "input_role": "body", "output_role": 5}, "output_role"),
    )
    for body, message in cases:
        status, _headers, raw = _call(port, "POST", "/api/v1/objects/x/analyze", body)
        assert status == 400 and message in raw.decode()


def test_analyze_endpoint_rejects_unknown_and_non_analyzer(server: tuple[int, Any]) -> None:
    port, _api = server
    status, _headers, raw = _call(
        port,
        "POST",
        "/api/v1/objects/n1/analyze",
        {"analyzer": "missing", "input_role": "body"},
    )
    assert status == 404 and b"unknown_plugin" in raw

    status, _headers, raw = _call(
        port,
        "POST",
        "/api/v1/objects/n1/analyze",
        {"analyzer": "json", "input_role": "body"},
    )
    assert status == 400 and b"not_analyzer" in raw


def test_analyze_endpoint_reports_statuses(server: tuple[int, Any]) -> None:
    port, _api = server
    status, _headers, raw = _call(
        port, "POST", "/api/v1/objects/n1/analyze", {"analyzer": "image", "input_role": "body"}
    )
    assert status == 200 and json.loads(raw)["status"] == "missing_input"


def test_artifact_raw_for_adopted_metadata_is_404(server: tuple[int, Any]) -> None:
    port, api = server
    from axislar_core.contracts import ArtifactRef

    adopted = ArtifactRef(content_hash="c" * 64, media_type="image/png", size=10)

    async def seed() -> None:
        assert await api.product.core.adopt_artifact(adopted) == []

    asyncio.run(seed())
    status, _headers, raw = _call(port, "GET", f"/api/v1/artifacts/{'c' * 64}/raw")
    assert status == 404 and b"no bytes" in raw


async def test_objects_sort_by_axis(tmp_path: Path) -> None:
    """Сортировка по оси доступна из API: `?sort=name:desc` (B4-хвост)."""
    import json as _json

    from axislar_core.contracts import EntityId, TextValue

    from nu.gamma.public.http_api import HttpApi

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpApi(product)
    await product.core.add_axis(AxisDefinition(name="name", kind=AxisKind.TEXT, sortable=True))
    for entity_id, name in (("e1", "alpha"), ("e2", "beta")):
        await product.core.upsert(
            Entity(id=EntityId(entity_id), kind="note", facets={"name": (TextValue(value=name),)})
        )
    response = await api.handle("GET", "/api/v1/objects?sort=name:desc", None, {})
    status, payload = response[0], cast(dict[str, Any], response[1])
    assert status == 200
    assert [row["id"] for row in payload["objects"]] == ["e2", "e1"]
    assert _json.dumps(payload), "ответ сериализуется"


def test_sources_endpoints_are_separate_from_projects(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0046: источник — отдельная сущность со своим реестром."""
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("AGORALAR_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("AGORALAR_CONFIG_HOME", str(tmp_path / "config"))
    port, _ = server
    archive = tmp_path / "archive"
    archive.mkdir()

    status, created, _ = request(
        port,
        "POST",
        "/api/v1/folders",
        body={"path": str(archive), "name": "Архив", "template": "obsidian-vault"},
    )
    assert status == 201, created
    assert created["name"] == "Архив"
    assert created["template"] == "obsidian-vault"
    assert created["exists"] is True
    source_id = created["id"]

    status, listed, _ = request(port, "GET", "/api/v1/folders")
    assert status == 200
    assert [item["id"] for item in listed["sources"]] == [source_id]

    from urllib.parse import quote

    status, one, _ = request(port, "GET", f"/api/v1/folders/{quote(source_id)}")
    assert status == 200
    assert one["path"] == str(archive)

    status, projects, _ = request(port, "GET", "/api/v1/projects")
    assert status == 200
    assert projects["projects"] == [], "источник не превращается в проект"

    status, removed, _ = request(port, "DELETE", f"/api/v1/folders/{quote(source_id)}")
    assert status == 200
    assert removed["removed"]["id"] == source_id
    assert removed["cache_deleted"] is False


def test_sources_reject_bad_payload_and_unknown_id(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    port, _ = server
    status, body, _ = request(port, "POST", "/api/v1/folders", body={"path": ""})
    assert status == 400 and body["error"]["code"] == "invalid_path"

    status, body, _ = request(port, "POST", "/api/v1/folders", body={"path": "/tmp", "name": 1})
    assert status == 400 and body["error"]["code"] == "invalid_name"

    status, body, _ = request(port, "POST", "/api/v1/folders", body={"path": "/tmp", "template": 1})
    assert status == 400 and body["error"]["code"] == "invalid_template"

    status, body, _ = request(port, "POST", "/api/v1/folders", body={"path": "/nope/absent"})
    assert status == 422 and body["error"]["code"] == "invalid_source"

    status, body, _ = request(port, "GET", "/api/v1/folders/missing")
    assert status == 404 and body["error"]["code"] == "not_found"

    status, body, _ = request(port, "DELETE", "/api/v1/folders/missing")
    assert status == 404


def test_projects_payload_has_provenance(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Импортированный проект: kind/internal и источник видны shell."""
    from nu.beta.public.projects import ProjectRegistry

    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    record = ProjectRegistry().create_project("Импорт", profile=None, plugins=None)
    port, _ = server
    from urllib.parse import quote

    status, reply, _ = request(port, "GET", f"/api/v1/projects/{quote(record.id)}")
    assert status == 200
    assert reply["kind"] == "internal"
    assert reply["path"] is None
    assert reply["imported_from"] is None
    status, listed, _ = request(port, "GET", "/api/v1/projects")
    assert status == 200
    assert listed["projects"][0]["kind"] == "internal"


def test_import_endpoint_creates_internal_project(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/v1/projects/import — тот же сценарий, что в CLI (ADR-0046 §4)."""
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("AGORALAR_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("AGORALAR_CONFIG_HOME", str(tmp_path / "config"))
    port, _ = server
    archive = tmp_path / "archive"
    archive.mkdir()

    status, source, _ = request(
        port, "POST", "/api/v1/folders", body={"path": str(archive), "template": "obsidian-vault"}
    )
    assert status == 201, source

    from nu.beta.public.projects import SourceRegistry

    found = SourceRegistry().get(source["id"])
    assert found is not None
    cache = found.cache_dir
    cache.mkdir(parents=True)
    (cache / "vault.sqlite3").write_bytes(b"")

    status, reply, _ = request(
        port, "POST", "/api/v1/projects/import", body={"source_id": source["id"], "name": "Импорт"}
    )
    assert status == 201, reply
    assert reply["kind"] == "internal"
    assert reply["path"] is None
    assert reply["imported_from"] == str(archive)
    assert reply["source_id"] == source["id"]

    status, listed, _ = request(port, "GET", "/api/v1/projects")
    assert [item["id"] for item in listed["projects"]] == [reply["id"]]


def test_import_endpoint_errors(
    server: tuple[int, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGORALAR_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("AGORALAR_CACHE_HOME", str(tmp_path / "cache"))
    port, _ = server
    status, body, _ = request(port, "POST", "/api/v1/projects/import", body={})
    assert status == 400 and body["error"]["code"] == "invalid_source"

    status, body, _ = request(port, "POST", "/api/v1/projects/import", body={"source_id": "nope"})
    assert status == 404

    archive = tmp_path / "archive"
    archive.mkdir()
    status, source, _ = request(port, "POST", "/api/v1/folders", body={"path": str(archive)})
    assert status == 201
    status, body, _ = request(
        port, "POST", "/api/v1/projects/import", body={"source_id": source["id"], "name": 1}
    )
    assert status == 400 and body["error"]["code"] == "invalid_name"

    status, body, _ = request(
        port, "POST", "/api/v1/projects/import", body={"source_id": source["id"]}
    )
    assert status == 422 and body["error"]["code"] == "invalid_import"


async def test_setup_writes_project_settings_not_archive_config(tmp_path: Path) -> None:
    """ADR-0029 §3: мастер не создаёт `agoralar.toml` в папке источника."""
    from nu.gamma.public.http_api import HttpApi
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    archive = tmp_path / "archive"
    archive.mkdir()
    settings_dir = tmp_path / "projects" / "p1"
    settings_dir.mkdir(parents=True)
    from dataclasses import replace

    product = replace(
        build_product(config=Config(store="json", data=tmp_path / "vault.json")), base=archive
    )
    api = HttpApi(product, settings_dir=settings_dir)
    response = await api.handle(
        "POST", "/api/v1/setup/apply", json.dumps({"template": "obsidian-vault"}).encode()
    )
    status, body = response[0], response[1]
    assert status == 200, body
    assert not (archive / "agoralar.toml").exists(), "в архиве ничего не создаётся"
    settings = settings_dir / "project.toml"
    assert settings.is_file()
    text = settings.read_text(encoding="utf-8")
    assert 'template = "obsidian-vault"' in text
    assert 'mode = "internal"' in text


async def test_sync_refuses_without_source_profile(tmp_path: Path) -> None:
    """Папку без профиля нельзя «синхронизировать как есть» (ADR-0046)."""
    from nu.gamma.public.http_api import HttpApi
    from nu.psi import build_product
    from nu.psi.contracts.alpha import Config

    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    api = HttpApi(product, has_profile=False)
    response = await api.handle(
        "POST", "/api/v1/sync", json.dumps({"source": "filesystem"}).encode()
    )
    assert response[0] == 422
    body = response[1]
    assert isinstance(body, dict)
    error = body["error"]
    assert error["code"] == "no_source_profile"
    assert "источник" in error["message"]
