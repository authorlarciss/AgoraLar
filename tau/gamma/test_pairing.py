"""App-режим: bearer меняется на HttpOnly cookie, cookie пускает к API (ADR-0028)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from nu.gamma.public import HttpResolver
from nu.psi import build_product
from nu.psi.contracts.alpha import Config


def api(tmp_path: Path, *, session_auth: bool = True) -> Any:
    product = build_product(config=Config(store="json", data=tmp_path / "vault.json"))
    return HttpResolver().make_http_api(product, token="secret", session_auth=session_auth)


def call(target: Any, method: str, path: str, headers: dict[str, str] | None = None) -> Any:
    body = json.dumps({}).encode() if method == "POST" else None
    result = asyncio.run(target.handle(method, path, body, headers or {}))
    assert isinstance(result[1], dict)
    return result


def cookie_from(result: Any) -> str:
    headers = result[2] if len(result) > 2 else {}
    raw: str = str(headers.get("Set-Cookie", ""))
    return raw.split(";", 1)[0]


def test_token_required_before_pairing(tmp_path: Path) -> None:
    target = api(tmp_path)
    status, payload = call(target, "GET", "/api/v1/objects")[:2]
    assert status == 401 and payload["error"] == "unauthorized"


def test_pair_requires_bearer(tmp_path: Path) -> None:
    target = api(tmp_path)
    status, payload = call(target, "POST", "/api/v1/pair")[:2]
    assert status == 401 and payload["error"] == "unauthorized"


def test_pair_issues_http_only_cookie_and_authenticates(tmp_path: Path) -> None:
    target = api(tmp_path)
    paired = call(target, "POST", "/api/v1/pair", {"Authorization": "Bearer secret"})
    assert paired[0] == 200 and paired[1] == {"paired": True}
    assert "HttpOnly" in paired[2]["Set-Cookie"] and "SameSite=Strict" in paired[2]["Set-Cookie"]

    cookie = cookie_from(paired)
    status, payload = call(target, "GET", "/api/v1/objects", {"Cookie": cookie})[:2]
    assert status == 200 and "objects" in payload

    stale = call(target, "GET", "/api/v1/objects", {"Cookie": "agoralar_session=wrong"})
    assert stale[0] == 401


def test_pair_disabled_without_app_mode(tmp_path: Path) -> None:
    target = api(tmp_path, session_auth=False)
    status, payload = call(target, "POST", "/api/v1/pair", {"Authorization": "Bearer secret"})[:2]
    assert status == 400 and payload["error"]["code"] == "pairing_disabled"
