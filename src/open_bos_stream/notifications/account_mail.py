"""E-Mails an einzelne Konten: Einladung, Passwort vergessen, Änderungshinweis.

Genutzt werden die SMTP-Einstellungen der Benachrichtigungen. Links zeigen
immer auf die eingerichtete öffentliche Adresse, nie auf den Host-Header der
Anfrage – sonst ließen sich Links in fremde Mails auf eigene Server lenken.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from datetime import datetime

from open_bos_stream.auth.password_links import (
    INVITE,
    LIFETIME_LABELS,
    RESET,
    PasswordLinks,
)
from open_bos_stream.core.installation import server_access_settings
from open_bos_stream.core.models import EMAIL_ADDRESS_PATTERN
from open_bos_stream.notifications.mailer import MailDeliveryError, send_mail

logger = logging.getLogger(__name__)

QUEUE_LIMIT = 100


def public_base_url() -> str:
    """Öffentliche HTTPS-Adresse des Servers, sonst leer."""

    settings = server_access_settings()
    domain = settings.get("public_domain") or ""
    if domain and settings.get("https_enabled") == "yes":
        return f"https://{domain}"
    return ""


class RequestLimit:
    """Höchstens ``limit`` Anforderungen je Schlüssel im Zeitfenster."""

    def __init__(self, limit: int, window_seconds: int, clock=time.monotonic) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._seen: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            for other, times in tuple(self._seen.items()):
                while times and times[0] <= now - self.window_seconds:
                    times.popleft()
                if not times:
                    del self._seen[other]
            times = self._seen.setdefault(key, deque())
            if len(times) >= self.limit:
                return False
            times.append(now)
            return True


class AccountMailService:
    def __init__(
        self,
        auth,
        notifications,
        *,
        sender=send_mail,
        event_log=None,
        base_url=public_base_url,
    ) -> None:
        self._auth = auth
        self._notifications = notifications
        self._send = sender
        self._events = event_log
        self._base_url = base_url
        self.links = PasswordLinks(auth)
        # Schutz vor Mailfluten über „Passwort vergessen“.
        self.account_limit = RequestLimit(3, 60 * 60)
        self.client_limit = RequestLimit(10, 15 * 60)
        self._queue: queue.Queue = queue.Queue(maxsize=QUEUE_LIMIT)
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        settings = self._notifications.settings
        return bool(
            settings.account_mails
            and settings.smtp_host
            and settings.sender
            and self._base_url()
        )

    @property
    def base_url(self) -> str:
        return self._base_url()

    # ------------------------------------------------------------------
    # Auslöser
    # ------------------------------------------------------------------

    def send_link(self, user_id: int, purpose: str) -> None:
        """Einladung oder Reset sofort senden; Fehler gehen an den Aufrufer."""

        if not self.available:
            raise MailDeliveryError("Konto-E-Mails sind nicht eingerichtet.")
        account = self._auth.ready().user_by_id(user_id)
        if account is None or not account["active"]:
            raise MailDeliveryError("Das Konto ist gesperrt oder nicht vorhanden.")
        address = account["email"].strip()
        if not EMAIL_ADDRESS_PATTERN.match(address):
            raise MailDeliveryError("Für das Konto ist keine gültige E-Mail-Adresse hinterlegt.")
        token = self.links.issue(account, purpose)
        # Das Token steht hinter "#": Es erreicht weder Serverprotokolle noch
        # Referrer-Angaben.
        link = f"{self._base_url()}/passwort#token={token}"
        if purpose == INVITE:
            subject = "Dein Zugang zu Open BOS Drohnen"
            lines = [
                "für dich wurde ein Konto bei Open BOS Drohnen angelegt.",
                f"Benutzername: {account['username']}",
                "",
                "Über diesen Link legst du dein Passwort fest:",
            ]
        else:
            subject = "Passwort für Open BOS Drohnen neu setzen"
            lines = [
                "für dein Konto wurde ein Link zum Setzen eines neuen Passworts angefordert.",
                f"Benutzername: {account['username']}",
                "",
                "Über diesen Link legst du ein neues Passwort fest:",
            ]
        lines += [
            link,
            "",
            f"Der Link gilt {LIFETIME_LABELS[purpose]} und nur einmal.",
        ]
        if purpose == RESET:
            lines.append(
                "Hast du das nicht angefordert, kannst du diese Nachricht "
                "ignorieren. Dein Passwort bleibt unverändert."
            )
        self._deliver(account, address, subject, lines, "Einladung" if purpose == INVITE else "Passwort-Link")

    def request_reset(self, identifier: str) -> None:
        """„Passwort vergessen“: alles im Hintergrund.

        So verraten weder Antwort noch Antwortzeit, ob es das Konto gibt.
        """

        self._enqueue(lambda: self._reset(identifier))

    def password_changed(self, user_id: int) -> None:
        self._enqueue(lambda: self._notify(
            user_id,
            "Dein Passwort wurde geändert",
            "das Passwort deines Kontos bei Open BOS Drohnen wurde geändert.",
        ))

    def email_changed(self, user_id: int, previous: str) -> None:
        """Hinweis an die bisherige Adresse."""

        self._enqueue(lambda: self._notify(
            user_id,
            "Deine E-Mail-Adresse wurde geändert",
            "die E-Mail-Adresse deines Kontos bei Open BOS Drohnen wurde geändert. "
            "Diese Nachricht geht an die bisherige Adresse.",
            address=previous,
        ))

    # ------------------------------------------------------------------

    def _reset(self, identifier: str) -> None:
        account = self._auth._login_account(identifier)
        if account is None or not account["active"] or not account["email"].strip():
            return
        if not self.account_limit.allow(str(account["id"])):
            return
        self.send_link(account["id"], RESET)

    def _notify(self, user_id: int, subject: str, text: str, *, address: str = "") -> None:
        account = self._auth.ready().user_by_id(user_id)
        if account is None:
            return
        address = (address or account["email"]).strip()
        if not EMAIL_ADDRESS_PATTERN.match(address):
            return
        lines = [
            text,
            f"Benutzername: {account['username']}",
            f"Zeitpunkt: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
            "",
            "Warst du das nicht, wende dich bitte sofort an den Admin deiner "
            f"Wehr. Anmeldung: {self._base_url()}/login",
        ]
        self._deliver(account, address, subject, lines, subject)

    def _deliver(self, account: dict, address: str, subject: str, lines: list[str], label: str) -> None:
        name = account.get("first_name") or account["username"]
        body = "\n".join([
            f"Hallo {name},",
            "",
            *lines,
            "",
            "Diese Nachricht wurde automatisch von Open BOS Drohnen versendet.",
        ])
        try:
            self._send(
                self._notifications.settings,
                self._notifications.password(),
                subject,
                body,
                recipients=[address],
            )
        except MailDeliveryError as exc:
            self._record("error", f"✉ {label} an Konto {account['username']} nicht versendet: {exc}")
            raise
        self._record("info", f"✉ {label} an Konto {account['username']} versendet")

    def _record(self, level: str, text: str) -> None:
        if self._events is not None:
            self._events.record(level, text)

    def _enqueue(self, job) -> None:
        if not self.available:
            return
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            logger.warning("Konto-E-Mail verworfen, Warteschlange voll.")
            return
        with self._lock:
            if not (self._worker and self._worker.is_alive()):
                self._worker = threading.Thread(
                    target=self._run, name="open-bos-account-mail", daemon=True,
                )
                self._worker.start()

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            try:
                job()
            except MailDeliveryError as exc:
                logger.warning("Konto-E-Mail nicht versendet: %s", exc)
            except Exception:
                logger.exception("Konto-E-Mail fehlgeschlagen.")
            finally:
                self._queue.task_done()

    def wait_idle(self) -> None:
        """Für Tests: warten, bis alle Aufträge abgearbeitet sind."""

        self._queue.join()
