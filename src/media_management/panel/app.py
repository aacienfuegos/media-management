import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from media_management import uploads
from media_management.db import get_state, init_main, init_public, now_iso, set_state
from media_management.health import health_detail
from media_management.logs import audit
from media_management.panel import (
    admin_routes, catalog_routes, links_routes, requests_routes, trash_routes, upload_routes, x9_routes)
from media_management.panel.deps import (
    CsrfUser, MainDb, PublicDb, User, client_ip, identity, render, roots_of, settings_of)
from media_management.roots import load_roots, media_problem
from media_management.settings import Settings, get_settings, require_key
from media_management.web import add_security_headers


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    require_key(settings.csrf_key, "MM_CSRF_KEY")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        await init_main(settings)
        await init_public(settings)
        # La limpieza de subidas abandonadas vive aquí y no en el worker porque el
        # worker monta la biblioteca en solo lectura. La primera pasada, antes de servir:
        # así, al parar, la tarea siempre está en su espera y no a medias con la BD.
        await uploads.purge_once(settings, app.state.roots)
        purge = asyncio.create_task(uploads.purge_loop(settings, app.state.roots))
        yield
        purge.cancel()
        with suppress(asyncio.CancelledError):
            await purge

    app = FastAPI(title="media-management panel", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.roots = load_roots(settings)
    # same-origin y no no-referrer: con no-referrer el navegador manda `Origin: null` en
    # los POST de formulario y la comprobación de origen del CSRF no puede funcionar.
    add_security_headers(app, referrer_policy="same-origin")
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    @app.exception_handler(StarletteHTTPException)
    async def not_found_page(request: Request, exc: StarletteHTTPException) -> Response:
        """Un 404 con la barra del panel en vez de JSON, solo para quien ya pasa la
        identidad: a los demás no se les enseña nada del panel."""
        if exc.status_code == 404 and request.method == "GET":
            try:
                user = identity(request)
            except HTTPException:
                pass
            else:
                return render(request, user, "error.html", status_code=404, code=404)
        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def error_page(request: Request, exc: Exception) -> Response:
        try:
            user = identity(request)
        except HTTPException:
            return Response("Error interno", status_code=500, media_type="text/plain")
        return render(request, user, "error.html", status_code=500, code=500)

    @app.get("/healthz")
    async def healthz(request: Request, conn: MainDb) -> JSONResponse:
        ok, detail = await health_detail(settings_of(request), roots_of(request), conn)
        return JSONResponse({"ok": ok, **detail}, status_code=200 if ok else 503)

    @app.get("/")
    async def home(request: Request, user: User, conn: MainDb, pconn: PublicDb) -> Response:
        roots = roots_of(request)
        counts = {name: {"files": 0, "bytes": 0} for name in roots}
        async with conn.execute(
                "SELECT root, COUNT(*), COALESCE(SUM(size_bytes), 0) FROM files "
                "WHERE present = 1 GROUP BY root") as cur:
            for root, n, total in await cur.fetchall():
                if root in counts:
                    counts[root] = {"files": n, "bytes": total}
        now = now_iso()
        async with conn.execute(
                "SELECT COUNT(*) FROM links WHERE revoked_at IS NULL AND expires_at > ?", (now,)) as cur:
            row = await cur.fetchone()
        active_links = row[0] if row else 0
        async with pconn.execute(
                "SELECT COUNT(*) FROM access_requests WHERE status = 'pending'") as cur:
            row = await cur.fetchone()
        pending = row[0] if row else 0
        ok, health = await health_detail(settings_of(request), roots, conn)
        scan = await get_state(conn, "last_scan")
        manifest = await get_state(conn, "manifest_status")
        comparison = await get_state(conn, "manifest_comparison")
        inbox = await uploads.inbox_listing(settings_of(request))
        return render(request, user, "home.html",
                      inbox_waiting=len(inbox["waiting"]), counts=counts, active_links=active_links, pending=pending,
                      health_ok=ok, health=health,
                      media_problem=media_problem(settings_of(request), roots),
                      scan=json.loads(scan) if scan else None,
                      manifest=json.loads(manifest) if manifest else None,
                      comparison=json.loads(comparison) if comparison else None)

    @app.post("/scan")
    async def request_scan(request: Request, user: CsrfUser, conn: MainDb) -> Response:
        await set_state(conn, "scan_requested", now_iso())
        await audit(conn, user, "scan_requested", "ok", ip=client_ip(request))
        await conn.commit()
        return RedirectResponse("/?hecho=scan", status_code=303)

    app.include_router(catalog_routes.router)
    app.include_router(admin_routes.router)
    app.include_router(links_routes.router)
    app.include_router(requests_routes.router)
    app.include_router(trash_routes.router)
    app.include_router(upload_routes.router)
    if settings.x9_check:
        app.include_router(x9_routes.router)
    return app
