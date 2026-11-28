"""Konfigurierbare Rollen: Verwaltung, Wirkung und Schutzregeln."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from open_bos_stream.auth.permissions import (
    MANAGE,
    MODULES,
    OPERATE,
    TEMPLATES,
    VIEW,
    allowed_orgs,
    capture_orgs,
    has_server,
)
from open_bos_stream.auth.service import AuthService
from open_bos_stream.db.database import Database, MIGRATIONS
from open_bos_stream.org.service import OrgError
from tests.test_organizations import PASSWORD, build


@pytest.fixture
def auth(tmp_path) -> AuthService:
    return AuthService(
        str(tmp_path / "users.yaml"), str(tmp_path / "auth.secret"), database=Database(None)
    )


def session(auth: AuthService, name: str) -> dict:
    return auth.authenticate(name, PASSWORD)


def test_migration_matches_the_templates_in_code(auth: AuthService) -> None:
    stored = {role["key"]: role for role in auth.ready().roles()}

    assert set(stored) == set(TEMPLATES)
    for key, template in TEMPLATES.items():
        for field in ("name", "organization_kind", "permissions"):
            assert stored[key][field] == template[field], (key, field)
        assert stored[key]["builtin"]


def test_custom_role_grants_exactly_its_rights_downwards(auth: AuthService) -> None:
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(
        name="Dokumentation", permissions={"incidents": MANAGE, "media": VIEW, "live": 0},
    )
    auth.create_user("doku", PASSWORD, role["key"], organization_id=ids["sg"])
    user = session(auth, "doku")

    assert allowed_orgs(user, "incidents", MANAGE) == {ids["sg"], ids["a"]}
    assert allowed_orgs(user, "media", VIEW) == {ids["sg"], ids["a"]}
    assert allowed_orgs(user, "media", OPERATE) == set()
    assert allowed_orgs(user, "live", VIEW) == set()
    assert capture_orgs(user) == set() and not has_server(user)
    assert user["role"] == "admin"  # grobe Einordnung: irgendwo „Verwalten“


def test_server_right_only_counts_in_the_top_organisation(auth: AuthService) -> None:
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(name="Technik", permissions={"server": 1})
    auth.create_user("unten", PASSWORD, role["key"], organization_id=ids["b"])
    auth.create_user("oben", PASSWORD, role["key"], organization_id=min(org.root_ids()))

    assert not has_server(session(auth, "unten"))
    assert has_server(session(auth, "oben"))


def test_role_changes_apply_to_open_sessions(auth: AuthService) -> None:
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(name="Archiv", permissions={"media": VIEW})
    auth.create_user("archiv", PASSWORD, role["key"], organization_id=ids["b"])
    token = auth.create_token(session(auth, "archiv"))
    media = auth.create_media_token(session(auth, "archiv"))
    assert allowed_orgs(auth.verify_token(token), "live", VIEW) == set()

    org.update_role(role["key"], permissions={"media": VIEW, "live": VIEW})

    assert allowed_orgs(auth.verify_token(token), "live", VIEW) == {ids["b"]}
    assert allowed_orgs(auth.verify_token(media, purpose="media"), "live", VIEW) == {ids["b"]}


def test_role_rules(auth: AuthService) -> None:
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(name="Fahrer", permissions={"incidents": VIEW})

    for values in (
        {"name": "fahrer", "permissions": {}},          # Name vergeben
        {"name": "Superadmin", "permissions": {}},      # fest
        {"name": "Neu", "permissions": {"x": 1}},       # unbekanntes Modul
        {"name": "Neu", "permissions": {"live": 3}},    # Stufe gibt es nicht
    ):
        with pytest.raises(OrgError):
            org.create_role(**values)
    with pytest.raises(OrgError):
        org.delete_role("viewer")

    auth.create_user("fahrer", PASSWORD, role["key"], organization_id=ids["a"])
    with pytest.raises(OrgError):
        org.delete_role(role["key"])
    org.set_roles(org.user_by_username("fahrer")["id"], ids["a"], ["viewer"])
    org.delete_role(role["key"])
    assert org.role(role["key"]) is None


def test_role_kind_cannot_change_while_assigned_elsewhere(auth: AuthService) -> None:
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(name="Zug", permissions={"incidents": VIEW})
    auth.create_user("zug", PASSWORD, role["key"], organization_id=ids["sg"])
    with pytest.raises(OrgError):
        org.update_role(role["key"], organization_kind="ortsfeuerwehr")


# ----------------------------------------------------------------------
# Schutzregeln der Konten (über HTTP)
# ----------------------------------------------------------------------


@pytest.fixture
def http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from open_bos_stream.core import container
    from open_bos_stream.main import app

    real = AuthService(
        str(tmp_path / "users.yaml"), str(tmp_path / "auth.secret"),
        database=Database(tmp_path / "open-bos.db"),
    )
    ids = build(real)
    org = real.ready()
    # Verwaltet nur Benutzer, ohne selbst Fachrechte zu haben.
    clerk = org.create_role(name="Kontenpflege", permissions={"users": MANAGE})
    ids["clerk"] = clerk["key"]
    real.create_user("pflege", PASSWORD, clerk["key"], organization_id=ids["b"])
    ids["pflege_ziel"] = real.create_user("ohne-rechte", PASSWORD, clerk["key"], organization_id=ids["b"])["user_id"]
    ids["team"] = org.user_by_username("b-team")["id"]
    real.create_user("b-admin", PASSWORD, "admin", organization_id=ids["b"])

    auth = container.auth_service
    for name in ("org", "_ready", "users_file", "secret_file", "revoked_file", "_secret_cache", "_incidents"):
        monkeypatch.setattr(auth, name, getattr(real, name))

    def client(username: str) -> TestClient:
        browser = TestClient(app)
        browser.cookies.set(auth.COOKIE_NAME, auth.create_token(auth.authenticate(username, PASSWORD)))
        return browser

    return client, ids, auth


def test_nobody_grants_more_than_they_have(http) -> None:
    client, ids, _auth = http
    clerk = client("pflege")
    membership = f"/api/org/users/{ids['pflege_ziel']}/memberships/{ids['b']}"
    new = {"password": PASSWORD, "first_name": "N", "last_name": "N", "organization_id": ids["b"]}

    assert clerk.put(membership, json={"roles": [ids["clerk"], "operator"]}).status_code == 403
    assert clerk.post("/api/org/users", json=new | {"username": "neu1", "role": "viewer"}).status_code == 403
    assert clerk.post("/api/org/users", json=new | {"username": "neu2", "role": ids["clerk"]}).status_code == 200
    listed = clerk.get("/api/org/organizations").json()["organizations"]
    own = next(item for item in listed if item["id"] == ids["b"])
    assert own["grantable_roles"] == [ids["clerk"]]


def test_accounts_with_more_rights_are_protected(http) -> None:
    client, ids, auth = http
    clerk = client("pflege")
    team = f"/api/org/users/{ids['team']}"

    assert clerk.patch(team, json={"password": "ein-neues-passwort"}).status_code == 403
    assert clerk.delete(team).status_code == 403
    assert clerk.delete(f"{team}/memberships/{ids['b']}").status_code == 403
    listed = clerk.get("/api/org/users").json()["users"]
    entry = next(item for item in listed if item["id"] == ids["team"])
    assert not entry["manageable"] and "Rechte" in entry["manage_hint"]
    assert auth.authenticate("b-team", PASSWORD)
    # Der Wehr-Admin hat alle Rechte des Drohnenteams und darf.
    assert client("b-admin").patch(team, json={"nickname": "x"}).status_code == 200


def test_only_superadmins_manage_roles(http) -> None:
    client, ids, _auth = http
    assert client("b-admin").get("/api/org/roles").status_code == 403
    boss = client("betreiber")
    data = boss.get("/api/org/roles").json()
    assert [item["key"] for item in data["modules"]] == list(MODULES)
    created = boss.post("/api/org/roles", json={"name": "Gerätewart", "permissions": {"drones": 3}})
    assert created.status_code == 200
    key = created.json()["role"]["key"]
    assert len(key) <= 16
    assert boss.patch(f"/api/org/roles/{key}", json={"permissions": {"drones": 2}}).status_code == 200
    assert boss.delete(f"/api/org/roles/{key}").status_code == 200
    assert boss.delete("/api/org/roles/admin").status_code == 409


def test_session_sent_to_the_browser_hides_internal_rights(http) -> None:
    client, _ids, _auth = http
    user = client("b-team").get("/auth/status").json()["user"]
    assert user["username"] == "b-team" and "rights" not in user


def test_downgrade_turns_custom_roles_into_viewers(tmp_path) -> None:
    from alembic import command
    from alembic.config import Config

    auth = AuthService(
        str(tmp_path / "users.yaml"), str(tmp_path / "auth.secret"),
        database=Database(tmp_path / "open-bos.db"),
    )
    ids = build(auth)
    org = auth.ready()
    role = org.create_role(name="Eigene", permissions={"incidents": VIEW})
    user = org.user_by_username("b-team")
    org.set_roles(user["id"], ids["b"], [role["key"]])
    org.set_roles(user["id"], ids["a"], [role["key"], "operator"])

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    with org.db.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0010_dji_live")
    with org.db.engine.connect() as connection:
        rows = connection.execute(
            text("SELECT organization_id, role FROM memberships WHERE user_id = :id"),
            {"id": user["id"]},
        ).all()

    assert sorted(rows) == sorted([(ids["b"], "viewer"), (ids["a"], "operator")])
