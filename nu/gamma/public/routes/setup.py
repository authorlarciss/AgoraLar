"""Маршруты мастера первого проекта и недавних."""

from __future__ import annotations

from pathlib import Path

from nu.gamma.public.http_helpers import Response, _dump, _json, _setup_payload, _v1_error
from nu.psi.contracts.beta import ProjectRegistry, apply_setup, preview_setup, setup_state
from nu.psi.product import Product


class SetupRoutes:
    """Часть `HttpApi`: маршруты модуля."""

    product: Product

    def _settings_dir(self) -> Path | None:
        """Каталог проекта: настройки пишутся туда, а не в папку архива."""
        value = getattr(self, "settings_dir", None)
        return Path(value) if value is not None else None

    def _v1_setup(self) -> Response:
        """Состояние мастера: нужен ли он и какие шаблоны есть.

        Папка — та, что обслуживает сервер (`product.base`), а не присланная
        клиентом: путь по HTTP не принимается (ADR-0020).
        """
        config_exists, templates = setup_state(self.product.base, settings_dir=self._settings_dir())
        return 200, {
            "base": str(self.product.base),
            "needs_setup": not config_exists,
            "templates": [
                {"name": item.name, "summary": item.summary, "store": item.store}
                for item in templates
            ],
        }

    def _v1_setup_template(self, body: bytes | None) -> tuple[str | None, Response | None]:
        try:
            payload = _json(body)
        except ValueError as error:
            return None, (400, _v1_error("invalid_body", str(error)))
        name = payload.get("template")
        if not isinstance(name, str) or not name:
            return None, (400, _v1_error("invalid_template", "template is required"))
        return name, None

    async def _v1_setup_preview(self, body: bytes | None) -> Response:
        name, failure = self._v1_setup_template(body)
        if failure is not None or name is None:
            return failure or (400, _v1_error("invalid_template", "template is required"))
        try:
            view = await preview_setup(
                self.product.base,
                name,
                self.product.core.storage,
                settings_dir=self._settings_dir(),
            )
        except ValueError as error:
            return 400, _v1_error("unknown_template", str(error))
        return 200, _setup_payload(view)

    async def _v1_setup_apply(self, body: bytes | None) -> Response:
        name, failure = self._v1_setup_template(body)
        if failure is not None or name is None:
            return failure or (400, _v1_error("invalid_template", "template is required"))
        try:
            view, errors = await apply_setup(
                self.product.base,
                name,
                self.product.core.storage,
                settings_dir=self._settings_dir(),
            )
        except ValueError as error:
            return 400, _v1_error("unknown_template", str(error))
        if errors:
            return 422, {"errors": [_dump(error) for error in errors]}
        return 200, _setup_payload(view)

    def _v1_recent(self) -> Response:
        """Проекты из реестра для стартового экрана (ADR-0029)."""
        records = ProjectRegistry().list()
        return 200, {
            "recent": [
                {
                    "id": item.id,
                    "path": str(item.path),
                    "name": item.name,
                    "exists": item.exists,
                    # Проект в реестре уже принят продуктом: конфиг не нужен.
                    "has_config": True,
                }
                for item in records
            ]
        }
