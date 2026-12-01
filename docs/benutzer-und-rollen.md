# Benutzer, Organisationen und Rollen

Organisationsbaum, Rollen, Ersteinrichtung und Gastlinks.

Seit Version 0.21 bildet Open BOS den Landkreis mit seinen Feuerwehren ab.
Konten, Organisationen, Rollen und Fernpilotennachweise liegen in einer
SQLite-Datenbank (`config/open-bos.db`, nur für den Dienstbenutzer lesbar).
Änderungen am Datenmodell spielt `update.sh` beim Start automatisch ein
(Alembic). Eine Sicherung des Ordners `config/` genügt, um alles zu sichern.

## Ersteinrichtung

Beim ersten Aufruf nach der Installation fordert Open BOS dazu auf, das erste
Konto (Superadmin) anzulegen. Dafür ist ein einmaliger **Einrichtungscode**
nötig, damit niemand einen frisch installierten Server vor dem Betreiber
übernehmen kann. Der Installer zeigt den Code am Ende an; er steht außerdem in
`config/setup.code` (nur für den Dienstbenutzer lesbar, z. B.
`sudo cat /opt/open-bos-stream/config/setup.code`). Das Journal nennt nur
den Ort, nicht den Code. Nach der Einrichtung wird er gelöscht.

## Organisationsbaum

```text
Landkreis
├── Stadt-, Gemeinde- oder Samtgemeindefeuerwehr
│   └── Ortsfeuerwehren
└── Kreiseinheiten (bei Bedarf)
```

Im Menüpunkt **„Organisation“** (für Wehr-Admins, Kreis-Admins und
Superadmins) legen Admins Untereinheiten
an, benennen sie (mit Kurzname, z. B. „OF Hagen“), hinterlegen den Standort
der Wache, archivieren oder löschen leere Einheiten.

## Rollen

| Rolle | darf |
|---|---|
| **Zuschauer** | Livebilder, Karte und Wetter der eigenen Organisation |
| **Drohnenteam** | zusätzlich Gastlinks für Quellen der eigenen Organisation |
| **Wehr-Admin** | zusätzlich Quellen der Organisation einrichten, Konten und Rollen im eigenen Bereich verwalten, Untereinheiten anlegen |
| **Ortsbrandmeister** | wie Wehr-Admin; nur in Ortsfeuerwehren vergebbar |
| **Kreis-Admin** (Wehr-Admin auf Landkreisebene) | alles im Landkreis, dazu serverweite Einstellungen wie Wetter, Systemseite |
| **Superadmin** | technische Verwaltung: Streaming-Ausgänge, Medien, E-Mail, Speicher, Display, Webzugriff; vergibt die Superadmin-Rolle |

- Rollen **vererben sich nach unten**: Wer bei der Samtgemeindefeuerwehr
  Wehr-Admin ist, ist es auch in allen Ortsfeuerwehren darunter.
- Eine Person kann in mehreren Organisationen unterschiedliche Rollen haben,
  auch mehrere in derselben (z. B. Ortsbrandmeister und Drohnenteam); es gelten
  die Rechte der höchsten Rolle.
- **Quellen gehören einer Wehr.** Konten sehen nur die Quellen ihrer
  Organisationen (samt Unterbaum) und Quellen ohne Zuordnung. Das gilt auch
  für Vollbild, WebRTC/HLS-Abrufe über Caddy und MediaMTX-Medientoken, das
  Ereignisprotokoll und die Gastlinks.
- Kontodaten (Name, Passwort, Sperre) ändert, wer **alle** Organisationen des
  Kontos verwaltet; Rollen im eigenen Bereich vergeben auch Wehr-Admins
  anderer Ebenen. Mindestens ein Superadmin bleibt immer erhalten.
- Nach einer Rollenänderung muss sich das Konto neu anmelden.
- **Fernpilotennachweise** (EU-Kompetenznachweis A1/A3, Fernpilotenzeugnis
  A2, STS) werden mit Nummer und Ablaufdatum je Konto erfasst; abgelaufene
  Nachweise sind rot markiert. Jede Person kann ihre eigenen Nachweise
  pflegen.
- Änderungen an Organisationen, Konten, Rollen und Nachweisen landen im
  Änderungsprotokoll der Datenbank.

## Übernahme beim Update auf 0.21

Beim ersten Start legt Open BOS den **„Landkreis“** und darunter die
Start-Organisation **„Meine Feuerwehr“** an (beide umbenennbar) und übernimmt
die bisherigen Konten aus `config/users.yaml`:

| bisher | danach |
|---|---|
| Superadmin | Superadmin und Kreis-Admin |
| Admin | Wehr-Admin der Start-Organisation |
| Viewer | Zuschauer der Start-Organisation |

Passwörter bleiben gültig. Die alte Datei wird als `users.yaml.importiert`
aufbewahrt. Bestehende Quellen und Gastlinks werden der Start-Organisation
zugeordnet.

Die Rechte werden sowohl in der Oberfläche als auch an jedem API-Endpunkt
geprüft. Jede Route deklariert ihre Mindestrolle (`auth/roles.py`); ein Test
schlägt fehl, sobald eine Route ohne Rolle hinzukommt.

Der lokale Kiosk erhält ausschließlich eine auf Loopback begrenzte
Viewer-Ansicht. Zusätzlich muss Chromium ein geheimes Ticket vorlegen, das der
Display-Dienst bei jedem Start neu erzeugt. Im normalen Chromium-Modus ist eine reguläre Anmeldung nötig,
wenn Einstellungen bedient werden sollen.
Eine vorübergehend nicht erreichbare Quelle wird unabhängig mit begrenztem
Backoff neu verbunden und unterbricht die übrigen Quellen nicht.

## Gastlinks für externe Stellen

Drohnenteams, Wehr-Admins und Superadmins erstellen unter Livebilder über
„Gastlinks“ → „Neuer Gastlink“ für Quellen ihrer Organisation einen
Link für Stellen ohne eigenes Konto, z. B. Polizei oder Kreisbrandmeister:
Bezeichnung, freigegebene Quellen und Gültigkeit (2, 8, 24 oder höchstens
48 Stunden). Der Link wird einmalig mit QR-Code angezeigt und lässt sich
kopieren oder auf dem Handy direkt teilen.

Gäste sehen eine reduzierte Ansicht mit den freigegebenen Livebildern
(einschließlich Vollbild) und der Karte – ohne Ereignisprotokoll, Mediathek,
Einstellungen oder Systemangaben. Die Freigabe gilt pro Quelle auch für die
Videoabrufe selbst: Caddy (`/auth/media-access`) und die
MediaMTX-Leserprüfung lassen Gäste nur die Streams der gewählten Quellen
abrufen. Nach Ablauf oder Sperrung endet die Gastansicht innerhalb weniger
Sekunden.

Unter Livebilder → „Gastlinks“ stehen alle aktiven Links sowie, eingeklappt, die in den
letzten 30 Tagen abgelaufenen oder gesperrten, mit Ersteller, Ablauf und
letztem Zugriff; ältere werden gelöscht. Jeder Admin kann aktive Links
sperren. Erstellen, Öffnen, Sperren und Ablauf eines Gastlinks
erscheinen zusätzlich im Ereignisprotokoll der Übersicht (für Admins und
Superadmins, Ereignisse der letzten 24 Stunden). Gespeichert wird nur ein Hash des Links in `config/guest_links.json`
(Rechte 0600). Öffnet ein angemeldeter Benutzer einen Gastlink im selben
Browser, bleibt seine Anmeldung erhalten; zum Ausprobieren eignet sich ein
privates Fenster.
