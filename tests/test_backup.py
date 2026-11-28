from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import tarfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from open_bos_stream.notifications.monitor import NotificationMonitor
from open_bos_stream.system.backup_status import backup_health


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("obs_backup", ROOT / "scripts" / "open-bos-backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


@pytest.fixture
def server(tmp_path: Path):
    install, etc, target = tmp_path / "opt", tmp_path / "etc", tmp_path / "backups"
    (install / "config" / "documents").mkdir(parents=True)
    versions = install / "src/open_bos_stream/db/migrations/versions"
    versions.mkdir(parents=True)
    (versions / "0001.py").write_text('revision = "0001_start"\n')
    (install / "src/open_bos_stream/version.py").write_text('VERSION = "9.9.9"\n')
    etc.mkdir()
    (etc / "server.env").write_text("PUBLIC_DOMAIN=alt.example\n")
    config = install / "config"
    (config / "stream.yaml").write_text("sources: []\n")
    (config / "auth.secret").write_bytes(b"geheim")
    os.chmod(config / "auth.secret", 0o600)
    (config / "documents" / "a.pdf").write_bytes(b"%PDF a")
    (config / "stream.example.yaml").write_text("beispiel\n")
    live = sqlite3.connect(config / "open-bos.db")
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE alembic_version (version_num TEXT)")
    live.execute("INSERT INTO alembic_version VALUES ('0001_start')")
    live.execute("CREATE TABLE incidents (name TEXT)")
    live.execute("INSERT INTO incidents VALUES ('erster')")
    live.commit()
    yield install, etc, target, live
    live.close()


def names(database: Path) -> list[str]:
    connection = sqlite3.connect(database)
    try:
        return [row[0] for row in connection.execute("SELECT name FROM incidents ORDER BY name")]
    finally:
        connection.close()


def test_backup_of_running_database_and_restore(server) -> None:
    install, etc, target, live = server
    config = install / "config"
    live.execute("INSERT INTO incidents VALUES ('noch im WAL')")
    live.commit()
    archive = backup.create(install, target, etc)

    assert oct(archive.stat().st_mode & 0o777) == "0o600" and oct(target.stat().st_mode & 0o777) == "0o700"
    manifest = backup.check(archive)
    assert manifest["version"] == "9.9.9" and manifest["revision"] == "0001_start"
    assert {"config/open-bos.db", "config/auth.secret", "config/documents/a.pdf", "etc/server.env"} <= set(manifest["files"])
    assert "config/stream.example.yaml" not in manifest["files"]
    assert json.loads((config / "backup_status.json").read_text())["ok"] is True

    live.execute("DELETE FROM incidents")
    live.commit()
    live.close()
    (config / "documents" / "a.pdf").unlink()
    (config / "documents" / "neu.pdf").write_bytes(b"neu")
    (config / "auth.secret").write_bytes(b"anders")
    (etc / "server.env").write_text("PUBLIC_DOMAIN=neu.example\n")
    backup.restore(archive, install, etc)

    assert names(config / "open-bos.db") == ["erster", "noch im WAL"]
    assert (config / "auth.secret").read_bytes() == b"geheim"
    assert oct((config / "auth.secret").stat().st_mode & 0o777) == "0o600"
    assert sorted(item.name for item in (config / "documents").iterdir()) == ["a.pdf"]
    assert "neu.example" in (etc / "server.env").read_text()  # nur mit --with-system
    backup.restore(archive, install, etc, with_system=True)
    assert "alt.example" in (etc / "server.env").read_text()


def test_newer_and_damaged_backups_are_refused(server, tmp_path: Path) -> None:
    install, etc, target, _ = server
    archive = backup.create(install, target, etc)
    (install / "src/open_bos_stream/db/migrations/versions/0001.py").write_text('revision = "0000"\n')
    with pytest.raises(backup.BackupError, match="neueren"):
        backup.restore(archive, install, etc)
    broken = tmp_path / "kaputt.tar.gz"
    broken.write_bytes(archive.read_bytes()[: archive.stat().st_size // 2])
    with pytest.raises(backup.BackupError):
        backup.check(broken)
    evil = tmp_path / "boese.tar.gz"
    (tmp_path / "x").write_bytes(b"x")
    manifest = {"format": 1, "files": {"config/../../x": {"sha256": "0", "mode": 0o600}}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with tarfile.open(evil, "w:gz") as tar:
        tar.add(tmp_path / "manifest.json", "manifest.json")
        tar.add(tmp_path / "x", "config/../../x")
    with pytest.raises(backup.BackupError, match="Unzulässig"):
        backup.check(evil)


def test_links_are_not_followed_and_media_is_optional(server, tmp_path: Path) -> None:
    install, etc, target, _ = server
    (tmp_path / "fremd").write_text("nicht sichern")
    (install / "config" / "link").symlink_to(tmp_path / "fremd")
    (install / "recordings").mkdir()
    (install / "recordings" / "r.mp4").write_bytes(b"video")
    archive = backup.create(install, target, etc)
    assert "config/link" not in backup.check(archive)["files"]
    assert not (target / "media").exists()
    backup.create(install, target, etc, with_media=True, now=datetime.now() + timedelta(seconds=2))
    (install / "recordings" / "r.mp4").unlink()
    backup.create(install, target, etc, with_media=True, now=datetime.now() + timedelta(seconds=4))
    assert (target / "media" / "recordings" / "r.mp4").read_bytes() == b"video"


def test_retention_by_kind(tmp_path: Path) -> None:
    start = datetime(2026, 11, 28, 3, 20)
    for days in range(100):
        stamp = (start - timedelta(days=days)).strftime("%Y%m%d-%H%M%S")
        (tmp_path / f"open-bos-{stamp}-daily.tar.gz").touch()
    for number in range(8):
        (tmp_path / f"open-bos-2026010{number + 1}-000000-update.tar.gz").touch()
    (tmp_path / "fremde-datei").touch()
    backup.prune(tmp_path)

    daily = sorted(tmp_path.glob("*-daily.tar.gz"))
    assert 19 <= len(daily) <= 22  # 14 Tage und ältere Wochenstände
    assert daily[-1].name.startswith("open-bos-20261128")
    assert len(list(tmp_path.glob("*-update.tar.gz"))) == 5
    assert (tmp_path / "fremde-datei").exists()


def test_status_and_notification(server, tmp_path: Path) -> None:
    install, etc, target, _ = server
    path = install / "config" / "backup_status.json"
    assert backup_health(path)["state"] == "never" and not backup_health(path)["problem"]
    backup.create(install, target, etc)
    assert backup_health(path)["state"] == "ok"
    later = datetime.now().astimezone() + timedelta(hours=49)
    assert backup_health(path, later)["state"] == "stale"

    blocked = tmp_path / "datei"
    blocked.write_text("kein Verzeichnis")
    with pytest.raises(backup.BackupError):
        backup.create(install, blocked, etc)
    health = backup_health(path)
    assert health["state"] == "failed" and health["last_success"]

    monitor = NotificationMonitor()
    base = {"services": {"mediamtx": {"online": True}}, "backup": health}
    assert not [item for item in monitor.evaluate(base, 0) if item.event == "backup_problem"]
    assert [item.event for item in monitor.evaluate(base, 61)] == ["backup_problem"]
    healed = base | {"backup": {"problem": False}}
    assert monitor.evaluate(healed, 120)[0].recovery


def test_update_and_install_use_the_backup() -> None:
    update = (ROOT / "scripts" / "update.sh").read_text()
    assert update.index("create --kind update") < update.index('"${SCRIPT_DIR}/deploy.sh"')
    install = (ROOT / "scripts" / "install-service.sh").read_text()
    assert '"${SYSTEM_HELPER_DIR}/backup"' in install and "open-bos-backup.timer" in install
    service = (ROOT / "scripts" / "open-bos-backup.service").read_text()
    assert "/usr/local/libexec/open-bos-stream/backup create --kind daily" in service
