import datetime
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import aiosqlite
import jinja2
from fastapi import Depends, HTTPException, Request, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ValidationError

from media_management.db import connect, parse_iso
from media_management.roots import Root
from media_management.security import check_csrf, csrf_token
from media_management.settings import DISPLAY_TZ, Settings, ip_in

TEMPLATES = Jinja2Templates(env=jinja2.Environment(
    loader=jinja2.FileSystemLoader(Path(__file__).parent / "templates"), autoescape=True))
_TZ = ZoneInfo(DISPLAY_TZ)


def _local(value: str | None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    if not value:
        return "—"
    return parse_iso(value).astimezone(_TZ).strftime(fmt)


def _size(n: int | None) -> str:
    if n is None:
        return "—"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            number = f"{size:.0f}" if unit == "B" else f"{size:.1f}".replace(".", ",")
            return f"{number}\u00a0{unit}"
        size /= 1024
    return str(n)


def _duration(s: float | None) -> str:
    if s is None:
        return "—"
    total = int(round(s))
    return f"{total // 60}:{total % 60:02d}"


def _ago(value: str | None) -> str:
    if not value:
        return "nunca"
    delta = datetime.datetime.now(datetime.UTC) - parse_iso(value)
    secs = int(delta.total_seconds())
    if secs < 0:
        secs = -secs
        prefix = "dentro de "
    else:
        prefix = "hace "
    if secs < 90:
        return prefix + f"{secs} s"
    if secs < 5400:
        return prefix + f"{secs // 60} min"
    if secs < 172800:
        return prefix + f"{secs // 3600} h"
    return prefix + f"{secs // 86400} días"


TEMPLATES.env.filters["local"] = _local
TEMPLATES.env.filters["size"] = _size
TEMPLATES.env.filters["duration"] = _duration
TEMPLATES.env.filters["ago"] = _ago


def settings_of(request: Request) -> Settings:
    s: Settings = request.app.state.settings
    return s


def roots_of(request: Request) -> dict[str, Root]:
    r: dict[str, Root] = request.app.state.roots
    return r


def identity(request: Request) -> str:
    """Usuario que Authentik ha autenticado, leído de la cabecera que pone el outpost.

    Solo vale si la petición llega desde Traefik: cualquiera que alcance el puerto
    directamente puede inventarse la cabecera."""
    settings = settings_of(request)
    client = request.client.host if request.client else None
    if not ip_in(client, settings.trusted_proxies):
        raise HTTPException(403, "origen no permitido")
    user = request.headers.get("x-authentik-username", "")
    if not user or user not in settings.panel_allowed_users:
        raise HTTPException(403, f"el usuario de Authentik «{user}» no está en MM_PANEL_ALLOWED_USERS, "
                                 "que compara el username, no el nombre visible ni el correo")
    return user


User = Annotated[str, Depends(identity)]


def client_ip(request: Request) -> str | None:
    """IP del cliente para el registro. Solo se llega aquí desde Traefik (identity lo
    exige), que añade la IP con la que le conectaron al final de X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else None


async def main_db(request: Request) -> AsyncGenerator[aiosqlite.Connection]:
    async with connect(settings_of(request).main_db) as conn:
        yield conn


async def public_db(request: Request) -> AsyncGenerator[aiosqlite.Connection]:
    async with connect(settings_of(request).public_db) as conn:
        yield conn


MainDb = Annotated[aiosqlite.Connection, Depends(main_db)]
PublicDb = Annotated[aiosqlite.Connection, Depends(public_db)]


async def require_csrf(request: Request, user: User) -> str:
    """Toda petición que cambia estado lleva un token ligado al usuario y viene del
    propio panel: la cookie de sesión de Authentik viaja en cualquier petición al
    dominio, incluidas las que dispara otra web."""
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "petición de otro origen")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "petición de otro origen")
    form = await request.form()
    given = form.get("csrf")
    if not isinstance(given, str) or not check_csrf(settings_of(request).csrf_key, user, given):
        raise HTTPException(403, "token CSRF inválido")
    return user


CsrfUser = Annotated[str, Depends(require_csrf)]


async def require_csrf_header(request: Request, user: User) -> str:
    """CSRF de las peticiones `fetch` de la subida. No lee el cuerpo, que el handler
    lee después a su manera, y no da por bueno que falte nada: las tres cabeceras las
    pone el navegador en un `fetch` al mismo origen, y `X-CSRF-Token` obliga además a
    un preflight que otra web no pasa."""
    if request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403, "petición de otro origen")
    origin = request.headers.get("origin")
    if not origin or urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "petición de otro origen")
    given = request.headers.get("x-csrf-token", "")
    if not given or not check_csrf(settings_of(request).csrf_key, user, given):
        raise HTTPException(403, "token CSRF inválido")
    return user


CsrfHeaderUser = Annotated[str, Depends(require_csrf_header)]


JSON_MAX = 256 * 1024
MAX_SIZE = 2**50


async def read_body(request: Request, limit: int) -> bytes:
    """El cuerpo contando bytes según llegan, sin fiarse de Content-Length:
    `request.body()` lo acumularía entero antes de poder medirlo."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, f"el cuerpo pasa de {limit} bytes")
    return bytes(body)


async def json_body[M: BaseModel](request: Request, model: type[M]) -> M:
    body = await read_body(request, JSON_MAX)
    try:
        return model.model_validate_json(body)
    except ValidationError as e:
        raise HTTPException(422, "cuerpo no válido") from e


# El aviso tras una acción viaja como clave en la URL de la redirección, nunca como
# texto: así la URL no puede inyectar mensajes en el panel.
FLASH = {
    "scan": "Escaneo pedido. El worker lo hará en su próxima vuelta.",
    "renewed": "Caducidad del enlace actualizada.",
    "revoked": "Enlace revocado. Ya no se puede abrir ni reanudar ninguna descarga.",
    "zip_enable": "ZIP activado. Se generará en segundo plano.",
    "zip_disable": "ZIP retirado del enlace.",
    "zip_regenerate": "El ZIP se volverá a generar.",
    "approved": "Solicitud aprobada. Ya puede descargar con su código.",
    "rejected": "Solicitud rechazada.",
    "grant_revoked": "Acceso de esa persona revocado.",
    "token_revoked": "Token revocado.",
    "trashed": "Fichero movido a la papelera. Se puede restaurar desde aquí.",
    "restored": "Fichero restaurado a su sitio.",
    "renamed": "Fichero renombrado.",
}


def render(request: Request, user: str, template: str, status_code: int = 200, **ctx: Any) -> Response:
    ctx.setdefault("roots", roots_of(request))
    ctx.setdefault("flash", FLASH.get(request.query_params.get("hecho", "")))
    settings = settings_of(request)
    return TEMPLATES.TemplateResponse(
        request, template,
        {"user": user, "csrf": csrf_token(settings.csrf_key, user), "x9_check": settings.x9_check, **ctx},
        status_code=status_code)
