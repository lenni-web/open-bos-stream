# Open BOS Stream – Hinweise für Claude Code

Lage- und Dokumentationssystem für Drohneneinheiten der Feuerwehren
(Livebilder, Einsätze, Karte, Wetter, Checklisten). Sprache für Oberfläche,
Changelog und Commits: **Deutsch**.

## Stack

- FastAPI (`src/open_bos_stream/main.py`), jede Route mit Dependency aus
  `auth/roles.py` (PUBLIC, GUEST, VIEWER, SUPERADMIN, SERVER_ADMIN, CAPTURE,
  `need((Modul, Stufe))`)
- Rechte: Module, Stufen und Häkchen in `auth/permissions.py`, Rollen in der
  Datenbank. Objekte immer mit `may(user, modul, stufe, organisation)` prüfen,
  Superadmin/Gast mit `is_superadmin()`/`is_guest()`, nie über Rollennamen;
  neue Routen in `tests/test_permissions.py` eintragen
- SQLite + SQLAlchemy Core, Migrationen mit Alembic unter
  `db/migrations/versions/` (fortlaufend `000N_name.py`)
- Jinja-Templates (`templates/`, Bausteine in `templates/components/`),
  Vanilla-JS (`static/js/`), CSS (`static/css/`), MapLibre 6
- Organisationsbaum Landkreis → Samtgemeinde → Ortswehr (`org/service.py`);
  Änderungen über `audit()` erhöhen `org.revision` (Rechte-Cache)
- Server-Profil: Caddy, MediaMTX, UFW (`scripts/`)

## Aufbau

- **Container** (`core/container.py`): Klasse `Container` mit allen Diensten,
  gebaut beim Start (`main.lifespan`), nicht beim Import. Zugriff
  `container.auth_service` usw. Neue Dienste dort anlegen.
- **Router holen Dienste über `api/deps.py`**, nie per
  `from open_bos_stream.core.container import …`: Parameter mit den
  `Annotated`-Kurzformen (`user: Account`, `incidents: Incidents`, …). Neuen
  Dienst dort als Funktion plus Kurzform ergänzen. Hilfen ohne FastAPI
  (WebSocket, Hintergrund) rufen `deps.<dienst>()` zur Laufzeit auf.
- **Fachregeln gehören in Dienste, nicht in Router** (z. B.
  `org/access.py`, `IncidentService`, `IncidentMap`, `incidents/views.py`).
  Dienste melden Verstöße mit eigenen Ausnahmen; `api/errors.py` bildet sie
  auf Statuscodes ab.
- **Namen in Protokollen** (`auth/identity.py`): `audit_name(user)`
  (Benutzername) für Audit- und Ereignisprotokoll, `display_name(user)` für
  Einsatztagebuch, Bericht, Export.
- **Dateien:** Alles neben `stream.yaml` über `core/paths.py`
  (`config_path(...)`), nie fest `config/...`. Templates und statische Dateien
  über `TEMPLATES_DIR`/`STATIC_DIR`.
- **Neue Dateien im Paketordner** (Icons, JS, CSS, Daten): Muster unter
  `[tool.setuptools.package-data]` in `pyproject.toml` prüfen bzw. ergänzen.
  Der Server nutzt das installierte Paket; fehlt ein Muster, liefert er 404
  (so fehlten in 0.28.12 die Icons).
- DJI-Anbindung zur Laufzeit (Drohnendienst, MQTT, Empfangsstellen):
  `dji/runtime.py`, Instanz `container.dji`. Der Drohnendienst
  `DroneService` (`dji/service.py`) besteht aus Abschnitten unter
  `dji/drones/` (Nachrichten, Zuordnung, Geräte, Livebild, Konten,
  Standorte, Auswertung); neue Methoden in den passenden Abschnitt.
- **Hintergrundaufgaben** (Schleifen unabhängig vom Browser) in
  `core/background.py` anlegen und in `LOOPS` eintragen, nicht in `main.py`.

## Entwicklung (Mac)

- venv liegt außerhalb des Repos: `~/.venvs/open-bos-stream` (Python 3.13).
  Das `.venv` im Repo ist ein Linux-venv und auf dem Mac unbrauchbar.
- Tests: `PYTHONPATH=src ~/.venvs/open-bos-stream/bin/python -m pytest -q`
- Linter: `~/.venvs/open-bos-stream/bin/ruff check .` (Regeln in
  `pyproject.toml`; `--fix` behebt unbenutzte Importe)
- Paketprüfung (baut, installiert und startet wie auf dem Server):
  `~/.venvs/open-bos-stream/bin/python scripts/check_package.py`
- In Tests Dienste mit `monkeypatch.setattr(container, "…", …)` ersetzen;
  `tests/service_binding.py:bind_auth()` lenkt den Container auf eine
  Test-Datenbank um. Nie Namen in Router-Modulen patchen.
- Lokaler Server:
  `PYTHONPATH=src ~/.venvs/open-bos-stream/bin/python -m uvicorn open_bos_stream.main:app --host 127.0.0.1 --port 8031`
  Login-API ist `POST /auth/login` (nicht `/api/...`). `config/` enthält
  lokale Daten (DB, stream.yaml) – vor Experimenten sichern, danach
  zurückspielen. Eine zweite Instanz bekommt eigene Daten über
  `OPEN_BOS_STREAM_CONFIG=/pfad/stream.yaml` (Aufnahmen und Snapshots liegen
  weiter im Arbeitsverzeichnis).
- Statische Dateien hängen `?v=<VERSION>` an; ohne Versionssprung hält der
  Browser alte JS/CSS-Dateien – beim lokalen Testen hart neu laden.
- Neue UI-Elemente: `tests/test_ui_contract.py` prüft Struktur und CSS.
- Doku: README nur Überblick und Entwicklung, Fachkapitel in `docs/`. Die
  Funktionsübersicht (PDF auf der Anmeldeseite) wird aus
  `docs/funktionsuebersicht.html` erzeugt (Befehl in der README).

## Commits

- Feature- und Fix-Commits enthalten nur ihre eigene Änderung. Vor dem
  Commit `git diff --staged` prüfen: Halbfertiges aus anderer Arbeit nie
  mitnehmen (in 0.28.23 hat ein mitgenommener Import eines noch fehlenden
  Moduls den Start verhindert).

## Release-Ablauf (nur wenn der Nutzer es verlangt)

1. Tests, Linter und Paketprüfung grün (siehe oben)
2. `CHANGELOG.md`: „## [Unreleased]“ → „## [x.y.z] - JJJJ-MM-TT“, neues
   leeres Unreleased darüber
3. `ROADMAP.md`: Eintrag unter „Letzte Releases“
4. Version in `src/open_bos_stream/version.py` und
   `tests/test_server_profile.py`
5. Commit „release: version x.y.z“ **nur mit diesen vier Dateien** (kein
   Code) → `git tag vx.y.z` → `git push origin main` und
   `git push origin vx.y.z`

## Regeln

- Interne Entwürfe (`docs/entwurf-*`) sind gitignored und werden nie
  veröffentlicht.
- Widmung in der Oberfläche beibehalten: „Danke an alle helfenden Hände im
  Einsatz, besonders der FF Agathenburg.“
- Zugangsdaten (DJI App Key/License, Tokens) nie ins Repository oder in den
  Chat – nur in Konfigurationsdateien auf dem Server.
- Fokus: Server-Profil; die Kiosk-Anzeige (`display/`, `web_access/`) ist
  eingefroren.
- Fahrplan und offene Punkte: `ROADMAP.md`.
