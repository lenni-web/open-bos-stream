# Karte

Grundkarten, Offline-Karte und Drohnen-Geozonen.

## Karte: Grundkarten online und offline

Die Karte nutzt MapLibre GL JS 6. Als Grundkarte stehen im Menü
„Kartenebenen“ zur Wahl; jeder Browser merkt sich seine Auswahl:

| Grundkarte | Quelle | Abdeckung |
|---|---|---|
| Karte (basemap.de) | basemap.de Web Vektor, © basemap.de / BKG, Datenquellen © GeoBasis-DE | Deutschland, amtliche Daten, monatlich aktualisiert; in der dunklen Darstellung der Nachtstil |
| Luftbild (Niedersachsen) | Digitale Orthophotos DOP20 des LGLN, Lizenz CC BY 4.0 | Niedersachsen, 20 cm je Pixel; Beschriftungen von basemap.de darüber, außerhalb Niedersachsens die Karte |
| Offline-Karte | eigene MBTiles-Datei (siehe unten) | je nach Datei, ohne Internet |

Alle Online-Abrufe laufen über den Server: Vektorkacheln werden komprimiert,
Luftbilder in WebP umgerechnet (rund 20 KB je Kachel) und einen Tag
zwischengespeichert. Browser verbinden sich nicht mit den Kartendiensten.
Ist der Online-Dienst nicht erreichbar, zeigt die Karte die Offline-Karte
mit einem Hinweis, sofern eine installiert ist. Wasserentnahmestellen,
Geozonen und Regenradar bleiben beim Wechsel der Grundkarte erhalten. Die
Radarseite nutzt ebenfalls basemap.de.

Ohne Internetzugang (z. B. auf einem Pi vor Ort) werden die Online-Karten in
`config/stream.yaml` abgeschaltet:

```yaml
map:
  online: false        # nur Offline-Karte
  base_map: offline    # Voreinstellung: online, aerial oder offline
```

## Offline-Karte Landkreis Stade

Mit den Online-Karten ist eine Offline-Karte auf dem Server optional; für
den Pi vor Ort und als Rückfall bleibt sie sinnvoll. Die Kartendaten sind
wegen ihrer Größe nicht Bestandteil des Repositorys. Für den Landkreis Stade
steht eine vorbereitete MBTiles-Datei bereit:

[Karte Landkreis Stade herunterladen](https://nextcloud.lenni-web.de/index.php/s/YXpLgCPG5Twm8MP)

Die heruntergeladene Datei muss auf einer Standardinstallation als
`stade.mbtiles` in folgendem Pfad liegen:

```text
/opt/open-bos-stream/mapdata/stade.mbtiles
```

Beispiel zum Installieren einer bereits auf den Raspberry Pi übertragenen
Datei:

```bash
sudo install \
  -o streampi \
  -g video \
  -m 0644 \
  /pfad/zur/heruntergeladenen-datei.mbtiles \
  /opt/open-bos-stream/mapdata/stade.mbtiles
```

Wenn ein abweichender Kartenpfad konfiguriert wurde, zeigt die Kartenansicht
bei fehlender Datei den tatsächlich verwendeten Zielpfad an.

### Drohnen-Geozonen (dipul)

Die Karte kann zusätzlich die Geozonen für Drohnen der Digitalen Plattform
Unbemannte Luftfahrt (dipul) einblenden. Die 33 aktuellen dipul-Ebenen sind
im Menü „Kartenebenen“ zu Gruppen zusammengefasst:

| Gruppe | Enthaltene Ebenen | Standard |
|---|---|---|
| Luftraum | Kontrollzonen, Flughäfen, Flugplätze, Flugbeschränkungsgebiete | an |
| Temporäre Einschränkungen | Temporäre Betriebseinschränkungen (z. B. NOTAM) | an |
| Schutzgebiete | Naturschutz-, FFH- und Vogelschutzgebiete, Nationalparks | an |
| Infrastruktur | Industrieanlagen, Kraftwerke, Umspannwerke, Stromleitungen, Windkraftanlagen | an |
| Verkehrswege | Autobahnen, Bundesstraßen, Bahnanlagen, Binnen-/Seewasserstraßen, Schifffahrtsanlagen | an |
| Einrichtungen | Krankenhäuser, Polizei, Behörden, JVA, Militär, Vertretungen, BSL-4-Labore u. a. | an |
| Sonstiges | Wohngrundstücke, Freibäder, Modellflugplätze, Hängegleiter | an |

Ein Klick auf die Karte zeigt die Geozonen der eingeblendeten Gruppen an
dieser Stelle mit Name, Art, Höhenbegrenzung und Rechtsgrundlage.

Die Kartenbilder ruft der Open-BOS-Server vom öffentlichen dipul-WMS
(`https://uas-betrieb.de/geoservices/dipul/wms`) ab und speichert sie eine
Stunde zwischen. Browser bauen dadurch keine Verbindung zu dipul auf, und
wiederholte Aufrufe belasten den Dienst nicht. Der Server benötigt dafür
ausgehenden HTTPS-Zugriff. Ist dipul nicht erreichbar, bleibt die
Offline-Karte nutzbar und unter der Karte erscheint ein Hinweis.

Die Daten stehen unter der Lizenz CC BY-ND 4.0 und werden unverändert
angezeigt; die Quellenangabe steht unter der Karte und in der Kartenecke.
Die Ebene dient nur der Orientierung, ist nicht rechtsverbindlich und
ersetzt nicht die Prüfung im offiziellen dipul-Map-Tool vor einem Flug.

## Funde und taktische Zeichen auf der Einsatzkarte

Wer den Einsatz bearbeiten darf, setzt im Bedienfeld der Einsatzkarte:

- **„! Fund“:** Stelle antippen, Bezeichnung und Notiz eintragen, optional
  einen Snapshot von einem Livebild anhängen. Alle im Einsatz bekommen die
  Push-Benachrichtigung „Fund im Einsatz gemeldet“ (sofern eingeschaltet), das
  Einsatztagebuch einen Eintrag. Im Livebild-Fenster der Karte setzt „! Fund“
  den Punkt dorthin, wohin die Kamera zeigt – geschätzt aus Position, Höhe,
  Flugrichtung und Kameraneigung; bei waagerechter Kamera auf die Drohne
  selbst. Die Stelle lässt sich vor dem Melden neu antippen.
- **„◆ Zeichen“:** taktische Zeichen angelehnt an die DV 102 / FwDV 102
  (Führung, Einheiten, Einrichtungen, Gefahren, Personen). Die Zeichen sind
  vereinfacht und ersetzen keine normgerechte Lagekarte.

Funde und Zeichen erscheinen in Pilot 2 auf der Einsatz-Ebene, in der
Gastansicht, im Einsatzbericht und im GeoJSON-Export. Antippen öffnet sie zum
Bearbeiten, Verschieben oder Löschen. Zur überflogenen Fläche siehe
[DJI-Anbindung](dji.md#überflogene-fläche).
