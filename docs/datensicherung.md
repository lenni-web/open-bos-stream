# Datensicherung

Gesichert werden Datenbank (Konten, Wehren, Einsätze, Checklisten, Drohnen-
und Flugdaten), Konfiguration mit allen Schlüsseln, Dokumente,
Ereignisprotokoll und `/etc/open-bos-stream`. Die Sicherung läuft, ohne die
Anwendung anzuhalten.

**Sie liegt auf demselben Server** (`/var/backups/open-bos`, nur für root).
Sie hilft bei Bedienfehlern und missglückten Updates, nicht beim Ausfall des
Servers.

## Wann gesichert wird

| Anlass | Aufbewahrt |
|---|---|
| täglich gegen 3:20 Uhr | 14 Tage, dazu 8 Wochenstände |
| vor jedem Update | die letzten 5 |
| von Hand | die letzten 10 |
| vor einer Wiederherstellung | die letzten 3 |

```bash
./scripts/backup.sh
```

```bash
./scripts/backup.sh --list
```

## Aufnahmen und Snapshots

Standardmäßig nicht enthalten. Einmalig mit `./scripts/backup.sh --with-media`,
dauerhaft mit `BACKUP_MEDIA=yes` in `/etc/open-bos-stream/backup.env`. Sie
werden nach `/var/backups/open-bos/media` kopiert; dort wird nie etwas
gelöscht, auch wenn die Aufnahme in Open BOS entfernt wurde.

Ein anderes Ziel, z. B. eine zweite Festplatte: `BACKUP_TARGET=/pfad` in
derselben Datei.

## Wiederherstellen

```bash
./scripts/restore.sh /var/backups/open-bos/open-bos-DATUM-UHRZEIT-daily.tar.gz
```

Das Skript prüft die Sicherung, fragt nach, sichert den jetzigen Stand und
spielt dann ein. Sicherungen aus einer neueren Programmversion werden
abgelehnt: zuerst aktualisieren. `--with-system` stellt zusätzlich Domain und
Firewall-Wahl wieder her (für einen neuen Server nur mit Bedacht).

Auf einem neuen Server: Open BOS installieren, Archiv hinkopieren,
wiederherstellen, bei DJI-Anbindung `./scripts/configure-dji.sh` ausführen.

## Datenschutz

Die Archive enthalten Zugangsdaten und personenbezogene Daten. Gelöschtes
bleibt darin, bis die Aufbewahrung abläuft. Nur Server-Administratoren
sollten Zugriff haben; Kopien nach außen nur verschlüsselt.
