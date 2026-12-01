"""Alle Dateien neben der Konfiguration folgen OPEN_BOS_STREAM_CONFIG.

Früher legten einzelne Dienste ihre Dateien fest unter ``config/`` relativ
zum Arbeitsverzeichnis ab. Eine zweite Instanz (und die Testsuite) öffnete
dadurch still die Datenbank und das Signier-Geheimnis der ersten.
"""

import os
from pathlib import Path

from open_bos_stream.core import paths
from open_bos_stream.core.container import (
    auth_service,
    documents_directory,
    guest_link_store,
    notification_service,
    push_service,
    server_event_log,
)
from open_bos_stream.dji.config import config_path as dji_config_path
from open_bos_stream.system.backup_status import status_path


def test_config_dir_follows_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.CONFIG_ENV, str(tmp_path / "stream.yaml"))

    assert paths.config_dir() == tmp_path
    assert paths.config_path("open-bos.db") == tmp_path / "open-bos.db"
    assert dji_config_path() == tmp_path / "dji.yaml"
    assert status_path() == tmp_path / "backup_status.json"


def test_config_dir_default_without_environment(monkeypatch):
    monkeypatch.delenv(paths.CONFIG_ENV, raising=False)

    assert paths.config_file() == Path("config/stream.yaml")


def test_services_use_test_config_dir():
    config_dir = Path(os.environ[paths.CONFIG_ENV]).parent

    files = {
        "users": auth_service.users_file,
        "secret": auth_service.secret_file,
        "setup": auth_service.setup_code_file,
        "revoked": auth_service.revoked_file,
        "database": auth_service.org.db.path,
        "guest_links": guest_link_store._path,
        "event_log": server_event_log._path,
        "notifications": notification_service._secret_file,
        "webpush": push_service._key_file,
        "documents": documents_directory,
    }
    for name, path in files.items():
        assert Path(path).parent == config_dir, name


def test_package_files_independent_of_working_directory():
    assert (paths.TEMPLATES_DIR / "index.html").is_file()
    assert (paths.STATIC_DIR / "js" / "service-worker.js").is_file()
    assert paths.STATIC_DIR.is_absolute()


def test_importing_the_app_builds_nothing(tmp_path) -> None:
    """Erst der Start baut den Container; der Import liest und schreibt nichts.

    In einem eigenen Prozess, weil der Container dieser Testsitzung schon
    gebaut ist.
    """

    import subprocess
    import sys
    import textwrap

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    fixture = Path(__file__).parent / "fixtures" / "stream.yaml"
    original = fixture.read_bytes()
    (config_dir / "stream.yaml").write_bytes(original)
    script = textwrap.dedent("""
        import json, os
        from pathlib import Path
        import open_bos_stream.main
        from open_bos_stream.core import container
        directory = Path(os.environ["OPEN_BOS_STREAM_CONFIG"]).parent
        before = {"built": container.built(), "files": sorted(p.name for p in directory.iterdir())}
        container.auth_service  # erster Zugriff baut
        after = {"built": container.built(), "same": container.current() is container.current()}
        print(json.dumps({"before": before, "after": after}))
    """)
    environment = {
        **os.environ,
        "OPEN_BOS_STREAM_CONFIG": str(config_dir / "stream.yaml"),
        # Der Unterprozess läuft woanders; das Paket kommt aus diesem Checkout.
        "PYTHONPATH": str(paths.PACKAGE_DIR.parent),
    }
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, env=environment,
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    import json

    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["before"] == {"built": False, "files": ["stream.yaml"]}
    assert data["after"] == {"built": True, "same": True}


def test_replaced_services_reach_late_lookups(monkeypatch) -> None:
    """Ein am Modul ersetzter Dienst gilt auch für Nachschlagen zur Laufzeit
    (hier: DJI-Laufzeit liest den Einsatzdienst); undo stellt ihn wieder her."""

    from open_bos_stream.core import container

    original = container.incident_service
    with monkeypatch.context() as patch:
        marker = object()
        patch.setattr(container, "incident_service", marker)
        assert container.incident_service is marker
        assert container.dji._incidents() is marker
        # Die Instanz selbst bleibt unverändert.
        assert container.current().incident_service is original
    assert container.incident_service is original
    assert container.dji._incidents() is original
