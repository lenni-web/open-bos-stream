import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from open_bos_stream.recording.playback import RecordingPlaybackCache


def fake_ffmpeg(monkeypatch, commands: list[list[str]]) -> None:
    class FakeProcess:
        returncode = 0

        def __init__(self, command, **kwargs):
            commands.append(command)
            self.command = command

        def communicate(self):
            Path(self.command[-1]).write_bytes(b"compatible")
            return None, ""

    monkeypatch.setattr(
        "open_bos_stream.recording.playback.subprocess.Popen",
        FakeProcess,
    )


def fake_ffprobe(monkeypatch, *streams: tuple[str, str, str | None]) -> None:
    payload = {
        "streams": [
            {"codec_type": kind, "codec_name": codec, "pix_fmt": pix_fmt}
            for kind, codec, pix_fmt in streams
        ]
    }
    monkeypatch.setattr(
        "open_bos_stream.recording.playback.subprocess.run",
        lambda command, **kwargs: SimpleNamespace(stdout=json.dumps(payload)),
    )


def test_compatible_recording_is_cached(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "recording_test.mp4"
    source.write_bytes(b"original")
    commands: list[list[str]] = []

    fake_ffmpeg(monkeypatch, commands)
    cache = RecordingPlaybackCache(tmp_path)

    first = cache.prepare(source)
    second = cache.prepare(source)

    assert first == second
    assert first.read_bytes() == b"compatible"
    assert len(commands) == 1
    assert ["-c:v", "libx264"] == commands[0][
        commands[0].index("-c:v"):commands[0].index("-c:v") + 2
    ]
    assert ["-movflags", "+faststart"] == commands[0][
        commands[0].index("-movflags"):commands[0].index("-movflags") + 2
    ]

    cache.remove(source)
    assert not first.exists()


@pytest.mark.parametrize(
    ("streams", "converted"),
    [
        ([("video", "hevc", "yuv420p")], True),
        ([("video", "h264", "yuv420p10le")], True),
        ([("video", "h264", "yuv420p"), ("audio", "pcm_alaw", None)], True),
        ([("video", "h264", "yuv420p"), ("audio", "aac", None)], False),
        ([("video", "h264", "yuvj420p")], False),
    ],
)
def test_finished_recording_is_prepared_only_when_needed(
    monkeypatch, tmp_path: Path, streams, converted
) -> None:
    source = tmp_path / "recording_test.mp4"
    source.write_bytes(b"original")
    commands: list[list[str]] = []
    fake_ffmpeg(monkeypatch, commands)
    fake_ffprobe(monkeypatch, *streams)
    cache = RecordingPlaybackCache(tmp_path)

    cache.schedule(source).result(timeout=5)

    assert len(cache.entries()) == int(converted)
    assert len(commands) == int(converted)


def test_no_background_copy_when_storage_is_low(
    monkeypatch, tmp_path: Path
) -> None:
    source = tmp_path / "recording_test.mp4"
    source.write_bytes(b"original")
    commands: list[list[str]] = []
    fake_ffmpeg(monkeypatch, commands)
    fake_ffprobe(monkeypatch, ("video", "hevc", "yuv420p"))
    cache = RecordingPlaybackCache(tmp_path, has_capacity=lambda: False)

    cache.schedule(source).result(timeout=5)

    assert commands == []


def test_deleting_a_recording_cancels_its_conversion(
    monkeypatch, tmp_path: Path
) -> None:
    source = tmp_path / "recording_test.mp4"
    source.write_bytes(b"original")
    cache = RecordingPlaybackCache(tmp_path)
    terminated: list[bool] = []

    class DeletedWhileRunning:
        returncode = 0

        def __init__(self, command, **kwargs):
            self.command = command

        def terminate(self):
            terminated.append(True)

        def communicate(self):
            Path(self.command[-1]).write_bytes(b"half")
            cache.remove(source)
            return None, ""

    monkeypatch.setattr(
        "open_bos_stream.recording.playback.subprocess.Popen",
        DeletedWhileRunning,
    )
    fake_ffprobe(monkeypatch, ("video", "hevc", "yuv420p"))

    cache.schedule(source).result(timeout=5)

    assert terminated == [True]
    assert list((tmp_path / ".playback-cache").iterdir()) == []


def test_closed_cache_accepts_no_more_work(tmp_path: Path) -> None:
    cache = RecordingPlaybackCache(tmp_path)
    cache.close()

    assert cache.schedule(tmp_path / "recording_test.mp4") is None
