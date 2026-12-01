"""API zur manuellen Steuerung des lokalen Displays."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from open_bos_stream.core.config import ConfigLoader
# Zur Laufzeit gelesen: Der Container entsteht erst beim Start.
from open_bos_stream.core import container
from open_bos_stream.display.config import DisplayConfig
from open_bos_stream.auth.roles import SUPERADMIN


router = APIRouter(
    dependencies=[SUPERADMIN],
    prefix="/display",
    tags=["Display"],
)
loader = ConfigLoader()


@router.get("/status")
async def display_status():
    return container.display_manager.status()


@router.get("/config")
async def get_display_config():
    return container.config.display


@router.put("/config")
async def save_display_config(config: DisplayConfig):
    previous = container.config.display.model_copy(deep=True)

    try:
        complete_config = loader.load()
        complete_config.display = config
        loader.save(complete_config)

        container.config.display = config
        container.display_manager.reload(config)

        if config.enabled:
            if container.display_manager.running:
                activated = container.display_manager.restart()
            else:
                activated = container.display_manager.start()

            if not activated:
                raise RuntimeError(
                    "Display-Dienst wurde nicht aktiv."
                )
        elif container.display_manager.running:
            container.display_manager.stop()

    except Exception as exc:
        complete_config = loader.load()
        complete_config.display = previous
        loader.save(complete_config)
        container.config.display = previous
        container.display_manager.reload(previous)

        try:
            if previous.enabled:
                container.display_manager.restart()
            elif container.display_manager.running:
                container.display_manager.stop()
        except Exception:
            logging.getLogger(__name__).warning(
                "Display nach fehlgeschlagener Aktivierung nicht zurückgesetzt.", exc_info=True,
            )

        raise HTTPException(
            status_code=409,
            detail={
                "code": "display_activation_failed",
                "message": str(exc),
            },
        ) from exc

    return {
        "success": True,
        "message": (
            "Display gestartet."
            if config.enabled
            else "Display beendet."
        ),
        "status": container.display_manager.status(),
    }
