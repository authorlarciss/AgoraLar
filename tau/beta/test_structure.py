"""Анализатор структуры: отчёт, а не решение (ADR-0041)."""

from __future__ import annotations

from nu.beta.public.structure import analyze_tree

NOTES = [
    "Notes/Characters/team-a/alpha.md",
    "Notes/Characters/team-a/beta.md",
    "Notes/Characters/team-b/gamma.md",
    "Notes/Characters/team-b/delta.md",
    "Notes/Worlds/planet-1/x.md",
    "Notes/Worlds/planet-1/y.md",
    "Notes/Worlds/planet-2/z.md",
    "Notes/Worlds/planet-2/w.md",
    "Notes/lonely.md",
]


def test_empty_tree_is_empty_report() -> None:
    report = analyze_tree([])
    assert report.root_objects == 0
    assert report.zones == ()
    assert report.depth_histogram == {}


def test_branches_are_separate_candidates_with_visible_values() -> None:
    report = analyze_tree(NOTES)
    assert report.root_objects == 9
    assert report.depth_histogram == {1: 1, 3: 8}
    paths = [zone.path for zone in report.zones]
    assert paths == ["Notes/Characters", "Notes/Worlds"]
    values = {zone.path: zone.levels[0].top for zone in report.zones}
    assert values["Notes/Characters"] == ("team-a", "team-b")
    assert values["Notes/Worlds"] == ("planet-1", "planet-2"), (
        "одинаковые числа, разный смысл — видно по значениям"
    )


def test_video_tree_gives_one_zone() -> None:
    tree = [
        "Owner/Video/Treat/Anime/VTA Berserk/clip.mp4",
        "Owner/Video/Treat/Anime/VTA Eva/clip2.mp4",
        "Owner/Video/Treat/Film/VTF Noir/clip3.mp4",
    ]
    report = analyze_tree(tree)
    assert [zone.path for zone in report.zones] == [""], (
        "однородный архив — одна зона на всё дерево"
    )
    assert report.zones[0].depth == 5
    assert report.zones[0].levels[3].top == ("Anime", "Film")


def test_short_and_deep_files_are_outliers() -> None:
    tree = [
        "Owner/Video/Treat/Anime/VTA Berserk/clip.mp4",
        "Owner/Video/Treat/Anime/VTA Eva/clip2.mp4",
        "Owner/Video/Treat/Film/VTF Noir/clip3.mp4",
        "Owner/Video/Treat/Anime/VTA Eva/clip4.mp4",
        "Owner/Video/multi.mp4",
    ]
    report = analyze_tree(tree)
    zone = report.zones[0]
    assert zone.path == "Owner/Video/Treat"
    assert zone.depth == 2
    assert zone.objects == 4
    assert report.uncovered == ("Owner/Video/multi.mp4",), (
        "выбившийся файл не растворяется, а показывается отдельно"
    )


def test_mixed_depth_tree_has_no_zone() -> None:
    tree = ["a/b/c.md", "a/x.md", "a/y.md", "a/z.md"]
    report = analyze_tree(tree, fill_threshold=0.9)
    assert report.zones == (), "дерево смешанной глубины — не повод угадывать зону"


def test_as_dict_is_sorted_and_serializable() -> None:
    data = analyze_tree(NOTES).as_dict()
    histogram = data["depth_histogram"]
    assert isinstance(histogram, dict) and list(histogram) == [1, 3]
    zones = data["zones"]
    assert isinstance(zones, list)
    zone = zones[0]
    assert isinstance(zone, dict) and zone["path"] == "Notes/Characters"
    levels = zone["levels"]
    assert isinstance(levels, list) and levels[0]["distinct"] == 2


def test_flat_branch_is_a_candidate() -> None:
    tree = [
        "Owner/Video/Treat/Anime/VTA Berserk/clip.mp4",
        "Owner/Video/Treat/Film/VTF Noir/clip2.mp4",
        "Owner/Unsorted/pic1.png",
        "Owner/Unsorted/vid1.mp4",
    ]
    report = analyze_tree(tree)
    by_path = {zone.path: zone for zone in report.zones}
    assert by_path["Owner/Unsorted"].flat is True, "ветка без внутренних уровней — тоже зона"
    assert by_path["Owner/Unsorted"].depth == 0
    assert by_path["Owner/Video"].flat is False
    assert any("соседи различаются" in conflict for conflict in report.conflicts)
