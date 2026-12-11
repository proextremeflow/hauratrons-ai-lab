"""FastAPI application: API routes, static web client, security headers."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__
from ..config import get_settings
from ..db import init_db, session_scope
from ..workflow.pipeline import seed
from . import routes_auth, routes_core, routes_github, routes_passkeys, routes_users
from .deps import authorize

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
MAX_BODY = 1_000_000


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with session_scope() as db:
        seed(db)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Hauratrons AI Lab", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    if settings.trusted_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)

    @app.middleware("http")
    async def harden(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY:
            return JSONResponse({"detail": "Request body too large."}, status_code=413)
        response: Response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if settings.cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = []
        for e in exc.errors()[:6]:
            field = ".".join(str(x) for x in e.get("loc", [])[1:]) or "request"
            problems.append(f"{field}: {e.get('msg')}")
        return JSONResponse({"detail": "Check these fields - " + "; ".join(problems)}, status_code=422)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    # Every API router goes through the RBAC policy (hal/security/rbac.py): deny by default,
    # role check, MFA, step-up for sensitive actions. Never include a router without it.
    guarded = [Depends(authorize)]
    for module in (routes_auth, routes_passkeys, routes_users, routes_core, routes_github):
        app.include_router(module.router, dependencies=guarded)

    web = settings.web_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def static(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        target = (web / path).resolve() if path else web / "index.html"
        if web not in target.parents and target != web / "index.html":
            raise HTTPException(404, "Not found.")
        if not target.is_file():
            target = web / "index.html"
        fresh = target.name in {"index.html", "sw.js", "manifest.json"}
        headers = {"Cache-Control": "no-cache"} if fresh else {"Cache-Control": "public, max-age=3600"}
        return FileResponse(target, headers=headers)

    return app


app = create_app()
