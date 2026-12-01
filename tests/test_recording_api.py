from types import SimpleNamespace
import asyncio

import pytest
from fastapi import HTTPException

from open_bos_stream.api import recording
from open_bos_stream.core import container


@pytest.mark.parametrize(
    "endpoint",
    [
        recording.play,
        recording.download,
    ],
)
def test_missing_recording_returns_404(
    monkeypatch: pytest.MonkeyPatch,
    endpoint,
) -> None:
    library = SimpleNamespace(get_file=lambda _filename: None)
    user = {"username": "x", "role": "superadmin"}

    with pytest.raises(HTTPException) as error:
        asyncio.run(endpoint("missing.mp4", user=user, library=library, config=container.config))

    assert error.value.status_code == 404
    assert error.value.detail == "Aufnahme nicht gefunden."


@pytest.mark.parametrize("endpoint", ["download", "view"])
def test_missing_snapshot_returns_404(endpoint) -> None:
    """Wie bei den Aufnahmen: fehlende Datei → 404 (früher 200 mit success=False)."""

    from open_bos_stream.api import snapshot

    library = SimpleNamespace(get_file=lambda _filename: None)
    user = {"username": "x", "role": "superadmin"}

    with pytest.raises(HTTPException) as error:
        asyncio.run(getattr(snapshot, endpoint)(
            "missing.jpg", user=user, library=library, config=container.config,
        ))

    assert error.value.status_code == 404
    assert error.value.detail == "Snapshot nicht gefunden."
