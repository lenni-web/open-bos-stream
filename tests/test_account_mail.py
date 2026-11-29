"""Einladung, „Passwort vergessen“ und Änderungshinweise per E-Mail."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from open_bos_stream.api import auth as auth_api, organizations as organizations_api
from open_bos_stream.auth.password_links import INVITE, RESET
from open_bos_stream.auth.rate_limit import LoginRateLimiter
from open_bos_stream.core import container
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.core.models import NotificationConfig
from open_bos_stream.main import app
from open_bos_stream.notifications import account_mail
from open_bos_stream.notifications.account_mail import AccountMailService
from open_bos_stream.notifications.mailer import MailDeliveryError, build_message
from tests.test_organizations import PASSWORD
from tests.test_permissions import _auth

NEW_PASSWORD = "ganz-neues-passwort"
ADDRESS = "mara@example.org"
BASE = "https://drohnen.example.org"


class Mails(list):
    fail = False

    def __call__(self, settings, password, subject, body, *, recipients):
        if self.fail:
            raise MailDeliveryError("SMTP-Server nicht erreichbar")
        self.append((recipients, subject, body))

    def token(self) -> str:
        return re.search(r"/passwort#token=([\w-]+)", self[-1][2]).group(1)


class Clock:
    now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path, monkeypatch):
    real = container.auth_service
    auth = _auth(tmp_path)
    auth.ready()
    for name in ("org", "_ready", "users_file", "secret_file", "revoked_file", "_secret_cache", "_incidents"):
        monkeypatch.setattr(real, name, getattr(auth, name))
    monkeypatch.setattr(real, "_revoked_cache", None, raising=False)

    mails = Mails()
    config = NotificationConfig(
        account_mails=True, smtp_host="smtp.example.org", sender="drohnen@example.org",
    )
    notifications = type("Settings", (), {"settings": config, "password": lambda self: ""})()
    service = AccountMailService(
        real, notifications, sender=mails, event_log=ServerEventLog(None),
        base_url=lambda: BASE,
    )
    clock = Clock()
    service.links._clock = clock
    for module in (auth_api, organizations_api):
        monkeypatch.setattr(module, "account_mail_service", service)
        monkeypatch.setattr(module, "login_rate_limiter", LoginRateLimiter())
    monkeypatch.setattr(organizations_api, "server_event_log", ServerEventLog(None))

    real.create_user("betreiber", PASSWORD, "superadmin", initial=True)
    user_id = real.create_user("mara", PASSWORD, "viewer", email=ADDRESS)["user_id"]

    def client(username: str | None = None) -> TestClient:
        browser = TestClient(app)
        if username:
            token = real.create_token(real.authenticate(username, PASSWORD))
            browser.cookies.set(real.COOKIE_NAME, token)
        return browser

    return type("World", (), {
        "auth": real, "mails": mails, "service": service, "config": config,
        "clock": clock, "client": staticmethod(client), "user_id": user_id,
    })()


def _forgot(world, identifier: str) -> dict:
    response = world.client().post("/auth/password/forgot", json={"username": identifier})
    assert response.status_code == 200, response.text
    world.service.wait_idle()
    return response.json()


def _set(world, token: str, password: str = NEW_PASSWORD):
    response = world.client().post("/auth/password/set", json={"token": token, "password": password})
    world.service.wait_idle()
    return response


def test_forgotten_password_link_works_once_and_notifies(world) -> None:
    _forgot(world, ADDRESS)
    assert world.mails[0][0] == [ADDRESS]
    assert f"{BASE}/passwort#token=" in world.mails[0][2]
    token = world.mails.token()

    checked = world.client().post("/auth/password/check", json={"token": token})
    assert checked.json() == {"username": "mara", "purpose": RESET}

    assert _set(world, token).status_code == 200
    assert world.auth.authenticate("mara", NEW_PASSWORD)
    assert not world.auth.authenticate("mara", PASSWORD)
    assert world.mails[-1][1] == "Dein Passwort wurde geändert"
    assert NEW_PASSWORD not in world.mails[-1][2]

    assert _set(world, token, "noch-ein-passwort").status_code == 410


def test_unknown_and_locked_accounts_get_the_same_answer_and_no_mail(world) -> None:
    known = _forgot(world, "mara")
    world.mails.clear()
    assert _forgot(world, "niemand") == known
    world.auth.ready().update_user(world.user_id, active=False)
    assert _forgot(world, "mara") == known
    assert not world.mails


def test_requests_per_account_are_limited(world) -> None:
    for _ in range(5):
        _forgot(world, "mara")
    assert len(world.mails) == 3


@pytest.mark.parametrize("change", ["expired", "password", "email", "locked", "newer"])
def test_link_becomes_invalid(world, change: str) -> None:
    _forgot(world, "mara")
    token = world.mails.token()
    org = world.auth.ready()
    if change == "expired":
        world.clock.now += 60 * 60 + 1
    elif change == "password":
        world.auth.set_password(world.user_id, "vom-admin-gesetzt")
    elif change == "email":
        org.update_user(world.user_id, email="neu@example.org")
    elif change == "locked":
        org.update_user(world.user_id, active=False)
    else:
        _forgot(world, "mara")
    assert _set(world, token).status_code == 410


def test_password_must_not_be_the_username_and_link_survives(world) -> None:
    world.auth.create_user("langername", PASSWORD, "viewer", email="lang@example.org")
    _forgot(world, "langername")
    token = world.mails.token()
    assert _set(world, token, "Langername").status_code == 422
    assert _set(world, token, "kurz").status_code == 422
    assert _set(world, token).status_code == 200


def _new_account(world, **extra):
    payload = {
        "username": "neu-konto", "first_name": "Neu", "last_name": "Konto",
        "email": "neu@example.org", "role": "viewer",
        "organization_id": world.auth.ready().default_organization_id(),
    } | extra
    return world.client("betreiber").post("/api/org/users", json=payload)


def test_invitation_lets_the_account_choose_its_password(world) -> None:
    response = _new_account(world, invite=True)
    assert response.status_code == 200, response.text
    assert response.json()["invited"] is True
    assert world.mails[-1][0] == ["neu@example.org"]
    world.clock.now += 6 * 24 * 60 * 60
    token = world.mails.token()
    checked = world.client().post("/auth/password/check", json={"token": token})
    assert checked.json()["purpose"] == INVITE
    assert _set(world, token).status_code == 200
    assert world.auth.authenticate("neu-konto", NEW_PASSWORD)


def test_failed_invitation_keeps_the_account_and_reports_it(world) -> None:
    world.mails.fail = True
    body = _new_account(world, invite=True).json()
    assert body["invited"] is False
    assert "nicht erreichbar" in body["mail_error"]
    assert world.auth.user("neu-konto")


def test_invitation_needs_address_and_enabled_mails(world) -> None:
    assert _new_account(world, invite=True, email="").status_code == 422
    assert _new_account(world).status_code == 422  # ohne Passwort und Einladung
    world.config.account_mails = False
    assert _new_account(world, invite=True).status_code == 409
    assert world.client().post("/auth/password/forgot", json={"username": "mara"}).status_code == 409
    assert world.auth.user("neu-konto") is None


def test_changing_the_own_address_needs_the_password(world) -> None:
    browser = world.client("mara")
    change = {"email": "neu@example.org"}
    assert browser.patch("/api/org/me", json=change).status_code == 403
    response = browser.patch("/api/org/me", json=change | {"current_password": PASSWORD})
    assert response.status_code == 200, response.text
    world.service.wait_idle()
    assert world.mails[-1][0] == [ADDRESS]
    # Andere Angaben bleiben ohne Passwort änderbar.
    assert browser.patch("/api/org/me", json=change | {"nickname": "M"}).status_code == 200


def test_changes_by_user_and_admin_are_announced(world) -> None:
    own = world.client("mara").patch(
        "/api/org/me", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert own.status_code == 200, own.text
    admin = world.client("betreiber").patch(
        f"/api/org/users/{world.user_id}", json={"password": "vom-admin-gesetzt"},
    )
    assert admin.status_code == 200, admin.text
    world.service.wait_idle()
    assert [mail[1] for mail in world.mails] == ["Dein Passwort wurde geändert"] * 2


def test_pages_and_links_use_the_configured_address(world, monkeypatch) -> None:
    page = world.client().get("/passwort", follow_redirects=False)
    assert page.status_code == 200
    assert "password.js" in page.text
    # Ein gefälschter Host-Header darf den Link nicht verändern.
    world.client().post(
        "/auth/password/forgot", json={"username": "mara"}, headers={"Host": "boese.example.com"},
    )
    world.service.wait_idle()
    assert "boese" not in world.mails[-1][2]

    for settings, expected in (
        ({"public_domain": "a.example.org", "https_enabled": "yes"}, "https://a.example.org"),
        ({"public_domain": "a.example.org", "https_enabled": "no"}, ""),
        ({"public_domain": "", "https_enabled": "yes"}, ""),
    ):
        monkeypatch.setattr(account_mail, "server_access_settings", lambda: settings)
        assert account_mail.public_base_url() == expected


def test_message_id_uses_the_sender_domain() -> None:
    config = NotificationConfig(sender="drohnen@example.org")
    message = build_message(config, "B", "T", ["a@example.org"])
    assert message["Message-ID"].endswith("@example.org>")
    assert message["To"] == "a@example.org"
