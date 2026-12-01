# Öffentliches Serverprofil: HTTPS, WebRTC und Firewall

HTTPS, WebRTC, Firewall und der Empfang von Drohnen über das Internet.

Bei einer interaktiven Serverinstallation fragt der Installer zusätzlich:

- öffentliche Domain
- HTTPS-Einrichtung mit Caddy und Let's Encrypt
- öffentliche WebRTC-Bereitstellung
- optionale Verwaltung der Host-Firewall mit UFW

Eine vollständige nicht-interaktive Installation ist beispielsweise:

```bash
./scripts/install.sh \
  --profile server \
  --domain stream.example.de \
  --https \
  --webrtc public \
  --firewall configure
```

Die Serverparameter werden in `/etc/open-bos-stream/server.env` gespeichert.
Normale Updates verwenden diese Werte ohne erneute Rückfragen. Sie können
bewusst über das Update-Skript geändert werden:

```bash
./scripts/update.sh \
  --domain stream.example.de \
  --https \
  --webrtc public \
  --firewall configure
```

Ein Update startet Open BOS neu; laufende Aufnahmen enden dabei und setzen
automatisch in einer neuen Datei fort (Eintrag im Einsatzprotokoll).
MediaMTX startet nur neu, wenn sich Programm, Dienst oder Konfiguration
geändert haben – sonst bleiben Livebilder, etwa aus DJI Pilot 2, verbunden.

Oder unabhängig von einem Update:

```bash
./scripts/configure-server-access.sh --interactive
```

Verfügbare Optionen:

| Option | Wirkung |
|---|---|
| `--domain NAME` | öffentliche DNS-Domain; Hostname oder `https://`-Adresse |
| `--alias-domain NAME` | weitere Domain, die dauerhaft auf die Hauptdomain weiterleitet (mehrfach möglich) |
| `--remove-alias-domain NAME` | eine Weiterleitungs-Domain entfernen |
| `--clear-alias-domains` | alle Weiterleitungs-Domains entfernen |
| `--https` | Caddy installieren und HTTPS aktivieren |
| `--no-https` | verwalteten Caddy-Zugriff deaktivieren |
| `--webrtc public` | Domain als öffentlichen WebRTC-/ICE-Host eintragen |
| `--webrtc local` | keine öffentliche WebRTC-Domain konfigurieren |
| `--firewall configure` | UFW-Regeln verwalten und aktivieren |
| `--firewall off` | vorhandene Firewall nicht verändern |

Weitere Domains (z. B. ein kürzerer Name) leiten per HTTP 308 dauerhaft auf
die Hauptdomain um; Pfad und Parameter bleiben erhalten. So gibt es weiterhin
nur eine Anmeldung, eine installierbare App und ein Push-Ziel. Caddy bezieht
auch für diese Domains automatisch ein Zertifikat; ihr DNS-Eintrag muss
ebenfalls auf den Server zeigen. Die Liste steht als `ALIAS_DOMAINS` in
`server.env` und bleibt bei Updates erhalten:

```bash
sudo ./scripts/configure-server-access.sh --alias-domain drohnen.beispiel.de
```

Vor der HTTPS-Aktivierung muss der A- beziehungsweise AAAA-Eintrag der Domain
auf den Server zeigen. Caddy fordert das Zertifikat direkt bei Let's Encrypt
an, erneuert es automatisch und leitet HTTP auf HTTPS um. Certbot wird nicht
benötigt.

Unter HTTPS werden alle Browserzugriffe über dieselbe Domain geführt:

```text
https://stream.example.de/              Open BOS Stream
https://stream.example.de/whep/...      WebRTC/WHEP
https://stream.example.de/hls/...       HLS
```

Uvicorn, HLS, WHEP, RTSP und die MediaMTX-API lauschen dabei ausschließlich
lokal. Der WebRTC-Medienstrom verwendet weiterhin UDP 8189. MediaMTX erhält
die öffentliche Domain automatisch als `webrtcAdditionalHosts`.

Caddy versieht öffentliche Antworten mit HSTS, MIME-Schutz, restriktiven
Frame-, Referrer- und Berechtigungsrichtlinien. HLS- und WHEP-Anfragen werden
vor der Weiterleitung gegen die Open-BOS-Sitzung geprüft. Das Sitzungscookie
trägt hinter HTTPS das Attribut `Secure`.

MediaMTX fragt bei jedem Lesezugriff die Anwendung. Erlaubt sind nur Leser
auf dem Server selbst (Caddy nach Sitzungsprüfung, interne FFmpeg-Prozesse,
lokales Display) sowie Browser mit einem kurzlebigen Medien-Token aus ihrer
Anmeldung. Streams lassen sich deshalb weder über den RTMP-Port 1935 noch
über RTSP, SRT oder die direkten HLS-/WHEP-Ports ohne Anmeldung abspielen.

Angemeldet wird mit dem Benutzernamen oder der E-Mail-Adresse des Kontos.
Eine Adresse gehört immer nur zu einem Konto.

Nach fünf fehlgeschlagenen Anmeldungen derselben Benutzer-/IP-Kombination
wird diese für 15 Minuten gesperrt. Zusätzlich greift eine IP-weite Grenze
gegen das Durchprobieren vieler Konten; über den lokalen Port-80-Proxy, der
alle Geräte als `127.0.0.1` erscheinen lässt, gilt nur die Sperre je Konto.
Fehlversuche und temporäre Sperren werden ohne Passwörter im
Anwendungsjournal protokolliert. Abmelden macht die Sitzung serverseitig
ungültig.

Wenn HTTPS deaktiviert bleibt, verwendet die Anwendung weiterhin die direkten
Ports 8000, 8888 und 8889. Passwörter und Bilder werden dann unverschlüsselt
übertragen; der Installer weist darauf hin.

## Firewall-Regeln

Bei `--firewall configure` erkennt der Installer zunächst den SSH-Port und
lässt ihn geöffnet. Anschließend verwaltet er folgende Open-BOS-Regeln:

| Port | Protokoll | Funktion |
|---|---|---|
| SSH-Port | TCP | Administration |
| 80 | TCP | HTTP und ACME-Prüfung |
| 443 | TCP | HTTPS, WHEP und HLS |
| 1935 | TCP | RTMP-Sender (Drohnen-Apps) |
| 8890 | UDP | SRT-Sender (geringe Latenz, z. B. Raspberry Pi) |
| 8883 | TCP | MQTT über TLS für DJI-Fernsteuerungen (DJI Cloud API, ab 0.26; nur mit HTTPS) |
| 8189 | UDP und TCP | WebRTC-Medien mit TCP-Rückfallweg |

Ohne HTTPS werden statt 80/443 die direkten Ports 8000, 8888 und 8889
freigegeben. Eine zusätzliche Firewall des vServer-Anbieters kann der
Installer nicht verändern und muss dort entsprechend konfiguriert werden.

## RTMP-Publisher-Token

In beiden Installationsprofilen erhält jede RTMP-Quelle automatisch einen
eigenen, zufälligen Publisher-Token mit genau 12 Zeichen. Die vollständige
Empfangsadresse ist auf der Seite „Drohnen“ zunächst verdeckt und kann bewusst
eingeblendet werden:

```text
rtmp://server.example:1935/quelle-1?token=GEHEIMNIS
```

MediaMTX fragt die Anwendung bei jeder externen Veröffentlichung ab. Dabei
müssen Quellen-ID und Token zusammenpassen; ein Token einer anderen Quelle
genügt nicht. Bestehende RTMP-Quellen erhalten beim ersten Laden nach dem
Update automatisch einen persistenten Token. Ältere, längere Tokens werden
einmalig auf die ersten 12 Zeichen gekürzt.

Der Token kann in der Quellenkonfiguration nach dem Einblenden selbst
festgelegt werden. Er muss aus genau 12 Buchstaben, Zahlen, Bindestrichen oder
Unterstrichen bestehen. Die zusammengesetzte Publisher-URL bleibt
schreibgeschützt und aktualisiert sich automatisch, sobald ID oder Token
geändert werden.

Der Token verhindert unbefugtes Publizieren, verschlüsselt den Transport aber
nicht. Port 1935 sollte deshalb möglichst über die Anbieter-Firewall auf
bekannte Absender-IP-Adressen beschränkt werden. VPN oder RTMPS sind als
spätere Härtung vorgesehen.

## SRT-Empfang mit geringer Latenz

Neben RTMP kann eine Quelle vom Typ „Sender → Server“ per **SRT** empfangen
werden. SRT läuft über UDP, gleicht Paketverluste aus und hält die
Verzögerung über einen festen Puffer klein – geeignet für Sender über
Mobilfunk, etwa einen Raspberry Pi mit HDMI-Capture-Card vor Ort. Typisch
sind 0,5 bis 1 Sekunde Ende-zu-Ende.

In der Quelle wird dazu „Empfangsprotokoll: SRT“ gewählt. Die Empfangsadresse
lautet dann:

```text
srt://server.example:8890?streamid=publish:quelle-3:token=GEHEIMNIS&latency=400000&pkt_size=1316
```

Apps mit eigenem Feld für die Stream-ID erhalten `publish:quelle-3:token=…`
und als Server `srt://server.example:8890`. Die Latenz legt der Sender fest;
300 bis 500 ms sind für Mobilfunk ein guter Wert (`latency` in Mikrosekunden
bei FFmpeg). Pfad und Token werden genauso geprüft wie bei RTMP; ein SRT-
Sender wird für eine RTMP-Quelle abgelehnt und umgekehrt. Alle Profile
(Direkt, Reparatur, Vorschau, Aufnahme, Weiterleitung) funktionieren
unverändert.

Die Host-Firewall öffnet dafür UDP 8890 (`--firewall configure`). Eine
Firewall des vServer-Anbieters muss UDP 8890 zusätzlich freigeben. Wie bei
RTMP schützt der Token vor fremden Sendern, verschlüsselt die Übertragung
aber nicht.

## Raspberry Pi vor Ort: HDMI-Bild per SRT an den Server

Ein Raspberry Pi mit HDMI-Capture-Card (lokales Profil) kann das Bild eines
Drohnen-Controllers oder einer Kamera mit geringer Verzögerung über Mobilfunk
an den Server senden. Der Pi kodiert dabei nur einmal; dasselbe Bild steht
zusätzlich vor Ort im Browser zur Verfügung.

1. **Server:** eine Quelle „Sender → Server (RTMP oder SRT)“ mit
   Empfangsprotokoll **SRT** anlegen und die SRT-Empfangsadresse kopieren.
2. **Pi, Quelle:** die Capture Card als Quelle mit dem Profil
   **„Transcodieren · geringe Latenz (Mobilfunk)“** einrichten. Encoder:
   `h264_v4l2m2m` (Hardware-Encoder des Pi 4); als Rückfall `libx264`.
   Für Mobilfunk eignen sich 1280×720 bei 25 fps und 2–3 Mbit/s.
   Das Profil setzt ein Schlüsselbild pro Sekunde, verzichtet auf B-Frames
   und minimiert alle Puffer; bei `libx264` zusätzlich `ultrafast` und
   `zerolatency`.
3. **Pi, Streaming-Ausgang:** Typ **SRT**, als Quelle die Capture Card, als
   Ziel die kopierte SRT-Adresse des Servers. Der Ausgang übernimmt das
   Video unverändert, puffert nicht zwischen und setzt – falls in der
   Adresse nicht anders angegeben – einen SRT-Puffer von 400 ms.

Erwartet werden etwa 0,5 bis 1 Sekunde vom HDMI-Eingang bis zum Browser.
Liefert die Capture-Card MJPEG, dekodiert der Pi jedes Bild vor dem Kodieren;
bei 1080p kann das die CPU des Pi 4 stark belasten, 720p ist die sichere
Wahl.

## Raspberry Pi vor Ort: RTSP vom Controller weiterleiten

Manche Controller senden nicht selbst per RTMP, sondern stellen einen
RTSP-Stream bereit, z. B. Parrot SkyController, Skydio Enterprise Controller,
Autel Smart Controller oder DJI Pilot 2. Der Server im Internet erreicht den
Controller nicht direkt. Ein Raspberry Pi vor Ort holt den Stream ab und
sendet ihn **ohne Neukodieren** per SRT an den Server.

1. **Netzwerk zum Controller:** Netzwerkkabel von der LAN-Buchse des Pi zu
   einem USB-C-Ethernet-Adapter am Controller. Das Skript richtet die
   Verbindung ein; der Weg ins Internet bleibt beim Mobilfunk:

   ```bash
   # Controller vergibt die Adresse (Parrot SkyController)
   ./scripts/pi-controller-network.sh dhcp
   # Pi vergibt die Adresse 10.42.0.x (Skydio und andere)
   ./scripts/pi-controller-network.sh share
   # Verbindung, Standardroute und vergebene Adressen prüfen
   ./scripts/pi-controller-network.sh status
   ```

   Alternativ hängen Pi und Controller im selben WLAN, etwa am
   Mobilfunk-Router.
2. **Server:** eine Quelle „Sender → Server (RTMP oder SRT)“ mit
   Empfangsprotokoll **SRT** anlegen und die SRT-Empfangsadresse kopieren.
3. **Pi, Quelle:** Typ **RTSP**, unter „Controller-Vorlage“ den Controller
   wählen. Die Vorlage setzt Transport und das Profil „Copy-Reparatur ·
   geringe Latenz“; die genaue RTSP-Adresse zeigt die Controller-App.
4. **Pi, Streaming-Ausgang:** Typ **SRT**, als Quelle die RTSP-Quelle, als
   Ziel die SRT-Adresse des Servers.

Die Vorlagen beruhen auf Herstellerangaben und sind noch nicht mit echten
Geräten geprüft. Autel und DJI können alternativ direkt per RTMP an den
Server senden; das ist meist einfacher.
