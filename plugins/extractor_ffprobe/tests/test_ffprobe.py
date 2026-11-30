"""ffprobe-экстрактор: разбор JSON, ошибки, отсутствие бинаря."""

from __future__ import annotations

import json
import subprocess

import pytest
from agora_extractor_ffprobe import (
    VERSION,
    FfprobeError,
    FfprobeExtractor,
    create,
    facts_from,
    plugin,
)

SAMPLE = {
    "format": {"duration": "123.456"},
    "streams": [
        {"codec_type": "audio", "codec_name": "aac"},
        {"codec_type": "video", "width": 1920, "height": 1080, "codec_name": "h264"},
    ],
}


def test_facts_from_ffprobe_json() -> None:
    facts = facts_from(SAMPLE)
    assert facts == {"duration": 123.456, "width": 1920, "height": 1080, "codec": "h264"}


def test_facts_ignore_broken_values() -> None:
    facts = facts_from({"format": {"duration": "not-a-number"}, "streams": "broken"})
    assert facts == {}


def test_accepts_video_media_types() -> None:
    extractor = FfprobeExtractor()
    assert extractor.accepts("video/mp4")
    assert extractor.accepts("application/octet-stream")
    assert not extractor.accepts("text/plain")
    assert extractor.version == VERSION
    assert "ffprobe" in extractor.describe()


def test_extract_runs_ffprobe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(SAMPLE).encode(), b"")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/ffprobe")
    monkeypatch.setattr("subprocess.run", fake_run)

    facts = FfprobeExtractor().extract(b"\x00\x00", "video/mp4")

    assert facts["duration"] == 123.456
    assert calls and calls[0][0] == "/usr/bin/ffprobe"
    assert "-show_streams" in calls[0]


def test_missing_ffprobe_is_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(FfprobeError, match="не найден"):
        FfprobeExtractor().extract(b"data", "video/mp4")


def test_failed_run_reports_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(command, 1, b"", b"moov atom not found")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/ffprobe")
    monkeypatch.setattr("subprocess.run", fake_run)
    with pytest.raises(FfprobeError, match="moov atom"):
        FfprobeExtractor().extract(b"data", "video/mp4")


def test_empty_bytes_rejected() -> None:
    with pytest.raises(FfprobeError, match="пустые байты"):
        FfprobeExtractor().extract(b"", "video/mp4")


def test_factory_reads_options() -> None:
    extractor = create({"executable": "/opt/ffprobe", "timeout": 5})
    assert extractor.executable == "/opt/ffprobe"
    assert extractor.timeout == 5
    assert create({}).executable == "ffprobe"
    assert plugin()["requires_contract"] == ">=8,<9"
