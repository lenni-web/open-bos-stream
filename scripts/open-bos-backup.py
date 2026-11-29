#!/usr/bin/env python3
"""Datensicherung und Wiederherstellung von Open BOS Drohnen.

Läuft als root. Auf dem Server liegt eine root-eigene Kopie unter
/usr/local/libexec/open-bos-stream/backup (das Installationsverzeichnis
gehört dem Dienstbenutzer). Nur Standardbibliothek, damit die Sicherung auch
ohne funktionierende Anwendungsumgebung arbeitet.

    open-bos-backup.py create [--kind daily|manual|update|pre-restore] [--with-media]
    open-bos-backup.py check ARCHIV
    open-bos-backup.py restore ARCHIV [--with-system]
    open-bos-backup.py list
    open-bos-backup.py decrypt ARCHIV.gpg ZIELDATEI
    open-bos-backup.py targets [add|list|test|remove NAME]

Externe Ziele (NAS, Nextcloud …) stehen in ``backup_targets.py``; dorthin
gehen tägliche und von Hand angestoßene Sicherungen, immer verschlüsselt.

``restore`` erwartet angehaltene Dienste (siehe scripts/restore.sh).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

# Nicht als root __pycache__ in das Installationsverzeichnis schreiben.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_targets  # noqa: E402


INSTALL_DIR = Path("/opt/open-bos-stream")
TARGET_DIR = Path("/var/backups/open-bos")
ETC_DIR = Path("/etc/open-bos-stream")
DATABASE = "open-bos.db"
STATUS_FILE = "backup_status.json"
MEDIA_DIRS = ("recordings", "snapshots")
SKIPPED = {STATUS_FILE, "stream.example.yaml", f"{DATABASE}-wal", f"{DATABASE}-shm"}
NAME = re.compile(r"^open-bos-(\d{8}-\d{6})-(daily|manual|update|pre-restore)\.tar\.gz$")
KEEP = {"manual": 10, "update": 5, "pre-restore": 3}
KEEP_DAYS, KEEP_WEEKS = 14, 8
# Vor Updates und Wiederherstellungen wird nur lokal gesichert.
SENT_KINDS = ("daily", "manual")


class BackupError(RuntimeError):
    pass


def settings(etc: Path) -> dict[str, str]:
    """``backup.env``: BACKUP_MEDIA=yes, BACKUP_TARGET=/pfad."""

    result = {}
    try:
        for line in (etc / "backup.env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if value and not key.lstrip().startswith("#"):
                result[key.strip()] = value.strip()
    except OSError:
        pass
    return result


def installed_version(install: Path) -> str:
    try:
        text = (install / "src/open_bos_stream/version.py").read_text(encoding="utf-8")
        return re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)[1]
    except (OSError, TypeError):
        return "unbekannt"


def known_revisions(install: Path) -> set[str]:
    found = set()
    for file in (install / "src/open_bos_stream/db/migrations/versions").glob("*.py"):
        match = re.search(r'^revision\s*=\s*"([^"]+)"', file.read_text(encoding="utf-8"), re.MULTILINE)
        if match:
            found.add(match[1])
    return found


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def regular_files(root: Path):
    """Nur echte Dateien: Verknüpfungen werden nie verfolgt."""

    if not root.is_dir() or root.is_symlink():
        return
    for directory, names, files in os.walk(root, followlinks=False):
        names[:] = sorted(name for name in names if not (Path(directory) / name).is_symlink())
        for name in sorted(files):
            path = Path(directory) / name
            if not path.is_symlink() and path.is_file():
                yield path


def give_back(path: Path, owner: os.stat_result) -> None:
    if os.geteuid() == 0:
        os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)


def copy_database(source: Path, destination: Path) -> str:
    """Konsistente Kopie bei laufender Anwendung; Rückgabe: Datenbankstand."""

    owner = source.stat()
    live = sqlite3.connect(source, timeout=30)
    copy = sqlite3.connect(destination)
    try:
        live.backup(copy)
        result = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise BackupError(f"Datenbank beschädigt: {result}")
        try:
            row = copy.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:
            row = None
    finally:
        copy.close()
        live.close()
        # Von root angelegte Hilfsdateien dürfen die Anwendung nicht aussperren.
        for suffix in ("-wal", "-shm"):
            extra = source.with_name(source.name + suffix)
            if extra.exists() and not extra.is_symlink():
                give_back(extra, owner)
    return row[0] if row else ""


def write_status(install: Path, **values) -> None:
    """Stand für die Systemseite (ohne Zugangsdaten)."""

    config = install / "config"
    if not config.is_dir():
        return
    path = config / STATUS_FILE
    try:
        status = json.loads(path.read_text(encoding="utf-8")) if not path.is_symlink() else {}
    except (OSError, ValueError):
        status = {}
    status.update(values)
    descriptor, temporary = tempfile.mkstemp(prefix=".backup-status.", dir=config)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(status, handle, ensure_ascii=False)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def mirror_media(install: Path, target: Path) -> int:
    """Neue und geänderte Aufnahmen kopieren; gelöscht wird in der Kopie nie."""

    copied = 0
    for name in MEDIA_DIRS:
        for source in regular_files(install / name):
            destination = target / "media" / name / source.relative_to(install / name)
            if destination.exists() and destination.stat().st_size == source.stat().st_size:
                continue
            if shutil.disk_usage(target).free < source.stat().st_size + 100 * 1024 * 1024:
                raise BackupError("Zu wenig Speicherplatz für die Sicherung der Aufnahmen.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            copied += 1
    return copied


def prune(target: Path) -> list[str]:
    archives: dict[str, list[tuple[datetime, Path]]] = {}
    for path in target.iterdir():
        match = NAME.match(path.name)
        if match:
            moment = datetime.strptime(match[1], "%Y%m%d-%H%M%S")
            archives.setdefault(match[2], []).append((moment, path))
    removed = []
    for kind, items in archives.items():
        items.sort(reverse=True)
        if kind == "daily":
            days, weeks, keep = [], [], set()
            for moment, path in items:
                day, week = moment.date(), moment.isocalendar()[:2]
                if day not in days and len(days) < KEEP_DAYS:
                    days.append(day)
                    keep.add(path)
                if week not in weeks and len(weeks) < KEEP_WEEKS:
                    weeks.append(week)
                    keep.add(path)
        else:
            keep = {path for _, path in items[:KEEP[kind]]}
        for _, path in items:
            if path not in keep:
                path.unlink()
                removed.append(path.name)
    return removed


def mirror_media(install: Path, target: Path) -> int:
    """Neue und geänderte Aufnahmen kopieren; gelöscht wird in der Kopie nie."""

    copied = 0
    for name in MEDIA_DIRS:
        for source in regular_files(install / name):
            destination = target / "media" / name / source.relative_to(install / name)
            if destination.exists() and destination.stat().st_size == source.stat().st_size:
                continue
            if shutil.disk_usage(target).free < source.stat().st_size + 100 * 1024 * 1024:
                raise BackupError("Zu wenig Speicherplatz für die Sicherung der Aufnahmen.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            copied += 1
    return copied


def surplus(names) -> list[str]:
    """Archivnamen, die nach der Aufbewahrungsregel wegfallen."""

    archives: dict[str, list[tuple[datetime, str]]] = {}
    for name in names:
        match = NAME.match(name)
        if match:
            moment = datetime.strptime(match[1], "%Y%m%d-%H%M%S")
            archives.setdefault(match[2], []).append((moment, name))
    removed = []
    for kind, items in archives.items():
        items.sort(reverse=True)
        if kind == "daily":
            days, weeks, keep = [], [], set()
            for moment, name in items:
                day, week = moment.date(), moment.isocalendar()[:2]
                if day not in days and len(days) < KEEP_DAYS:
                    days.append(day)
                    keep.add(name)
                if week not in weeks and len(weeks) < KEEP_WEEKS:
                    weeks.append(week)
                    keep.add(name)
        else:
            keep = {name for _, name in items[:KEEP[kind]]}
        removed += [name for _, name in items if name not in keep]
    return removed


def prune(target: Path) -> list[str]:
    removed = surplus(path.name for path in target.iterdir())
    for name in removed:
        (target / name).unlink()
    return removed


def media_files(install: Path):
    for name in MEDIA_DIRS:
        for source in regular_files(install / name):
            yield source, f"{name}/{source.relative_to(install / name).as_posix()}"


def send_external(install: Path, target: Path, etc: Path, archive: Path, stamp: str) -> list[dict]:
    """Kopien an die externen Ziele; Fehler dort lassen die Sicherung bestehen."""

    try:
        previous = json.loads((install / "config" / STATUS_FILE).read_text(encoding="utf-8"))["external"]
    except (OSError, ValueError, KeyError, TypeError):
        previous = []
    try:
        targets, passphrase = backup_targets.load(etc)
    except (backup_targets.TargetError, OSError) as exc:
        results = [{"name": "Einstellungen", "kind": "", "ok": False, "message": str(exc)[:300],
                    "last_attempt": stamp, "last_success": None}]
    else:
        results = backup_targets.send(
            targets, passphrase, archive, target, media_files=lambda: media_files(install),
            surplus=surplus, now=stamp, previous=previous,
        )
    write_status(install, external=results)
    return results


def create(install: Path, target: Path, etc: Path, *, kind: str = "manual",
           with_media: bool = False, now: datetime | None = None) -> Path:
    now = now or datetime.now()
    try:
        archive = _create(install, target, etc, kind, now)
        media = mirror_media(install, target) if with_media else None
        prune(target)
    except (BackupError, OSError, sqlite3.Error, tarfile.TarError) as exc:
        write_status(install, ok=False, last_attempt=now.astimezone().isoformat(timespec="seconds"),
                     message=str(exc)[:300])
        raise BackupError(str(exc)) from exc
    stamp = now.astimezone().isoformat(timespec="seconds")
    write_status(
        install, ok=True, last_attempt=stamp, last_success=stamp, message="",
        file=archive.name, size=archive.stat().st_size, kind=kind, target=str(target),
        with_media=with_media, media_copied=media,
    )
    if kind in SENT_KINDS:
        send_external(install, target, etc, archive, stamp)
    return archive


def _create(install: Path, target: Path, etc: Path, kind: str, now: datetime) -> Path:
    config = install / "config"
    if not config.is_dir():
        raise BackupError(f"{config} fehlt.")
    target.mkdir(parents=True, exist_ok=True)
    os.chmod(target, 0o700)
    sources = [
        (path, f"config/{path.relative_to(config).as_posix()}")
        for path in regular_files(config)
        if path.name not in SKIPPED and path.name != DATABASE and not path.name.startswith(".")
    ]
    sources += [(path, f"etc/{path.relative_to(etc).as_posix()}") for path in regular_files(etc)]
    database = config / DATABASE
    needed = sum(path.stat().st_size for path, _ in sources)
    if database.exists():
        needed += 2 * database.stat().st_size
    if shutil.disk_usage(target).free < needed + 100 * 1024 * 1024:
        raise BackupError("Zu wenig Speicherplatz für die Sicherung.")

    with tempfile.TemporaryDirectory(prefix=".arbeit.", dir=target) as work:
        revision = ""
        if database.exists() and not database.is_symlink():
            copy = Path(work) / DATABASE
            revision = copy_database(database, copy)
            sources.append((copy, f"config/{DATABASE}"))
        files = {}
        staged = []
        for number, (path, name) in enumerate(sources):
            # Erst kopieren: Prüfsumme und Archivinhalt stimmen so überein.
            held = Path(work) / f"datei-{number}"
            shutil.copyfile(path, held)
            files[name] = {"sha256": sha256(held), "mode": path.stat().st_mode & 0o777}
            if name == f"config/{DATABASE}":
                files[name]["mode"] = 0o600
            staged.append((held, name))
        manifest = {
            "format": 1, "version": installed_version(install), "revision": revision,
            "created_at": now.astimezone().isoformat(timespec="seconds"), "kind": kind, "files": files,
        }
        final = target / f"open-bos-{now.strftime('%Y%m%d-%H%M%S')}-{kind}.tar.gz"
        partial = Path(work) / "archiv"
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            data = json.dumps(manifest, indent=1).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
            for held, name in staged:
                tar.add(held, arcname=name, recursive=False)
        check(partial)
        os.replace(partial, final)
    return final


def _safe(name: str) -> bool:
    parts = name.split("/")
    return parts[0] in ("config", "etc") and len(parts) > 1 and not any(part in ("", ".", "..") for part in parts)


def check(archive: Path, into: Path | None = None) -> dict:
    """Prüfsummen und Datenbank prüfen; mit ``into`` dorthin entpacken."""

    with tempfile.TemporaryDirectory() as temporary:
        into = into or Path(temporary)
        try:
            with tarfile.open(archive, "r:gz") as tar:
                manifest = json.load(tar.extractfile("manifest.json"))
                if manifest.get("format") != 1:
                    raise BackupError("Unbekanntes Sicherungsformat.")
                for name, expected in manifest["files"].items():
                    member = tar.getmember(name)
                    if not _safe(name) or not member.isfile():
                        raise BackupError(f"Unzulässiger Eintrag: {name}")
                    destination = into / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as source, destination.open("wb") as handle:
                        shutil.copyfileobj(source, handle)
                    if sha256(destination) != expected["sha256"]:
                        raise BackupError(f"Prüfsumme falsch: {name}")
        except (OSError, KeyError, ValueError, tarfile.TarError, EOFError) as exc:
            raise BackupError(f"Sicherung nicht lesbar: {exc}") from exc
        database = into / "config" / DATABASE
        if database.exists():
            connection = sqlite3.connect(database)
            try:
                result = connection.execute("PRAGMA integrity_check").fetchone()[0]
            except sqlite3.Error as exc:
                raise BackupError(f"Datenbank in der Sicherung nicht lesbar: {exc}") from exc
            finally:
                connection.close()
            if result != "ok":
                raise BackupError("Datenbank in der Sicherung ist beschädigt.")
    return manifest


def restore(archive: Path, install: Path, etc: Path, *, with_system: bool = False) -> dict:
    config = install / "config"
    if not config.is_dir() or config.is_symlink():
        raise BackupError(f"{config} fehlt.")
    owner = config.stat()
    with tempfile.TemporaryDirectory(prefix="open-bos-restore.") as temporary:
        work = Path(temporary)
        manifest = check(archive, into=work)
        revision = manifest.get("revision")
        if revision and revision not in known_revisions(install):
            raise BackupError(
                f"Die Sicherung stammt aus einer neueren Programmversion ({manifest.get('version')}). "
                "Bitte zuerst aktualisieren."
            )
        if f"config/{DATABASE}" in manifest["files"]:
            for suffix in ("-wal", "-shm"):
                (config / f"{DATABASE}{suffix}").unlink(missing_ok=True)
        for name, entry in manifest["files"].items():
            area, relative = name.split("/", 1)
            if area == "etc" and not with_system:
                continue
            root = config if area == "config" else etc
            destination = root / relative
            parent = root
            for part in Path(relative).parts[:-1]:
                parent = parent / part
                if parent.is_symlink():
                    raise BackupError(f"Verknüpfung im Ziel: {parent}")
                if not parent.exists():
                    parent.mkdir(mode=0o750)
                    if area == "config":
                        give_back(parent, owner)
            descriptor, partial = tempfile.mkstemp(prefix=".restore.", dir=destination.parent)
            os.close(descriptor)
            shutil.copyfile(work / name, partial)
            os.chmod(partial, entry["mode"])
            if area == "config":
                give_back(Path(partial), owner)
            os.replace(partial, destination)
        # Dokumente, die es zum Zeitpunkt der Sicherung nicht gab, entfernen.
        for path in list(regular_files(config / "documents")):
            if f"config/{path.relative_to(config).as_posix()}" not in manifest["files"]:
                path.unlink()
    return manifest


def report_external(install: Path) -> int:
    """Ergebnis der Übertragung ausgeben; 2, wenn ein Ziel fehlschlug."""

    try:
        results = json.loads((install / "config" / STATUS_FILE).read_text(encoding="utf-8"))["external"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    for item in results:
        if item["ok"]:
            print(f"Übertragen nach „{item['name']}“. {item['message']}".rstrip())
        else:
            print(f"WARNUNG: Kopie nach „{item['name']}“ fehlgeschlagen: {item['message']}", file=sys.stderr)
    return 0 if all(item["ok"] for item in results) else 2


def unseal_archive(archive: Path, destination: Path, etc: Path) -> None:
    """Verschlüsselte Kopie öffnen: hinterlegtes Passwort, sonst nachfragen."""

    configured = backup_targets.passphrase_of(backup_targets.read_config(etc))
    os.umask(0o077)
    if configured:
        try:
            backup_targets.decrypt(archive, destination, configured)
            return
        except backup_targets.TargetError:
            print("Das hinterlegte Passwort passt nicht.", file=sys.stderr)
    backup_targets.decrypt(archive, destination, getpass.getpass("Verschlüsselungspasswort: "))


def manage_targets(action: str, name: str | None, etc: Path) -> int:
    try:
        if action == "add":
            return backup_targets.add(etc)
        if action == "remove":
            if not name:
                raise BackupError("Welches Ziel? targets remove NAME")
            return backup_targets.remove(etc, name)
        return backup_targets.test(etc) if action == "test" else backup_targets.show(etc)
    except (KeyboardInterrupt, EOFError):
        print("\nAbgebrochen, nichts geändert.")
        return 1


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open BOS: Datensicherung")
    parser.add_argument("--install-dir", type=Path, default=INSTALL_DIR)
    parser.add_argument("--etc-dir", type=Path, default=ETC_DIR)
    parser.add_argument("--target", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create")
    make.add_argument("--kind", choices=("daily", "manual", "update", "pre-restore"), default="manual")
    make.add_argument("--with-media", action="store_true")
    for command in ("check", "restore"):
        one = commands.add_parser(command)
        one.add_argument("archive", type=Path)
        if command == "restore":
            one.add_argument("--with-system", action="store_true")
    commands.add_parser("list")
    unseal = commands.add_parser("decrypt")
    unseal.add_argument("archive", type=Path)
    unseal.add_argument("destination", type=Path)
    external = commands.add_parser("targets")
    external.add_argument("action", nargs="?", choices=("add", "list", "test", "remove"), default="list")
    external.add_argument("name", nargs="?")
    options = parser.parse_args(arguments)
    configured = settings(options.etc_dir)
    target = options.target or Path(configured.get("BACKUP_TARGET") or TARGET_DIR)
    try:
        if options.command == "create":
            media = options.with_media or configured.get("BACKUP_MEDIA", "").lower() in ("yes", "ja", "true", "1")
            archive = create(options.install_dir, target, options.etc_dir, kind=options.kind, with_media=media)
            print(f"Gesichert: {archive} ({archive.stat().st_size / 1024 / 1024:.1f} MB)")
            if options.kind in SENT_KINDS:
                return report_external(options.install_dir)
        elif options.command == "check":
            manifest = check(options.archive)
            print(f"In Ordnung: Version {manifest['version']} vom {manifest['created_at']}, "
                  f"{len(manifest['files'])} Dateien.")
        elif options.command == "restore":
            manifest = restore(options.archive, options.install_dir, options.etc_dir,
                               with_system=options.with_system)
            print(f"Eingespielt: Version {manifest['version']} vom {manifest['created_at']}.")
        elif options.command == "decrypt":
            unseal_archive(options.archive, options.destination, options.etc_dir)
        elif options.command == "targets":
            return manage_targets(options.action, options.name, options.etc_dir)
        else:
            for path in sorted(target.glob("open-bos-*.tar.gz")) if target.is_dir() else []:
                print(f"{path}  {path.stat().st_size / 1024 / 1024:.1f} MB")
    except (BackupError, backup_targets.TargetError) as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
