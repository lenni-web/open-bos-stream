"""Hintergrundaufgaben: gesammelt starten und sauber beenden."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

from open_bos_stream.core import background, container


def test_start_runs_every_loop_and_stop_cancels_them(monkeypatch) -> None:
    started: list[str] = []

    def endless(name: str):
        async def loop() -> None:
            started.append(name)
            await asyncio.Event().wait()

        loop.__name__ = name
        return loop

    monkeypatch.setattr(background, "LOOPS", (endless("a"), endless("b")))

    async def run() -> list[asyncio.Task]:
        tasks = background.start()
        await asyncio.sleep(0)
        await background.stop(tasks)
        return tasks

    tasks = asyncio.run(run())
    assert sorted(started) == ["a", "b"]
    assert [task.get_name() for task in tasks] == ["a", "b"]
    assert all(task.cancelled() for task in tasks)


def test_known_loops_are_registered() -> None:
    names = {loop.__name__ for loop in background.LOOPS}
    assert names == {
        "automatic_recording_loop", "storage_protection_loop",
        "notification_loop", "load_history_loop", "playback_catch_up_loop",
        "flight_log_loop",
    }


def test_playback_catch_up_runs_at_next_night() -> None:
    evening = datetime(2026, 12, 5, 22, 30)
    assert background.seconds_until_hour(3, evening) == 4.5 * 3600
    night = datetime(2026, 12, 6, 3, 0)
    assert background.seconds_until_hour(3, night) == 24 * 3600


def test_playback_catch_up_uses_recording_directory(monkeypatch, tmp_path) -> None:
    calls = []

    class Cache:
        def schedule_missing(self, directory, *, max_age):
            calls.append((directory, max_age))
            return 2

    monkeypatch.setattr(container, "playback_cache", Cache(), raising=False)
    monkeypatch.setattr(
        container, "recording_library", SimpleNamespace(directory=tmp_path),
        raising=False,
    )

    assert background.catch_up_playback_copies() == 2
    assert calls == [(tmp_path, 21 * 24 * 60 * 60)]
