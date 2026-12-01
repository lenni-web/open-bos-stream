# Betrieb

Ereignisprotokoll, E-Mail-Benachrichtigungen und Zeitzone.

## Ereignisprotokoll

Das Ereignisprotokoll in der Übersicht wird vom Server geführt – auch dann,
wenn keine Oberfläche geöffnet ist – und ist für alle Admins und Superadmins
gleich. Erfasst werden unter anderem:

- Signal einer Quelle verfügbar oder verloren (Verlust nach zwei Prüfungen)
- Aufnahme gestartet, gespeichert, abgebrochen oder fehlgeschlagen
- Snapshot erstellt, Aufnahmen und Snapshots gelöscht
- Weiterleitung gestartet, gestoppt oder unerwartet beendet
- Streaming-Server nicht erreichbar, Speicher knapp oder erschöpft
- Konfiguration, Speicherschutz, Aufnahmesteuerung und Benachrichtigungen
  gespeichert
- Gastlinks erstellt, geöffnet, gesperrt oder abgelaufen
- versendete und fehlgeschlagene E-Mail-Benachrichtigungen
- Start und Ende des Dienstes

Bei Bedienaktionen steht der auslösende Benutzer am Ende der Meldung. Die
Einträge liegen in `config/event_log.jsonl`, überstehen Neustarts und
Updates und werden nach 30 Tagen automatisch entfernt. Die Oberfläche zeigt
beim Öffnen die letzten 200 Einträge und lädt danach nur neue nach.
„Leeren“ blendet die bisherigen Einträge nur im eigenen Browser aus; für
andere bleiben sie erhalten. Zuschauer und Gäste sehen das Protokoll nicht.

## E-Mail-Benachrichtigungen bei Störungen

In den Einstellungen richtet ein Superadmin unter „Benachrichtigungen“ den
Versand über einen eigenen SMTP-Server ein (Server, Port, Verschlüsselung,
Benutzername, Passwort, Absender und bis zu zehn Empfänger). „Speichern und
Testnachricht senden“ prüft die Einstellungen sofort.

Gemeldet werden, jeweils einzeln abschaltbar:

| Ereignis | Auslöser |
|---|---|
| Drohne ohne Signal | Eine Quelle, die gesendet hat, ist 30 s ohne Signal |
| Streaming-Server nicht erreichbar | MediaMTX ist 20 s nicht erreichbar |
| Speicher knapp oder erschöpft | Warnschwelle bzw. Mindestgrenze unterschritten |
| Aufnahme abgebrochen oder fehlgeschlagen | Streamabbruch, Speichermangel oder ungültige Datei |
| Streaming-Ausgang unerwartet beendet | FFmpeg einer Weiterleitung beendet sich selbst |
| Server gestartet | Dienststart, z. B. nach Neustart, Update oder Absturz |

Kurze Aussetzer werden abgewartet, jede Störung wird höchstens alle zehn
Minuten gemeldet, und nach einer gemeldeten Störung folgt eine Entwarnung.
Quellen, die seit dem Start nie gesendet haben (Drohne nicht in der Luft),
gelten nicht als gestört. Die Überwachung läuft im Server, auch ohne geöffnete
Oberfläche; der Versand erfolgt im Hintergrund und bremst Streaming und
Aufnahme nicht aus.

Das SMTP-Passwort steht nicht in `config/stream.yaml`, sondern in
`config/notifications.secret` (Rechte 0600) und wird nie an den Browser
ausgeliefert. Ziel-URLs in Fehlermeldungen von Weiterleitungen werden ohne
Stream-Schlüssel versendet. Admins sehen weder Mailserver noch Empfänger.

## Zeitzone

Server laufen oft in UTC. Damit Uhrzeiten in E-Mails, Gastlink-Meldungen,
Dateinamen von Aufnahmen und Snapshots sowie im Journal der deutschen Zeit
entsprechen, verwendet Open BOS Stream unabhängig von der Systemzeitzone
`Europe/Berlin` mit automatischer Sommer-/Winterzeit. Eine andere Zone lässt
sich über die Umgebungsvariable `OPEN_BOS_TIMEZONE` setzen, z. B. per
systemd-Override des Dienstes. Die Systemzeit des Servers bleibt unverändert;
wer auch Systemprotokolle in deutscher Zeit möchte, kann zusätzlich
`sudo timedatectl set-timezone Europe/Berlin` ausführen.
