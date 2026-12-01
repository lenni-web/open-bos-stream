"""Installiertes Paket prüfen: bauen, installieren, starten, abrufen.

Die Testsuite läuft mit ``PYTHONPATH=src`` direkt aus dem Quellbaum. Der
Server installiert die Anwendung dagegen als Paket ins venv
(``scripts/install-service.sh``) und liest Templates und statische Dateien
aus dieser Kopie. Was dort fehlt, fällt in den Tests nicht auf – so fehlten
in 0.28.12 Icons und Web-App-Manifest.

Dieses Skript macht es wie der Server: Es baut das Paket aus einer Kopie,
installiert es in ein eigenes Verzeichnis, startet ``uvicorn`` aus einem
fremden Arbeitsverzeichnis mit einer Test-Konfiguration und ruft einige
Seiten ab. Nur Standardbibliothek; die Laufzeitpakete
(``requirements.txt``) müssen im aufrufenden Python installiert sein.

    python scripts/check_package.py            # lokal oder in der CI
    python scripts/check_package.py --keep     # Arbeitsordner behalten
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Pfad → erwarteter Status. Geschützte Seiten ohne Anmeldung: 401.
EXPECTED = {
    "/auth/status": 200,
    "/login": 200,
    "/passwort": 200,
    "/sw.js": 200,
    "/static/manifest.webmanifest": 200,
    "/static/icons/open-bos-stream.svg": 200,
    "/static/icons/open-bos-stream-180.png": 200,
    "/static/css/modern.css": 200,
    "/static/js/app.js": 200,
    "/config/": 401,
    "/api/incidents": 401,
}
STARTUP_SECONDS = 30
LOG_FAILURES = ("Traceback", "ERROR:")


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, check=True, **kwargs)


def build(work: Path) -> Path:
    """Wie install-service.sh: aus einer Kopie bauen, ohne Reste im Quellbaum."""

    source = work / "build"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source)
    shutil.copytree(
        ROOT / "src", source / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
    )
    site = work / "site"
    run([sys.executable, "-m", "pip", "install", "--quiet", "--no-deps",
         "--target", str(site), str(source)])
    return site


def environment(site: Path, config_file: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["PYTHONPATH"] = str(site)
    env["OPEN_BOS_STREAM_CONFIG"] = str(config_file)
    return env


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def status(url: str) -> int | str:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError as error:
        return type(error).__name__


def check(work: Path) -> list[str]:
    problems: list[str] = []
    site = build(work)
    run_dir = work / "run"
    config_dir = run_dir / "config"
    config_dir.mkdir(parents=True)
    config_file = config_dir / "stream.yaml"
    shutil.copy2(ROOT / "tests" / "fixtures" / "stream.yaml", config_file)
    env = environment(site, config_file)

    # Das Paket muss aus der Installation kommen, nicht aus dem Quellbaum.
    location = subprocess.run(
        [sys.executable, "-c", "import open_bos_stream; print(open_bos_stream.__file__)"],
        cwd=run_dir, env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not location.startswith(str(site)):
        problems.append(f"Paket nicht aus der Installation geladen: {location}")

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log_file = work / "server.log"
    with log_file.open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "open_bos_stream.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=run_dir, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + STARTUP_SECONDS
            while status(base + "/auth/status") != 200:
                if server.poll() is not None or time.monotonic() > deadline:
                    problems.append("Server ist nicht gestartet.")
                    break
                time.sleep(0.25)
            else:
                for path, expected in EXPECTED.items():
                    got = status(base + path)
                    mark = "ok" if got == expected else "FEHLER"
                    print(f"{mark:6} {got} {path} (erwartet {expected})")
                    if got != expected:
                        problems.append(f"{path}: {got} statt {expected}")
        finally:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                problems.append("Server hat sich nicht beendet.")

    output = log_file.read_text(encoding="utf-8")
    if "Application startup complete" not in output:
        problems.append("Start nicht abgeschlossen (siehe Protokoll).")
    if any(marker in output for marker in LOG_FAILURES):
        problems.append("Fehler im Server-Protokoll.")
    if problems:
        print("\n--- Server-Protokoll ---\n" + output, file=sys.stderr)
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true", help="Arbeitsordner nicht löschen")
    args = parser.parse_args()

    work = Path(tempfile.mkdtemp(prefix="open-bos-package-"))
    try:
        problems = check(work)
    finally:
        if args.keep:
            print(f"Arbeitsordner: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    if problems:
        print("\nPaketprüfung fehlgeschlagen:", *problems, sep="\n- ", file=sys.stderr)
        return 1
    print("\nPaketprüfung bestanden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
