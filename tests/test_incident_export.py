"""Einsatzpaket: ZIP mit Bericht, Verlauf, Karte, Medien und Prüfsummen."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime

import pytest

from open_bos_stream.core import container
from open_bos_stream.incidents.export import Entry, log_csv, stream_zip
from open_bos_stream.media.library import MediaLibrary
from open_bos_stream.recording.library import RecordingLibrary
from open_bos_stream.snapshot.library import SnapshotLibrary
from tests.test_incidents import api  # noqa: F401
from tests.test_organizations import auth  # noqa: F401


SQUARE = {"type": "Polygon", "coordinates": [[[9.0, 53.0], [9.01, 53.0], [9.01, 53.01], [9.0, 53.0]]]}


def unpack(data: bytes) -> dict[str, bytes]:
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert archive.testzip() is None
    return {name.split("/", 1)[1]: archive.read(name) for name in archive.namelist()}


@pytest.fixture
def ended(api, tmp_path, monkeypatch):  # noqa: F811
    recordings = RecordingLibrary(str(tmp_path / "recordings"))
    snapshots = SnapshotLibrary(str(tmp_path / "snapshots"))
    monkeypatch.setattr(container, "recording_library", recordings)
    monkeypatch.setattr(container, "snapshot_library", snapshots)
    monkeypatch.setattr(container, "media_library", MediaLibrary(recordings, snapshots))
    api.login("b-team")
    created = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"], "keyword": "Suche", "latitude": 53.0, "longitude": 9.0,
    }).json()["incident"]
    url = f"/api/incidents/{created['id']}"
    api.post(f"{url}/map/items", json={"name": "B2", "geometry": SQUARE})
    api.post(f"{url}/sources", json={"source_id": "b1"})
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    api.video = f"recording_b1_{stamp}.mp4"
    api.image = f"snapshot_b1_{stamp}.jpg"
    (tmp_path / "recordings" / api.video).write_bytes(b"video" * 1000)
    (tmp_path / "snapshots" / api.image).write_bytes(b"bild")
    api.url = url
    api.code = created["code"]
    return api


def end(client) -> None:
    client.login("b-team")
    assert client.post(f"{client.url}/status", json={"status": "ended"}).status_code == 200


def test_only_lead_admins_after_the_end(ended) -> None:
    ended.login("kreis")
    assert ended.get(f"{ended.url}/export").status_code == 422  # läuft noch
    end(ended)
    for user in ("b-team", "b-zuschauer", "a-admin"):
        ended.login(user)
        assert ended.get(f"{ended.url}/export").status_code in (403, 404), user
        assert ended.get(f"{ended.url}/export.zip").status_code in (403, 404), user


def test_package_contains_everything_with_checksums(ended) -> None:
    end(ended)
    ended.login("kreis")
    overview = ended.get(f"{ended.url}/export").json()
    assert overview["videos"] == {"count": 1, "bytes": 5000}
    assert overview["snapshots"] == {"count": 1, "bytes": 4}
    assert overview["telemetry"] is False

    answer = ended.get(f"{ended.url}/export.zip")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/zip"
    assert f"einsatz_{ended.code}.zip" in answer.headers["content-disposition"]
    files = unpack(answer.content)
    assert set(files) == {
        "bericht.html", "verlauf.csv", "karte.geojson", "pruefsummen.sha256",
        f"aufnahmen/{ended.video}", f"snapshots/{ended.image}",
    }
    assert files[f"aufnahmen/{ended.video}"] == b"video" * 1000
    report = files["bericht.html"].decode()
    assert f'src="snapshots/{ended.image}"' in report and "/api/incidents/" not in report
    assert "Einsatzpaket heruntergeladen" in files["verlauf.csv"].decode("utf-8-sig")
    names = [item["properties"]["name"] for item in json.loads(files["karte.geojson"])["features"]]
    assert names == ["Einsatzort", "B2"]
    for line in files["pruefsummen.sha256"].decode().splitlines():
        digest, name = line.split("  ", 1)
        assert hashlib.sha256(files[name]).hexdigest() == digest
    # Der normale Bericht zeigt die Bilder weiter vom Server.
    assert f'src="{ended.url}/media/{ended.image}"' in ended.get(f"{ended.url}/report").text


def test_media_can_be_left_out(ended) -> None:
    end(ended)
    ended.login("kreis")
    files = unpack(ended.get(f"{ended.url}/export.zip?videos=false&snapshots=false").content)
    assert set(files) == {"bericht.html", "verlauf.csv", "karte.geojson", "pruefsummen.sha256"}
    assert "<img" not in files["bericht.html"].decode()


def test_vanished_file_is_reported(tmp_path) -> None:
    files = unpack(b"".join(stream_zip("x", [Entry("aufnahmen/weg.mp4", path=tmp_path / "weg.mp4")])))
    assert "aufnahmen/weg.mp4" in files["fehlende-dateien.txt"].decode()


def test_large_files_are_streamed_in_pieces(tmp_path) -> None:
    big = tmp_path / "gross.mp4"
    big.write_bytes(bytes(5 * 1024 * 1024))
    parts = list(stream_zip("x", [Entry("gross.mp4", path=big)]))
    assert max(map(len, parts)) < 3 * 1024 * 1024
    assert len(unpack(b"".join(parts))["gross.mp4"]) == big.stat().st_size


def test_log_has_no_formulas() -> None:
    text = log_csv([{"at": "2026-11-28T10:00:00+01:00", "text": "=1+1", "actor": "@x"}])
    assert "'=1+1;'@x" in text


def test_video_plays_from_the_compatible_copy(ended, tmp_path, monkeypatch) -> None:
    """Im Einsatz öffnet ein Video im Browser statt als Download (iOS-App)."""

    copy = tmp_path / "kompatibel.mp4"
    copy.write_bytes(b"h264")
    prepared = []

    class Cache:
        def prepare(self, file):
            prepared.append(file.name)
            return copy

    monkeypatch.setattr(container, "playback_cache", Cache())
    answer = ended.get(f"{ended.url}/media/{ended.video}?play=1")
    assert answer.status_code == 200 and answer.content == b"h264"
    assert answer.headers["content-type"] == "video/mp4"
    assert "attachment" not in answer.headers.get("content-disposition", "")
    assert prepared == [ended.video]
    # Ohne play bleibt es beim Original, Snapshots werden nie aufbereitet.
    assert ended.get(f"{ended.url}/media/{ended.video}").content == b"video" * 1000
    assert ended.get(f"{ended.url}/media/{ended.image}?play=1").content == b"bild"
    assert prepared == [ended.video]
