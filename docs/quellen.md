# Quellen (Drohnen und Kameras)

Empfang, Profile und Diagnose der Livebilder.

## Mehrere gleichwertige Quellen (vornehmlich Drohnen)

Eine Quelle ist alles, was ein Livebild liefert – vornehmlich Drohnen, aber
auch Netzwerkkameras oder eine Capture Card. In der Oberfläche heißen alle
Quellen „Drohnen“.

Auf der Seite „Drohnen“ lassen sich beliebig viele Quellen anlegen; eine feste
Obergrenze gibt es nicht. Stattdessen bewertet die Anwendung laufend CPU,
Arbeitsspeicher und Systemlast (Mittelwert über 30 Sekunden) und zeigt bei
hoher Auslastung auf allen Seiten einen Hinweis; hält eine Überlastung länger
als zwei Minuten an, gibt es eine Benachrichtigung per E-Mail bzw. Push.
Unterstützt
werden alle vorhandenen Eingangsadapter: Capture Card, RTMP, RTSP, SRT, UDP,
HTTP und HLS. Jede Quelle besitzt einen eigenen Namen, eine strikt validierte
ID sowie ein Verarbeitungsprofil:

- `Direkt / Stream Copy`: Video ohne Neukodierung übernehmen
- `Copy mit Zeitstempel-Korrektur`: Originalvideo mit reparierten Zeitstempeln
- `Copy-Reparatur · geringe Latenz`: kleinere Eingangsqueue und eng begrenzter
  RTSP-Puffer für bereits weitgehend stabile Quellen
- `Übersichts-Vorschau · ausgewogen (max. 480p)` (nur RTMP): transkodierte
  H.264-Vorschau mit maximal 854×480 Pixeln, 12 fps und etwa 1,1 Mbit/s;
  empfohlen für bis zu vier gleichzeitig aktive Quellen
- `Übersichts-Vorschau · sparsam (max. 360p)` (nur RTMP): transkodierte
  H.264-Vorschau mit maximal 640×360 Pixeln, 12 fps und etwa 800 kbit/s;
  empfohlen für viele gleichzeitige Quellen oder knappere CPU-Reserven
- `Transcodieren`: den pro Quelle gewählten Encoder verwenden

Unter Einstellungen → „Empfangsprofile“ legen ausschließlich Superadmins per
Haken fest, welche Profile beim RTMP-/SRT-Empfang allen Admins angeboten
werden. Versteckte Profile sehen Wehr-Admins nicht und können sie auch nicht
neu wählen; Drohnen, die ein solches Profil bereits nutzen, behalten es.
Mindestens ein Profil bleibt freigegeben.

Bei `Transcodieren` erscheinen Encoder, Bitrate, Pixelformat, GOP, Preset und
Tune direkt innerhalb der betroffenen Quelle. Es gibt keine missverständliche
globale Transcoding-Karte mehr; Quellen können unterschiedliche Einstellungen
verwenden.

Die Quellen lassen sich mit den Pfeilschaltflächen umsortieren. Diese
Reihenfolge wird gespeichert und ebenso im Livebildraster verwendet.
Das optionale Feld „Drohnen-Typ“ hält je Quelle das eingesetzte Modell fest,
ohne die technische Verarbeitung oder Empfangsadresse zu beeinflussen.

RTSP-Quellen können zusätzlich eine maskierte `Vorschau-URL` erhalten. Ist
sie gesetzt, nutzt die Liveübersicht diesen Stream anstelle der Haupt-URL.
Für 4K-/H.265-Kameras empfiehlt sich hier ein H.264-Substream mit 720p oder
1080p. Das reduziert Decoder- und WebRTC-Last deutlich. Beim Öffnen des
Vollbildmodus wechselt nur der gewählte Player auf einen separaten Viewerpfad
des Hauptstreams. Dieser Relay wird erst bei Bedarf gestartet, von mehreren
gleichzeitigen Vollbildnutzern gemeinsam verwendet und nach dem letzten Nutzer
mit zehn Sekunden Nachlaufzeit wieder beendet. Während des Starts und bei einem
Fehler bleibt der Substream sichtbar; beim Schließen wird ebenfalls wieder
der Substream verwendet. Eine leere Vorschau-URL verwendet weiterhin den
Hauptstream.

Liefert ein RTMP-Publisher nur einen einzelnen Stream, erzeugen die beiden
Vorschau-Profile daraus eine leichtere Browserausgabe. `Ausgewogen`
begrenzt das Bild auf 854×480, 12 fps und etwa 1,1 Mbit/s. Diese Variante ist
für bis zu vier gleichzeitig aktive Quellen der empfohlene Standard und bleibt
auf Tablets deutlich klarer. `Sparsam` begrenzt auf 640×360, 12 fps und etwa
800 kbit/s. Diese Variante ist für mehr parallele Quellen oder schwächere
Server vorgesehen. Beide Skalierungen erhalten das Seitenverhältnis;
720p-, 1080p-, 4K- und abweichende Formate funktionieren gleichermaßen und
kleinere Quellen werden nicht vergrößert. Audio ist in der Vorschau
deaktiviert. Das CPU-sparende `ultrafast`-Preset hält mehrere parallele
Vorschauen leichter in Echtzeit. Beim Vollbild wechselt der Browser bei beiden
Profilen auf den unveränderten RTMP-Eingang. Da die Vorschauen per Software
kodiert werden, sollte ihre CPU-Auslastung vor einem breiten Einsatz mit realen
Quellen geprüft werden.

Bestehende Konfigurationen mit dem bisherigen Vorschau-Profil werden nach
dem Update automatisch als `ausgewogen` interpretiert. Wer die geringere Last
der 360p-Variante behalten möchte, wählt anschließend ausdrücklich `sparsam`.

Snapshots und Aufnahmen verwenden immer den Originalstream in voller Qualität,
auch wenn die Liveübersicht eine reduzierte Vorschau zeigt. Bei den
RTMP-Vorschauprofilen ist das der unveränderte Publisherpfad, bei RTSP mit
Vorschau-URL der Kamera-Hauptstream. Dieser wird über denselben
bedarfsgesteuerten Relay wie die Vollbildanzeige bereitgestellt und während
einer Aufnahme offen gehalten. Steht der Hauptstream innerhalb von acht
Sekunden nicht bereit, wird ersatzweise die Vorschau verwendet; der
Medienbalken weist dann auf die Vorschauqualität hin.

Aufnahmen werden ohne erneute Videokodierung gespeichert. H.264 und H.265
bleiben unverändert, H.265 wird zusätzlich als `hvc1` gekennzeichnet, damit
Safari und iOS die Datei direkt abspielen können. Nur andere Videoformate
werden nach H.264 und browserfremdes Audio nach AAC konvertiert.

Können nicht alle Browser eine Aufnahme direkt abspielen, etwa H.265, erzeugt
der Server direkt nach Aufnahmeende im Hintergrund eine kompatible MP4-Datei.
Die Aufnahmen werden dabei nacheinander und mit niedrigerer Priorität
verarbeitet; bei langen 4K-Aufnahmen dauert das einige Zeit. Wird der Speicher
knapp oder ist die Kopie bereits bereinigt, entsteht sie erst beim Abspielen.
Der Download liefert immer das Original, das unverändert bleibt. Beim Löschen
der Aufnahme wird auch die Kopie entfernt.

Während einer laufenden Aufnahme wird noch kein Mediathek-Eintrag veröffentlicht.
Beim Stoppen beendet die Anwendung FFmpeg kontrolliert, prüft die temporäre Datei
mit `ffprobe` und übernimmt sie erst danach atomar als sichtbare MP4-Datei. Eine
abgebrochene oder nicht validierbare Aufnahme wird nicht in der Mediathek
angeboten.

Bei RTMP wird der Empfangspfad automatisch aus der ID erzeugt und kann nicht
separat verändert werden. In beiden Installationsprofilen hängt die
Oberfläche den individuellen, standardmäßig verdeckten Publisher-Token an:

```text
rtmp://<Server-IP>:1935/quelle-1?token=<TOKEN-DER-QUELLE>
rtmp://<Server-IP>:1935/quelle-2?token=<TOKEN-DER-QUELLE>
```

IDs dürfen ausschließlich Kleinbuchstaben, Zahlen, Bindestriche und
Unterstriche enthalten. MediaMTX prüft alle Pfade gemeinsam; das Dashboard
öffnet eine WebRTC-Kachel erst, wenn der jeweilige Stream verfügbar ist.

RTSP-Netzwerkkameras können direkt als Quelle eingetragen werden, zum Beispiel:

```text
rtsp://admin:PASSWORT@192.168.1.50:554/Preview_01_main
```

Zugangsdaten werden in der Oberfläche maskiert und in Streamer-Protokollen
redigiert. Verwaltete Quellen werden durch einen systemd-Dienst überwacht.
Der Mehrquellen-Runner wertet zusätzlich den maschinenlesbaren
FFmpeg-Fortschritt aus. Bleiben Bildzähler und Medienzeit trotz laufendem
Prozess stehen, beendet der Watchdog nach einer Starttoleranz nur den
betroffenen FFmpeg-Prozess und verbindet diese Quelle mit begrenztem Backoff
neu. Die übrigen Quellen laufen dabei weiter. Im Journal ist dieser Fall an
`kein Medienfortschritt` erkennbar:

```bash
sudo journalctl -u open-bos-streamer.service -f
```

Auf der Systemseite erscheint derselbe Zustand direkt an jeder Quelle. Für
verwaltete FFmpeg-Quellen werden FPS, Geschwindigkeit, seit dem Prozessstart
verworfene und duplizierte Frames sowie der Zeitpunkt des letzten echten
Medienfortschritts, CPU-Auslastung und Arbeitsspeicher in einer kompakten
Diagnosezeile angezeigt. Direkte
RTMP-Passthrough-Quellen haben keinen FFmpeg-Prozess und werden entsprechend
als MediaMTX-Empfang ausgewiesen.

Aus diesen Einzelwerten bildet die Systemseite außerdem eine gemeinsame
Gesundheitsbewertung pro Quelle. Eine zu geringe Echtzeitgeschwindigkeit,
kürzlich verworfene oder duplizierte Frames, fehlender Medienfortschritt und
mehrere Neustarts innerhalb kurzer Zeit werden dabei getrennt ausgewiesen.
Die Detailmeldung steht als Hinweis direkt am Status. Neustartanzahl und
Reconnect-Zustand gelten seit dem letzten Start des Streamer-Dienstes.

Fallen mehrere verwaltete Quellen gleichzeitig aus, bleiben ihre
exponentiellen Backoffs unabhängig. Der konkrete Wiederanlauf wird je
Quellen-ID leicht versetzt, damit nicht viele FFmpeg-Prozesse und
Netzwerkverbindungen im selben Moment neu aufgebaut werden.

Bei verwalteten RTMP-Quellen startet FFmpeg erst, nachdem MediaMTX den
Publisherpfad als verfügbar meldet. Eine ausgeschaltete Drohne oder ein noch
nicht gestarteter Testpublisher wird deshalb als „Wartet auf Eingangssignal“
angezeigt und erzeugt keine FFmpeg-Neustartschleife. Nach Eintreffen des
Signals beginnt die Verarbeitung typischerweise innerhalb einer Sekunde.

Die tiefergehende ffprobe-Paketdiagnose öffnet kurzzeitig einen zusätzlichen
Leser am Viewerpfad der ausgewählten Quelle. Sie wird ausschließlich über den
Button „Tiefendiagnose“ in der jeweiligen Quellenkarte gestartet, misst zwei
Sekunden und wird je Quelle eine Minute zwischengespeichert. Systemweit kann
nur eine solche Messung gleichzeitig laufen. Normale Dashboard-Aktualisierungen
und mehrere geöffnete Browser starten keine Probeprozesse mehr.

Das Ergebnis enthält tatsächliche und nominelle Bildrate, Bitrate,
Paketanzahl, rückwärtslaufende DTS-Zeitstempel, Jitter, maximale Paketlücke
und daraus abgeleitete Warnungen. Da der MediaMTX-Viewerpfad gemessen wird,
wird auch bei lokalen Capture Cards keine zweite Geräteverbindung geöffnet.
FFmpeg selbst läuft ohne interaktive Eingabe und protokolliert im
Normalbetrieb nur Warnungen und Fehler; die maschinenlesbaren
Fortschrittsdaten bleiben davon unberührt.

### Reproduzierbarer Mehrquellen-Dauertest

Für einen Test ohne mehrere Kameras kann auf einem separaten Rechner einmalig
ein synthetischer H.264/AAC-Clip erzeugt werden:

```bash
./scripts/generate-test-video.sh
```

Die erzeugte Datei liegt unter `testdata/open-bos-test-720p.mp4`, wird wegen
ihrer Größe nicht in Git aufgenommen und enthält 60 Sekunden 720p/25 FPS mit
einem synthetischen Tonsignal. Das H.264-Baseline-Signal wird ausdrücklich
ohne B-Frames erzeugt, da diese in WebRTC nicht unterstützt werden. Das
Publisher-Skript lehnt fremde Testclips mit erkannten B-Frames vor dem Start
ab. Anschließend werden die in den Einstellungen
angezeigten zwölfstelligen Publisher-Tokens in eine lokale Datei geschrieben:

```text
quelle-1=AbCdEf123456
quelle-2=GhIjKl789012
```

Die Datei muss vor dem Test geschützt werden. Sie wird weder vom Skript
verändert noch in das Projekt kopiert:

```bash
chmod 600 test-tokens.env
./scripts/multi-source-test.sh \
  --server ffw-stream.de \
  --tokens-file test-tokens.env \
  --count 4 \
  --duration 1800
```

Erlaubt sind 1, 4 oder 8 parallele Publisher. Jeder FFmpeg-Prozess liest den
Clip in Echtzeit und sendet ihn per Stream Copy, sodass der Testsender nur
wenig CPU benötigt. Die Starts werden um jeweils eine Sekunde versetzt.
`--duration 0` läuft bis `Strg+C`; Protokolle landen in `test-results/`.
Für einen aussagekräftigen Netzwerk- und Servertest sollte das Skript nicht
auf dem Open-BOS-Server, sondern auf einem Laptop oder zweiten Rechner laufen.
Die komplette Hilfe zeigt `./scripts/multi-source-test.sh --help`.
Ein abweichender FFmpeg-Pfad kann für portable oder isolierte Installationen
über `FFMPEG_BIN=/pfad/zu/ffmpeg` angegeben werden; ffprobe ist für die
Metadatenprüfung optional.

Vor einem längeren Lauf kann ein Superadmin auf der Systemseite das
„Browser-Testprotokoll“ starten. Es speichert alle fünf Sekunden CPU, RAM,
Temperatur, Signal- und Laufzeitstatus jeder Quelle sowie WebRTC-Bitrate,
Paketverlust, Jitter, Drop-Frames, letzten Bildfortschritt und automatische
Player-Reconnects. Die laufende Sitzung liegt ohne Publisher-Tokens im lokalen
Browserspeicher, übersteht einen Reload und kann anschließend als JSON
heruntergeladen werden. Nach spätestens 1000 Messpunkten werden die ältesten
Werte verworfen, damit der Browser nicht unkontrolliert Speicher belegt. Die
dauerhafte Speicherung erfolgt gebündelt alle 30 Sekunden, damit der Testmodus
selbst insbesondere auf Tablets möglichst wenig zusätzliche Last erzeugt.

Parallel sammelt auf dem VServer ein zweites Skript Ressourcenwerte und die
relevanten systemd-Journale im gleichen Zeitfenster:

```bash
sudo ./scripts/server-test-monitor.sh \
  --duration 3600 \
  --output /var/tmp/open-bos-test-8-quellen
```

Das Ziel enthält `system.log`, `services.log`, `kernel.log` und
`metadata.txt`. Ohne `--duration` läuft die Sammlung bis `Strg+C`. Damit sind
Publisher-, Server- und Browserseite eines Testlaufs getrennt und dauerhaft
auswertbar. Prozessargumente und Journale werden vor dem Speichern auf
URL-Passwörter und bekannte Token-/Passphrase-Parameter geprüft und maskiert.

Bei RTSP-Netzwerkkameras ist TCP die robuste Voreinstellung. Liefert die
Kamera trotz stabiler LAN-Verbindung kurze Aussetzer oder auffällige
Zeitstempel, kann pro Quelle „Copy mit Zeitstempel-Korrektur“ gewählt werden.
Für RTSP bleibt dabei – anders als beim aggressiven RTMP-Latenzmodus – ein
moderater FFmpeg-Eingangspuffer erhalten. Das glättet kleine Schwankungen,
kann die Latenz aber geringfügig erhöhen. Erst wenn die Systemdiagnose danach
weiterhin Drop-/Dup-Frames oder fehlenden Fortschritt meldet, sollte ein
Transcoding-Profil oder der Kamera-Substream geprüft werden.

## RTMP Copy mit Zeitstempel-Reparatur

Für RTMP-Quellen mit rückwärtslaufenden DTS, fehlenden Zeitstempeln
oder stark schwankenden Paketabständen steht das Quellenprofil
`RTMP Copy mit Zeitstempel-Reparatur` zur Verfügung. Das Video wird
nicht neu kodiert. FFmpeg kopiert den Originalcodec und normalisiert
den Zeitverlauf zwischen zwei getrennten MediaMTX-Pfaden. Lokale
RTMP-Eingänge werden intern über den RTSP/TCP-Spiegel gelesen, damit
MediaMTX den lokalen Leser bei stark fehlerhafter Frame-Reihenfolge
nicht schon vor der Reparatur beendet.

Beispiel:

```text
RTMP-Eingang:       rtmp://127.0.0.1:1935/live/drohne
Stabilisierte Ausgabe: rtsp://127.0.0.1:8554/drohne
```

Die Systemseite zeigt zusätzlich die gemessene Eingangsbitrate,
Paketabstände sowie lokale WebRTC-Statistiken des aktuellen Browsers.

Admins und Superadmins können auf der Systemseite die letzten Meldungen von
Anwendung, Streamer und MediaMTX einsehen. Die Stream-Logansicht aktualisiert
sich bei geöffneter Ansicht alle fünf Sekunden; Tokens, URL-Zugangsdaten und
Passwörter werden serverseitig vor der Ausgabe verdeckt. Der zusätzlich
angebotene Server-Neustart bleibt ausschließlich Superadmins vorbehalten und
kann erst nach zwei aufeinanderfolgenden Bestätigungen zeitversetzt ausgelöst
werden. Beide Funktionen verwenden root-eigene Hilfsprogramme ohne frei
wählbare Befehle oder Parameter und werden auch über die API entsprechend der
Rolle geschützt.

Eine laufende Aufnahme wird durch einen separaten Wächter unabhängig von der
geöffneten Oberfläche überwacht. Endet FFmpeg unerwartet, etwa weil die
Streamverbindung abbricht, wird die temporäre MP4-Datei automatisch geprüft.
Eine gültige Teilaufnahme wird unmittelbar in der Mediathek veröffentlicht
und als durch Streamabbruch beendet gemeldet; eine nicht abspielbare Datei
wird entfernt und mit Fehlerstatus ausgewiesen. Im manuellen Aufnahmemodus
startet ein später zurückkehrender Stream keine neue Aufnahme. Nur der bewusst
aktivierte Automatikmodus startet bei einem erneuten Signal eine neue Datei.

Als zusätzliche Abstimmung steht `Copy-Reparatur · geringe Latenz` bereit.
Sie behält Stream Copy, Zeitstempelkorrektur und RTSP/TCP bei, reduziert aber
die Eingangsqueue von 512 auf 128 Pakete und begrenzt die RTSP-Verzögerung auf
100 ms. Das Profil eignet sich zum Vergleich bei nur leicht ruckelnden,
ansonsten stabilen Quellen. Bei stärkeren Paketlücken oder Bildaussetzern ist
`Copy mit Zeitstempel-Korrektur` weiterhin die robustere Einstellung.

## Passthrough (altes Konfigurationsformat)

> **Veraltet:** Dieses Beispiel zeigt das Einzelstream-Format von vor
> Version 0.11. Heute wählt man unter „Drohnen“ das Empfangsprofil
> `rtmp_passthrough` (siehe oben). Das alte Format liest der Server nur noch
> bis Version 1.0 ein.

Bereits kodierte Netzwerkstreams können ohne zusätzlichen FFmpeg-Relay
direkt über MediaMTX wiedergegeben werden:

```yaml
input:
  type: rtmp
  mode: copy
  url: rtmp://127.0.0.1:1935/live/drohne

encoder:
  codec: copy

stream:
  name: live/drohne
  rtsp_url: rtsp://127.0.0.1:8554/live/drohne
  passthrough: true
```

Im Passthrough-Modus wird der Stream vom externen Publisher gesteuert.
Open BOS Stream startet dafür keinen internen FFmpeg-Streamer. Overlays,
lokales Audio und Video-Konvertierung benötigen weiterhin den normalen
Transcoding-Modus.
