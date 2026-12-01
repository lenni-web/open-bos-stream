# Open BOS Stream

<img src="src/open_bos_stream/static/icons/open-bos-stream.svg" alt="Open BOS Stream" width="96">

Open BOS Stream ist eine webbasierte Plattform für Drohneneinsätze von BOS (Behörden und Organisationen mit Sicherheitsaufgaben). Sie kombiniert Live-Video, Lagekarte, Flugwetter und einsatzrelevante Overlays in einer leichtgewichtigen Anwendung für Debian-Server und Raspberry Pi.

In der Oberfläche heißt die Anwendung seit Version 0.20.5 **Open BOS Drohnen**.
Repository, Python-Paket, Dienste und Pfade (`/opt/open-bos-stream`) behalten
ihren technischen Namen.

Die HTTPS-Oberfläche kann auf iOS über „Zum Home-Bildschirm“ und auf Android
über „App installieren“ beziehungsweise „Zum Startbildschirm hinzufügen“ als
eigenständige Web-App mit Open-BOS-Stream-Icon abgelegt werden.

---

## Features

- Beliebig viele gleichwertige Live-Quellen (vornehmlich Drohnen) mit RTMP, RTSP, SRT, UDP, HTTP,
  HLS oder lokaler Capture Card; die Serverlast wird überwacht und bei hoher
  Auslastung ein Hinweis angezeigt
- WebRTC-Wiedergabe mit optionalem Stream Copy, Zeitstempel-Reparatur oder
  Transcoding je Quelle; Vollbild im Originalstream
- Individuelle RTMP-Empfangspfade mit Publisher-Token
- Weiterleitung einzelner Quellen an weitere Ziele per RTMP, SRT oder RTSP
- Aufnahmen und Snapshots in voller Qualität mit Mediathek,
  „Behalten“-Markierung und Speicherschutz
- Kartenansicht mit MapLibre 6: amtliche Online-Karte (basemap.de), Luftbild
  Niedersachsen (LGLN DOP20) oder Offline-Karte (MBTiles), dazu
  Wasserentnahmestellen und Drohnen-Geozonen (dipul)
- Wetter für den Flugbetrieb: DWD-Messwerte, Wind in 120 m Höhe,
  DWD-Warnungen, Kp-Index, Wetter-Ampel und Niederschlagsradar mit
  Vorhersage
- Landkreis, Samtgemeinde- und Ortsfeuerwehren mit Rollen (Zuschauer,
  Drohnenteam, Wehr-Admin), vererbten Rechten und getrennten Quellen je Wehr
- Fernpilotennachweise (A1/A3, A2, STS) mit Ablaufdatum
- Zeitlich begrenzte Gastlinks für ausgewählte Livebilder, ohne Konto
- E-Mail-Benachrichtigung bei Störungen mit Entwarnung
- Moderne Oberfläche mit Hell-/Dunkelmodus, optimiert für Smartphone,
  Tablet und Desktop
- Raspberry-Pi-Profil mit optionalem Wayland/labwc-Display
- Debian-Serverprofil mit optionalem Caddy/HTTPS, WebRTC und UFW
- Produktionsbetrieb über systemd sowie automatische Installationsprüfung
- Wiederholbarer Installer und Update-Mechanismus

---

## Voraussetzungen

- Raspberry Pi OS oder Debian
- Python 3.13 oder neuer
- Git
- Internetzugang während der Installation

Die benötigten Systempakete werden automatisch installiert.

---

## Installation

```bash
git clone <repository-url>
cd open-bos-stream
./scripts/install.sh --profile server   # oder --profile local (Raspberry Pi)
```

Der Installer richtet Systempakete, MediaMTX, die Python-Umgebung und den
Dienst `open-bos-stream` unter `/opt/open-bos-stream` ein und prüft die
Installation. Aktualisiert wird mit `./scripts/update.sh`; `config/`,
`mapdata/`, `recordings/` und `snapshots/` bleiben dabei erhalten.

Profile, MediaMTX-Optionen, Dienstbenutzer und Systemdienst:
[docs/installation.md](docs/installation.md). Für einen öffentlich
erreichbaren Server mit HTTPS und WebRTC:
[docs/server-profil.md](docs/server-profil.md).

---

## Dokumentation

| Thema | Datei |
|---|---|
| Installation, Update, Systemdienst | [docs/installation.md](docs/installation.md) |
| Öffentliches Serverprofil: HTTPS, WebRTC, Firewall, SRT | [docs/server-profil.md](docs/server-profil.md) |
| Quellen (Drohnen und Kameras), Profile, Diagnose | [docs/quellen.md](docs/quellen.md) |
| DJI-Anbindung und Pilot 2 | [docs/dji.md](docs/dji.md) |
| Benutzer, Organisationen, Rollen, Gastlinks | [docs/benutzer-und-rollen.md](docs/benutzer-und-rollen.md) |
| Aufnahmen, Snapshots, Speicherschutz | [docs/aufnahmen.md](docs/aufnahmen.md) |
| Einsatzpaket für die Ablage | [docs/einsatzpaket.md](docs/einsatzpaket.md) |
| Karte, Offline-Karte, Geozonen | [docs/karten.md](docs/karten.md) |
| Wetter und Niederschlagsradar | [docs/wetter.md](docs/wetter.md) |
| Oberfläche | [docs/oberflaeche.md](docs/oberflaeche.md) |
| Betrieb: Ereignisprotokoll, E-Mail, Zeitzone | [docs/betrieb.md](docs/betrieb.md) |
| Datensicherung | [docs/datensicherung.md](docs/datensicherung.md) |
| Lokales Profil: Display, Webzugriff | [docs/lokales-profil.md](docs/lokales-profil.md) |

Änderungen je Version stehen im [CHANGELOG](CHANGELOG.md), geplante Schritte
in der [ROADMAP](ROADMAP.md), Hinweise für Beiträge in
[CONTRIBUTING](CONTRIBUTING.md).

---

## Projektstruktur

```
config/              Konfiguration, Datenbank, Geheimnisse (nicht im Repository)
docs/                Dokumentation
mapdata/             Kartenmaterial (nicht im Repository)
recordings/          Aufnahmen
scripts/             Installation, Update, Datensicherung, Systemdienste
snapshots/           Snapshots
src/open_bos_stream/ Anwendung
tests/               Tests (pytest)
```

Im Paket `src/open_bos_stream/`:

```
main.py              Einstieg: App, Start und Ende, Hintergrundschleifen
api/                 HTTP-Routen (FastAPI); deps.py, errors.py
auth/                Anmeldung, Rechte, Gastlinks, Simulation
core/                Konfiguration, Pfade, Container, Ereignisprotokoll
db/                  Datenbankschema und Migrationen (Alembic)
org/                 Organisationen, Konten, Rollen, Verwaltungsrechte
incidents/           Einsätze, Einsatzkarte, Einsatzpaket
checklists/          Checklisten und Dokumente
dji/                 DJI-Anbindung (MQTT, Pilot 2)
stream/ stream_output/ mediamtx/ overlay/   Streaming und Weiterleitungen
recording/ snapshot/ media/                 Aufnahmen, Snapshots, Speicher
map/ weather/                               Karte und Wetter
notifications/                              E-Mail und Web Push
dashboard/ system/ logging/                 Übersicht, Systemdaten, Protokoll
display/ web_access/                        lokales Profil (eingefroren)
templates/ static/                          Oberfläche (Jinja, JavaScript, CSS)
```

Nach der Installation liegt die Anwendung unter `/opt/open-bos-stream`.

---

## Entwicklung

Lokale Python-Umgebung erstellen:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Tests ausführen:

```bash
PYTHONPATH=src python -m pytest -q
```

Linter (Ruff, Regeln in `pyproject.toml`: unbenutzte und doppelte Namen,
undefinierte Namen, Syntaxfehler; `--fix` behebt das meiste selbst):

```bash
ruff check .
```

Die Testsuite läuft aus dem Quellbaum. Der Server nutzt dagegen das
installierte Paket; ob es vollständig ist und startet, prüft:

```bash
python scripts/check_package.py
```

Das Skript baut das Paket wie `install-service.sh`, installiert es in einen
temporären Ordner, startet `uvicorn` daraus und ruft einige Seiten ab.

Auf GitHub laufen bei jedem Push auf `main` und bei Pull Requests automatisch
die Testsuite, der Linter, diese Paketprüfung, eine Syntax- und
Formatprüfung des Frontends (`scripts/check-frontend.sh`) sowie eine Syntaxprüfung der
Shell-Skripte (`.github/workflows/tests.yml`). `requirements.txt` enthält nur
die Laufzeitpakete, `requirements-dev.txt` zusätzlich die Testwerkzeuge.

Die Funktionsübersicht auf der Anmeldeseite
(`src/open_bos_stream/static/docs/open-bos-stream-funktionsuebersicht.pdf`)
wird aus `docs/funktionsuebersicht.html` erzeugt, z. B. mit Chrome:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --no-pdf-header-footer --virtual-time-budget=15000 --print-to-pdf=src/open_bos_stream/static/docs/open-bos-stream-funktionsuebersicht.pdf "file://$PWD/docs/funktionsuebersicht.html"
```

Entwicklungsserver starten:

```bash
PYTHONPATH=src uvicorn open_bos_stream.main:app --reload
```

Die Konfiguration liegt standardmäßig in `config/stream.yaml` relativ zum
Arbeitsverzeichnis. Mit `OPEN_BOS_STREAM_CONFIG` lässt sie sich verlegen,
etwa für eine zweite Instanz; Datenbank, Benutzer, Geheimnisse, Gastlinks
und Ereignisprotokoll liegen dann im selben Ordner (`core/paths.py`).
Aufnahmen und Snapshots landen weiterhin unter `recordings/` und
`snapshots/` im Arbeitsverzeichnis.

```bash
OPEN_BOS_STREAM_CONFIG=/pfad/zur/demo/stream.yaml PYTHONPATH=src uvicorn open_bos_stream.main:app --port 8032
```

### Aufbau des Codes

- **Start:** `main.py` legt die App an. Beim Start (`lifespan`) entsteht der
  Container, die Datenbank wird migriert und die Hintergrundschleifen
  (Aufnahmen, Speicher, Störungsmeldungen) laufen an.
- **Container:** `core/container.py` legt alle Dienste in der Reihenfolge
  ihrer Abhängigkeiten an – beim Start, nicht beim Import. Zugriff über
  `container.auth_service` usw.
- **Router:** holen angemeldete Person und Dienste über FastAPI-Abhängigkeiten
  aus `api/deps.py`, z. B. `def route(user: Account, incidents: Incidents)`.
  Fachliche Fehler der Dienste bildet `api/errors.py` auf Statuscodes ab.
- **Rechte:** Jede Route deklariert ihre Mindestanforderung (`auth/roles.py`,
  z. B. `need(("drones", OPERATE))`); ob sie für ein bestimmtes Objekt gilt,
  prüfen die Dienste mit `may(...)` (`auth/permissions.py`). Neue Routen gehören
  in die Rechte-Matrix `tests/test_permissions.py`.
- **Dateien:** Alles neben `stream.yaml` (Datenbank, Geheimnisse, Protokoll)
  leitet `core/paths.py` ab; Templates und statische Dateien liegen im Paket.
  Neue Dateien im Paketordner brauchen einen Eintrag unter `package-data` in
  `pyproject.toml` (sonst fehlen sie auf installierten Servern; ein Test und
  `scripts/check_package.py` prüfen das).
- **Tests:** Dienste lassen sich mit `monkeypatch.setattr(container, "…", …)`
  ersetzen; `tests/service_binding.py` lenkt den Container auf eine
  Test-Datenbank um.

---

## Lizenz

Dieses Projekt steht unter der MIT-Lizenz.
