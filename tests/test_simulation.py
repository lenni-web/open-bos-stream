"""Superadmins simulieren Konten und Rollen, aber nur lesend."""

from __future__ import annotations

import time

from open_bos_stream.auth import simulation
from tests.test_permissions import template, world  # noqa: F401 (Fixtures)


def _start(browser, **payload):
    return browser.post("/auth/simulation", json=payload)


def _user_id(world, username: str) -> int:  # noqa: F811
    return world.auth.ready().user_by_username(username)["id"]


def test_simulated_account_sees_like_the_account(world) -> None:  # noqa: F811
    browser = world.client("super")
    expected = world.client("zuschauer").get("/api/incidents").json()
    assert _start(browser, user_id=_user_id(world, "b-zuschauer")).status_code == 200

    status = browser.get("/auth/status").json()["user"]
    assert status["username"] == "b-zuschauer"
    assert "simulated_memberships" not in status
    assert browser.get("/api/incidents").json() == expected
    assert browser.get("/api/org/users").status_code == 403
    assert 'id="simulation-banner"' in browser.get("/").text


def test_simulated_role_without_account(world) -> None:  # noqa: F811
    browser = world.client("super")
    organization = world.auth.ready().memberships(_user_id(world, "b-team"))[0]["organization_id"]
    assert _start(browser, role="operator", organization_id=organization).status_code == 200

    page = browser.get("/")
    assert page.status_code == 200
    assert "Simulation: " in page.text
    # Ohne dieses Skript lässt sich die Simulation nicht beenden.
    assert "/static/js/simulation.js" in page.text
    assert browser.get("/api/incidents").status_code == 200
    assert browser.get("/api/org/users").status_code == 403

    token = browser.get("/auth/media-token").json()["token"]
    assert world.auth.verify_token(token, purpose="media")["simulation"]
    assert world.auth.verify_token(token) is None


def test_writes_are_blocked_until_stopped(world) -> None:  # noqa: F811
    browser = world.client("super")
    _start(browser, user_id=_user_id(world, "b-admin"))

    blocked = browser.post("/api/incidents", json={})
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == simulation.BLOCKED_MESSAGE
    assert browser.patch("/api/org/me", json={}).status_code == 403

    assert browser.delete("/auth/simulation").status_code == 200
    assert browser.get("/auth/status").json()["user"]["username"] == "betreiber"
    actions = [item["action"] for item in world.auth.ready().audit_entries()]
    assert actions[:2] == ["simulation.stop", "simulation.start"]


def test_expired_simulation_does_not_write_as_superadmin(world, monkeypatch) -> None:  # noqa: F811
    browser = world.client("super")
    _start(browser, user_id=_user_id(world, "b-team"))
    later = time.time() + simulation.SECONDS + 5
    monkeypatch.setattr(simulation.time, "time", lambda: later)

    ended = browser.post("/api/incidents", json={})
    assert ended.status_code == 409
    assert browser.get("/auth/status").json()["user"]["username"] == "betreiber"


def test_only_superadmins_and_never_as_superadmin(world) -> None:  # noqa: F811
    target = _user_id(world, "b-zuschauer")
    assert _start(world.client("kreis"), user_id=target).status_code == 403
    browser = world.client("super")
    assert _start(browser, user_id=_user_id(world, "betreiber")).status_code == 422

    # Das Cookie wirkt nicht in der Sitzung eines anderen Kontos.
    _start(browser, user_id=target)
    other = world.client("team")
    other.cookies.set(simulation.COOKIE_NAME, browser.cookies[simulation.COOKIE_NAME])
    assert other.get("/auth/status").json()["user"]["username"] == "b-team"
