"""Atomisches Anwenden der Stream-Konfiguration."""

from __future__ import annotations

import logging
from pathlib import Path
from threading import RLock
from typing import Protocol

from open_bos_stream.core.config import ConfigLoader
from open_bos_stream.core.config_preflight import (
    ConfigPreflightError,
    ConfigPreflightValidator,
)
from open_bos_stream.core.models import (
    AppConfig,
    MediaCaptureConfig,
    NotificationConfig,
    StorageConfig,
    WeatherConfig,
)
from open_bos_stream.core.installation import installation_profile

logger = logging.getLogger(__name__)


class Reloadable(Protocol):
    def reload(self, config: AppConfig) -> None: ...


class StreamController(Reloadable, Protocol):
    @property
    def managed(self) -> bool: ...

    def start(self) -> bool: ...
    def stop(self) -> bool: ...
    def restart(self) -> bool: ...
    def wait_until_ready(self, timeout: float = 8.0) -> bool: ...


class ConfigApplyError(RuntimeError):
    """Die neue Konfiguration konnte nicht aktiviert werden."""


class ConfigApplyService:
    """Persistiert und aktiviert eine Konfiguration mit Rollback."""

    def __init__(
        self,
        loader: ConfigLoader,
        runtime_config: AppConfig,
        stream: StreamController,
        outputs: Reloadable,
        preflight: ConfigPreflightValidator | None = None,
        probe: Reloadable | None = None,
    ) -> None:
        self._loader = loader
        self._runtime = runtime_config
        self._stream = stream
        self._outputs = outputs
        self._preflight = preflight or ConfigPreflightValidator()
        self._probe = probe
        self._lock = RLock()

    @staticmethod
    def _validate(config: AppConfig) -> None:
        for source in config.sources:
            if not source.enabled:
                continue
            if (
                source.type == "v4l2"
                and installation_profile() == "server"
            ):
                raise ConfigApplyError(
                    f"Die lokale Kamera '{source.name}' ist im "
                    "Server-Profil nicht verfügbar."
                )
            if (
                source.type == "v4l2"
                and not Path(source.device or "").exists()
            ):
                raise ConfigApplyError(
                    f"Capture-Gerät '{source.device}' der Drohne "
                    f"'{source.name}' ist nicht verfügbar."
                )
            if source.type == "rtsp" and not source.url:
                raise ConfigApplyError(
                    f"Für die RTSP-Drohne '{source.name}' fehlt die URL."
                )

    def _replace_runtime(self, config: AppConfig) -> None:
        for field_name in AppConfig.model_fields:
            setattr(
                self._runtime,
                field_name,
                getattr(config, field_name),
            )

        self._stream.reload(self._runtime)
        self._outputs.reload(self._runtime)
        if self._probe is not None:
            self._probe.reload(self._runtime)

    def apply(self, candidate: AppConfig) -> str:
        with self._lock:
            return self._apply(candidate)

    def _apply(self, candidate: AppConfig) -> str:
        checks = self.test(candidate)

        previous = self._runtime.model_copy(deep=True)
        previous_managed = self._stream.managed

        try:
            candidate_managed = any(
                source.enabled and source.requires_process
                for source in candidate.sources
            )
            if previous_managed and not candidate_managed:
                self._stream.stop()

            self._loader.save(candidate)
            self._replace_runtime(candidate)

            if not candidate_managed:
                self._loader.save_last_known_good(candidate)
                return (
                    f"Vorabprüfung erfolgreich ({len(checks)} Prüfungen). "
                    f"{len(candidate.sources)} Drohnen im Direktbetrieb übernommen; "
                    "MediaMTX wartet auf Publisher."
                )

            if not self._stream.restart():
                raise ConfigApplyError(
                    "Der Streamer wurde nicht aktiv."
                )

            if not self._stream.wait_until_ready():
                raise ConfigApplyError(
                    "MediaMTX hat den neuen Stream nicht "
                    "innerhalb des Zeitlimits erkannt."
                )

            self._loader.save_last_known_good(candidate)
            return (
                f"Vorabprüfung erfolgreich ({len(checks)} Prüfungen). "
                f"{len(candidate.sources)} Drohnen aktiviert und "
                "Streamer neu gestartet."
            )

        except Exception as exc:
            try:
                if self._stream.managed:
                    self._stream.stop()
            except Exception:
                logger.warning("Streamer beim Zurücksetzen nicht gestoppt.", exc_info=True)

            self._loader.save(previous)
            self._replace_runtime(previous)

            if previous_managed:
                try:
                    self._stream.restart()
                except Exception:
                    logger.warning(
                        "Streamer nach dem Zurücksetzen nicht neu gestartet.", exc_info=True,
                    )

            if isinstance(exc, ConfigApplyError):
                raise

            raise ConfigApplyError(str(exc)) from exc

    def update_source(self, source_id: str, source) -> None:
        """Eine Drohne hinzufügen, ändern oder (``None``) entfernen.

        Direkter RTMP-Empfang braucht keinen Neustart, andere Livebilder
        laufen weiter. Nur Profile mit eigener Verarbeitung starten den
        Streamer neu.
        """

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            previous = next((item for item in candidate.sources if item.id == source_id), None)
            sources = [item for item in candidate.sources if item.id != source_id]
            if source is not None:
                position = next(
                    (index for index, item in enumerate(candidate.sources) if item.id == source_id),
                    len(sources),
                )
                sources.insert(position, source)
            data = candidate.model_dump()
            data["sources"] = [item.model_dump() for item in sources]
            candidate = type(candidate).model_validate(data)
            if any(item is not None and item.enabled and item.requires_process
                   for item in (previous, source)):
                self._apply(candidate)
                return
            self.test(candidate)
            self._loader.save(candidate)
            self._replace_runtime(candidate)
            self._loader.save_last_known_good(candidate)

    def update_media_capture(
        self,
        media_capture: MediaCaptureConfig,
    ) -> MediaCaptureConfig:
        """Mediensteuerung ohne Neustart des Streamers speichern."""

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            candidate.media_capture = media_capture.model_copy(deep=True)
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.media_capture = candidate.media_capture
            return candidate.media_capture.model_copy(deep=True)

    def assign_unowned_sources(self, organization_id: int) -> list[str]:
        """Quellen ohne Organisation einmalig der Start-Wehr zuordnen."""

        with self._lock:
            unowned = [
                source.id
                for source in self._runtime.sources
                if source.organization_id is None
            ]
            if not unowned:
                return []
            candidate = self._runtime.model_copy(deep=True)
            for source in candidate.sources:
                if source.organization_id is None:
                    source.organization_id = organization_id
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.sources = candidate.sources
            return unowned

    def update_storage(
        self,
        storage: StorageConfig,
    ) -> StorageConfig:
        """Speicherschutz ohne Neustart des Streamers speichern."""

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            candidate.storage = storage.model_copy(deep=True)
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.storage = candidate.storage
            return candidate.storage.model_copy(deep=True)

    def update_notifications(
        self,
        notifications: NotificationConfig,
    ) -> NotificationConfig:
        """Benachrichtigungen ohne Neustart des Streamers speichern."""

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            candidate.notifications = notifications.model_copy(deep=True)
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.notifications = candidate.notifications
            return candidate.notifications.model_copy(deep=True)

    def update_hidden_source_profiles(self, hidden: list[str]) -> list[str]:
        """Freigabe der Empfangsprofile ohne Neustart des Streamers speichern."""

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            candidate.hidden_source_profiles = list(hidden)
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.hidden_source_profiles = candidate.hidden_source_profiles
            return list(candidate.hidden_source_profiles)

    def update_weather(
        self,
        weather: WeatherConfig,
    ) -> WeatherConfig:
        """Wettereinstellungen ohne Neustart des Streamers speichern."""

        with self._lock:
            candidate = self._runtime.model_copy(deep=True)
            candidate.weather = weather.model_copy(deep=True)
            self._loader.save(candidate)
            self._loader.save_last_known_good(candidate)
            self._runtime.weather = candidate.weather
            return candidate.weather.model_copy(deep=True)

    def test(self, candidate: AppConfig) -> list[str]:
        """Prüft eine Konfiguration ohne sie zu speichern."""

        self._validate(candidate)
        try:
            return self._preflight.validate(candidate)
        except ConfigPreflightError as exc:
            raise ConfigApplyError(
                f"Vorabprüfung fehlgeschlagen: {exc}"
            ) from exc

    def restore_last_known_good(self) -> str:
        try:
            candidate = self._loader.load_last_known_good()
        except FileNotFoundError as exc:
            raise ConfigApplyError(
                "Es ist noch keine funktionierende "
                "Konfiguration gesichert."
            ) from exc

        return self.apply(candidate)
