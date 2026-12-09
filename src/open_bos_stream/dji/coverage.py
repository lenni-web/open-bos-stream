"""Überflogene Fläche eines Einsatzes schätzen (ohne Datenbank).

Aus Position, Höhe über dem Startpunkt und Kameraneigung jeder Meldung
entsteht ein Streifen entlang der Flugspur. Seine Breite ist die
Bildbreite am Boden bei senkrechter Kamera:

    Breite = 2 · Höhe · tan(Bildwinkel / 2)

Bewusst eine Schätzung: „überflogen“ heißt nicht „gesehen“. Gelände,
Bewuchs, Zoom und schräge Kamera bleiben unberücksichtigt; Meldungen mit
deutlich schräger Kamera (flacher als ``OBLIQUE_PITCH``) zählen nicht,
ebenso Meldungen unter ``MIN_HEIGHT_M`` (Start, Landung, Boden).
"""

from __future__ import annotations

import math
from collections.abc import Iterable

# Horizontaler Bildwinkel der Wärmebildkamera einer Mavic 3T (etwa 61°);
# die Weitwinkelkamera sieht mehr. Vorsichtig gewählt.
FOV_DEGREES = 60.0
MIN_HEIGHT_M = 5.0
MAX_HEIGHT_M = 150.0
OBLIQUE_PITCH = -45.0
# Größere Lücken oder Sprünge verbinden nicht (neuer Flug, GPS-Ausreißer).
MAX_GAP_S = 30.0
MAX_STEP_M = 300.0
# Raster für den Anteil je Quadrant.
MIN_CELL_M = 3.0
MAX_CELLS = 40_000
EARTH_M = 6371008.8


def swath_width(height_m: float, fov_degrees: float = FOV_DEGREES) -> float:
    height = min(max(height_m, 0.0), MAX_HEIGHT_M)
    return 2 * height * math.tan(math.radians(fov_degrees) / 2)


class Projection:
    """Lokale ebene Koordinaten in Metern um einen Bezugspunkt."""

    def __init__(self, lon0: float, lat0: float) -> None:
        self.lon0 = lon0
        self.lat0 = lat0
        self.kx = math.radians(1) * EARTH_M * math.cos(math.radians(lat0))
        self.ky = math.radians(1) * EARTH_M

    def __call__(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky


def segments(points: Iterable[tuple], fov_degrees: float = FOV_DEGREES) -> list[tuple]:
    """Streifen ``(lon1, lat1, lon2, lat2, breite_m)`` aus Meldungen.

    ``points``: ``(sekunden, lon, lat, höhe_m, neigung)`` je Drohne in
    zeitlicher Folge; ``neigung`` darf None sein (unbekannt zählt).
    Dicht liegende Punkte werden ausgedünnt (Schweben, häufige Meldungen).
    """

    result = []
    last = None
    for seconds, lon, lat, height, pitch in points:
        usable = (height is not None and height >= MIN_HEIGHT_M
                  and (pitch is None or pitch <= OBLIQUE_PITCH))
        if not usable:
            last = None
            continue
        width = swath_width(height, fov_degrees)
        if last is not None:
            gap = seconds - last[0]
            projection = Projection(last[1], last[2])
            step = math.hypot(*projection(lon, lat))
            if gap > MAX_GAP_S or step > MAX_STEP_M:
                last = None
            elif step < max(MIN_CELL_M, min(width, last[3]) / 3):
                # Kaum bewegt: Punkt auslassen, Breite aber mitnehmen.
                last = (last[0], last[1], last[2], max(last[3], width))
                continue
            else:
                result.append((last[1], last[2], lon, lat, min(width, last[3])))
        if last is None:
            # Einzelner Punkt (z. B. Schweben über einer Stelle) als kurzer Streifen.
            result.append((lon, lat, lon, lat, width))
        last = (seconds, lon, lat, width)
    return result


def _point_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    if length == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def covered_fraction(ring: list, strips: list[tuple]) -> float:
    """Anteil (0 bis 1) eines Polygons, der in den Streifen liegt."""

    points = [(float(lon), float(lat)) for lon, lat, *_ in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3 or not strips:
        return 0.0
    projection = Projection(sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    polygon = [projection(*point) for point in points]
    xs = [point[0] for point in polygon]
    ys = [point[1] for point in polygon]
    left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    area = max((right - left) * (top - bottom), 1.0)
    cell = max(MIN_CELL_M, math.sqrt(area / MAX_CELLS))
    nx = max(1, math.ceil((right - left) / cell))
    ny = max(1, math.ceil((top - bottom) / cell))

    # Zellen innerhalb des Polygons (Mittelpunkt, Strahlverfahren je Zeile).
    inside = bytearray(nx * ny)
    edges = list(zip(polygon, polygon[1:] + polygon[:1]))
    total = 0
    for j in range(ny):
        y = bottom + (j + 0.5) * cell
        crossings = sorted(
            x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            for (x1, y1), (x2, y2) in edges if (y1 > y) != (y2 > y)
        )
        for start, end in zip(crossings[::2], crossings[1::2]):
            first = max(0, math.ceil((start - left) / cell - 0.5))
            last = min(nx - 1, math.floor((end - left) / cell - 0.5))
            for i in range(first, last + 1):
                inside[j * nx + i] = 1
                total += 1
    if not total:
        return 0.0

    covered = bytearray(nx * ny)
    count = 0
    for lon1, lat1, lon2, lat2, width in strips:
        ax, ay = projection(lon1, lat1)
        bx, by = projection(lon2, lat2)
        half = width / 2
        if max(ax, bx) + half < left or min(ax, bx) - half > right \
                or max(ay, by) + half < bottom or min(ay, by) - half > top:
            continue
        i0 = max(0, math.floor((min(ax, bx) - half - left) / cell))
        i1 = min(nx - 1, math.ceil((max(ax, bx) + half - left) / cell))
        j0 = max(0, math.floor((min(ay, by) - half - bottom) / cell))
        j1 = min(ny - 1, math.ceil((max(ay, by) + half - bottom) / cell))
        for j in range(j0, j1 + 1):
            y = bottom + (j + 0.5) * cell
            row = j * nx
            for i in range(i0, i1 + 1):
                index = row + i
                if not inside[index] or covered[index]:
                    continue
                if _point_segment(left + (i + 0.5) * cell, y, ax, ay, bx, by) <= half:
                    covered[index] = 1
                    count += 1
    return count / total


def strips_geojson(strips: list[tuple]) -> dict:
    """Streifen als Linien mit ``width_m`` (aufeinanderfolgende zusammengefasst)."""

    features = []
    line: list = []
    widths: list[float] = []

    def flush() -> None:
        if line:
            features.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": line if len(line) > 1 else line * 2},
                "properties": {"width_m": round(sum(widths) / len(widths), 1)},
            })

    for lon1, lat1, lon2, lat2, width in strips:
        start = [round(lon1, 7), round(lat1, 7)]
        end = [round(lon2, 7), round(lat2, 7)]
        similar = widths and abs(width - widths[0]) <= 0.15 * widths[0]
        if line and line[-1] == start and similar:
            line.append(end)
            widths.append(width)
            continue
        flush()
        line = [start, end] if end != start else [start]
        widths = [width]
    flush()
    return {"type": "FeatureCollection", "features": features}
