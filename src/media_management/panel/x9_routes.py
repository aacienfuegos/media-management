"""Rutas de la página "Comprobar X9". Ninguna declara parámetros de cuerpo: el cuerpo se
lee dentro del handler, después de la identidad y del CSRF, y con tope. Las dos llamadas
llevan el CSRF por cabecera, también la consulta, aunque no escriba."""
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from media_management import x9
from media_management.panel.deps import (
    MAX_SIZE, CsrfHeaderUser, MainDb, User, json_body, render, roots_of, settings_of)
from media_management.roots import media_problem

router = APIRouter()

Name = Annotated[str, Field(pattern=f"^{x9.NAME_RE.pattern}$", max_length=64)]


class LookupIn(BaseModel):
    names: list[Name] = Field(min_length=1, max_length=x9.MAX_NAMES)


class SeenFile(BaseModel):
    name: Name
    size: int = Field(ge=0, le=MAX_SIZE)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SeenIn(BaseModel):
    files: list[SeenFile] = Field(min_length=1, max_length=x9.MAX_NAMES)


@router.get("/comprobar-x9")
async def page(request: Request, user: User) -> Response:
    return render(request, user, "comprobar_x9.html", problem=media_problem(settings_of(request), roots_of(request)))


@router.post("/comprobar-x9/consulta")
async def lookup(request: Request, user: CsrfHeaderUser, conn: MainDb) -> JSONResponse:
    data = await json_body(request, LookupIn)
    settings = settings_of(request)
    problem = media_problem(settings, roots_of(request))
    if problem is not None:
        return JSONResponse({"error": f"La comprobación no está disponible: {problem}"}, status_code=503)
    return JSONResponse({"files": await x9.lookup(conn, settings, data.names)})


@router.post("/comprobar-x9/visto")
async def seen(request: Request, user: CsrfHeaderUser, conn: MainDb) -> JSONResponse:
    data = await json_body(request, SeenIn)
    await x9.record_seen(conn, user, [(f.name, f.size, f.sha256) for f in data.files])
    return JSONResponse({"recorded": len(data.files)})
