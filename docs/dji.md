# DJI-Anbindung einrichten (Cloud API, Pilot 2)

Live-Daten liefern Enterprise-Drohnen, die mit **DJI Pilot 2** geflogen
werden, zum Beispiel die Mavic 3E/3T mit der RC Pro Enterprise.
Consumer-Drohnen (DJI Fly) senden weiterhin nur ihr Livebild per RTMP.

> **Stand:** Die Verbindung wurde mit der Fernsteuerung einer Mavic 3T und
> Pilot 2 bestätigt.

## Voraussetzungen

- Server-Profil mit HTTPS und eigener Domain
- DJI-Entwicklerkonto mit einer App vom Typ „Cloud API“
  (App-ID, App Key, Lizenz)
- Fernsteuerung mit Internetzugang (Hotspot oder LTE)

## Server

```bash
./scripts/update.sh
```

```bash
./scripts/configure-dji.sh
```

```bash
sudo nano /opt/open-bos-stream/config/dji.yaml
```

Dort `app_id`, `app_key` und `license` eintragen, speichern und neu starten:

```bash
sudo systemctl restart open-bos-stream.service
```

Die Datei enthält Zugangsdaten: nicht kopieren, nicht ins Repository.

## Fernsteuerung

1. In Pilot 2 „Cloud Service“ (Cloud-Dienste) → „Open Platforms“ öffnen.
2. `https://<domain>/dji` eingeben und mit dem eigenen Konto anmelden
   (Drohnenteam oder höher).
3. In Open BOS unter „Drohnen“ die neuen Geräte benennen und einer Wehr
   zuordnen. Erst dann erscheinen die Daten auf der Karte der Wehr.

## Aufzeichnung

- Jede Nachricht von Drohne und Fernsteuerung wird unverändert gespeichert.
- Hat die Wehr genau einen laufenden Einsatz, wird die Drohne automatisch
  zugeordnet, sonst auf der Einsatzseite unter „Drohnendaten“.
- Bei Zuordnung werden bereits empfangene Daten ab Alarmzeit nachgetragen.
- Daten mit Einsatz bleiben, bis der Einsatz gelöscht wird. Daten ohne
  Einsatz werden nach 24 Stunden gelöscht.
- Download auf der Einsatzseite: Flugwerte (CSV) und alle Daten (JSONL).
- Nicht erfasst wird, was während eines Funklochs nicht gesendet wurde.

## Fehlersuche beim ersten Verbinden

- Die Seite `/dji` zeigt unten ein Verbindungsprotokoll. Die Fernsteuerung
  verbindet sich per MQTT über WebSocket (`wss://<domain>:443/mqtt`); der
  Aufbau darf bis zu einer Minute dauern.
- Broker: `sudo tail -f /var/log/mosquitto/mosquitto.log`
- Anwendung: `sudo journalctl -u open-bos-stream -f`
- Kommt nichts beim Broker an: `sudo tcpdump -ni any tcp port 8883`
- `public_scheme` nicht auf `tcp` stellen: Das Broker-Passwort ginge
  unverschlüsselt über das Netz.

## Livebild

1. Unter „Drohnen“ eine Drohne mit RTMP-Empfang derselben Wehr anlegen.
2. Bei der DJI-Drohne unter „Livebild“ auswählen.
3. Starten und stoppen an der DJI-Drohne oder im Einsatz; „Autostart“ startet
   von selbst, solange die Drohne in einem Einsatz ist und sendet.

Die Verbindungsseite `/dji` muss dafür einmal verbunden worden sein. RTMP von
der Fernsteuerung zum Server ist unverschlüsselt (Port 1935).

## Abschalten oder Konten verwerfen

```bash
./scripts/configure-dji.sh --new-password
```

```bash
./scripts/configure-dji.sh --disable
```

Jede Fernsteuerung hat ein eigenes Broker-Konto zu ihrer Seriennummer und liest
nur ihre eigenen Befehle. Bei jeder Anmeldung wird das Passwort erneuert.
Sperren oder Entfernen unter „Drohnen“ löscht das Konto.
