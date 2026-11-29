"""Externe Speicherziele der Datensicherung: NAS, Nextcloud, WebDAV, Ordner.

Gehört zu ``open-bos-backup.py`` und liegt auf dem Server als root-eigene
Kopie daneben. Nur Standardbibliothek; für die Übertragung werden die
Systemprogramme ``gpg``, ``smbclient`` und ``sftp`` benutzt.

Nach außen geht ausschließlich Verschlüsseltes. Die Ziele stehen mit ihren
Zugangsdaten in ``/etc/open-bos-stream/backup-targets.conf`` (nur root); die
Weboberfläche kann sie weder lesen noch ändern.
"""

from __future__ import annotations

import base64
import configparser
import getpass
import http.client
import io
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


CONFIG_NAME = "backup-targets.conf"
ENCRYPTION = "verschluesselung"
KINDS = {
    "smb": "NAS über Windows-Freigabe (SMB)",
    "sftp": "NAS oder zweiter Rechner über SSH (SFTP)",
    "nextcloud": "Nextcloud",
    "webdav": "anderer WebDAV-Speicher",
    "ordner": "eingehängter Ordner oder Festplatte",
}
REQUIRED = {
    "smb": ("server", "freigabe", "benutzer", "passwort"),
    "sftp": ("server", "benutzer", "schluessel"),
    "nextcloud": ("url", "benutzer", "passwort"),
    "webdav": ("url", "benutzer", "passwort"),
    "ordner": ("pfad",),
}
MARKER = ".open-bos-ziel"
SUFFIX = ".gpg"
# Aufnahmen, die gerade noch geschrieben werden, bleiben bis zum nächsten Lauf.
SETTLE_SECONDS = 600
SPARE = 100 * 1024 * 1024
TIMEOUT = 6 * 3600
# Namen landen in Befehlen von smbclient und sftp: nur Unbedenkliches zulassen.
SAFE_PART = re.compile(r"[\w .()+=,@-]+")
SAFE_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")


class TargetError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    kind: str
    options: dict = field(default_factory=dict)

    @property
    def media(self) -> bool:
        return self.options.get("aufnahmen", "").lower() in ("ja", "yes", "true", "1")


def safe_path(path: str) -> list[str]:
    """Zerlegt einen Zielpfad und lehnt alles Bedenkliche ab."""

    parts = [part for part in path.replace("\\", "/").split("/") if part]
    for part in parts:
        if part in (".", "..") or part.startswith("-") or not SAFE_PART.fullmatch(part):
            raise TargetError(f"Unzulässiger Name im Zielpfad: {part!r}")
    return parts


# --- Konfiguration -----------------------------------------------------------

def _parser() -> configparser.ConfigParser:
    return configparser.ConfigParser(interpolation=None, default_section="\0")


def read_config(etc: Path) -> configparser.ConfigParser:
    parser = _parser()
    path = etc / CONFIG_NAME
    if path.exists():
        try:
            parser.read_string(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, configparser.Error) as exc:
            # Die Meldung von configparser zitiert die Zeile, also evtl. ein Passwort.
            raise TargetError(f"{CONFIG_NAME} ist nicht lesbar ({type(exc).__name__}).") from None
    return parser


def write_config(etc: Path, parser: configparser.ConfigParser) -> None:
    etc.mkdir(parents=True, exist_ok=True)
    text = io.StringIO()
    text.write("# Externe Ziele der Datensicherung. Enthält Zugangsdaten.\n\n")
    parser.write(text)
    descriptor, temporary = tempfile.mkstemp(prefix=".targets.", dir=etc)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text.getvalue())
    os.chmod(temporary, 0o600)
    os.replace(temporary, etc / CONFIG_NAME)


def passphrase_of(parser: configparser.ConfigParser) -> str:
    return parser.get(ENCRYPTION, "passwort", fallback="")


def load(etc: Path) -> tuple[list[Target], str]:
    parser = read_config(etc)
    targets = []
    for name in parser.sections():
        if name == ENCRYPTION:
            continue
        options = dict(parser.items(name))
        kind = options.get("art", "")
        if not SAFE_NAME.fullmatch(name):
            raise TargetError(f"Unzulässiger Zielname: {name!r}")
        if kind not in KINDS:
            raise TargetError(f"Ziel „{name}“: unbekannte Art {kind!r}.")
        missing = [key for key in REQUIRED[kind] if not options.get(key)]
        if missing:
            raise TargetError(f"Ziel „{name}“: es fehlt {', '.join(missing)}.")
        targets.append(Target(name, kind, options))
    passphrase = passphrase_of(parser)
    if targets and len(passphrase) < 12:
        raise TargetError("Ohne Verschlüsselungspasswort (mindestens 12 Zeichen) wird nichts übertragen.")
    return targets, passphrase


# --- Verschlüsselung ---------------------------------------------------------

def _run(command: list[str], *, text_input: str = "", env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, input=text_input, capture_output=True, text=True, errors="replace",
            timeout=TIMEOUT, env=None if env is None else os.environ | env,
        )
    except FileNotFoundError:
        raise TargetError(f"Programm „{command[0]}“ ist nicht installiert.") from None
    except subprocess.TimeoutExpired:
        raise TargetError(f"„{command[0]}“ hat zu lange gebraucht.") from None


def _gpg(arguments: list[str], passphrase: str) -> None:
    with tempfile.TemporaryDirectory(prefix="open-bos-gpg.") as home:
        result = _run(
            ["gpg", "--homedir", home, "--batch", "--yes", "--quiet", "--no-symkey-cache",
             "--pinentry-mode", "loopback", "--passphrase-fd", "0", *arguments],
            text_input=passphrase + "\n",
        )
        if shutil.which("gpgconf"):
            _run(["gpgconf", "--homedir", home, "--kill", "all"])
    if result.returncode != 0:
        raise TargetError(f"gpg: {_last_line(result.stderr)}")


def encrypt(source: Path, destination: Path, passphrase: str) -> None:
    _gpg(["--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none",
          "--output", str(destination), str(source)], passphrase)


def decrypt(source: Path, destination: Path, passphrase: str) -> None:
    _gpg(["--output", str(destination), "--decrypt", str(source)], passphrase)


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200] if lines else "unbekannter Fehler"


# --- Ziele -------------------------------------------------------------------
# Jede Art kann dasselbe: hochladen (mit Ordnern), auflisten, löschen.
# Pfade sind relativ zum eingestellten Ordner und mit „/“ getrennt.

class FolderStorage:
    def __init__(self, target: Target):
        self.root = Path(target.options["pfad"])

    def _path(self, remote: str) -> Path:
        # Die Markierung liegt auf dem Speicher selbst. Fehlt sie, ist er nicht
        # eingehängt, und nichts darf auf der Serverplatte landen.
        if not (self.root / MARKER).is_file():
            raise TargetError(f"{self.root}: Speicher nicht eingehängt (Datei {MARKER} fehlt).")
        return self.root.joinpath(*safe_path(remote))

    def put(self, local: Path, remote: str) -> None:
        destination = self._path(remote)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(destination.parent).free < local.stat().st_size + SPARE:
            raise TargetError("Zu wenig Speicherplatz auf dem Ziel.")
        partial = destination.with_name(destination.name + ".teil")
        shutil.copyfile(local, partial)
        os.replace(partial, destination)

    def listing(self, folder: str = "") -> dict[str, int]:
        path = self._path(folder)
        if not path.is_dir():
            return {}
        return {item.name: item.stat().st_size for item in path.iterdir() if item.is_file()}

    def delete(self, remote: str) -> None:
        self._path(remote).unlink(missing_ok=True)


class SmbStorage:
    LINE = re.compile(r"^  (.+?)\s+([ADHNRS]*)\s+(\d+)\s+\w{3} \w{3}\s+\d+ \d\d:\d\d:\d\d \d{4}$")
    MISSING = ("NT_STATUS_NO_SUCH_FILE", "NT_STATUS_OBJECT_NAME_NOT_FOUND", "NT_STATUS_OBJECT_PATH_NOT_FOUND")

    def __init__(self, target: Target):
        options = target.options
        self.options = options
        server = safe_path(options["server"])
        share = options["freigabe"].strip("/\\")
        if len(server) != 1 or any(mark in share for mark in '/\\";'):
            raise TargetError("Server oder Freigabe ist ungültig.")
        self.service = f"//{server[0]}/{share}"
        self.folder = safe_path(options.get("ordner", ""))

    def _path(self, remote: str) -> list[str]:
        return self.folder + safe_path(remote)

    def _command(self, command: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory(prefix="open-bos-smb.") as work:
            # Zugangsdaten über eine Datei, damit sie nicht in der Prozessliste stehen.
            auth = Path(work) / "auth"
            lines = [f"username = {self.options['benutzer']}", f"password = {self.options['passwort']}"]
            if self.options.get("domaene"):
                lines.append(f"domain = {self.options['domaene']}")
            auth.touch(mode=0o600)
            auth.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return _run(["smbclient", self.service, "-A", str(auth), "-c", command])

    @staticmethod
    def _failed(result: subprocess.CompletedProcess) -> TargetError:
        return TargetError(f"NAS (SMB): {_last_line(result.stdout + result.stderr)}")

    def put(self, local: Path, remote: str) -> None:
        parts = self._path(remote)
        for depth in range(1, len(parts)):
            # Vorhandene Ordner melden einen Fehler; entscheidend ist das Hochladen.
            self._command('mkdir "{}"'.format("\\".join(parts[:depth])))
        result = self._command('put "{}" "{}"'.format(local, "\\".join(parts)))
        if result.returncode != 0:
            raise self._failed(result)

    def listing(self, folder: str = "") -> dict[str, int]:
        pattern = "\\".join(self._path(folder) + ["*"])
        result = self._command(f'ls "{pattern}"')
        if result.returncode != 0:
            if any(code in result.stdout + result.stderr for code in self.MISSING):
                return {}
            raise self._failed(result)
        found = {}
        for line in result.stdout.splitlines():
            match = self.LINE.match(line)
            if match and "D" not in match[2]:
                found[match[1]] = int(match[3])
        return found

    def delete(self, remote: str) -> None:
        result = self._command('del "{}"'.format("\\".join(self._path(remote))))
        if result.returncode != 0:
            raise self._failed(result)


class SftpStorage:
    def __init__(self, target: Target):
        options = target.options
        for key in ("server", "benutzer"):
            if options[key].startswith("-") or not SAFE_PART.fullmatch(options[key].replace(":", "")):
                raise TargetError(f"„{key}“ ist ungültig.")
        self.host = options["server"]
        self.user = options["benutzer"]
        self.port = str(int(options.get("port") or 22))
        self.key = options["schluessel"]
        self.known_hosts = options.get("bekannte_rechner") or str(Path(self.key).with_name("backup_known_hosts"))
        folder = options.get("ordner", "")
        self.absolute = folder.startswith("/")
        self.folder = safe_path(folder)

    def _path(self, remote: str) -> str:
        path = "/".join(self.folder + safe_path(remote))
        return ("/" + path) if self.absolute else path

    def _batch(self, commands: list[str]) -> subprocess.CompletedProcess:
        return _run(
            ["sftp", "-b", "-", "-P", self.port, "-i", self.key,
             "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=20",
             "-o", "ServerAliveInterval=30", "-o", "StrictHostKeyChecking=accept-new",
             "-o", f"UserKnownHostsFile={self.known_hosts}", f"{self.user}@{self.host}"],
            text_input="\n".join(commands) + "\n",
        )

    @staticmethod
    def _failed(result: subprocess.CompletedProcess) -> TargetError:
        return TargetError(f"SFTP: {_last_line(result.stderr)}")

    def put(self, local: Path, remote: str) -> None:
        path = self._path(remote)
        pieces = path.strip("/").split("/")[:-1]
        root = "/" if path.startswith("/") else ""
        # „-“ vor dem Befehl: Fehler (Ordner gibt es schon) wird übergangen.
        commands = [f'-mkdir "{root}{"/".join(pieces[:depth])}"' for depth in range(1, len(pieces) + 1)]
        commands += [f'put "{local}" "{path}.teil"', f'-rm "{path}"', f'rename "{path}.teil" "{path}"']
        result = self._batch(commands)
        if result.returncode != 0:
            raise self._failed(result)

    def listing(self, folder: str = "") -> dict[str, int]:
        result = self._batch([f'ls -ln "{self._path(folder) or "."}"'])
        if result.returncode != 0:
            if "not found" in result.stderr or "No such file" in result.stderr:
                return {}
            raise self._failed(result)
        found = {}
        for line in result.stdout.splitlines():
            fields = line.split(None, 8)
            if len(fields) == 9 and fields[0].startswith("-") and fields[4].isdigit():
                found[fields[8].rsplit("/", 1)[-1]] = int(fields[4])
        return found

    def delete(self, remote: str) -> None:
        result = self._batch([f'rm "{self._path(remote)}"'])
        if result.returncode != 0:
            raise self._failed(result)


class WebDavStorage:
    LOCAL = ("localhost", "127.0.0.1", "::1")

    def __init__(self, target: Target):
        options = target.options
        url = urlsplit(options["url"].rstrip("/"))
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in self.LOCAL):
            raise TargetError("Die Adresse muss mit https:// beginnen.")
        if not url.hostname or url.username:
            raise TargetError("Die Adresse ist ungültig.")
        self.secure = url.scheme == "https"
        self.host, self.port = url.hostname, url.port
        self.base = unquote(url.path).strip("/").split("/") if url.path.strip("/") else []
        if target.kind == "nextcloud":
            self.base += ["remote.php", "dav", "files", options["benutzer"]]
        self.folder = safe_path(options.get("ordner", ""))
        token = f"{options['benutzer']}:{options['passwort']}".encode()
        self.authorization = "Basic " + base64.b64encode(token).decode()

    def _url(self, parts: list[str], *, collection: bool = False) -> str:
        path = "/" + "/".join(quote(part, safe="") for part in self.base + parts)
        return path.rstrip("/") + "/" if collection else path

    def _request(self, method: str, path: str, *, body=None, headers: dict | None = None) -> tuple[int, bytes]:
        if self.secure:
            connection = http.client.HTTPSConnection(
                self.host, self.port, timeout=300, context=ssl.create_default_context())
        else:
            connection = http.client.HTTPConnection(self.host, self.port, timeout=300)
        try:
            connection.request(method, path, body=body,
                               headers={"Authorization": self.authorization} | (headers or {}))
            response = connection.getresponse()
            return response.status, response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise TargetError(f"Verbindung zu {self.host} fehlgeschlagen: {exc}") from None
        finally:
            connection.close()

    def _failed(self, status: int) -> TargetError:
        hint = {
            401: "Anmeldung abgelehnt (bei Nextcloud ein App-Passwort verwenden)",
            403: "Zugriff verweigert", 404: "Ordner nicht gefunden, Adresse prüfen",
            413: "Datei zu groß für den Speicher", 507: "Speicher voll",
        }.get(status)
        if hint is None:
            hint = "Weiterleitung, bitte die endgültige Adresse eintragen" if 300 <= status < 400 else "Fehler"
        return TargetError(f"{self.host}: {hint} (HTTP {status}).")

    def put(self, local: Path, remote: str) -> None:
        parts = self.folder + safe_path(remote)
        for depth in range(1, len(parts)):
            status, _ = self._request("MKCOL", self._url(parts[:depth], collection=True))
            if status not in (201, 405):  # 405: gibt es schon
                raise self._failed(status)
        with local.open("rb") as handle:
            status, _ = self._request(
                "PUT", self._url(parts), body=handle,
                headers={"Content-Length": str(local.stat().st_size),
                         "Content-Type": "application/octet-stream"},
            )
        if status not in (200, 201, 204):
            raise self._failed(status)

    def listing(self, folder: str = "") -> dict[str, int]:
        parts = self.folder + safe_path(folder)
        status, body = self._request(
            "PROPFIND", self._url(parts, collection=True), headers={"Depth": "1"})
        if status == 404:
            return {}
        if status != 207:
            raise self._failed(status)
        try:
            tree = ElementTree.fromstring(body)
        except ElementTree.ParseError:
            raise TargetError(f"{self.host}: Antwort nicht lesbar (ist das eine WebDAV-Adresse?).") from None
        found = {}
        for response in tree.iter("{DAV:}response"):
            if response.find(".//{DAV:}collection") is not None:
                continue
            href = response.findtext("{DAV:}href") or ""
            size = response.findtext(".//{DAV:}getcontentlength") or "0"
            found[unquote(href.rstrip("/").rsplit("/", 1)[-1])] = int(size)
        return found

    def delete(self, remote: str) -> None:
        status, _ = self._request("DELETE", self._url(self.folder + safe_path(remote)))
        if status not in (200, 204, 404):
            raise self._failed(status)


STORAGES = {"ordner": FolderStorage, "smb": SmbStorage, "sftp": SftpStorage,
            "nextcloud": WebDavStorage, "webdav": WebDavStorage}


def storage_for(target: Target):
    try:
        return STORAGES[target.kind](target)
    except ValueError:
        raise TargetError(f"Ziel „{target.name}“: Einstellung ungültig.") from None


def probe(target: Target) -> None:
    """Schreibt eine kleine Datei, findet sie wieder und löscht sie."""

    storage = storage_for(target)
    name = f"open-bos-test-{secrets.token_hex(4)}.txt"
    with tempfile.TemporaryDirectory(prefix="open-bos-probe.") as work:
        local = Path(work) / name
        local.write_text("Open BOS: Verbindungstest\n", encoding="utf-8")
        storage.put(local, name)
        if storage.listing().get(name) != local.stat().st_size:
            raise TargetError("Die Testdatei kam nicht vollständig an.")
        storage.delete(name)


# --- Übertragung -------------------------------------------------------------

def _send_file(storage, source: Path, remote: str, passphrase: str, work: Path) -> int:
    """Verschlüsseln, hochladen, Größe am Ziel prüfen. Rückgabe: Bytes."""

    folder, _, name = remote.rpartition("/")
    if shutil.disk_usage(work).free < source.stat().st_size + SPARE:
        raise TargetError("Zu wenig Speicherplatz zum Verschlüsseln.")
    sealed = work / "paket.gpg"
    encrypt(source, sealed, passphrase)
    try:
        size = sealed.stat().st_size
        storage.put(sealed, remote)
        arrived = storage.listing(folder).get(name)
        if arrived != size:
            raise TargetError(f"„{name}“ kam nicht vollständig an.")
        return size
    finally:
        sealed.unlink(missing_ok=True)


def _send_media(storage, target: Target, files, passphrase: str, work: Path, state_file: Path) -> tuple[int, int]:
    """Neue Aufnahmen übertragen; am Ziel wird nie etwas davon gelöscht."""

    try:
        sent = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sent = {}
    listings: dict[str, dict[str, int]] = {}
    copied = skipped = 0
    for source, relative in files:
        try:
            info = source.stat()
        except FileNotFoundError:
            continue
        if time.time() - info.st_mtime < SETTLE_SECONDS:
            continue
        remote = f"media/{relative}{SUFFIX}"
        try:
            safe_path(remote)
        except TargetError:
            skipped += 1
            continue
        folder, _, name = remote.rpartition("/")
        if folder not in listings:
            listings[folder] = storage.listing(folder)
        stamp = [info.st_size, int(info.st_mtime)]
        if sent.get(relative) == stamp and name in listings[folder]:
            continue
        _send_file(storage, source, remote, passphrase, work)
        sent[relative] = stamp
        copied += 1
        # Nach jeder Datei merken: ein Abbruch beginnt nicht wieder von vorn.
        state_file.write_text(json.dumps(sent), encoding="utf-8")
    return copied, skipped


def send(targets: list[Target], passphrase: str, archive: Path, state_dir: Path,
         *, media_files, surplus, now: str, previous: list | None = None) -> list[dict]:
    """Überträgt das Archiv an alle Ziele; ein Fehler hält die anderen nicht auf.

    ``media_files()`` liefert (Datei, relativer Name), ``surplus(namen)`` die
    nach der Aufbewahrungsregel zu löschenden Archivnamen.
    """

    before = {item.get("name"): item for item in previous or [] if isinstance(item, dict)}
    results = []
    for target in targets:
        entry = {
            "name": target.name, "kind": target.kind, "ok": False, "message": "",
            "last_attempt": now, "last_success": before.get(target.name, {}).get("last_success"),
            "with_media": target.media, "media_copied": None,
        }
        try:
            storage = storage_for(target)
            with tempfile.TemporaryDirectory(prefix=".senden.", dir=state_dir) as work:
                _send_file(storage, archive, archive.name + SUFFIX, passphrase, Path(work))
                present = [name[:-len(SUFFIX)] for name in storage.listing() if name.endswith(SUFFIX)]
                for name in surplus(present):
                    storage.delete(name + SUFFIX)
                if target.media:
                    copied, skipped = _send_media(
                        storage, target, media_files(), passphrase, Path(work),
                        state_dir / f".gesendet-{target.name}.json",
                    )
                    entry["media_copied"] = copied
                    if skipped:
                        entry["message"] = f"{skipped} Dateien mit ungeeignetem Namen ausgelassen."
            entry["ok"], entry["last_success"] = True, now
        except (TargetError, OSError) as exc:
            entry["message"] = str(exc)[:300]
        results.append(entry)
    return results


# --- Einrichtung am Server ---------------------------------------------------

def _ask(question: str, default: str = "", *, required: bool = True, secret: bool = False) -> str:
    while True:
        suffix = f" [{default}]" if default else ""
        prompt = f"{question}{suffix}: "
        answer = (getpass.getpass(prompt) if secret else input(prompt)).strip() or default
        if answer or not required:
            return answer
        print("Bitte etwas eingeben.")


def _yes(question: str) -> bool:
    return input(f"{question} [j/N]: ").strip().lower() in ("j", "ja", "y")


def _ensure_passphrase(parser: configparser.ConfigParser) -> None:
    if passphrase_of(parser):
        return
    print("\nAlle Kopien werden mit einem Passwort verschlüsselt.")
    print("Ohne dieses Passwort lässt sich nichts wiederherstellen.")
    while True:
        value = getpass.getpass("Eigenes Passwort (mind. 12 Zeichen, leer = erzeugen): ")
        if not value:
            alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
            value = "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(5))
            print(f"\n    {value}\n")
        elif len(value) < 12:
            print("Zu kurz.")
            continue
        elif getpass.getpass("Wiederholen: ") != value:
            print("Stimmt nicht überein.")
            continue
        break
    print("Jetzt außerhalb des Servers aufbewahren (Passwortspeicher, Tresor).")
    while input("Notiert? Dann „notiert“ eingeben: ").strip().lower() != "notiert":
        pass
    parser[ENCRYPTION] = {"passwort": value}


def _ssh_key(etc: Path) -> Path:
    key = etc / "backup_ssh_key"
    if not key.exists():
        etc.mkdir(parents=True, exist_ok=True)
        result = _run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "open-bos-backup", "-f", str(key)])
        if result.returncode != 0:
            raise TargetError(f"ssh-keygen: {_last_line(result.stderr)}")
    print("\nDiesen öffentlichen Schlüssel beim Benutzer auf dem Ziel eintragen")
    print("(authorized_keys), SFTP muss dort eingeschaltet sein:\n")
    print((key.with_name(key.name + ".pub")).read_text(encoding="utf-8"))
    input("Eingetragen? Weiter mit Enter. ")
    return key


def add(etc: Path) -> int:
    parser = read_config(etc)
    kinds = list(KINDS)
    print("Welches Ziel soll dazukommen?\n")
    for number, kind in enumerate(kinds, 1):
        print(f"  {number}  {KINDS[kind]}")
    choice = _ask("\nNummer")
    if not choice.isdigit() or not 1 <= int(choice) <= len(kinds):
        raise TargetError("Keine gültige Auswahl.")
    kind = kinds[int(choice) - 1]
    name = _ask("Kurzer Name für das Ziel", "nextcloud" if kind == "nextcloud" else "nas")
    if not SAFE_NAME.fullmatch(name) or name == ENCRYPTION:
        raise TargetError("Name: nur Buchstaben, Ziffern, - und _.")
    if parser.has_section(name) and not _yes(f"„{name}“ gibt es schon. Ersetzen?"):
        return 1
    values = {"art": kind}
    if kind == "smb":
        values["server"] = _ask("Adresse des NAS (Name oder IP)")
        values["freigabe"] = _ask("Name der Freigabe")
        values["ordner"] = _ask("Ordner in der Freigabe", "open-bos", required=False)
        values["benutzer"] = _ask("Benutzer")
        values["passwort"] = _ask("Passwort", secret=True)
    elif kind == "sftp":
        values["server"] = _ask("Adresse (Name oder IP)")
        values["port"] = _ask("Port", "22")
        values["benutzer"] = _ask("Benutzer")
        values["ordner"] = _ask("Ordner auf dem Ziel", "open-bos")
        values["schluessel"] = str(_ssh_key(etc))
    elif kind in ("nextcloud", "webdav"):
        if kind == "nextcloud":
            print("Am besten ein eigenes Konto und dort unter Einstellungen → Sicherheit")
            print("ein App-Passwort anlegen.")
            values["url"] = _ask("Adresse der Nextcloud (https://…)")
        else:
            values["url"] = _ask("WebDAV-Adresse (https://…)")
        values["benutzer"] = _ask("Benutzer")
        values["passwort"] = _ask("Passwort", secret=True)
        values["ordner"] = _ask("Ordner", "Open-BOS", required=False)
    else:
        values["pfad"] = _ask("Pfad des eingehängten Speichers (z. B. /mnt/nas/open-bos)")
        root = Path(values["pfad"])
        if not root.is_absolute() or not root.is_dir():
            raise TargetError("Diesen Ordner gibt es nicht. Erst den Speicher einhängen.")
        (root / MARKER).write_text("Ziel der Datensicherung von Open BOS\n", encoding="utf-8")
    if _yes("Auch Aufnahmen und Snapshots dorthin übertragen? (kann sehr groß werden)"):
        values["aufnahmen"] = "ja"
    _ensure_passphrase(parser)
    parser[name] = values

    print("\nVerbindung wird getestet …")
    try:
        probe(Target(name, kind, values))
        print("In Ordnung.")
    except (TargetError, OSError) as exc:
        print(f"Test fehlgeschlagen: {exc}")
        if not _yes("Trotzdem speichern?"):
            return 1
    write_config(etc, parser)
    print(f"Gespeichert in {etc / CONFIG_NAME}.")
    print("Erste Kopie jetzt mit ./scripts/backup.sh, danach täglich von selbst.")
    return 0


def remove(etc: Path, name: str) -> int:
    parser = read_config(etc)
    if name == ENCRYPTION or not parser.has_section(name):
        raise TargetError(f"Ziel „{name}“ gibt es nicht.")
    parser.remove_section(name)
    write_config(etc, parser)
    print(f"„{name}“ entfernt. Die dort liegenden Kopien bleiben erhalten.")
    return 0


def show(etc: Path) -> int:
    targets, _ = load(etc)
    if not targets:
        print("Kein externes Ziel eingerichtet.")
    for target in targets:
        where = target.options.get("url") or target.options.get("pfad") or target.options.get("server", "")
        media = " (mit Aufnahmen)" if target.media else ""
        print(f"{target.name}: {KINDS[target.kind]}, {where}{media}")
    return 0


def test(etc: Path) -> int:
    targets, _ = load(etc)
    if not targets:
        print("Kein externes Ziel eingerichtet.")
    failed = 0
    for target in targets:
        try:
            probe(target)
            print(f"{target.name}: in Ordnung")
        except (TargetError, OSError) as exc:
            failed += 1
            print(f"{target.name}: {exc}")
    return 1 if failed else 0
