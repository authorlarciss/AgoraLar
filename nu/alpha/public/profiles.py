"""Профиль источника как данные (ADR-0038, ADR-0039).

Профиль описывает, что в чужом дереве считать объектом: какие уровни
каталогов дают оси, что исключить как служебное, откуда брать `kind`.
Домен в профиле не живёт: нет «книги» или «видеоархива», есть наборы
правил, которые можно применить к любому дереву.

Профиль — данные проекта, а не файл в архиве: см. ADR-0039.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

#: Версия формата профиля. Меняется только вместе с ADR.
PROFILE_VERSION = 1

#: Имя секции профиля в настройках проекта.
PROFILE_TABLE = "source_profile"


@dataclass(frozen=True, slots=True)
class DepthLevel:
    """Уровень каталога → ось.

    `glob` сужает, какие сегменты попадают на этот уровень: шаблон
    сравнивается с именем сегмента целиком. `"*"` — любые.
    """

    axis: str
    glob: str = "*"


@dataclass(frozen=True, slots=True)
class SourceProfile:
    """Правила разбора источника: исключения, оси каталогов, вид объекта.

    `depth` — эвристика импорта, а не обязанность пользователя: недостающие
    уровни дают разреженность (это норма), лишние — предупреждение, но
    объект всё равно импортируется (ADR-0016: адаптер сообщает).
    """

    name: str
    source: str
    default_kind: str = "object"
    exclude: tuple[str, ...] = ()
    depth: tuple[DepthLevel, ...] = ()
    kind_by_suffix: Mapping[str, str] = field(default_factory=dict)
    tags_axis: str | None = None
    links_axis: str | None = None
    #: Снимать легаси-код из начала названия (ADR-0041 §5). Включено по
    #: умолчанию: иначе «название страны» в одном подграфе не равно
    #: «название страны» в другом. Флаг виден и отключаем до анализа.
    strip_codes: bool = True
