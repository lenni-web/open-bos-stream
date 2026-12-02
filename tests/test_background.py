"""Hintergrundaufgaben: gesammelt starten und sauber beenden."""

import asyncio

from open_bos_stream.core import background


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
        "notification_loop", "load_history_loop",
    }
