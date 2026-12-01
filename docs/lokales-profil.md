# Lokales Profil (Raspberry Pi)

Lokales Display und Webzugriff. Die Kiosk-Anzeige wird derzeit nicht weiterentwickelt.

## Lokales Display

Der Display-Dienst startet bei Bedarf eine eigene minimale
labwc/Wayland-Sitzung und öffnet darin Chromium. Dadurch funktioniert die
Anzeige auch auf Raspberry Pi OS, wenn nach dem Boot zunächst nur die
Shell-Konsole sichtbar ist. labwc, seatd und die D-Bus-Komponenten werden
vom Installationsskript eingerichtet. Das Display kann in den Einstellungen
manuell in drei Modi gestartet werden:

- `kiosk`: Dashboard ohne Chromium-Browserrahmen
- `normal`: normales Chromium-Fenster mit Bedienoberfläche
- `stream`: reduzierte Vollbildanzeige des Live-Streams

Der Dienst wird bewusst nicht beim Boot aktiviert. Nach einem manuellen
Start startet systemd die Display-Sitzung bei einem Absturz erneut.

Status und Logs:

```bash
systemctl status open-bos-display.service
journalctl -u open-bos-display.service -f
```

In der eigenständigen minimalen labwc-Sitzung wird kein Bildschirmschoner
oder Desktop-Power-Manager gestartet. Bei aktivierter Option bleibt die
Anzeige daher ohne zusätzliche, privilegierte Inhibit-Sperre aktiv.

## Webzugriff im lokalen Profil

Die Oberfläche bleibt immer unter `http://<geraet>:8000` erreichbar.
In den Einstellungen kann zusätzlich der HTTP-Standardport aktiviert
werden, sodass `http://<geraet>` ohne Portangabe genügt.

Ein eigener systemd-Socket leitet Port 80 intern an Port 8000 weiter.
Ist Port 80 bereits belegt, bleibt die Anwendung auf Port 8000
verfügbar und zeigt den Konflikt in den Einstellungen und auf der
Systemseite an.

Diese Umschaltung gilt nur für das lokale Profil. Im Server-Profil übernimmt
Caddy die Ports 80 und 443. Bei aktiviertem HTTPS ist Port 8000 nur noch über
Loopback erreichbar.
