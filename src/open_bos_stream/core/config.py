from pathlib import Path
import logging
import os
import tempfile

import yaml

from open_bos_stream.core.models import AppConfig
from open_bos_stream.core.paths import config_file as default_config_file


logger = logging.getLogger(__name__)

class LegacyConfigError(ValueError):
    """Konfiguration im Einzelstream-Format von vor Version 0.11.

    Bis 0.29.4 wurde dieses Format beim Einlesen umgewandelt; seitdem nicht
    mehr. Eine solche Datei hat noch keine Liste ``sources``.
    """

    def __init__(self, path: Path) -> None:
        super().__init__(
            f"{path} hat das Format von vor Version 0.11 (ohne `sources`) und "
            "wird nicht mehr umgewandelt. Bitte einmal mit Version 0.29.4 "
            "starten, unter Einstellungen speichern und dann aktualisieren – "
            "oder die Datei aus config/stream.example.yaml neu anlegen."
        )
        self.path = path


class ConfigLoader:

    def __init__(
        self,
        config_file: str | None = None,
    ) -> None:

        self.config_file = Path(config_file or default_config_file())

    def load(self) -> AppConfig:

        with self.config_file.open(
            "r",
            encoding="utf-8",
        ) as file:

            data = yaml.safe_load(file)

        if isinstance(data, dict) and "sources" not in data:
            raise LegacyConfigError(self.config_file)

        publisher_tokens_need_migration = any(
            source.get("type") == "rtmp"
            and len(str(source.get("publish_token") or "").strip()) != 12
            for source in data.get("sources", [])
        )
        config = AppConfig(**data)
        if publisher_tokens_need_migration:
            # Einmalige Migration: MediaMTX liest den Token bei jeder
            # Publish-Anmeldung neu aus der Laufzeitkonfiguration.
            self._save_to(self.config_file, config)
        return config

    def save(
        self,
        config: AppConfig,
    ) -> None:
        self._save_to(self.config_file, config)

    @staticmethod
    def _save_to(path: Path, config: AppConfig) -> None:

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        data = config.model_dump()
        # Markierung für Versionen bis 0.29.4: Eine bewusst geleerte
        # Quellenliste wird dort beim Zurückrollen nicht wieder aufgefüllt.
        data["sources_configured"] = True

        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            text=True,
        )
        temporary_path = Path(temporary)

        try:
            with os.fdopen(
                descriptor,
                "w",
                encoding="utf-8",
            ) as file:
                yaml.safe_dump(
                    data,
                    file,
                    allow_unicode=True,
                    sort_keys=False,
                )
                file.flush()
                os.fsync(file.fileno())

            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)

    @property
    def last_known_good_file(self) -> Path:
        return self.config_file.with_name(
            f"{self.config_file.stem}.last-known-good"
            f"{self.config_file.suffix}"
        )

    def save_last_known_good(self, config: AppConfig) -> None:
        self._save_to(self.last_known_good_file, config)

    def load_last_known_good(self) -> AppConfig:
        loader = ConfigLoader(str(self.last_known_good_file))
        return loader.load()
