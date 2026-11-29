"""Einmal-Links, mit denen ein Konto sein Passwort selbst setzt.

In der Datenbank steht nur der Hash des Tokens. Je Konto gilt höchstens ein
Link; er verfällt nach der Frist, nach dem Einlösen und sobald sich Passwort
oder E-Mail-Adresse des Kontos ändern.
"""

from __future__ import annotations

import hashlib
import secrets
import time

from sqlalchemy import delete, insert, select

from open_bos_stream.db.schema import password_links

INVITE = "invite"
RESET = "reset"
LIFETIME_SECONDS = {INVITE: 7 * 24 * 60 * 60, RESET: 60 * 60}
LIFETIME_LABELS = {INVITE: "7 Tage", RESET: "eine Stunde"}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _stamp(account: dict) -> str:
    return _hash(f"{account['password_hash']}\n{account['email'].strip().casefold()}")


class PasswordLinks:
    def __init__(self, auth, clock=time.time) -> None:
        self._auth = auth
        self._clock = clock

    def issue(self, account: dict, purpose: str) -> str:
        """Neues Token; ein früherer Link des Kontos wird ungültig."""

        token = secrets.token_urlsafe(32)
        org = self._auth.ready()
        with org.db.engine.begin() as connection:
            connection.execute(
                delete(password_links).where(password_links.c.user_id == account["id"])
            )
            connection.execute(insert(password_links).values(
                user_id=account["id"],
                token_hash=_hash(token),
                purpose=purpose,
                stamp=_stamp(account),
                expires_at=int(self._clock()) + LIFETIME_SECONDS[purpose],
            ))
        return token

    def resolve(self, token: str) -> tuple[dict, str] | None:
        """Konto und Zweck, solange der Link gilt."""

        org = self._auth.ready()
        with org.db.engine.connect() as connection:
            row = connection.execute(
                select(password_links).where(password_links.c.token_hash == _hash(token))
            ).first()
        if row is None or row.expires_at < self._clock():
            return None
        account = org.user_by_id(row.user_id)
        if account is None or not account["active"] or row.stamp != _stamp(account):
            return None
        return account, row.purpose

    def consume(self, token: str) -> bool:
        """Link entwerten; bei gleichzeitigen Anfragen gewinnt genau eine."""

        org = self._auth.ready()
        with org.db.engine.begin() as connection:
            result = connection.execute(
                delete(password_links).where(password_links.c.token_hash == _hash(token))
            )
        return result.rowcount == 1
