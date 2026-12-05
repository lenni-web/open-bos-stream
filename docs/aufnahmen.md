# Aufnahmen und Snapshots

Aufnahmen, Snapshots, Mediathek und Speicherschutz.

## Snapshots und Aufnahmen einer ausgewählten Quelle

Superadmins können in den Einstellungen eine aktive Quelle als Medienquelle
festlegen. Über den kompakten Balken oberhalb der Livebilder lassen sich für
diese Quelle Snapshots erstellen sowie Aufnahmen starten und stoppen. Während
einer Aufnahme zeigt der Balken die laufende Dauer; die beim Start verwendete
Quelle bleibt für diese Aufnahme fest gebunden.

Neue Dateien enthalten die Quellen-ID und einen Zeitstempel:

```text
snapshots/snapshot_quelle-1_20260801_201530.jpg
recordings/recording_quelle-1_20260801_201530.mp4
```

Die Dateien erscheinen automatisch in der vorhandenen Mediathek. Auslösen und
ansehen kann das Drohnenteam für die Drohnen seiner Wehr, löschen der
Wehr-Admin. Ist die ausgewählte Quelle offline, bleiben die Schaltflächen
deaktiviert.

Aufnahmen lassen sich manuell und automatisch steuern:

- **Manuell:** Das Drohnenteam startet und stoppt die Aufnahme seiner Drohnen
  auf der Seite „Livebilder“.
- **Automatisch pro Quelle:** Unter „Automatisch aufnehmen“ werden die
  Quellen angehakt, die selbstständig aufnehmen sollen (höchstens vier). Die
  Anwendung überwacht jede dieser Quellen serverseitig: Sobald ihr Signal
  verfügbar ist, beginnt eine neue Aufnahme; endet das Signal, wird die Datei
  kontrolliert abgeschlossen und in der Mediathek veröffentlicht. Kehrt das
  Signal zurück, entsteht eine neue Aufnahme. Für automatisch aufnehmende
  Quellen sind manuelle Start-/Stopp-Befehle gesperrt.

Mehrere Aufnahmen laufen parallel, z. B. zwei Drohnen gleichzeitig oder eine
automatische Quelle und die manuelle Aufnahme einer anderen Medienquelle.
Eine feste Obergrenze für gleichzeitige Aufnahmen gibt es nicht; bei hoher
Serverlast erscheint ein Hinweis. Jede Videokachel
zeigt eine laufende Aufnahme mit Dauer an („● Auto-Aufnahme 12:34“). Da
H.264 und H.265 unverändert kopiert werden, kostet jede weitere Aufnahme kaum
Rechenleistung, aber entsprechend Speicherplatz. Bei Speichermangel werden
alle laufenden Aufnahmen sauber abgeschlossen.

Die Auswahl wird unmittelbar gespeichert und benötigt nicht den allgemeinen
Button „Änderungen speichern“. Dabei werden weder laufende Streams noch der
Mehrquellen-Streamer neu gestartet. Wird eine Quelle aus der Automatik
genommen, endet ihre automatisch gestartete Aufnahme. Konfigurationen bis
Version 0.18 mit „Aufnahme automatisch steuern“ werden beim Update
übernommen: Die bisherige Medienquelle nimmt weiter automatisch auf.

Ein einzelner kurzzeitig fehlender Statuswert beendet die Aufnahme nicht;
erst ein bestätigter Signalverlust löst den Abschluss aus. Die Automatik läuft
auch dann weiter, wenn keine Weboberfläche geöffnet ist.

## Speicherschutz und automatische Bereinigung

In den Einstellungen legt ein Superadmin unter „Speicherschutz“ zwei
Schwellwerte für den freien Speicher des Medienverzeichnisses fest:

- **Warnung** (Standard 15 % frei): Medienbalken und Systemseite weisen auf
  knappen Speicher hin.
- **Mindestgrenze** (Standard 5 % frei): Neue Aufnahmen und Snapshots werden
  gesperrt. Eine laufende Aufnahme wird sauber abgeschlossen, gespeichert und
  als „Wegen Speichermangel beendet“ gemeldet.

Optional kann „Älteste Medien bei Speichermangel löschen“ aktiviert werden.
Unterschreitet der freie Speicher dann die Mindestgrenze, löscht die Anwendung
die ältesten Aufnahmen und Snapshots, bis wieder zwei Prozentpunkte mehr als
die Mindestgrenze frei sind. Die Prüfung läuft alle 30 Sekunden sowie direkt
vor jeder neuen Aufnahme und jedem Snapshot, auch ohne geöffnete Oberfläche.
Jede Löschung erscheint im Anwendungsjournal; die letzte Bereinigung wird auf
der Systemseite angezeigt. Reicht das nicht aus, bleibt die Sperre bestehen.

Browserkompatible Wiedergabekopien in `recordings/.playback-cache` zählen
ebenfalls zum Speicherschutz. Sie werden bei Speichermangel immer zuerst
entfernt, unabhängig davon, ob die automatische Bereinigung aktiviert ist, da
sie beim nächsten Abspielen neu erzeugt werden können. Kopien, die 21 Tage
nicht abgespielt wurden, entfernt die Anwendung automatisch.

Die Kopien entstehen nach Aufnahmeende im Hintergrund. Fiel das aus (Neustart,
Update, knapper Speicher), holt die Anwendung fehlende Kopien der Aufnahmen
der letzten 21 Tage zwei Minuten nach dem Start und jede Nacht um 3 Uhr nach.
Ältere Aufnahmen werden beim ersten Abspielen umgewandelt, was je nach Länge
einige Zeit dauert.

Wichtige Medien lassen sich in der Mediathek mit dem Schloss-Symbol als
„Behalten“ markieren. Sie werden nie automatisch gelöscht; manuelles Löschen
bleibt möglich. Die Markierung wird als versteckte Datei
`.<dateiname>.keep` neben der Mediendatei gespeichert.
