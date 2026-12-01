"""Einstellungen und Testversand der E-Mail-Benachrichtigungen."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import AccountMails, ConfigApply, EventLog, Notifications, User
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.roles import SUPERADMIN
from open_bos_stream.core.models import NotificationConfig
from open_bos_stream.notifications.mailer import MailDeliveryError

router = APIRouter(
    dependencies=[SUPERADMIN],
    prefix="/config/notifications",
    tags=["Benachrichtigungen"],
)


class NotificationUpdate(NotificationConfig):
    """Einstellungen plus optionales neues Passwort.

    Ein leeres Passwort behält das gespeicherte; ``clear_password`` löscht
    es. Das gespeicherte Passwort wird nie an den Browser ausgeliefert.
    """

    password: str | None = Field(default=None, max_length=255)
    clear_password: bool = False


def _settings_payload(notifications, mails) -> dict:
    return {
        **notifications.settings.model_dump(),
        "password_set": notifications.password_set,
        # Leer: Ohne öffentliche HTTPS-Adresse gibt es keine Konto-E-Mails.
        "public_url": mails.base_url,
        "last_result": notifications.status() or None,
    }


@router.get("")
async def get_notifications(notifications: Notifications, mails: AccountMails) -> dict:
    return _settings_payload(notifications, mails)


@router.put("")
async def save_notifications(
    update: NotificationUpdate, user: User, notifications: Notifications,
    mails: AccountMails, apply: ConfigApply, events: EventLog,
) -> dict:
    settings = NotificationConfig.model_validate(
        update.model_dump(exclude={"password", "clear_password"})
    )
    try:
        await run_in_threadpool(
            notifications.set_password,
            update.password,
            clear=update.clear_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await run_in_threadpool(apply.update_notifications, settings)
    events.record(
        "success",
        "✉ Benachrichtigungen gespeichert ("
        + ("eingeschaltet" if settings.enabled else "ausgeschaltet")
        + ")",
        actor=audit_name(user),
    )
    return {
        "success": True,
        "message": "Benachrichtigungen wurden gespeichert.",
        "notifications": _settings_payload(notifications, mails),
    }


@router.post("/test")
async def send_test_notification(notifications: Notifications) -> dict:
    try:
        await run_in_threadpool(notifications.send_test)
    except MailDeliveryError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    recipients = ", ".join(notifications.settings.recipients)
    return {
        "success": True,
        "message": f"Testnachricht an {recipients} versendet.",
    }
