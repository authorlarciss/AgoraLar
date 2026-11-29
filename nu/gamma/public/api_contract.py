"""Контракт API v1: версия и перечень маршрутов (ADR-0023, этап S1).

Документ существует ради клиентов: UI — отдельный проект, поэтому ему нужно
узнать, с какой версией API он говорит и что вообще доступно, не читая
исходники продукта. Список маршрутов здесь — единственный источник для
справки `GET /api/v1` и для контрактных тестов; при добавлении маршрута его
дописывают сюда.

Версия API меняется отдельно от версии продукта: `v1` живёт, пока живы его
маршруты, даже если пакет ушёл вперёд.
"""

from __future__ import annotations

from typing import Final

from packaging.specifiers import InvalidSpecifier, SpecifierSet

#: Версия HTTP API (не версия продукта и не версия контракта ядра).
API_VERSION: Final = "1"

#: Заголовок, которым клиент объявляет свою версию API (ADR-0023, S3):
#: несовместимый клиент получает внятный отказ, а не пустой экран.
API_HEADER: Final = "X-Agora-Api"

#: Маршруты v1: метод, шаблон пути, назначение.
#: Шаблон в фигурных скобках — параметр пути; тесты подставляют заглушки.
ENDPOINTS: Final[tuple[tuple[str, str, str], ...]] = (
    ("GET", "/api/v1", "версии и перечень маршрутов"),
    ("GET", "/api/v1/objects", "список объектов с фильтрами"),
    ("POST", "/api/v1/objects", "создать объект"),
    ("GET", "/api/v1/objects/{id}", "карточка объекта и ETag"),
    ("PUT", "/api/v1/objects/{id}", "записать объект, If-Match"),
    ("DELETE", "/api/v1/objects/{id}", "удалить объект (tombstone)"),
    ("GET", "/api/v1/objects/{id}/links", "связи объекта"),
    ("GET", "/api/v1/graph", "окно графа вокруг ids"),
    ("GET", "/api/v1/stats", "разреженность по осям"),
    ("GET", "/api/v1/status", "состояние синхронизации для шапки"),
    ("GET", "/api/v1/sources", "источники и их настройки"),
    ("GET", "/api/v1/recent", "недавние проекты (только чтение)"),
    ("GET", "/api/v1/setup", "состояние мастера первого проекта"),
    ("POST", "/api/v1/setup/preview", "превью шаблона без записи"),
    ("POST", "/api/v1/setup/apply", "применить шаблон к папке проекта"),
    ("POST", "/api/v1/sync", "запустить синхронизацию в фоне"),
    ("GET", "/api/v1/jobs/{id}", "состояние задачи"),
    ("POST", "/api/v1/jobs/{id}/cancel", "отменить задачу"),
    ("POST", "/api/v1/patch", "массовая правка фасетов"),
    ("POST", "/api/v1/undo", "откатить последнюю правку"),
    ("POST", "/api/v1/artifacts", "загрузить артефакт"),
    ("GET", "/api/v1/artifacts/{hash}", "метаданные артефакта (JSON+base64)"),
    ("GET", "/api/v1/artifacts/{hash}/raw", "байты артефакта потоком"),
    ("POST", "/api/v1/objects/{id}/analyze", "анализатор по одному объекту"),
)


def accepts_api(declared: str) -> bool:
    """Совместим ли объявленный клиентом диапазон с этой версией API.

    Принимаем и «1», и «>=1,<2»: клиенту достаточно назвать мажорную версию.
    """
    text = declared.strip()
    if not text:
        return False
    if text.isdigit():
        return text == API_VERSION
    try:
        return SpecifierSet(text).contains(API_VERSION)
    except InvalidSpecifier:
        return False


__all__ = ["API_HEADER", "API_VERSION", "ENDPOINTS", "accepts_api"]
