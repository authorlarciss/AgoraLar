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
PROFILE_VERSION = 2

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
class ExtraLevel:
    """Редкий более глубокий уровень, который становится отдельной осью.

    Такой уровень не расширяет глубину зоны: его получают только объекты,
    у которых он реально есть (фильм — персонаж, игра — локация).
    """

    axis: str
    offset: int = 0


@dataclass(frozen=True, slots=True)
class ZoneProfile:
    """Зона: участок дерева со своим смыслом уровней (ADR-0041 §2).

    `match` — glob по пути каталога от корня источника. Первая подошедшая
    зона выигрывает; файл без зоны разбирается по правилам профиля.
    """

    #: Пути-шаблоны зоны. Несколько — одна зона для однородных ветвей.
    matches: tuple[str, ...]
    depth: tuple[DepthLevel, ...] = ()
    exclude: tuple[str, ...] = ()
    kind: str | None = None
    strip_codes: bool | None = None
    extra: ExtraLevel | None = None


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
    #: Отдавать name/path/filename текстовыми осями, а не скалярами
    #: (ADR-0044). По умолчанию выключено: старые проекты работают как
    #: раньше, новые шаблоны включают явно.
    text_axes: bool = False
    #: Зоны дерева (ADR-0041). Пусто — плоский профиль, как в v1.
    zones: tuple[ZoneProfile, ...] = ()
    #: Код из названия раскладывается в оси (ADR-0042):
    #: `{"VTA": {"type": "video", "purpose": "treat"}}`.
    code_axes: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    #: Ось, куда пишется снятый код («V», «VT»). Пусто — код только снимается.
    #: Коды снимаются на всех уровнях глубины (ADR-0047), в ось попадает код
    #: последнего уровня: он и есть «код объекта».
    code_axis: str | None = None
