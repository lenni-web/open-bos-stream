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

> **Stand:** Mit der Mavic 3T und Pilot 2 geprüft: Starten, Stoppen und
> Bildqualität aus Open BOS; die Linse folgt der Auswahl in Pilot 2.

1. Unter „Drohnen“ bei der DJI-Drohne (mit Wehr) „Livebild“ einschalten.
2. Bei Bedarf Empfangsprofil, „Im Einsatz aufnehmen“ und „Autostart“ wählen.
3. Starten und stoppen an der Drohne, im Einsatz, automatisch oder direkt
   in Pilot 2 (siehe unten).
4. „Bildqualität“ senkt bei schwachem Netz das Datenvolumen.
5. Die Linse (Weitwinkel, Zoom, Wärmebild) wählt der Pilot in Pilot 2; das
   Livebild folgt ihr. Aus Open BOS lässt sie sich nicht umschalten: Pilot 2
   beantwortet den Befehl dafür nicht (mit der Mavic 3T geprüft).

### Start in Pilot 2

Nach dem Verbinden über `/dji` übergibt die Seite Pilot 2 die
Empfangsadresse der Drohne an dieser Fernsteuerung. Sie zeigt dann
„Livebild von … lässt sich auch in Pilot 2 starten.“ Der Pilot startet und
stoppt das Livebild in Pilot 2 über das Wolkensymbol der Cloud-Verbindung:
Antippen öffnet die Übersicht mit dem Startknopf für das Livebild.
Open BOS erkennt Start und Stopp nach einigen Sekunden, trägt beides ins
Einsatztagebuch ein und startet ein dort beendetes Livebild im selben
Einsatz nicht per Autostart neu.

> **Stand:** Mit der Mavic 3T und Pilot 2 geprüft.

Das Bild kommt per RTMP an (Port 1935, unverschlüsselt); die Cloud-Verbindung
überträgt nur den Startbefehl. Open BOS verwaltet Empfangsadresse und
Sende-Schlüssel selbst. Die Verbindungsseite `/dji` muss einmal verbunden
worden sein.

## Quadranten auf der Fernsteuerung

> **Stand:** Anzeige der Quadranten und Speichern in Pilot 2 gezeichneter
> Elemente mit der Mavic-3T-Fernsteuerung geprüft.

Nach dem Verbinden über `/dji` zeigt die Karte in Pilot 2 je laufendem Einsatz
der eigenen bzw. beteiligten Wehr eine gesperrte Ebene mit Einsatzort und
Quadranten; Übungen tragen „ÜBUNG“ im Namen. Änderungen kommen nach wenigen
Sekunden an, mit dem Einsatzende verschwindet die Ebene.

| Status | Farbe in Pilot 2 |
|---|---|
| offen | Blau |
| zugewiesen | Gelb |
| wird abgesucht | Orange (laut DJI-Doku `0xB620E0`) |
| abgesucht | Grün |
| Fund / Hinweis | Rot |

Die Einsatz-Ebene ist in Pilot 2 schreibgeschützt; Quadranten werden in
Open BOS bearbeitet. Gezeichnet wird in Pilot 2 in der Ebene „Von den Fernsteuerungen“.
Diese Punkte, Linien und Flächen werden höchstens 30 Tage gespeichert, an
Fernsteuerungen der eigenen Wehr weitergegeben und auf der Einsatzkarte als
Ebene „Von den Fernsteuerungen“ angezeigt (nur lesen, mit Name, Wehr und Uhrzeit).

Flächen aus Pilot 2 zählen nicht zu den Quadranten des Einsatzes. Das
Bedienfeld der Einsatzkarte führt sie gesondert auf („Von den Fernsteuerungen: … nicht
eingerechnet“), sofern sie seit Einsatzbeginn und höchstens 10 km vom Einsatz
entfernt gezeichnet wurden. „Als Quadrant übernehmen“ (im Bedienfeld oder
beim Antippen der Fläche) macht daraus einen normalen Quadranten mit Status,
Zuständigkeit und Eintrag im Einsatzbericht; die Zeichnung in Pilot 2
entfällt dabei.

Mit dem Einsatzende werden die nicht übernommenen Zeichnungen des Einsatzes
gelöscht, auf der Einsatzkarte wie in Pilot 2. Dazu zählen alle Zeichnungen
der beteiligten Wehren zwischen Einsatzbeginn und -ende, die höchstens 10 km
vom Einsatzort entfernt sind (ohne Einsatzort: von einem Quadranten). Gehört
eine Zeichnung auch zu einem anderen laufenden Einsatz, bleibt sie stehen.
Das Einsatztagebuch nennt die entfernten Zeichnungen. Quadranten des
Einsatzes, auch übernommene, bleiben erhalten.

Der Zugang der Karte gilt sieben Tage ab dem Öffnen von `/dji`. Er endet
sofort, wenn die Fernsteuerung gesperrt oder entfernt, das Konto deaktiviert
oder sein Passwort geändert wird.

Prüfen am Gerät: Erscheinen die gesperrten Ebenen? Stimmen die Farben? Kommen
Statusänderungen ohne Neuladen an? Fehler stehen im Verbindungsprotokoll auf
`/dji` und in `sudo journalctl -u open-bos-stream -f`.

## Andere Drohnen und Standorte auf der Fernsteuerung

> **Stand:** Geteilte Standorte mit der Mavic-3T-Fernsteuerung geprüft;
> andere Drohnen noch nicht (bisher nur eine Drohne im Test).

Nach dem Verbinden über `/dji` zeigt die Karte in Pilot 2 aus laufenden
Einsätzen der eigenen bzw. beteiligten Wehr:

- Drohnen, die dem Einsatz zugeordnet sind und gerade senden, samt ihrer
  Fernsteuerung. Die eigene Fernsteuerung und Drohne zeigt Pilot 2 selbst.
- Standorte, die Personen auf der Einsatzkarte freiwillig teilen. Sie
  verschwinden fünf Minuten nach der letzten Meldung. Ist die Messung älter
  als eine Minute, steht das Alter am Namen („Stand vor 4 min“).

Die Positionen werden alle drei Sekunden gesendet. Die Anzeige dient der
Übersicht und ersetzt weder Luftraumbeobachtung noch Absprachen zwischen den
Fernpiloten.

Prüfen am Gerät: Erscheinen andere Drohnen und Personen, mit passendem Namen
und Symbol? Bewegen sie sich flüssig? Verschwinden sie nach dem Einsatzende?

## Flugbuch

> **Stand:** Noch nicht an der Drohne geprüft.

Jeder Flug einer zugeordneten DJI-Drohne wird automatisch erfasst: Start, wenn
die Drohne in der Luft meldet, Landung, wenn sie wieder am Boden ist oder zwei
Minuten keine Daten kommen. Flüge unter 15 Sekunden entfallen. Gespeichert
werden Dauer, größte Höhe über Startpunkt, größte Entfernung, Strecke,
Akkustand bei Start und Landung, die Akkus und – falls die Drohne einem
laufenden Einsatz zugeordnet ist – der Einsatz.

Pilot ist, wer zuletzt an der Fernsteuerung der Drohne über `/dji` angemeldet
war. Bei geteilten Fernsteuerungen korrigieren Admins der Wehr den Piloten im
Flugbuch; Pilot und Admins tragen Notizen ein.

- **Seite „Drohnen“ → Flugbuch:** Flüge der Wehr mit Filtern (Zeitraum, Pilot,
  Drohne), Summen je Pilot und Drohne, CSV-Datei. Jede Drohne zeigt in der
  Geräteliste Anzahl, Flugzeit und letzten Flug.
- **Mein Konto → Mein Flugbuch:** eigene Flüge der letzten 12 Monate, etwa
  für den Nachweis der Flugpraxis.
- **Einsatz:** Flüge im Abschnitt „Drohnen im Einsatz“ und im Einsatzbericht.

Das Flugbuch hilft beim Nachweis, ersetzt aber kein vorgeschriebenes
Betriebstagebuch, solange dessen Inhalt nicht abgedeckt ist.

## Akkus

> **Stand:** Noch nicht an der Drohne geprüft; welche Felder ein Modell
> meldet, unterscheidet sich (z. B. Ladezyklen, Lagertage).

Aus den Flugdaten führt Open BOS je Akku (Seriennummer) Ladezyklen,
Temperaturen, Flüge, Flugzeit und letzten Ladestand. Hinweise gibt es bei:

| Hinweis | Grenze |
|---|---|
| viele Ladezyklen | ab 200 Zyklen |
| lange voll gelagert | ab 10 Tagen laut Drohne |
| heiß | über 60 °C |
| kalt gestartet | unter 15 °C in der ersten Minute des Flugs |
| tief entladen | unter 10 % bei der Landung |

Neue Hinweise erscheinen im Ereignisprotokoll der Wehr und als
Push-Benachrichtigung „Auffälliger Drohnenakku“ an alle, die die Drohnen der
Wehr sehen und das Ereignis eingeschaltet haben. Admins der Wehr setzen
Hinweise nach der Prüfung zurück, tragen Notizen ein oder sondern Akkus aus.
Maßgeblich bleiben die Angaben des Herstellers.

## Überflogene Fläche

Aus Position, Höhe über Startpunkt und Kameraneigung schätzt Open BOS den
Streifen, den die Kamera gesehen hat: Breite = 2 × Höhe × tan(30°), also etwa
die Flughöhe selbst. Gezählt wird nur bei nach unten gerichteter Kamera
(Neigung mindestens 45°) und zwischen 5 und 150 m Höhe. Die Einsatzkarte zeigt
die Streifen als grüne Ebene und je Quadrant den Anteil („≈ 80 % überflogen“);
ab 90 % schlägt sie „Als abgesucht markieren“ vor. Pilot 2 zeigt den Anteil in
10-%-Schritten im Namen des Quadranten. Der Einsatzbericht nennt ihn je
Quadrant.

Die Schätzung kennt weder Gelände noch Bewuchs, Zoom oder Wärmebild.
Überflogen heißt nicht abgesucht – die Entscheidung bleibt beim Menschen.

## Funde auf der Fernsteuerung

Ein Punkt, der in Pilot 2 mit einem Namen beginnend mit „Fund“ gesetzt wird
(z. B. „Fund Jacke“), wird zum Fund des Einsatzes der Fernsteuerung: rot auf
der Einsatzkarte und in Pilot 2, Eintrag im Einsatztagebuch und
Push-Benachrichtigung. Andere Punkte lassen sich auf der Einsatzkarte mit
„Als Fund übernehmen“ übernehmen.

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
