"""Маршруты синхронизации, задач, статуса и источников."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from axislar_core.contracts import IEntitySource, SyncPolicy, apply_plan, plan_sync

from nu.gamma.public.http_helpers import Response, _json, _v1_error
from nu.psi.contracts.beta import UnknownPluginError
from nu.psi.product import Product

_LOG = logging.getLogger("agoralar.http")


class SyncRoutes:
    """Часть `HttpApi`: маршруты модуля."""

    product: Product
    ui_description: str
    _jobs: dict[str, dict[str, Any]]
    _jobs_lock: threading.Lock
    _autosync_thread: threading.Thread | None
    _last_sync: dict[str, Any] | None

    def _v1_sync(self, body: bytes | None) -> Response:
        """Запустить синхронизацию источника в фоне; вернуть id задачи.

        Синхронизация 10k файлов не должна подвешивать вкладку, поэтому здесь
        только постановка задачи: прогресс клиент читает из `/api/v1/jobs/{id}`.
        """
        try:
            payload = _json(body)
        except ValueError as error:
            return 400, _v1_error("invalid_body", str(error))
        if not getattr(self, "has_profile", True):
            return 422, _v1_error(
                "no_source_profile",
                "у проекта нет профиля источника: папку нужно добавить как "
                "источник (Источники → Добавить) и импортировать в проект; "
                "синхронизация «как есть» писала бы сырые скаляры мимо схемы",
            )
        source_name = payload.get("source")
        if not isinstance(source_name, str) or not source_name:
            return 400, _v1_error("invalid_source", "source is required")
        raw_options = payload.get("options")
        if raw_options is not None and not isinstance(raw_options, dict):
            return 400, _v1_error("invalid_source", "options must be an object")
        # Тело перекрывает секцию `[plugins.<имя>]`: обычно UI вообще ничего не
        # передаёт и источник берёт настройки из конфига.
        options = {
            **self.product.plugins.get(source_name, {}),
            **(raw_options or {}),
        }

        try:
            manifest = self.product.registry.get(source_name)
        except UnknownPluginError as error:
            return 404, _v1_error("unknown_plugin", str(error))
        if manifest.kind.value != "source":
            return 400, _v1_error(
                "invalid_source", f"plugin {source_name!r} is {manifest.kind.value}, not source"
            )

        started = self._start_sync(source_name, options)
        if not isinstance(started, str):
            return started
        return 202, {"job": {"id": started, "status": "running"}}

    def _start_sync(self, source_name: str, options: dict[str, Any]) -> str | Response:
        """Поставить задачу синхронизации; вернуть id или готовый отказ."""
        job_id = uuid4().hex
        with self._jobs_lock:
            if any(job["status"] == "running" for job in self._jobs.values()):
                return 409, _v1_error("sync_running", "another sync is already running")
            self._jobs[job_id] = {
                "id": job_id,
                "source": source_name,
                "status": "running",
                "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "finished_at": None,
                "scanned": 0,
                "applied": 0,
                "error": None,
                "cancel_requested": False,
            }
        threading.Thread(
            target=self._run_sync_job,
            args=(job_id, source_name, options),
            daemon=True,
        ).start()
        return job_id

    def _v1_job(self, job_id: str) -> Response:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return 404, _v1_error("job_not_found", f"job {job_id!r} not found")
            return 200, {"job": dict(job)}

    def _v1_cancel(self, job_id: str) -> Response:
        """Попросить задачу остановиться.

        Отмена кооперативная: скан источника и запись пачки прерывать на
        середине нельзя (пачка атомарна), поэтому флаг проверяется на
        границах — после скана и перед применением плана.
        """
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return 404, _v1_error("job_not_found", f"job {job_id!r} not found")
            if job["status"] != "running":
                return 409, _v1_error(
                    "job_not_running", f"job is {job['status']}, nothing to cancel"
                )
            job["cancel_requested"] = True
            return 202, {"job": dict(job)}

    def _run_sync_job(self, job_id: str, source_name: str, options: dict[str, Any]) -> None:
        """Тело фоновой задачи: скан → план → применение."""
        try:
            asyncio.run(self._sync_job(job_id, source_name, options))
        except Exception as error:  # задача не должна валить сервер
            _LOG.exception("sync job failed")
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job.update(
                        status="failed",
                        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                        error=str(error),
                    )

    async def _sync_job(self, job_id: str, source_name: str, options: dict[str, Any]) -> None:
        manifest = self.product.registry.get(source_name)
        source = manifest.factory(options)
        if not isinstance(source, IEntitySource):
            raise ValueError(f"plugin {source_name!r} is not an entity source")
        source_id = str(options.get("source_id", ""))
        storage = self.product.core.storage
        scanned = [entity async for entity in source.scan()]
        if self._cancelled(job_id):
            self._finish(job_id, "cancelled", scanned=len(scanned))
            return
        existing = await storage.list_entities(include_deleted=True)
        plan = plan_sync(scanned, existing, SyncPolicy(source_id=source_id, complete=True))
        if self._cancelled(job_id):
            self._finish(job_id, "cancelled", scanned=len(scanned))
            return
        applied = await apply_plan(storage, plan)
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(
                    status="done",
                    finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    scanned=len(scanned),
                    applied=applied,
                )

    def _cancelled(self, job_id: str) -> bool:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            return bool(job and job.get("cancel_requested"))

    def _finish(self, job_id: str, status: str, *, scanned: int = 0, applied: int = 0) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(
                status=status,
                finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                scanned=scanned,
                applied=applied,
            )

    def start_autosync(self) -> None:
        """Запустить автосинхронизацию по конфигу `[sync]` (5.6).

        `on_open` — прогон сразу при старте, `interval` — период повторов
        (0 — только при открытии). Один поток на процесс; повторный вызов
        ничего не делает.
        """
        source = self.product.sync.get("source")
        if not isinstance(source, str) or not source or self._autosync_thread is not None:
            return
        raw_interval = self.product.sync.get("interval", 0)
        interval = raw_interval if isinstance(raw_interval, int) and raw_interval > 0 else 0
        on_open = self.product.sync.get("on_open", True) is not False

        def loop() -> None:
            if on_open:
                self._run_autosync(source)
            while interval > 0:
                threading.Event().wait(interval)
                self._run_autosync(source)

        self._autosync_thread = threading.Thread(target=loop, daemon=True)
        self._autosync_thread.start()

    def _run_autosync(self, source: str) -> None:
        options = dict(self.product.plugins.get(source, {}))
        result = self._start_sync(source, options)
        if not isinstance(result, str):
            return
        self._wait_job(result)

    def _wait_job(self, job_id: str) -> None:
        """Дождаться задачи и запомнить итог для статуса."""
        while True:
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is None or job["status"] != "running":
                    if job is not None:
                        self._last_sync = dict(job)
                    return
            threading.Event().wait(0.2)

    def _v1_sources(self) -> Response:
        """Источники из реестра и их настроенные секции конфига."""
        sources = [
            {
                "name": manifest.name,
                "options": dict(self.product.plugins.get(manifest.name, {})),
            }
            for manifest in self.product.registry.available
            if manifest.kind.value == "source"
        ]
        return 200, {"sources": sources}

    def _v1_status(self) -> Response:
        """Состояние синхронизации для шапки UI (5.6)."""
        with self._jobs_lock:
            running = [job for job in self._jobs.values() if job["status"] == "running"]
            last = dict(self._last_sync) if self._last_sync else None
        return 200, {
            "sync": {
                "running": bool(running),
                "job": running[-1]["id"] if running else None,
                "last": last,
            },
            "ui": {"description": self.ui_description},
        }
