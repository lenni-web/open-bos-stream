# Datensicherung

Gesichert werden Datenbank (Konten, Wehren, Einsätze, Checklisten, Drohnen-
und Flugdaten), Konfiguration mit allen Schlüsseln, Dokumente,
Ereignisprotokoll und `/etc/open-bos-stream`. Die Sicherung läuft, ohne die
Anwendung anzuhalten.

**Die Sicherung liegt zunächst auf demselben Server**
(`/var/backups/open-bos`, nur für root). Das hilft bei Bedienfehlern und
missglückten Updates, nicht beim Ausfall des Servers. Dafür gibt es
[externe Ziele](#externe-ziele).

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

## Externe Ziele

```bash
./scripts/configure-backup-target.sh
```

Das Skript fragt Art und Zugangsdaten ab und prüft die Verbindung. Mehrere
Ziele nebeneinander sind möglich.

| Art | Was nötig ist |
|---|---|
| NAS über Windows-Freigabe (SMB) | Adresse, Name der Freigabe, Benutzer, Passwort |
| NAS oder zweiter Rechner über SSH (SFTP) | Adresse, Benutzer, Ordner; das Skript erzeugt einen Schlüssel, der dort eingetragen wird |
| Nextcloud | Adresse, Benutzer, App-Passwort (Einstellungen → Sicherheit) |
| anderer WebDAV-Speicher | WebDAV-Adresse (`https://`), Benutzer, Passwort |
| eingehängter Ordner oder Festplatte | Pfad; der Speicher muss selbst eingehängt werden |

```bash
./scripts/configure-backup-target.sh --list
```

```bash
./scripts/configure-backup-target.sh --test
```

```bash
./scripts/configure-backup-target.sh --remove NAME
```

**Erreichbarkeit:** Der Server muss das Ziel selbst erreichen. Steht er im
Rechenzentrum und das NAS im Gerätehaus, braucht es eine Verbindung dorthin
(z. B. VPN). Eine Freigabe nie offen ins Internet stellen.

**Verschlüsselung:** Nach außen geht nur Verschlüsseltes (`gpg`, AES-256).
Das Passwort wird beim ersten Ziel festgelegt oder erzeugt. **Ohne dieses
Passwort ist keine Wiederherstellung möglich** – außerhalb des Servers
aufbewahren.

**Wann übertragen wird:** nach der täglichen und nach jeder von Hand
gestarteten Sicherung. Die Aufbewahrung gilt auf dem Ziel wie auf dem Server.
Ist ein Ziel nicht erreichbar, bleibt die Sicherung auf dem Server bestehen;
die Systemseite zeigt den Fehler, und die Benachrichtigung zur Datensicherung
greift.

**Aufnahmen und Snapshots** je Ziel wählbar. Sie werden einzeln verschlüsselt
unter `media/` abgelegt, jede nur einmal, und dort nie gelöscht.

**Schutz vor Löschung:** Wer den Server übernimmt, kommt mit den hinterlegten
Zugangsdaten auch an die Kopien. Deshalb ein eigenes Konto nur für die
Sicherung anlegen und auf dem Ziel zusätzlich Versionen bzw. Schnappschüsse
einschalten.

Die Einstellungen stehen in `/etc/open-bos-stream/backup-targets.conf` (nur
root). Über die Weboberfläche lassen sie sich weder lesen noch ändern.

### Aus einer externen Kopie wiederherstellen

Die Datei (`open-bos-….tar.gz.gpg`) auf den Server holen und einspielen; das
Verschlüsselungspasswort wird bei Bedarf abgefragt:

```bash
./scripts/restore.sh open-bos-DATUM-UHRZEIT-daily.tar.gz.gpg
```

An jedem anderen Rechner lässt sie sich mit GnuPG bzw. Gpg4win öffnen.
Aufnahmen werden einzeln so entschlüsselt.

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
bleibt darin, bis die Aufbewahrung abläuft; Aufnahmen auf externen Zielen
müssen dort selbst gelöscht werden. Nur Server-Administratoren
sollten Zugriff haben; Kopien nach außen nur verschlüsselt.
