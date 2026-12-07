"""Rutas de la subida de buceo. Ninguna declara parámetros de cuerpo: el cuerpo se lee
dentro del handler, después de la identidad y del CSRF, y con tope."""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from media_management import uploads
from media_management.panel.deps import CsrfHeaderUser, MainDb, User, client_ip, render, roots_of, settings_of

router = APIRouter()

JSON_MAX = 256 * 1024
MAX_SIZE = 2**50


class FileIn(BaseModel):
    name: str = Field(max_length=1024)
    size: int = Field(ge=0, le=MAX_SIZE)


class InventoryIn(BaseModel):
    files: list[FileIn] = Field(max_length=1000)


class CreateIn(BaseModel):
    name: str = Field(max_length=1024)
    size: int = Field(gt=0, le=MAX_SIZE)


class CompleteIn(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


async def _read_body(request: Request, limit: int) -> bytes:
    """El cuerpo contando bytes según llegan, sin fiarse de Content-Length:
    `request.body()` lo acumularía entero antes de poder medirlo."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, f"el cuerpo pasa de {limit} bytes")
    return bytes(body)


async def _json[M: BaseModel](request: Request, model: type[M]) -> M:
    body = await _read_body(request, JSON_MAX)
    try:
        return model.model_validate_json(body)
    except ValidationError as e:
        raise HTTPException(422, "cuerpo no válido") from e


def _error(e: uploads.UploadError) -> JSONResponse:
    return JSONResponse({"error": e.message, **e.extra}, status_code=e.status)


def _check_id(upload_id: str) -> None:
    if not uploads.ID_RE.fullmatch(upload_id):
        raise HTTPException(404)


@router.get("/subir")
async def upload_page(request: Request, user: User) -> Response:
    settings = settings_of(request)
    return render(request, user, "upload.html",
                  problem=uploads.unavailable(settings, roots_of(request)),
                  inbox=await uploads.inbox_listing(settings),
                  min_free_gb=settings.upload_min_free_gb)


@router.get("/subir/entrada")
async def inbox(request: Request, user: User) -> JSONResponse:
    return JSONResponse(await uploads.inbox_listing(settings_of(request)))


@router.post("/subir/inventario")
async def inventory(request: Request, user: CsrfHeaderUser, conn: MainDb) -> JSONResponse:
    data = await _json(request, InventoryIn)
    try:
        result = await uploads.inventory(conn, settings_of(request), roots_of(request),
                                         [(f.name, f.size) for f in data.files])
    except uploads.UploadError as e:
        return _error(e)
    return JSONResponse(result)


@router.post("/subir/crear")
async def create(request: Request, user: CsrfHeaderUser, conn: MainDb) -> JSONResponse:
    data = await _json(request, CreateIn)
    try:
        result = await uploads.create(conn, settings_of(request), roots_of(request), data.name, data.size,
                                      user, client_ip(request))
    except uploads.UploadError as e:
        return _error(e)
    return JSONResponse(result)


@router.post("/subir/{upload_id}/trozo")
async def chunk(request: Request, upload_id: str, user: CsrfHeaderUser, conn: MainDb,
                offset: Annotated[int, Query(ge=0)]) -> JSONResponse:
    _check_id(upload_id)
    settings = settings_of(request)
    try:
        limit = await uploads.check_chunk(conn, settings, roots_of(request), upload_id, offset)
        try:
            data = await _read_body(request, limit)
        except HTTPException as e:
            return JSONResponse({"error": e.detail, "received": offset}, status_code=e.status_code)
        if not data:
            raise HTTPException(422, "trozo vacío")
        received = await uploads.write_chunk(conn, settings, upload_id, offset, data, user, client_ip(request))
    except uploads.UploadError as e:
        return _error(e)
    return JSONResponse({"received": received})


@router.post("/subir/{upload_id}/terminar")
async def complete(request: Request, upload_id: str, user: CsrfHeaderUser, conn: MainDb) -> JSONResponse:
    _check_id(upload_id)
    data = await _json(request, CompleteIn)
    try:
        await uploads.complete(conn, settings_of(request), roots_of(request), upload_id, data.sha256,
                               user, client_ip(request))
    except uploads.UploadError as e:
        return _error(e)
    return JSONResponse({"status": "done"})
