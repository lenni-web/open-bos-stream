from __future__ import annotations

from open_bos_stream.system.load_history import LoadHistory


class Fake:
    def __init__(self) -> None:
        self.now = 1000.0
        self.total = 0.0
        self.idle = 0.0
        self.ram = 40.0

    def cpu(self) -> tuple[float, float]:
        return self.total, self.idle

    def step(self, seconds: float, busy_share: float) -> None:
        self.now += seconds
        self.total += seconds
        self.idle += seconds * (1 - busy_share)


def history(fake: Fake) -> LoadHistory:
    return LoadHistory(
        window=60,
        interval=10,
        clock=lambda: fake.now,
        cpu_reader=fake.cpu,
        ram_reader=lambda: fake.ram,
    )


def test_first_sample_only_sets_baseline_and_cpu_comes_from_deltas() -> None:
    fake = Fake()
    item = history(fake)
    item.sample()
    assert item.snapshot()["samples"] == []

    fake.step(10, 0.25)
    item.sample()
    fake.step(10, 0.9)
    fake.ram = 55.5
    item.sample()

    samples = item.snapshot()["samples"]
    assert [sample[1:] for sample in samples] == [[25.0, 40.0], [90.0, 55.5]]


def test_only_the_window_is_kept() -> None:
    fake = Fake()
    item = history(fake)
    item.sample()
    for _ in range(12):
        fake.step(10, 0.5)
        item.sample()

    snapshot = item.snapshot()
    assert snapshot["window"] == 60
    assert len(snapshot["samples"]) == 7
    assert snapshot["now"] - snapshot["samples"][0][0] <= 60


def test_counter_reset_is_skipped() -> None:
    fake = Fake()
    item = history(fake)
    fake.total = 500.0
    item.sample()
    fake.total = 100.0
    fake.now += 10
    item.sample()
    assert item.snapshot()["samples"] == []
