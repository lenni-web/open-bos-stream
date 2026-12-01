from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from open_bos_stream.api.deps import org_service
from open_bos_stream.version import VERSION
from open_bos_stream.auth.permissions import (
    MANAGE,
    MODULES,
    OPERATE,
    VIEW,
    anywhere,
    capture_orgs,
    has_server,
    is_superadmin,
    public_user,
)
from open_bos_stream.core.container import account_mail_service, auth_service
from open_bos_stream.core.installation import installation_profile
from open_bos_stream.core.paths import STATIC_DIR, TEMPLATES_DIR
from open_bos_stream.auth.roles import PUBLIC, VIEWER

router = APIRouter(tags=["Web"])

templates = Jinja2Templates(directory=TEMPLATES_DIR)


def permissions(user: dict) -> dict:
    """Was die Oberfläche einblendet (die Schnittstellen prüfen selbst).

    Je Modul die höchste Stufe, die irgendwo gilt.
    """

    levels = {
        module: next(
            (level for level in (MANAGE, OPERATE, VIEW) if anywhere(user, module, level)), 0
        )
        for module in MODULES
    }
    return {
        **levels,
        "capture": capture_orgs(user) != set(),
        "server_admin": has_server(user),
        "superadmin": is_superadmin(user),
    }


def role_entries(user: dict) -> list[dict]:
    """Rollen für das Benutzermenü, je Eintrag eine Organisation."""

    if user.get("role") == "superadmin":
        return [{
            "organization": "Ganzer Server",
            "roles": [{"role": "superadmin", "label": "Superadmin"}],
        }]
    if "user_id" not in user:
        role = user.get("role", "")
        label = {"viewer": "Zuschauer", "admin": "Admin"}.get(role)
        return [{"organization": "", "roles": [{"role": role, "label": label}]}] if label else []
    org = org_service()
    names = {
        item["id"]: item["short_name"] or item["name"]
        for item in org.organizations()
    }
    labels = org.role_names()
    entries: dict[int, dict] = {}
    memberships = user.get("simulated_memberships")
    if memberships is None:
        memberships = org.memberships(user["user_id"])
    for item in memberships:
        entry = entries.setdefault(item["organization_id"], {
            "organization": names.get(item["organization_id"], "?"),
            "roles": [],
        })
        entry["roles"].append({
            "role": item["role"],
            "label": labels.get(item["role"], item["role"]),
        })
    return list(entries.values())


@router.get("/", response_class=HTMLResponse, dependencies=[VIEWER])
async def dashboard(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "request": request,
            "host": request.url.hostname,
            "version": VERSION,
            "user": request.state.user,
            "client_user": public_user(request.state.user),
            "can": permissions(request.state.user),
            "role_entries": role_entries(request.state.user),
            "installation_profile": installation_profile(),
            # Für direkte MediaMTX-Abrufe ohne Caddy (WHEP/HLS).
            "media_token": auth_service.create_media_token(
                request.state.user
            ),
        },
    )


@router.get("/login", response_class=HTMLResponse, dependencies=[PUBLIC])
async def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request,
            "version": VERSION,
            "account_mails": account_mail_service.available,
        },
    )


@router.get("/passwort", response_class=HTMLResponse, dependencies=[PUBLIC])
async def password_page(request: Request):
    """Passwort anfordern bzw. über den Link aus der E-Mail setzen."""

    return templates.TemplateResponse(
        request=request,
        name="password.html",
        context={
            "request": request,
            "version": VERSION,
            "account_mails": account_mail_service.available,
        },
    )


@router.get("/display/stream", response_class=HTMLResponse, dependencies=[PUBLIC])
async def display_stream(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="display_stream.html",
        context={
            "request": request,
            "version": VERSION,
        },
    )


@router.get("/sw.js", include_in_schema=False, dependencies=[PUBLIC])
async def service_worker():
    """Service Worker im Wurzelpfad, damit er für die ganze App gilt."""

    return FileResponse(
        STATIC_DIR / "js" / "service-worker.js",
        media_type="text/javascript",
        headers={
            # Updates sofort übernehmen, nie aus einem Zwischenspeicher.
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
        },
    )
