# Wetter und Niederschlagsradar

Flugwetter, Wetter-Ampel und Niederschlagsradar.

Die Übersicht zeigt für alle angemeldeten Nutzer eine Wetterkarte für den
Flugbetrieb, die Karte zusätzlich das Wetter der Kartenmitte und auf Wunsch
das Niederschlagsradar des DWD.

Der Menüpunkt **Wetter** bündelt alles auf einer Seite: dieselben Angaben wie
die Übersicht mit einer Vorhersage über 24 Stunden und eine eigene
Radarkarte mit **Zeitleiste**. Ein Schieberegler wählt den Zeitpunkt von zwei
Stunden zurück bis 90 Minuten voraus (alle 10 Minuten), „Abspielen“ zeigt die
Bewegung der Niederschlagsgebiete als Animation. Bilder bis „Jetzt“ sind
Messungen, danach die Vorhersage des DWD (Radar-Nowcast). Alle Zeitpunkte
laden im Hintergrund – zuerst „Jetzt“, dann von dort nach außen –, damit die
Animation ohne Nachladen läuft. Vergangene Bilder speichert der Server eine
Stunde zwischen, aktuelle und vorhergesagte vier Minuten.

| Angabe | Quelle | Aktualisierung |
|---|---|---|
| Messwerte der nächsten DWD-Station (Wind, Böen, Temperatur, Niederschlag, Sicht) | Bright Sky (Daten: DWD) | 10 Minuten |
| Vorhersage der nächsten 24 Stunden, Wind in 80 und 120 m Höhe | Open-Meteo, Modell DWD ICON | 30 Minuten |
| Amtliche Wetterwarnungen für die Gemeinde | Bright Sky (Daten: DWD) | 10 Minuten |
| Kp-Index, angezeigt als „Satellitennavigation“: ruhig, unruhig (ab 4), Sturm (ab 5) | NOAA SWPC | 60 Minuten |
| Taupunkt, Taupunktdifferenz, geschätzte Wolkenuntergrenze (125 m je °C Differenz) | aus Messwerten bzw. Vorhersage berechnet | mit den Messwerten |
| Sonnenauf- und -untergang, bürgerliche Dämmerung | auf dem Server berechnet | laufend |
| Niederschlagsradar: 2 Stunden Rückblick, Vorhersage bis +90 Minuten | DWD-GeoServer (Produkt RV) | 5 Minuten |

Die **Wetter-Ampel** vergleicht die Werte mit einstellbaren Grenzwerten
(Einstellungen → Wetter): Dauerwind am Boden und in 120 m, Böen, Temperatur,
Niederschlag und Sicht. Gelb bedeutet „nahe am Grenzwert“ (ab 75 %), leichter
Niederschlag, Kp ab 4, eine markante DWD-Warnung, eine kritische Stunde in
der Vorhersage, eine Taupunktdifferenz bis 2 °C (Nebel, beschlagene Optik),
eine geschätzte Wolkenuntergrenze unter 200 m, Vereisungsgefahr (−10 bis
+3 °C bei feuchter Luft oder Niederschlag) oder Dunkelheit nach Ende der
bürgerlichen Dämmerung; Rot bedeutet einen überschrittenen Grenzwert, Kp ab 5 oder eine
Unwetterwarnung. Die Voreinstellungen (10 m/s Wind, 12 m/s Böen, −10 bis
40 °C) entsprechen den empfindlichsten Geräten wie Mavic 3T und Matrice 4T;
eine Flotte mit Matrice 30/350 kann höhere Werte eintragen. Die Ampel ist eine
Orientierungshilfe – maßgeblich bleiben die Herstellerangaben und die
Entscheidung der Fernpilotin oder des Fernpiloten.

Ohne eigenen Standort gilt die Kartenmitte. Alle Abrufe laufen über den
Server und werden zwischengespeichert; Browser verbinden sich nicht mit den
Wetterdiensten. Der Server braucht dafür ausgehenden HTTPS-Zugriff. Fällt
eine Quelle aus, zeigen die übrigen weiter Daten. Ohne Internetzugang (z. B.
auf einem Pi vor Ort ohne Mobilfunk) lässt sich das Wettermodul in den
Einstellungen ausschalten.
