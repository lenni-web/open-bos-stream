# Installation und Betrieb des Dienstes

Installation, Aktualisierung und Verwaltung des Systemdienstes. Für einen öffentlich erreichbaren Server siehe auch [Serverprofil](server-profil.md).

## Installation

Repository klonen:

```bash
git clone <repository-url>
cd open-bos-stream
```

Installer starten:

```bash
./scripts/install.sh
```

Der Installer fragt bei einer interaktiven Neuinstallation nach dem Profil:

- `local`: Raspberry Pi bzw. lokaler Rechner mit optionaler Capture Card und
  lokalem Wayland-Display
- `server`: Debian-Server mit Netzwerkquellen, ohne Chromium, labwc, seatd
  und Display-Dienst

Für eine nicht-interaktive Installation kann das Profil direkt angegeben
werden:

```bash
./scripts/install.sh --profile server
```

Die Auswahl wird in `/etc/open-bos-stream/profile` gespeichert. Ein Update
verwendet automatisch das vorhandene Profil. Ein bewusster Profilwechsel ist
mit `./scripts/update.sh --profile local|server` möglich.

MediaMTX wird in beiden Profilen als Systemkomponente unter
`/usr/local/bin/mediamtx` verwaltet. Ist dort noch keine Binärdatei vorhanden,
übernimmt der Installer zunächst eine vorhandene Altinstallation aus dem
`PATH` oder aus `/home/<service-user>/mediamtx`. Fehlt MediaMTX vollständig,
lädt er die zum System passende offizielle Version für `amd64`, `arm64`,
`armv7` oder `armv6`, prüft deren SHA256-Summe und installiert sie.
Der frühere Standardpfad `/home/streampi/mediamtx` wird dabei ausdrücklich
auch dann erkannt, wenn `install-service.sh` direkt aufgerufen wird.

Bei einer interaktiven Erstinstallation wird der Download bestätigt. Für
automatisierte Installationen stehen folgende Optionen zur Verfügung:

```bash
# Fehlende Installation automatisch ergänzen (Standard)
./scripts/install.sh --profile local

# Die im Projekt festgelegte Version bewusst neu installieren
./scripts/install.sh --profile server --install-mediamtx

# Eine bestimmte kompatible Version installieren
./scripts/install.sh --install-mediamtx --mediamtx-version 1.21.4

# Bereits heruntergeladenes offizielles Archiv verwenden
./scripts/install.sh \
  --mediamtx-version 1.21.4 \
  --mediamtx-archive /pfad/mediamtx_v1.21.4_linux_arm64.tar.gz

# Download deaktivieren und eine vorhandene Installation verlangen
./scripts/install.sh --no-install-mediamtx
```

Liegt neben einem lokalen Archiv eine Datei mit der Endung `.sha256`, wird
diese Prüfsumme verwendet. Andernfalls lädt der Installer die offizielle
Prüfsummendatei des gewählten Releases. Normale Updates behalten eine bereits
installierte MediaMTX-Version bei; ein Versionswechsel erfolgt nur mit
`--install-mediamtx`.

Bezugsquelle und Release-Artefakte:
[offizielle MediaMTX-Releases](https://github.com/bluenviron/mediamtx/releases).

Der Installer übernimmt automatisch:

- Installation der Systemabhängigkeiten
- Installation oder Migration von MediaMTX
- Deployment nach `/opt/open-bos-stream`
- Einrichtung der Produktionsumgebung
- Erstellung der Python-Virtualenv
- Installation des systemd-Dienstes
- Funktionsprüfung

## Installation als root und Dienstbenutzer

Der Installer kann sowohl als normaler Benutzer mit `sudo` als auch direkt
als `root` ausgeführt werden. Die Anwendung selbst läuft unabhängig davon
immer unter einem unprivilegierten Dienstkonto. Standardmäßig verwendet Open
BOS Stream weiterhin `streampi:video`, damit bestehende Raspberry-Pi-Systeme
kompatibel bleiben.

Fehlen Benutzer oder Gruppe auf einem frischen Debian-System, legt der
Installer sie automatisch an. Der Benutzer erhält ein Home-Verzeichnis und
eine gesperrte Passwortanmeldung; er wird nicht in die Gruppe `sudo`
aufgenommen. Die gewählte Identität wird dauerhaft in
`/etc/open-bos-stream/install.env` gespeichert und bei Updates wiederverwendet.

Für eine abweichende Dienstidentität:

```bash
./scripts/install.sh \
  --profile server \
  --service-user openbos \
  --service-group openbos
```

Auch ein späterer bewusster Wechsel ist möglich:

```bash
./scripts/update.sh \
  --service-user openbos \
  --service-group openbos
```

Die systemd-Units, Laufzeitverzeichnisse und notwendigen sudoers-Regeln werden
dabei neu erzeugt. Bei einem Root-Aufruf weist der Installer ausdrücklich
darauf hin, dass die Dienste trotzdem unprivilegiert gestartet werden.

Für Git bleibt der Eigentümer des geklonten Repositorys maßgeblich. Gehört
das Repository root, führt auch das Update den Git-Abruf als root aus. Bei
privaten Repositories müssen deshalb die passenden Zugangsdaten für diesen
Repository-Eigentümer vorhanden sein.

Die Installation wurde sowohl als lokales Raspberry-Pi-Profil als auch als
Serverprofil auf einem frischen Debian-System vorgesehen. Abgebrochene
Installationen können nach Behebung der Ursache erneut mit denselben Optionen
gestartet werden; vorhandene Laufzeitdaten und Konfigurationen bleiben dabei
erhalten.

## Update

Ein bestehendes System wird aktualisiert mit:

```bash
./scripts/update.sh
```

Dabei bleiben erhalten:

- `config/`
- `mapdata/`
- `recordings/`
- `snapshots/`

## Wichtige Installationsskripte

| Skript | Beschreibung |
|---------|--------------|
| `install.sh` | Vollständige Neuinstallation |
| `update.sh` | Aktualisierung einer bestehenden Installation |
| `verify-installation.sh` | Installationsprüfung |
| `install-service.sh` | Installation des systemd-Dienstes |
| `configure-server-access.sh` | Caddy, WebRTC und optionale UFW-Regeln |

## Systemdienst

Status prüfen:

```bash
systemctl status open-bos-stream.service
```

Dienst neu starten:

```bash
sudo systemctl restart open-bos-stream.service
```

Logs anzeigen:

```bash
journalctl -u open-bos-stream.service -f
```

## Deployment-Information

Die installierte Version wird gespeichert in:

```
/opt/open-bos-stream/.deployment
```

Beispiel:

```
Version=0.4.10
Commit=abc1234
Installed=2026-07-22 18:42:11
```
