# Einsatzpaket für die Ablage

Auf der Einsatzseite lädt „Einsatzpaket“ alle Unterlagen eines beendeten
oder abgeschlossenen Einsatzes als ZIP-Archiv. Den Knopf sehen Admins der
führenden Wehr.

| Datei | Inhalt |
|---|---|
| `bericht.html` | Einsatzbericht, offline im Browser lesbar und als PDF druckbar |
| `verlauf.csv` | Ereignisse mit Zeit und Person (für Tabellenkalkulationen) |
| `karte.geojson` | Einsatzort und Quadranten mit Status |
| `aufnahmen/` | Videos im Original (abwählbar) |
| `snapshots/` | Bilder (abwählbar) |
| `drohnendaten/` | `flugwerte.csv` und `alle-daten.jsonl` (abwählbar) |
| `pruefsummen.sha256` | SHA-256 jeder Datei |

Dokumente der Wehr und Gastlinks sind nicht enthalten. Das Archiv entsteht
während des Herunterladens und belegt keinen zusätzlichen Platz auf dem
Server. Dateien, die dabei nicht mehr lesbar sind, nennt
`fehlende-dateien.txt`.

Prüfen, ob die Dateien seit dem Export unverändert sind (im entpackten
Ordner):

```bash
shasum -a 256 -c pruefsummen.sha256
```

Die Prüfsummen liegen selbst im Paket. Sie zeigen Übertragungs- und
Speicherfehler, sind aber kein rechtssicherer Nachweis.

Das Paket enthält personenbezogene Daten und Bildmaterial: nur an einem
zugriffsgeschützten Ort ablegen. Jeder Download steht im Einsatzverlauf.
