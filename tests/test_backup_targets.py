from __future__ import annotations

import http.server
import os
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from open_bos_stream.system.backup_status import backup_health
from test_backup import ROOT, backup, server  # noqa: F401


targets = backup.backup_targets
PASSWORD = "sehr-geheimes-passwort"


@pytest.fixture(autouse=True)
def fake_gpg(monkeypatch, request):
    """gpg gibt es nicht auf jedem Entwicklungsrechner; ein Test nutzt das echte."""

    if "echtes_gpg" in request.keywords:
        return

    def seal(source: Path, destination: Path, passphrase: str) -> None:
        destination.write_bytes(b"VERSCHLUESSELT" + source.read_bytes()[::-1])

    monkeypatch.setattr(targets, "encrypt", seal)


def configure(etc: Path, **sections) -> None:
    parser = targets.read_config(etc)
    parser["verschluesselung"] = {"passwort": PASSWORD}
    for name, values in sections.items():
        parser[name] = values
    targets.write_config(etc, parser)


def mounted(path: Path) -> Path:
    path.mkdir(exist_ok=True)
    (path / targets.MARKER).touch()
    return path


class WebDav(http.server.BaseHTTPRequestHandler):
    """Kleiner Nachbau: Ordner und Dateien im Speicher."""

    files: dict[str, bytes] = {}
    folders: set[str] = set()

    def log_message(self, *args):
        pass

    def _answer(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _begin(self) -> str | None:
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.headers.get("Authorization", "").startswith("Basic "):
            self._answer(401)
            return None
        if self.headers["Authorization"] == "Basic d3Jvbmc6ZmFsc2No":  # wrong:falsch
            self._answer(401)
            return None
        self.data = data
        return unquote(self.path).strip("/")

    def do_MKCOL(self):
        if (path := self._begin()) is not None:
            existed = path in self.folders
            self.folders.add(path)
            self._answer(405 if existed else 201)

    def do_PUT(self):
        if (path := self._begin()) is not None:
            self.files[path] = self.data
            self._answer(201)

    def do_DELETE(self):
        if (path := self._begin()) is not None:
            self._answer(204 if self.files.pop(path, None) is not None else 404)

    def do_PROPFIND(self):
        if (path := self._begin()) is None:
            return
        inside = {name: data for name, data in self.files.items() if name.rpartition("/")[0] == path}
        if not inside and path not in self.folders:
            return self._answer(404)
        entries = [f"<d:response><d:href>/{quote(path)}/</d:href><d:propstat><d:prop>"
                   "<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"]
        for name, data in inside.items():
            entries.append(f"<d:response><d:href>/{quote(name)}</d:href><d:propstat><d:prop><d:resourcetype/>"
                           f"<d:getcontentlength>{len(data)}</d:getcontentlength></d:prop></d:propstat></d:response>")
        self._answer(207, f'<d:multistatus xmlns:d="DAV:">{"".join(entries)}</d:multistatus>'.encode())


@pytest.fixture
def webdav():
    WebDav.files, WebDav.folders = {}, set()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), WebDav)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_nextcloud_and_folder_receive_only_encrypted_copies(server, webdav, tmp_path: Path) -> None:  # noqa: F811
    install, etc, target, _ = server
    disk = mounted(tmp_path / "nas")
    configure(
        etc,
        nextcloud={"art": "nextcloud", "url": webdav, "benutzer": "obos", "passwort": "app%pw",
                   "ordner": "Open BOS/Sicherung"},
        nas={"art": "ordner", "pfad": str(disk)},
    )
    assert oct((etc / targets.CONFIG_NAME).stat().st_mode & 0o777) == "0o600"
    archive = backup.create(install, target, etc)

    remote = f"remote.php/dav/files/obos/Open BOS/Sicherung/{archive.name}.gpg"
    assert list(WebDav.files) == [remote]
    assert WebDav.files[remote].startswith(b"VERSCHLUESSELT")
    assert sorted(item.name for item in disk.iterdir()) == [targets.MARKER, f"{archive.name}.gpg"]
    health = backup_health(install / "config" / "backup_status.json")
    assert health["state"] == "ok" and [item["ok"] for item in health["external"]] == [True, True]
    assert PASSWORD not in (install / "config" / "backup_status.json").read_text()
    assert not list(target.glob(".senden.*"))


def test_failing_target_keeps_backup_and_is_reported(server, tmp_path: Path) -> None:  # noqa: F811
    install, etc, target, _ = server
    status = install / "config" / "backup_status.json"
    disk = mounted(tmp_path / "nas")
    configure(etc, nas={"art": "ordner", "pfad": str(disk)})
    backup.create(install, target, etc)
    reached = backup_health(status)["external"][0]["last_success"]

    (disk / targets.MARKER).unlink()  # Speicher nicht mehr eingehängt
    archive = backup.create(install, target, etc, now=datetime.now() + timedelta(seconds=2))
    assert archive.exists() and not (disk / f"{archive.name}.gpg").exists()
    health = backup_health(status)
    assert health["state"] == "external" and health["problem"]
    assert "nicht eingehängt" in health["message"] and health["external"][0]["last_success"] == reached
    assert backup.report_external(install) == 2

    # Vor einem Update wird nicht übertragen, der Stand der Ziele bleibt stehen.
    backup.create(install, target, etc, kind="update", now=datetime.now() + timedelta(seconds=4))
    assert backup_health(status)["state"] == "external"


def test_stale_copy_and_unreadable_settings(server) -> None:  # noqa: F811
    install, etc, target, _ = server
    status = install / "config" / "backup_status.json"
    backup.write_status(
        install, ok=True, last_success=datetime.now().astimezone().isoformat(),
        external=[{"name": "nas", "ok": True, "last_success": "2026-01-01T00:00:00+00:00"}],
    )
    assert "älter" in backup_health(status)["message"]
    (etc / targets.CONFIG_NAME).write_text("passwort ohne abschnitt = streng-geheim\n")
    backup.create(install, target, etc)
    health = backup_health(status)
    assert health["state"] == "external" and "nicht lesbar" in health["message"]
    assert "streng-geheim" not in status.read_text()


def test_nothing_leaves_without_a_passphrase(server, tmp_path: Path) -> None:  # noqa: F811
    install, etc, target, _ = server
    disk = mounted(tmp_path / "nas")
    parser = targets.read_config(etc)
    parser["nas"] = {"art": "ordner", "pfad": str(disk)}
    targets.write_config(etc, parser)
    backup.create(install, target, etc)
    assert [item.name for item in disk.iterdir()] == [targets.MARKER]
    assert "Verschlüsselungspasswort" in backup_health(install / "config" / "backup_status.json")["message"]


def test_retention_applies_to_the_target(server, tmp_path: Path) -> None:  # noqa: F811
    install, etc, target, _ = server
    disk = mounted(tmp_path / "nas")
    configure(etc, nas={"art": "ordner", "pfad": str(disk)})
    for number in range(12):
        (disk / f"open-bos-202601{number + 1:02}-000000-manual.tar.gz.gpg").touch()
    (disk / "eigene-datei.gpg").touch()
    backup.create(install, target, etc)
    assert len(list(disk.glob("*-manual.tar.gz.gpg"))) == 10
    assert (disk / "eigene-datei.gpg").exists()


def test_media_is_sent_once_and_never_deleted(server, webdav) -> None:  # noqa: F811
    install, etc, target, _ = server
    configure(etc, wolke={"art": "webdav", "url": f"{webdav}/dav", "benutzer": "u", "passwort": "p",
                          "aufnahmen": "ja"})
    (install / "recordings" / "tag").mkdir(parents=True)
    done = install / "recordings" / "tag" / "flug 1.mp4"
    done.write_bytes(b"video")
    os.utime(done, (time.time() - 3600, time.time() - 3600))
    (install / "recordings" / "laeuft.mp4").write_bytes(b"wird noch geschrieben")
    evil = install / "recordings" / 'a";!id;".mp4'
    evil.write_bytes(b"x")
    os.utime(evil, (time.time() - 3600, time.time() - 3600))

    status = install / "config" / "backup_status.json"
    backup.create(install, target, etc)
    media = [name for name in WebDav.files if name.startswith("dav/media/")]
    assert media == ["dav/media/recordings/tag/flug 1.mp4.gpg"]
    item = backup_health(status)["external"][0]
    assert item["ok"] and "ungeeignetem Namen" in item["message"]

    done.unlink()
    backup.create(install, target, etc, now=datetime.now() + timedelta(seconds=2))
    assert media[0] in WebDav.files


def test_webdav_errors_and_plain_http(webdav) -> None:
    wrong = targets.Target("x", "webdav", {"url": webdav, "benutzer": "wrong", "passwort": "falsch"})
    with pytest.raises(targets.TargetError, match="App-Passwort"):
        targets.probe(wrong)
    targets.probe(targets.Target("x", "webdav", {"url": webdav, "benutzer": "u", "passwort": "p"}))
    assert not WebDav.files
    with pytest.raises(targets.TargetError, match="https"):
        targets.storage_for(targets.Target(
            "x", "nextcloud", {"url": "http://cloud.example.org", "benutzer": "u", "passwort": "p"}))


def test_smb_commands_keep_the_password_out_of_the_command_line(monkeypatch, tmp_path: Path) -> None:
    calls, secrets_seen = [], []

    def run(command, **_):
        calls.append(command)
        secrets_seen.append(Path(command[3]).read_text())
        listing = ("  .                                   D        0  Sun Nov 29 10:00:00 2026\n"
                   "  open-bos-1.tar.gz.gpg               A      123  Sun Nov 29 10:00:00 2026\n"
                   "\t\t61202244 blocks of size 4096. 100 blocks available\n")
        return type("R", (), {"returncode": 0, "stdout": listing, "stderr": ""})()

    monkeypatch.setattr(targets, "_run", run)
    storage = targets.storage_for(targets.Target("nas", "smb", {
        "server": "192.168.1.10", "freigabe": "backup", "ordner": "open-bos", "benutzer": "u",
        "passwort": "streng-geheim"}))
    local = tmp_path / "paket.gpg"
    local.write_bytes(b"x")
    storage.put(local, "media/a.gpg")
    assert [call[-1] for call in calls] == [
        'mkdir "open-bos"', 'mkdir "open-bos\\media"', f'put "{local}" "open-bos\\media\\a.gpg"']
    assert storage.listing() == {"open-bos-1.tar.gz.gpg": 123}
    assert all("streng-geheim" not in " ".join(call) for call in calls)
    assert all("password = streng-geheim" in text for text in secrets_seen)
    for bad in ('a";!id;".mp4', "../x", "a\nb", "-x"):
        with pytest.raises(targets.TargetError):
            storage.put(local, bad)


SFTP_SERVER = Path("/usr/libexec/sftp-server")
if not SFTP_SERVER.exists():
    SFTP_SERVER = Path("/usr/lib/openssh/sftp-server")


@pytest.mark.skipif(not (shutil.which("sftp") and SFTP_SERVER.exists()), reason="sftp fehlt")
def test_sftp_against_the_real_client(monkeypatch, tmp_path: Path) -> None:
    """Echtes sftp, mit lokalem sftp-server statt SSH-Verbindung."""

    original = targets._run

    def local_server(command, **options):
        return original(["sftp", "-b", "-", "-D", str(SFTP_SERVER)], **options)

    monkeypatch.setattr(targets, "_run", local_server)
    root = tmp_path / "ziel ordner"
    root.mkdir()
    target = targets.Target("nas", "sftp", {
        "server": "nas", "benutzer": "u", "schluessel": str(tmp_path / "key"), "ordner": f"{root}/open-bos"})
    storage = targets.storage_for(target)
    assert storage.listing() == {}
    local = tmp_path / "paket.gpg"
    local.write_bytes(b"12345")
    storage.put(local, "media/recordings/flug 1.gpg")
    storage.put(local, "media/recordings/flug 1.gpg")  # Überschreiben
    assert storage.listing("media/recordings") == {"flug 1.gpg": 5}
    storage.delete("media/recordings/flug 1.gpg")
    assert storage.listing("media/recordings") == {}
    targets.probe(target)


@pytest.mark.echtes_gpg
@pytest.mark.skipif(not shutil.which("gpg"), reason="gpg fehlt")
def test_real_gpg_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "klar"
    source.write_bytes(os.urandom(4096))
    targets.encrypt(source, tmp_path / "zu", PASSWORD)
    targets.decrypt(tmp_path / "zu", tmp_path / "offen", PASSWORD)
    assert (tmp_path / "offen").read_bytes() == source.read_bytes()
    with pytest.raises(targets.TargetError):
        targets.decrypt(tmp_path / "zu", tmp_path / "falsch", "ein-anderes-passwort")


def test_setup_asks_and_stores_a_target(tmp_path: Path, monkeypatch, capsys) -> None:
    etc, disk = tmp_path / "etc", tmp_path / "platte"
    disk.mkdir()
    answers = iter(["5", "platte", str(disk), "n", "notiert"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    monkeypatch.setattr(targets.getpass, "getpass", lambda *_: "")  # Passwort erzeugen lassen
    assert backup.main(["--etc-dir", str(etc), "targets", "add"]) == 0
    loaded, passphrase = targets.load(etc)
    assert [item.name for item in loaded] == ["platte"] and len(passphrase) == 29
    assert passphrase in capsys.readouterr().out
    assert backup.main(["--etc-dir", str(etc), "targets", "test"]) == 0
    assert backup.main(["--etc-dir", str(etc), "targets", "remove", "platte"]) == 0
    assert targets.load(etc)[0] == []


def test_installation_ships_the_targets_module() -> None:
    install = (ROOT / "scripts" / "install-service.sh").read_text()
    assert '"${SYSTEM_HELPER_DIR}/backup_targets.py"' in install
    packages = (ROOT / "scripts" / "install-dependencies.sh").read_text()
    assert all(name in packages for name in ("gnupg", "smbclient", "openssh-client"))
