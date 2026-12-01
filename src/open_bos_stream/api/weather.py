"""Wetter, Niederschlagsradar und Wettereinstellungen."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Response
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import (
    ConfigApply,
    EventLog,
    Incidents,
    Orgs,
    Radar,
    User,
    Weather,
    runtime_config,
)
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.roles import GUEST, SERVER_ADMIN
from open_bos_stream.core.models import WeatherConfig
from open_bos_stream.map.service import DEFAULT_CENTER
from open_bos_stream.weather.places import weather_places
from open_bos_stream.weather.radar import (
    RadarUnavailableError,
    TIMELINE_MAX_ZOOM,
    TIMELINE_STEP_MINUTES,
    timeline_frames,
)

router = APIRouter(
    prefix="/api/weather",
    tags=["weather"],
)


def _settings() -> WeatherConfig:
    return runtime_config().weather


def _require_enabled() -> WeatherConfig:
    settings = _settings()
    if not settings.enabled:
        raise HTTPException(
            status_code=404,
            detail="Das Wettermodul ist ausgeschaltet.",
        )
    return settings


def default_location(settings: WeatherConfig) -> dict:
    if settings.latitude is not None and settings.longitude is not None:
        return {
            "latitude": settings.latitude,
            "longitude": settings.longitude,
            "name": settings.location_name or "Eingestellter Standort",
            "origin": "configured",
        }
    longitude, latitude, _zoom = DEFAULT_CENTER
    return {
        "latitude": latitude,
        "longitude": longitude,
        "name": settings.location_name or "Kartenmitte",
        "origin": "map",
    }


@router.get("", dependencies=[GUEST])
async def weather(
    user: User,
    org: Orgs,
    incidents: Incidents,
    weather_service: Weather,
    lat: float | None = None,
    lon: float | None = None,
    place: str | None = None,
    choices: bool = False,
) -> dict:
    """Wetter für Koordinaten oder für einen Ort des Kontos.

    Ohne ``lat``/``lon`` gilt der Ort ``place``; fehlt er oder gibt es ihn
    nicht mehr (z. B. beendeter Einsatz), wählt der Server automatisch.
    """

    settings = _require_enabled()
    if (lat is None) != (lon is None):
        raise HTTPException(
            status_code=400,
            detail="Breite und Länge gemeinsam angeben.",
        )
    places: list[dict] = []
    automatic = None
    if lat is not None:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(status_code=400, detail="Ungültige Koordinate.")
        location = {
            "latitude": lat,
            "longitude": lon,
            "name": "Kartenausschnitt",
            "origin": "query",
        }
        if choices:
            places, automatic = await run_in_threadpool(
                weather_places, user, org, incidents, default_location(settings)
            )
    else:
        places, automatic = await run_in_threadpool(
            weather_places, user, org, incidents, default_location(settings)
        )
        by_key = {item["key"]: item for item in places}
        location = by_key.get(place) or by_key[automatic]

    report = await run_in_threadpool(
        weather_service.report,
        settings,
        location["latitude"],
        location["longitude"],
    )
    report["location"] = location
    if places:
        report["places"] = [
            {"key": item["key"], "name": item["name"]} for item in places
        ]
        report["automatic_place"] = automatic
    report["limits"] = settings.model_dump(
        include={
            "wind_limit_ms",
            "gust_limit_ms",
            "min_temperature_c",
            "max_temperature_c",
            "rain_limit_mm_h",
            "visibility_min_m",
        }
    )
    return report


@router.get("/radar", dependencies=[GUEST])
def radar_layers(radar: Radar) -> dict:
    settings = _settings()
    return {"enabled": settings.enabled, **radar.layers()}


@router.get(
    "/radar/tiles/{offset}/{z}/{x}/{y}.png",
    dependencies=[GUEST],
)
async def radar_tile(offset: int, z: int, x: int, y: int, radar: Radar) -> Response:
    _require_enabled()
    try:
        data = await run_in_threadpool(radar.tile, offset, z, x, y)
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail="Unbekannter Radarzeitpunkt.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RadarUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=240"},
    )


@router.get("/radar/frames", dependencies=[GUEST])
def radar_frames(radar: Radar, lat: float | None = None, lon: float | None = None) -> dict:
    settings = _require_enabled()
    frames = timeline_frames(datetime.now(timezone.utc))
    location = default_location(settings)
    if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
        location = {"latitude": lat, "longitude": lon, "name": "Wetter-Standort", "origin": "query"}
    # Zeitleiste rund um den Standort im Hintergrund vorladen: Der DWD
    # braucht mehrere Sekunden je Bild; danach kommen sie aus dem Speicher.
    radar.warm(location["latitude"], location["longitude"], frames)
    return {
        "frames": frames,
        "step_minutes": TIMELINE_STEP_MINUTES,
        "location": location,
        **radar.layers(),
        "max_zoom": TIMELINE_MAX_ZOOM,
    }


@router.get(
    "/radar/time/{stamp}/{z}/{x}/{y}.png",
    dependencies=[GUEST],
)
async def radar_tile_at(stamp: str, z: int, x: int, y: int, radar: Radar) -> Response:
    _require_enabled()
    try:
        data = await run_in_threadpool(radar.tile_at, stamp, z, x, y)
        settled = radar.is_settled(stamp)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RadarUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return Response(
        content=data,
        media_type="image/png",
        # Abgeschlossene vergangene Bilder ändern sich nicht mehr.
        headers={"Cache-Control": f"private, max-age={3600 if settled else 240}"},
    )


@router.get("/settings", dependencies=[SERVER_ADMIN])
def weather_settings() -> dict:
    return {"weather": _settings()}


@router.put("/settings", dependencies=[SERVER_ADMIN])
async def save_weather_settings(
    weather: WeatherConfig, user: User, apply: ConfigApply, events: EventLog,
) -> dict:
    saved = await run_in_threadpool(apply.update_weather, weather)
    events.record(
        "info",
        "🌦 Wettereinstellungen gespeichert",
        actor=audit_name(user),
    )
    return {
        "success": True,
        "message": "Wettereinstellungen wurden gespeichert.",
        "weather": saved,
    }
