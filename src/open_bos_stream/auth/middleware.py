from typing import Callable

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from open_bos_stream.auth import simulation
from open_bos_stream.auth.permissions import is_guest
from open_bos_stream.auth.service import AuthService
from open_bos_stream.display.ticket import TICKET_PARAMETER, ticket_valid


PUBLIC_PREFIXES = (
    "/static/",
    "/sw.js",
    "/auth/status",
    "/auth/setup",
    "/auth/login",
    "/auth/logout",
    "/auth/password/",
    "/login",
    "/display/stream",
    "/internal/mediamtx/auth",
    "/g/",
    # Karte und Lagebild für DJI Pilot 2: eigener Token (x-auth-token).
    "/map/api/",
    "/manage/api/",
)


def secure_cookies(request: Request) -> bool:
    """Cookies nur über HTTPS mit dem Secure-Attribut ausliefern.

    Hinter Caddy liefert uvicorn das Schema aus X-Forwarded-Proto.
    """

    return request.url.scheme == "https"


class AuthMiddleware(BaseHTTPMiddleware):
    """Setzt ``request.state.user`` aus dem Sitzungs-Cookie.

    ``provider`` liefert den Anmeldedienst bei jeder Anfrage (die App wird
    angelegt, bevor der Container gebaut ist); Tests übergeben ``service``.
    """

    def __init__(
        self,
        app,
        service: AuthService | None = None,
        provider: Callable[[], AuthService] | None = None,
    ) -> None:
        super().__init__(app)
        if (service is None) == (provider is None):
            raise ValueError("Entweder service oder provider angeben.")
        self._service = service
        self._provider = provider

    @property
    def service(self) -> AuthService:
        return self._service if self._service is not None else self._provider()

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        user = self.service.verify_token(
            request.cookies.get(self.service.COOKIE_NAME)
        )
        request.state.user = user

        token = request.cookies.get(simulation.COOKIE_NAME)
        if not token:
            return await self._handle(request, call_next, request.state.user)

        simulated = simulation.resolve(self.service, user, token)
        allowed = simulation.write_allowed(request.method, path)
        if simulated is None:
            # Abgelaufen oder ungültig: nichts mehr ändern, ohne es zu sagen.
            response = (
                await self._handle(request, call_next, user)
                if allowed
                else JSONResponse({"detail": simulation.ENDED_MESSAGE}, status_code=409)
            )
            response.delete_cookie(simulation.COOKIE_NAME, path="/")
            return response
        if not allowed:
            return JSONResponse({"detail": simulation.BLOCKED_MESSAGE}, status_code=403)
        request.state.real_user = user
        request.state.user = simulated
        return await self._handle(request, call_next, simulated)

    async def _handle(self, request: Request, call_next, user: dict | None):
        path = request.url.path
        local_kiosk = (
            path == "/"
            and request.query_params.get("display") == "1"
            and request.client is not None
            and request.client.host in {"127.0.0.1", "::1"}
            and ticket_valid(request.query_params.get(TICKET_PARAMETER))
        )
        if local_kiosk:
            request.state.user = {
                "username": "Lokales Display",
                "role": "viewer",
            }
            response = await call_next(request)
            response.set_cookie(
                self.service.COOKIE_NAME,
                self.service.create_display_token(),
                max_age=self.service.SESSION_SECONDS,
                httponly=True,
                samesite="strict",
                secure=secure_cookies(request),
                path="/",
            )
            return response

        # "/dji": Anmeldeseite für Pilot 2, "/passwort": Passwort setzen
        # (beide exakt, kein Präfix).
        if path in ("/dji", "/passwort") or path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)

        if not self.service.configured:
            if path == "/" or "text/html" in request.headers.get("accept", ""):
                return RedirectResponse("/login?setup=1", status_code=303)
            return JSONResponse(
                {"detail": "Ersteinrichtung erforderlich."},
                status_code=401,
            )

        if not user:
            if path == "/" or "text/html" in request.headers.get("accept", ""):
                return RedirectResponse("/login", status_code=303)
            return JSONResponse(
                {"detail": "Anmeldung erforderlich."},
                status_code=401,
            )

        # Gäste haben nur die reduzierte Gastansicht.
        if is_guest(user) and path == "/":
            return RedirectResponse("/guest", status_code=303)

        # Die Rolle prüft jeder Endpunkt selbst (auth/roles.py).
        return await call_next(request)
