# Open BOS Stream Roadmap

Die Roadmap beschreibt die geplante Weiterentwicklung von **Open BOS Stream**.
Sie dient als Orientierung und wird bei jedem Release aktualisiert.

Der Schwerpunkt liegt auf der **Serveranwendung** (Debian-Serverprofil mit
Caddy/HTTPS, WebRTC und mehreren Netzwerkquellen). Das lokale
Raspberry-Pi-Profil mit Kiosk-Display bleibt lauffähig, wird aber nicht
funktional weiterentwickelt.

---

# Erreichter Stand (bis 0.29.x)

Grundlagen aus den Versionen bis 0.12, ergänzt um den heutigen Stand.
Organisationen, Einsätze, Checklisten und DJI-Anbindung im Einzelnen unter
„Weiterentwicklung zu „Open BOS““.

### Grundlage und Betrieb

- [x] FastAPI-Anwendung mit systemd-Diensten für Anwendung, Streamer und MediaMTX
- [x] Wiederholbarer Installer und Update-Mechanismus mit Installationsprüfung
- [x] Profile `local` und `server`, frei wählbares Dienstkonto
- [x] Verwaltete MediaMTX-Installation mit SHA256-Prüfung
- [x] Debian-Serverprofil mit Caddy, Let's Encrypt, öffentlichem WebRTC und UFW

### Quellen und Streaming

- [x] Gleichwertige Quellen (RTMP, RTSP, SRT, UDP, HTTP, HLS, Capture Card) ohne
  feste Obergrenze; stattdessen Überwachung der Serverlast
- [x] Stream Copy, Zeitstempel-Reparatur, Niedriglatenz-Reparatur und Transcoding je Quelle
- [x] Mehrquellen-Vorschauprofile (480p ausgewogen, 360p sparsam)
- [x] RTSP-Vorschau-URL mit bedarfsgesteuertem Vollbild-Relay
- [x] Watchdog mit unabhängigem, versetztem Backoff je Quelle
- [x] Streaming-Ausgänge mit wählbarer Quelle
- [x] Mobile Web-App (iOS/Android) und Vollbildwiedergabe

### Sicherheit

- [x] Organisationsbaum Landkreis → Samtgemeinde → Ortswehr; Rechte vererben
  sich nach unten
- [x] Rollen in der Datenbank, frei anpassbar: je Modul (Einsätze, Checklisten,
  Vorlagen und Dokumente, Livebilder, Aufnahmen, Gastlinks, Drohnen,
  Organisation, Benutzer) eine Stufe Ansehen, Bedienen oder Verwalten, dazu
  die Häkchen „Aufnahme und Snapshot auslösen“ und „Server-Einstellungen“
- [x] Mitgelieferte Rollen Zuschauer, Drohnenteam, Wehr-Admin und
  Ortsbrandmeister; fest sind nur Superadmin (alle Rechte) und Gast
- [x] Prüfung jeder Route in der API (kein Endpunkt ohne Rechteangabe, per
  Test abgesichert) und Prüfung je Objekt und Organisation
- [x] Zeitlich begrenzte Gastlinks für ausgewählte Drohnen und für Einsätze
- [x] Anmeldesperre gegen Durchprobieren von Passwörtern
- [x] RTMP-Publisher-Tokens je Quelle
- [x] HLS/WHEP nur für angemeldete Benutzer (Caddy `forward_auth`)
- [x] Sicherheitsheader (HSTS, CSP-Frame-Schutz, Referrer, Permissions)
- [x] Kiosk-Anmeldung nur mit geheimem Display-Ticket

### Diagnose

- [x] FPS, Geschwindigkeit, Drop-/Dup-Frames, CPU und RAM je Quelle
- [x] Gesundheitsbewertung und ffprobe-Tiefendiagnose je Quelle
- [x] Bereinigtes Stream-Protokoll mit Recht „Server-Einstellungen“,
  Server-Neustart nur für Superadmins
- [x] Browser-Testprotokoll, Mehrquellen-Lasttest und Server-Testmonitor

### Medien und Karte

- [x] Snapshots und Aufnahmen der gewählten Medienquelle mit Mediathek
- [x] Validierte, atomar veröffentlichte Aufnahmen; sichere Teilaufnahmen bei Abbruch
- [x] Automatische, signalgesteuerte Aufnahme
- [x] Offline-Karte (MapLibre, MBTiles) mit Wasserentnahmestellen-Overlays

---

# Letzte Releases

- **0.30.3** (2026-12-30): Python-Bibliotheken, MapLibre GL 6.23.1 und
  hls.js 1.7.5 aktualisiert
- **0.30.2** (2026-12-24): MediaMTX 1.23.0 als Standard, Python-Bibliotheken
  aktualisiert, MediaMTX-API im lokalen Profil nur noch auf 127.0.0.1
- **0.30.1** (2026-12-09): Funktionsübersicht (PDF) auf Stand 0.30
- **0.30.0** (2026-12-09): Einsatzauswertung aus den Flugdaten:
  automatisches Flugbuch, Akku-Hinweise, überflogene Fläche je Quadrant,
  Funde (Web, Livebild, Pilot 2) und taktische Zeichen angelehnt an die DV 102
- **0.29.7** (2026-12-09): Intern: Fachregeln der Router für DJI, Pilot 2
  und Gastlinks in die Dienste verschoben; Roadmap-Stand aktualisiert
- **0.29.6** (2026-12-06): Nicht übernommene Zeichnungen aus Pilot 2
  verschwinden mit dem Einsatzende von Karte und Fernsteuerung
- **0.29.5** (2026-12-05): Fehlende Wiedergabekopien nach dem Start und
  nachts nachholen, Serverauslastung nur für Superadmins, Altformat von vor
  0.11 wird nicht mehr umgewandelt (klare Fehlermeldung)
- **0.29.4** (2026-12-03): Livebild direkt in DJI Pilot 2 starten und
  stoppen (Wolkensymbol), Ereignisprotokoll zeigt Datum und Uhrzeit
- **0.29.3** (2026-12-02): Intern: Hintergrundaufgaben in `core/background.py`,
  Drohnendienst in Abschnitte unter `dji/drones/` geteilt
- **0.29.2** (2026-12-01): Einsatzkarte in der Einsatzansicht nennt die
  Quadranten ausgeschrieben („3 Quadranten: 3 offen“)
- **0.29.1** (2026-12-01): Einsatzübersicht als Tabelle mit Filtern und
  Suche, Einsatzansicht mit Kennzahlen und zwei Spalten, Maßstabsleiste auf
  der Karte, einheitlich „Fernsteuerung“ bei DJI-Daten
- **0.29.0** (2026-12-01): Funktionsübersicht auf zwei Seiten (Stand 0.29),
  Pakete aufgeräumt, Hinweise für die Entwicklung in `CLAUDE.md`
- **0.28.27** (2026-12-01): Videos im Einsatz im eigenen Player mit
  Schließen-Knopf statt als Download (iPhone-App)
- **0.28.26** (2026-12-01): Akkustand der Fernsteuerung, übersichtlichere
  Darstellung „Drohnen im Einsatz“
- **0.28.25** (2026-12-01): Verlauf von CPU und Arbeitsspeicher der letzten
  Stunde auf der Systemseite
- **0.28.24** (2026-12-01): Korrektur von 0.28.23 (startete nicht)
- **0.28.23** (2026-12-01, startet nicht – überspringen): Flächen aus
  Pilot 2 als Quadrant übernehmen,
  MediaMTX nur bei Änderungen neu starten, Livebild und Aufnahme nach Neustart
- **0.28.22** (2026-12-01): Ebene „Aus Pilot 2“ auf der Einsatzkarte,
  Kurzname der Wehr statt Kontoname in Pilot 2, Auswahl „Zuständig“ bleibt offen
- **0.28.21** (2026-12-01): Linse des DJI-Livebilds folgt Pilot 2 (Knöpfe
  entfallen), Hinweis bei fehlender Antwort zur Qualität
- **0.28.20** (2026-12-01): Livebild-Fenster der Einsatzkarte lesbar und
  innerhalb der Karte, Fehler beim Linsenwechsel sichtbar
- **0.28.19** (2026-12-01): DJI-Fernsteuerung meldet sich nach erneutem
  Aufruf von `/dji` mit dem aktuellen Passwort an
- **0.28.18** (2026-12-01): Linter (Ruff) in der CI, fehlende Snapshots mit
  404, toter Code entfernt
- **0.28.17** (2026-12-01): Einrichtungscode nicht mehr im Journal, Rechte
  statt Rollennamen, Paketprüfung in der CI, Dokumentation unter `docs/`
- **0.28.16** (2026-12-01): Intern: Anmeldung, MediaMTX und Konfiguration
  auf gemeinsame Abhängigkeiten, Container entsteht erst beim Start
- **0.28.15** (2026-12-01): Intern: 13 weitere Router auf gemeinsame
  Abhängigkeiten, DJI-Anbindung als eigener Laufzeitdienst
- **0.28.14** (2026-12-01): Intern: Organisations- und Einsatz-Router auf
  gemeinsame Abhängigkeiten, Verwaltungsregeln in eigenen Diensten
- **0.28.13** (2026-12-01): Icons und Web-App-Manifest fehlten auf
  installierten Servern seit 0.28.12
- **0.28.12** (2026-12-01): Link zur Wetterseite unter der Karte,
  `OPEN_BOS_STREAM_CONFIG` gilt für alle Konfigurationsdateien,
  einheitliche Namen im Audit-Protokoll
- **0.28.11** (2026-11-30): Karte zeigt wieder geöffnete Einsätze sofort,
  Organisation und Benutzer laden beim Öffnen neu
- **0.28.10** (2026-11-30): Andere Drohnen und geteilte Standorte auf der
  Karte in Pilot 2, Standorte mit Altersangabe (noch ohne Test am Gerät)
- **0.28.9** (2026-11-30): Organisationsart „Hilfsorganisation“, Systemseite
  entschlackt, IPv6-Adresse, CPU-Temperatur nur im lokalen Profil
- **0.28.8** (2026-11-29): Verschlüsselte Kopien der Datensicherung auf NAS,
  Nextcloud, WebDAV oder Datenträger
- **0.28.7** (2026-11-29): Konto-E-Mails: Einladung, „Passwort vergessen“
  und Hinweise bei Änderungen am Konto
- **0.28.6** (2026-11-29): Gastlinks unter „Livebilder“ verwalten,
  „Einstellungen“ für Drohnenteams ausgeblendet
- **0.28.5** (2026-11-29): Superadmins simulieren Konten und Rollen, um
  Sichtbarkeit und Rechte zu prüfen (nur Ansehen)
- **0.28.4** (2026-11-29): Karte zeigt die Flugspur sendender Drohnen auch
  ohne gewählten Einsatz
- **0.28.3** (2026-11-29): Funktionsübersicht (PDF) auf der Anmeldeseite auf
  dem Stand 0.28
- **0.28.2** (2026-11-28): Livebild-Optionen der DJI-Geräte kompakter
- **0.28.1** (2026-11-28): Einsatzpaket zum Herunterladen: alle Unterlagen
  eines beendeten Einsatzes als ZIP für die Ablage
- **0.28.0** (2026-11-28): Einsatzort und Quadranten auf der Karte in Pilot 2
  (noch ohne Test am Gerät)
- **0.27.7** (2026-11-28): Datensicherung und Wiederherstellung, täglich
  und vor Updates, mit Anzeige auf der Systemseite
- **0.27.6** (2026-11-28): Bildqualität und Linse des DJI-Livebilds wählen
- **0.27.5** (2026-11-28): Seite „Drohnen“ mit Speichern-Leiste im Block der
  Livebild-Drohnen
- **0.27.4** (2026-11-28): Rollen mit Rechten je Modul, einstellbar durch
  den Superadmin; kompatible Wiedergabedatei direkt nach der Aufnahme
- **0.27.3** (2026-11-28): Verbindungsprüfung nur noch durch Admins der
  eigenen Wehr, Rechtetests für alle Schnittstellen
- **0.27.2** (2026-11-28): Livebild direkt an der DJI-Drohne einrichten,
  ohne eigene RTMP-Drohne
- **0.27.1** (2026-11-28): Livebild der Drohnen direkt auf der
  Einsatzkarte, mit HLS als Rückfall
- **0.27.0** (2026-11-28): Livebild der DJI-Drohne verknüpfen, starten und
  stoppen, Autostart je Drohne, eigenes Broker-Konto je Fernsteuerung
- **0.26.17** (2026-11-28): DJI-Drohnen erscheinen unter „Drohnen im
  Einsatz“ und im Bericht; Verbindungstest mit der Mavic 3T bestanden
- **0.26.16** (2026-11-28): DJI-Anmeldeseite wartet länger auf die
  Verbindung und wechselt die Adresse nicht mehr
- **0.26.15** (2026-11-28): DJI-Fernsteuerung verbindet sich auch über
  WebSocket auf Port 443, genaueres Verbindungsprotokoll auf `/dji`
- **0.26.14** (2026-11-28): Drohnenteams lösen Aufnahme und Snapshot selbst
  aus, beteiligte Wehren entfernt nur die führende Wehr, Beteiligung mit
  von–bis auch im Einsatzbericht
- **0.26.13** (2026-11-28): Wetter am passenden Ort (Einsatz, eigene Wache
  oder Gerätestandort), Radar folgt dem Ort
- **0.26.12** (2026-11-28): Organisationsseite listet je Organisation die
  Drohnen mit Name und Typ
- **0.26.11** (2026-11-28): Organisationsseite neu gestaltet, Mitglieder je
  Organisation aufklappbar, Suche nach Organisation oder Person
- **0.26.10** (2026-11-28): Empfangsprofile je Haken freigeben oder
  verstecken (Superadmin), Einsatzkarte nach Einsatzende gesperrt, Nachträge
  im Einsatzbericht
- **0.26.9** (2026-11-27): Jede Organisation legt eigene Dokumente ab,
  Roadmap für 0.27 und 0.28
- **0.26.8** (2026-11-27): Luftbildkacheln werden gespeichert, Drohnenprofile
  erklärt, deutlichere Raster und Flächen, Logo bei Push-Meldungen
- **0.26.7** (2026-11-27): Einsatzkarte schätzt Flächengröße, Flugzeit und
  Akkus für Raster, Flächen und Quadranten
- **0.26.6** (2026-11-27): Wehren pflegen eigene Checklisten, Zuständigkeit
  auf der Einsatzkarte aus der Drohnenliste, Gastlinks werden nach 30 Tagen
  gelöscht
- **0.26.5** (2026-11-27): Drohnen im Einsatz nehmen automatisch auf,
  Snapshot und Aufnahme an jeder Drohnenkachel
- **0.26.4** (2026-11-27): Mediathek nach Drohne filterbar und kompakter,
  „Quellen“ heißen jetzt „Drohnen“, Wetter unter der Karte
- **0.26.3** (2026-11-27): Einsätze je Drohne mit Zähler und Beteiligten,
  neue Benutzerseite, mehrere Rollen je Organisation, Anmeldung per E-Mail
- **0.26.2** (2026-11-27): Einsatzansicht auf dem Handy ohne Überstand
- **0.26.1** (2026-11-27): Seite „Drohnen“ für alle Konten (eigene Wehr, nur
  lesen), Kurzanleitung für DJI Pilot 2
- **0.26.0** (2026-11-27): DJI-Anbindung über Pilot 2 mit Live-Position und
  Aufzeichnung aller Drohnendaten im Einsatz (noch ohne Test mit echter
  Hardware), neue Seite „Drohnen“, Standort per Smartphone
- **0.25.7** (2026-11-27): Standort der Wache per Pin auf der Karte wählen
- **0.25.6** (2026-11-27): Organisationen in der Hierarchie verschieben,
  Baumdarstellung mit passenden Einordnungen je Art
- **0.25.5** (2026-11-27): Rolle Ortsbrandmeister, erneut erfasstes
  Einsatzwetter wird ergänzt statt überschrieben
- **0.25.4** (2026-11-27): Menüpunkt Benutzer mit Vor-, Nach- und Spitzname,
  dipul-Geozonen als eine Ebene, schnelleres Niederschlagsradar,
  Ereignisprotokoll nur für Superadmins
- **0.25.3** (2026-11-27): Aufräum-Release nach Code-Review, Firewall-Port
  8883 (MQTT/TLS) für die DJI-Anbindung
- **0.25.2** (2026-11-27): Weitere Domains als Weiterleitung auf die Hauptdomain
- **0.25.1** (2026-11-27): Sicherheits-Update nach Code-Review (Sende-Schlüssel,
  Einsatzführung, Protokolle, Quell-Adressen, Passwort-Hashing), Aufräumen
- **0.25.0** (2026-11-27): Checklisten-Modul (Vorlagen des Landkreises,
  eigene Listen, Einsatz-Checklisten mit Pflichtpositionen, Dokumente);
  Widmung an die Freiwilligen Feuerwehren
- **0.24.4** (2026-11-27): Mein Konto, Aufnahmen je Wehr, aktualisierte
  Funktionsübersicht
- **0.24.3** (2026-11-27): Keine feste Grenze mehr für Quellen und
  Aufnahmen; Überwachung der Serverlast mit Hinweis und Benachrichtigung
- **0.24.2** (2026-11-27): Flächen auf der Einsatzkarte per Antippen des
  ersten Punkts, Doppelklick oder Enter abschließen
- **0.24.1** (2026-11-27): Logofarben als Akzente, neue Beschreibung auf
  der Anmeldeseite
- **0.24.0** (2026-11-27): Einsatzkarte mit live abgeglichenen Quadranten,
  Kennzeichnung von Übungen
- **0.23.0** (2026-11-27): Einsätze mit Alarmierung, beteiligten Wehren,
  Personen, Drohnen, Wetter, Aufnahmen, Verlauf, Bericht und Einsatz-Gastlinks
- **0.22.0** (2026-11-27): Push-Benachrichtigungen pro Gerät, Menüpunkt
  „Aufnahmen“ statt „Medien“, Seite auf Smartphones nicht mehr seitlich
  verschiebbar
- **0.21.1** (2026-11-27): Abmelden repariert, eigener Menüpunkt Organisation
- **0.21.0** (2026-11-27): Organisationen (Landkreis, Samtgemeinden, Ortswehren),
  Rollen, Fernpilotennachweise, Quellen je Wehr; eigene Seite Livebilder
- **0.20.5** (2026-11-26): Name in der Oberfläche „Open BOS Drohnen“
- **0.20.4** (2026-11-26): 24-Stunden-Vorhersage aufklappbar
- **0.20.3** (2026-11-26): Wetterseite neu sortiert, Kp-Index im Klartext,
  Erklärungen zu allen Wetterangaben
- **0.20.2** (2026-11-26): Wasser-Ebenen gruppiert (Hydranten / Unabhängige
  Löschwasserstellen), unklare Lagertanks als Ring
- **0.20.1** (2026-11-26): Wetterseite einspaltig; Taupunkt, Wolkenbasis,
  Sonnenauf- und -untergang
- **0.20.0** (2026-11-26): MapLibre 6, Online-Karte basemap.de, Luftbild
  Niedersachsen, Offline-Karte als Rückfall
- **0.19.1** (2026-11-26): Wetterseite mit Radar-Zeitleiste, Smartphone-Menü
  mit „Mehr“, Untertitel „BOS Drohnen Suite“
- **0.19.0** (2026-11-26): Wetter für den Flugbetrieb mit Ampel, DWD-Warnungen
  und Regenradar; Anleitung zur Installation als App
- **0.18.12** (2026-11-26): RTSP-Stream vom Controller über den Raspberry Pi
  weiterleiten (Vorlagen für DJI, Parrot, Skydio, Autel; Netzwerk-Skript)
- **0.18.11** (2026-11-26): Wasser-Ebenen bereinigt (keine Gülle- und
  Gastanks mehr), Bibliotheken aktualisiert, Karten-HTML abgesichert
- **0.18.10** (2026-11-26): SRT-Empfang auf dem Server, latenzarmes Senden vom
  Raspberry Pi
- **0.18.9** (2026-11-24): Dauerhaftes Ereignisprotokoll auf dem Server
  (30 Tage, für alle Admins)
- **0.18.8** (2026-11-24): Automatische Aufnahme pro Quelle, bis zu vier
  Aufnahmen parallel
- **0.18.7** (2026-11-24): Dokumentation und Funktionsübersicht aktualisiert
- **0.18.6** (2026-11-24): Uhrzeiten in deutscher Zeit statt Server-UTC
- **0.18.5** (2026-11-24): Kompakte Speichern-Leiste der Einstellungen auf
  Smartphones
- **0.18.4** (2026-11-24): Gastlinks im Ereignisprotokoll
- **0.18.3** (2026-11-24): Zeitlich begrenzte Gastlinks für ausgewählte
  Livebilder
- **0.18.2** (2026-11-24): E-Mail-Benachrichtigungen bei Störungen
- **0.18.1** (2026-11-24): MediaMTX 1.21.4, aktualisierte Python- und
  Browser-Bibliotheken, maskierte Ausgangsnamen, Aufräumarbeiten
- **0.18.0** (2026-11-24): Neue Oberfläche mit fester Seitenleiste,
  Statusanzeige, Benutzermenü und Dunkelmodus; Karte in voller Fensterhöhe
- **0.17.3** (2026-11-24): Schlankere, aufgeräumte Eingabefelder auf der
  Anmeldeseite
- **0.17.2** (2026-11-24): Kartenebenen beim Öffnen der Karte eingeklappt
- **0.17.1** (2026-11-24): Anmeldefenster und Aussetzer beim Abspielen
  von Livestreams behoben
- **0.17.0** (2026-11-22): Sicherheitshärtung (Streams nur mit Anmeldung,
  Einrichtungscode, Rollen pro Endpunkt), RTSP-Ausgänge, Funktionsübersicht
- **0.16.2** (2026-10-09): Alle Kartenebenen standardmäßig eingeblendet
- **0.16.1** (2026-10-09): Verbesserte Darstellung auf Smartphones und Tablets
- **0.16.0** (2026-10-09): Drohnen-Geozonen (dipul) in der Karte mit
  Zonenabfrage per Klick
- **0.15.3** (2026-10-08): Aufgeräumte Ansicht für Zuschauer
- **0.15.2** (2026-10-08): MediaMTX 1.21.1 als Standardversion, Caddyfile
  im `caddy fmt`-Format
- **0.15.1** (2026-10-08): Wiedergabe-Cache im Speicherschutz,
  MediaMTX-Version auf der Systemseite
- **0.15.0** (2026-10-03): Aufnahmen und Snapshots in voller Qualität des
  Originalstreams, H.265 ohne Live-Umwandlung
- **0.14.0** (2026-10-03): Speicherschutz mit Warnung, Sperre, optionaler
  Bereinigung und „Behalten“-Markierung
- **0.13.0** (2026-10-03): Automatische Aufnahme abhängig vom Eingangssignal,
  Sicherheitsfix für die Kiosk-Anmeldung

---

# Kurzfristig: Serverbetrieb absichern

### Medien

- [x] Aufnahmen und Snapshots in voller Qualität des Originalstreams

### Validierung

- [ ] Vier reale Einsatzquellen über längere Laufzeit auf dem Server validieren
- [ ] Acht Quellen im sparsamen Vorschauprofil als Belastungstest validieren

### Qualitätssicherung

- [x] Continuous Integration: Testsuite bei jedem Push auf GitHub ausführen
- [x] Release-Tags wieder konsequent setzen (ab `v0.13.0`)

### Transportsicherheit

- [x] SRT-Empfang mit Token für Sender über Mobilfunk
- [ ] Verschlüsselter Quellenempfang über RTMPS oder SRT mit Passphrase
- [ ] Latenzarmes Senden vom Raspberry Pi per SRT mit echter Hardware validieren
- [x] RTSP-Stream vom Controller über den Pi weiterleiten (Vorlagen, Netzwerk-Skript)
- [ ] RTSP-Weiterleitung mit echten Controllern validieren (Parrot, Skydio, Autel, DJI)
- [ ] Empfehlungen zur Absender-IP-Beschränkung für Port 1935 in der Oberfläche

### Speicher

- [x] Speicherplatzwarnung und Sperre neuer Medien bei Speichermangel
- [x] Optionale automatische Bereinigung der ältesten Medien bei Speichermangel
- [x] „Behalten“-Markierung für Medien, die nie automatisch gelöscht werden

---

# Mittelfristig: Betrieb und Bedienung

### Oberfläche

- [x] Feste, einklappbare Seitenleiste, Statusanzeige mit Details und Benutzermenü
- [x] Hell-/Dunkelmodus nach Geräteeinstellung oder fest gewählt
- [x] Einsatzpaket: Bericht, Verlauf, Karte, Aufnahmen und Snapshots eines
  Einsatzes als ZIP
- [ ] Externe Ziele für das Einsatzpaket (z. B. NAS oder Cloud-Speicher)

### Konfiguration

- [x] Vollständige Sicherung und Wiederherstellung per Skript (inkl. Benutzer)
- [x] Verschlüsselte Kopie der Sicherung auf externe Speicher (NAS per SMB
  oder SFTP, Nextcloud, WebDAV, Datenträger)
- [ ] Externe Ziele an echtem NAS und echter Nextcloud erproben, einschließlich
  Wiederherstellung
- [ ] Wiederherstellung über die Weboberfläche über den letzten funktionierenden Stand hinaus

### Monitoring

- [ ] Netzwerkdurchsatz und Speicherplatz auf der Systemseite im Zeitverlauf
- [x] E-Mail-Benachrichtigung bei Quellenausfall oder Systemproblemen, mit Entwarnung
- [ ] Weitere Benachrichtigungskanäle (z. B. Push über ntfy, Webhook)

### Benutzer

- [x] Zeitlich begrenzte Gastlinks für ausgewählte Livebilder, ohne Konto
- [ ] Protokoll sicherheitsrelevanter Aktionen (Anmeldung, Benutzer- und Konfigurationsänderungen)
- [ ] Optionale Zwei-Faktor-Anmeldung für Admins und Superadmins

### Karte

- [x] Drohnen-Geozonen (dipul) mit Zonenabfrage per Klick
- [x] Eigene Marker: Funde und taktische Zeichen auf der Einsatzkarte
- [ ] Weitere Overlay-Typen
- [x] Wasser-Ebenen ohne Gülle-, Gas- und andere Fremdtanks
- [ ] Kartenverwaltung (MBTiles hochladen und auswählen)
- [x] Umstieg auf MapLibre 6 (ESM, WebGL2)
- [x] Online-Grundkarte basemap.de und Luftbild Niedersachsen, Offline-Karte als Rückfall
- [x] Wetter für den Flugbetrieb mit Ampel, DWD-Warnungen und Niederschlagsradar

---

# Weiterentwicklung zu „Open BOS“

Schwerpunkt bleiben Drohnen und Drohneneinsätze. Geplante Reihenfolge:

1. **0.19** Wetter und Regenradar ✔
2. **0.20** Umstieg auf MapLibre 6, Online-Grundkarte basemap.de und Luftbild ✔
3. **0.21** Datenbank (SQLite) und Organisationsmodell: Landkreis, Wehren,
   Mitglieder, Rollen je Wehr und auf Landkreisebene ✔
4. **0.22** Push-Benachrichtigungen pro Gerät ✔
5. **0.23** Einsätze: Alarmierung, Beteiligte mit Einsatzrollen, Zuordnung
   von Aufnahmen, Snapshots und Ereignissen, Einsatzbericht als PDF;
   Zusammenarbeit mehrerer Wehren, Einsatz-Gastlinks ✔
6. **0.24** Einsatzkarte mit Quadranten: zeichnen, benennen, Status; für
   alle Beteiligten sofort sichtbar; Übungen kennzeichnen ✔
7. **0.25** Checklisten-Modul: Vorlagen des Landkreises, eigene Listen der
   Wehren, Checklisten im Einsatz mit Pflichtpositionen, Dokumente ✔
8. **0.26** DJI Cloud API (Pilot 2, Enterprise-Drohnen): Anbindung,
   Live-Telemetrie auf der Karte, Aufzeichnung je Einsatz ✔; Verbindung
   mit der Mavic-3T-Fernsteuerung bestätigt ✔
9. **0.27** Livebild über die Cloud-Anbindung:
   - 0.27.0: DJI-Drohne und Livebild verknüpfen, von Open BOS aus starten
     und stoppen, Autostart, Aufnahme im Einsatz ✔
   - 0.27.1: Livebild auf der Einsatzkarte ✔
   - 0.27.2: Livebild direkt an der DJI-Drohne ✔
   - 0.27.6: Linse (z. B. Wärmebild) und Qualität wählen ✔
10. **0.28** Lagebild auf der Fernsteuerung:
    - 0.28.0: Quadranten mit Status auf der Karte in Pilot 2 ✔
    - 0.28.10: andere Drohnen und freiwillig geteilte Standorte in Pilot 2
      (Standorte ✔, andere Drohnen am Gerät noch ungetestet)
    - in Pilot 2 Gezeichnetes auf der Einsatzkarte und als Quadrant
      übernehmen ✔
11. **0.30** Einsatzauswertung aus den Flugdaten (umgesetzt, am Gerät
    ungetestet): automatisches Flugbuch, Akku-Überwachung, überflogene Fläche
    je Quadrant, Funde (Web, Livebild, Pilot 2), taktische Zeichen angelehnt
    an die DV 102
12. **1.0** Umbenennung in „Open BOS“ mit Migrationsskript, Dokumenten-Modul
    (Ablage je Organisation seit 0.26.9 vorhanden; weiterer Ausbau offen)

Bei Bedarf (zurückgestellt):

- Quadranten abfliegen: Quadrant als Flugroute in Pilot 2 wählen, Start immer
  durch den Fernpiloten

---

# Langfristige Ziele

- Plugin-Schnittstellen für Overlays, Datenquellen und Ereignisse
- BOS-Erweiterungen: Sirenen, Pegelstände, Einsatzmittel
- Offiziell unterstützte Plattformen: Debian und Ubuntu Server

---

# Nicht mehr im Fokus

- Lokales Kiosk-Display (labwc/Chromium) auf dem Raspberry Pi: wird gewartet,
  aber nicht funktional erweitert.

---

# Projektvision

Open BOS Stream soll eine leichtgewichtige, einfach installierbare und modular
erweiterbare Streaming- und Kartenplattform für Behörden und Organisationen
mit Sicherheitsaufgaben (BOS) sein, die zuverlässig auf einem eigenen Server
betrieben werden kann.

Der Fokus liegt auf:

- einfacher Installation und Aktualisierung
- robustem, nachvollziehbarem Serverbetrieb
- Sicherheit und Datenschutz
- schneller Bedienung auch auf Tablets und Smartphones
- langfristiger Wartbarkeit
