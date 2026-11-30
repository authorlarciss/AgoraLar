"""Копирование источника в данные проекта: план, проверка, move (ADR-0034)."""

from __future__ import annotations

from pathlib import Path

from axislar_core.contracts import Entity, EntityId, Origin

from nu.beta.public.copy import apply_copy, plan_copy

HASH_A = "a" * 64
HASH_B = "b" * 64


def entity(key: str, digest: str, *, kind: str = "video") -> Entity:
    return Entity(
        id=EntityId(f"{abs(hash(key)) % 10**8:08d}-0000-0000-0000-000000000000"),
        kind=kind,
        origin=Origin(source_id="src", key=key, content_hash=digest, hash_algo="sha256"),
    )


def make_source(root: Path, files: dict[str, bytes]) -> None:
    for key, payload in files.items():
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)


def test_plan_counts_size_and_duplicates(tmp_path: Path) -> None:
    source = tmp_path / "src"
    make_source(source, {"a/x.mp4": b"12345", "a/y.mp4": b"12345"})
    plan = plan_copy(
        [entity("a/x.mp4", HASH_A), entity("a/y.mp4", HASH_A), entity("a/z.mp4", HASH_B)],
        source,
        tmp_path / "dst",
    )
    assert plan.copies == 1, "второй файл с тем же хэшем не копируется повторно"
    assert plan.duplicates == 1
    assert plan.total_bytes == 5
    assert "a/z.mp4" in plan.missing, "файла нет — в отчёт, а не в копию"
    assert plan.no_source == ()
    assert plan.fits is True


def test_entity_without_origin_is_reported(tmp_path: Path) -> None:
    plan = plan_copy([Entity(id=EntityId("e-1"), kind="note")], tmp_path, tmp_path / "dst")
    assert plan.no_source == ("e-1",)
    assert plan.copies == 0


def test_apply_copies_and_verifies(tmp_path: Path) -> None:
    source = tmp_path / "src"
    make_source(source, {"a/x.mp4": b"data"})
    plan = plan_copy([entity("a/x.mp4", HASH_A)], source, tmp_path / "dst")
    result = apply_copy(plan)
    assert result.copied == 1
    assert result.verified == 1
    assert (tmp_path / "dst" / "a" / "x.mp4").read_bytes() == b"data"
    assert source.joinpath("a/x.mp4").exists(), "copy не удаляет источник"


def test_move_deletes_source_only_after_verification(tmp_path: Path) -> None:
    source = tmp_path / "src"
    make_source(source, {"a/x.mp4": b"data"})
    plan = plan_copy([entity("a/x.mp4", HASH_A)], source, tmp_path / "dst")
    apply_copy(plan, move=True)
    assert not source.joinpath("a/x.mp4").exists(), "move удаляет источник"
    assert (tmp_path / "dst" / "a" / "x.mp4").exists()


def test_skipped_duplicates_are_copied_none(tmp_path: Path) -> None:
    source = tmp_path / "src"
    make_source(source, {"a/x.mp4": b"s", "a/y.mp4": b"s"})
    plan = plan_copy(
        [entity("a/x.mp4", HASH_A), entity("a/y.mp4", HASH_A)], source, tmp_path / "dst"
    )
    result = apply_copy(plan)
    assert result.copied == 1
    assert result.skipped == 1


def test_summary_is_human_readable(tmp_path: Path) -> None:
    source = tmp_path / "src"
    make_source(source, {"a/x.mp4": b"x" * 2048})
    plan = plan_copy([entity("a/x.mp4", HASH_A)], source, tmp_path / "dst")
    text = plan.summary()
    assert "к копированию: 1" in text
    assert "КиБ" in text
    assert plan.as_dict()["copies"] == 1
