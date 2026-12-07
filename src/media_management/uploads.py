"""Subida reanudable de buceo desde el panel.

Cada subida escribe en `.subidas/<id>.part`, con un id que genera el servidor. Al
terminar, con el tamaño y el SHA-256 releídos del disco, el fichero pasa a
`entrada-buceo/<nombre>` y a su lado `<nombre>.sha256`, siempre sin pisar
(`rename_noreplace`). De ahí lo recoge el script del host, que lo comprueba otra vez
y lo mueve a `buceo/`.

Es la segunda excepción a "la app nunca borra": los ficheros a medias propios de
`.subidas/`, y solo por id de la tabla `uploads`, en `_discard`."""
import asyncio
import datetime
import errno
import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import aiosqlite

from media_management.db import connect, iso, now_iso, utcnow
from media_management.logs import audit
from media_management.roots import Root, media_problem
from media_management.settings import Settings
from media_management.trash import rename_noreplace

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"DJI_[0-9]{14}_[0-9]{4}_D\.(MP4|JPG)")
ID_RE = re.compile(r"[0-9a-f]{32}")
LIBRARY_DIRS = ("buceo", "originales-120fps")
CHUNK_MAX = 16 * 1024 * 1024
GB = 1024**3
PURGE_EVERY_S = 3600
_REASON_MAX = 4096
# Un clip que el host ha devuelto a la entrada con su `.rechazado`: no pasará a buceo/
# hasta que alguien lo borre a mano, así que ni "ya está" ni en verde.
REJECTED = "rechazado"
REJECTED_MESSAGE = "Rechazado por el host: bórralo de la entrada para volver a subirlo"

# Un solo proceso sirve el panel (cli.py, sin workers): un lock por subida basta para
# que un trozo, el final y la limpieza de la misma subida no se crucen.
_locks: dict[str, asyncio.Lock] = {}


class UploadError(Exception):
    def __init__(self, code: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = code
        self.message = message
        self.extra = extra


def valid_name(name: str) -> bool:
    return NAME_RE.fullmatch(name) is not None


def _lock(upload_id: str) -> asyncio.Lock:
    return _locks.setdefault(upload_id, asyncio.Lock())


def unavailable(settings: Settings, roots: dict[str, Root]) -> str | None:
    problem = media_problem(settings, roots)
    if problem is not None:
        return problem
    for what, path in (("entrada-buceo/", settings.upload_inbox), (".subidas/", settings.upload_parts)):
        if path.is_symlink() or not path.is_dir():
            return f"falta la carpeta {what} en la base de media o no es una carpeta"
    return None


def _library_index(settings: Settings) -> dict[str, str]:
    found: dict[str, str] = {}
    for folder in LIBRARY_DIRS:
        for _, _, files in os.walk(settings.media_base / folder, followlinks=False):
            for f in files:
                if valid_name(f):
                    found.setdefault(f, f"{folder}/")
    return found


def _staged(settings: Settings, name: str) -> str | None:
    inbox = settings.upload_inbox
    if os.path.lexists(inbox / f"{name}.rechazado"):
        return REJECTED
    if os.path.lexists(inbox / name) or os.path.lexists(inbox / f"{name}.sha256"):
        return "entrada-buceo/"
    if os.path.lexists(settings.upload_processing / name):
        return ".entrada-proceso/"
    return None


async def existing(settings: Settings, names: Iterable[str]) -> dict[str, str]:
    """Dónde está ya cada nombre, mirando el disco y no el catálogo, que va hasta un
    escaneo por detrás. Un solo recorrido de la biblioteca por llamada."""
    def go() -> dict[str, str]:
        index = _library_index(settings)
        out: dict[str, str] = {}
        for name in names:
            where = index.get(name) or _staged(settings, name)
            if where is not None:
                out[name] = where
        return out
    return await asyncio.to_thread(go)


async def free_bytes(settings: Settings) -> int:
    return (await asyncio.to_thread(shutil.disk_usage, settings.upload_parts)).free


async def pending_bytes(conn: aiosqlite.Connection) -> int:
    async with conn.execute(
            "SELECT COALESCE(SUM(size_bytes - received_bytes), 0) FROM uploads WHERE status = 'active'") as cur:
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def _active(conn: aiosqlite.Connection, upload_id: str) -> aiosqlite.Row | None:
    if not ID_RE.fullmatch(upload_id):
        return None
    async with conn.execute("SELECT * FROM uploads WHERE id = ? AND status = 'active'", (upload_id,)) as cur:
        return await cur.fetchone()


async def _active_by_name(conn: aiosqlite.Connection) -> dict[str, aiosqlite.Row]:
    async with conn.execute("SELECT * FROM uploads WHERE status = 'active'") as cur:
        return {r["name"]: r for r in await cur.fetchall()}


async def inventory(conn: aiosqlite.Connection, settings: Settings, roots: dict[str, Root],
                    files: list[tuple[str, int]]) -> dict[str, Any]:
    """Qué pasaría con cada fichero si se subiera, sin escribir nada."""
    problem = unavailable(settings, roots)
    if problem is not None:
        raise UploadError(503, f"La subida no está disponible: {problem}")
    where = await existing(settings, [n for n, _ in files if valid_name(n)])
    active = await _active_by_name(conn)
    out: list[dict[str, Any]] = []
    new_bytes = 0
    for name, size in files:
        item: dict[str, Any] = {"name": name, "size": size}
        upload = active.get(name)
        if not valid_name(name):
            item["state"] = "invalid"
        elif size <= 0:
            item["state"] = "empty"
        elif name in where:
            item.update(state="exists", where=where[name])
        elif upload is not None and upload["size_bytes"] == size:
            item.update(state="partial", upload_id=upload["id"], received=upload["received_bytes"])
        elif upload is not None:
            item["state"] = "conflict"
        else:
            item["state"] = "new"
            new_bytes += size
        out.append(item)
    free = await free_bytes(settings)
    needed = new_bytes + await pending_bytes(conn)
    min_free = settings.upload_min_free_gb * GB
    return {"files": out, "free": free, "needed": needed, "min_free": min_free,
            "fits": free - needed >= min_free}


def _parts_fd(settings: Settings) -> int:
    return os.open(settings.upload_parts, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def _create_file(settings: Settings, filename: str, data: bytes = b"") -> None:
    dfd = _parts_fd(settings)
    try:
        fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


def _discard(settings: Settings, upload_id: str) -> None:
    """El único borrado de este módulo: los dos ficheros de una subida, por su id."""
    if not ID_RE.fullmatch(upload_id):
        raise ValueError(f"id de subida no válido: {upload_id!r}")
    try:
        dfd = _parts_fd(settings)
    except FileNotFoundError:
        return
    try:
        for suffix in (".part", ".sha256"):
            try:
                os.unlink(f"{upload_id}{suffix}", dir_fd=dfd)
            except FileNotFoundError:
                pass
    finally:
        os.close(dfd)


def _space_message(free: int, needed: int, min_free: int) -> str:
    return (f"No cabe: hay {free / GB:.1f} GB libres, hacen falta {needed / GB:.1f} GB "
            f"y tienen que quedar {min_free / GB:.0f} GB libres")


async def create(conn: aiosqlite.Connection, settings: Settings, roots: dict[str, Root],
                 name: str, size: int, user: str, ip: str | None) -> dict[str, Any]:
    """Crea la subida, o devuelve la que ya está a medias con ese nombre y tamaño: así
    el cliente sabe desde dónde seguir."""
    if not valid_name(name):
        raise UploadError(422, "Nombre no válido")
    if size <= 0:
        raise UploadError(422, "Fichero vacío")
    problem = unavailable(settings, roots)
    if problem is not None:
        raise UploadError(503, f"La subida no está disponible: {problem}")
    upload = (await _active_by_name(conn)).get(name)
    if upload is not None:
        if upload["size_bytes"] != size:
            raise UploadError(409, "Hay una subida a medias de este nombre con otro tamaño", where=".subidas/")
        return {"upload_id": upload["id"], "received": upload["received_bytes"]}
    where = (await existing(settings, [name])).get(name)
    if where is not None:
        raise UploadError(409, REJECTED_MESSAGE if where == REJECTED else f"Ya está en {where}", where=where)
    free = await free_bytes(settings)
    needed = size + await pending_bytes(conn)
    min_free = settings.upload_min_free_gb * GB
    if free - needed < min_free:
        raise UploadError(507, _space_message(free, needed, min_free), free=free, needed=needed,
                          min_free=min_free)
    upload_id = secrets.token_hex(16)
    now = now_iso()
    try:
        await conn.execute(
            "INSERT INTO uploads (id, name, size_bytes, status, created_by, created_at, updated_at) "
            "VALUES (?, ?, ?, 'active', ?, ?, ?)", (upload_id, name, size, user, now, now))
    except sqlite3.IntegrityError as e:
        await conn.rollback()
        raise UploadError(409, "Hay otra subida de este nombre empezando ahora mismo", where=".subidas/") from e
    try:
        await asyncio.to_thread(_create_file, settings, f"{upload_id}.part")
    except OSError as e:
        await conn.rollback()
        raise UploadError(503, f"No se ha podido crear el fichero a medias: {e.strerror}") from e
    await audit(conn, user, "upload_created", "ok", target=name, ip=ip, id=upload_id, size=size)
    await conn.commit()
    return {"upload_id": upload_id, "received": 0}


async def _fail(conn: aiosqlite.Connection, settings: Settings, upload: aiosqlite.Row, reason: str,
                user: str, ip: str | None) -> None:
    await conn.execute("UPDATE uploads SET status = 'failed', reason = ?, updated_at = ? "
                       "WHERE id = ? AND status = 'active'", (reason, now_iso(), upload["id"]))
    await asyncio.to_thread(_discard, settings, upload["id"])
    await audit(conn, user, "upload_failed", "error", target=upload["name"], ip=ip, id=upload["id"],
                size=upload["size_bytes"], reason=reason)
    await conn.commit()


async def check_chunk(conn: aiosqlite.Connection, settings: Settings, roots: dict[str, Root],
                      upload_id: str, offset: int) -> int:
    """Lo que se comprueba antes de leer un trozo. Devuelve cuántos bytes puede traer."""
    upload = await _active(conn, upload_id)
    if upload is None:
        raise UploadError(404, "No hay ninguna subida activa con ese id")
    if offset != upload["received_bytes"]:
        raise UploadError(409, "El trozo no empieza donde va la subida", received=upload["received_bytes"])
    problem = unavailable(settings, roots)
    if problem is not None:
        raise UploadError(503, f"La subida no está disponible: {problem}")
    free = await free_bytes(settings)
    min_free = settings.upload_min_free_gb * GB
    if free < min_free:
        raise UploadError(507, f"Quedan {free / GB:.1f} GB libres y tienen que quedar {min_free / GB:.0f} GB",
                          free=free, min_free=min_free)
    return int(min(CHUNK_MAX, upload["size_bytes"] - upload["received_bytes"]))


def _write_part(settings: Settings, upload_id: str, offset: int, data: bytes) -> None:
    dfd = _parts_fd(settings)
    try:
        fd = os.open(f"{upload_id}.part", os.O_WRONLY | os.O_NOFOLLOW, dir_fd=dfd)
    finally:
        os.close(dfd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "el fichero a medias no es un fichero regular")
        # Lo que pase de lo confirmado es la cola de un trozo cortado: fuera.
        os.ftruncate(fd, offset)
        view = memoryview(data)
        pos = offset
        while view:
            n = os.pwrite(fd, view, pos)
            view, pos = view[n:], pos + n
        os.fsync(fd)
    finally:
        os.close(fd)


async def write_chunk(conn: aiosqlite.Connection, settings: Settings, upload_id: str, offset: int,
                      data: bytes, user: str, ip: str | None) -> int:
    async with _lock(upload_id):
        upload = await _active(conn, upload_id)
        if upload is None:
            raise UploadError(404, "No hay ninguna subida activa con ese id")
        if offset != upload["received_bytes"]:
            raise UploadError(409, "El trozo no empieza donde va la subida", received=upload["received_bytes"])
        if offset + len(data) > upload["size_bytes"]:
            raise UploadError(413, "El trozo pasa del tamaño declarado del fichero")
        try:
            await asyncio.to_thread(_write_part, settings, upload_id, offset, data)
        except OSError as e:
            reason = f"no se ha podido escribir el fichero a medias: {e.strerror}"
            await _fail(conn, settings, upload, reason, user, ip)
            raise UploadError(409, f"Subida fallida: {reason}", status="failed", reason=reason) from e
        received = offset + len(data)
        await conn.execute("UPDATE uploads SET received_bytes = ?, updated_at = ? "
                           "WHERE id = ? AND status = 'active' AND received_bytes = ?",
                           (received, now_iso(), upload_id, offset))
        await conn.commit()
        return received


def _hash_part(settings: Settings, upload_id: str, size: int) -> str | None:
    """SHA-256 del fichero a medias releído del disco, o None si ya no es el que se ha
    subido (no es un fichero regular o no tiene el tamaño)."""
    dfd = _parts_fd(settings)
    try:
        fd = os.open(f"{upload_id}.part", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd)
    except OSError:
        return None
    finally:
        os.close(dfd)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
            return None
        h = hashlib.sha256()
        while block := f.read(1024 * 1024):
            h.update(block)
    return h.hexdigest()


async def complete(conn: aiosqlite.Connection, settings: Settings, roots: dict[str, Root],
                   upload_id: str, given: str, user: str, ip: str | None) -> None:
    async with _lock(upload_id):
        upload = await _active(conn, upload_id)
        if upload is None:
            raise UploadError(404, "No hay ninguna subida activa con ese id")
        if upload["received_bytes"] != upload["size_bytes"]:
            raise UploadError(409, "Faltan bytes por subir", received=upload["received_bytes"])
        problem = unavailable(settings, roots)
        if problem is not None:
            raise UploadError(503, f"La subida no está disponible: {problem}")
        name = upload["name"]
        actual = await asyncio.to_thread(_hash_part, settings, upload_id, upload["size_bytes"])
        if actual is None or not hmac.compare_digest(actual, given):
            reason = "hash" if actual is not None else "el fichero a medias ha cambiado en disco"
            await _fail(conn, settings, upload, reason, user, ip)
            raise UploadError(422, "No coincide: vuelve a subirlo", status="failed", reason=reason)
        where = (await existing(settings, [name])).get(name)
        if where is not None:
            if where == REJECTED:
                reason, text = "rechazado por el host", REJECTED_MESSAGE
            else:
                reason, text = f"ya está en {where}", f"Ya está en {where}: no se ha pasado a la entrada"
            await _fail(conn, settings, upload, reason, user, ip)
            raise UploadError(409, text, status="failed", reason=reason, where=where)
        await _publish(conn, settings, upload, actual, user, ip)


async def _publish(conn: aiosqlite.Connection, settings: Settings, upload: aiosqlite.Row, digest: str,
                   user: str, ip: str | None) -> None:
    """Primero el fichero de datos y después el marcador, los dos sin pisar: el host
    solo mira un nombre cuando ya tiene su `.sha256`."""
    upload_id, name = upload["id"], upload["name"]
    parts, inbox = settings.upload_parts, settings.upload_inbox
    steps = (
        (lambda: _create_file(settings, f"{upload_id}.sha256", f"{digest}  {name}\n".encode()),
         "el marcador temporal ya existía", "no se ha podido escribir el marcador"),
        (lambda: rename_noreplace(parts / f"{upload_id}.part", inbox / name),
         "ya está en entrada-buceo/", "no se ha podido mover a entrada-buceo/"),
        # Si falla este, el fichero de datos ya está en la entrada y de la entrada no se
        # borra nada: el host lo rechazará por hash si el marcador que hay no es el suyo.
        (lambda: rename_noreplace(parts / f"{upload_id}.sha256", inbox / f"{name}.sha256"),
         "el marcador ya existía", "no se ha podido mover el marcador"),
    )
    for step, clash, other in steps:
        try:
            await asyncio.to_thread(step)
        except OSError as e:
            reason = clash if e.errno == errno.EEXIST else f"{other}: {e.strerror}"
            await _fail(conn, settings, upload, reason, user, ip)
            raise UploadError(409, f"Subida fallida: {reason}", status="failed", reason=reason) from e
    await conn.execute("UPDATE uploads SET status = 'done', sha256 = ?, updated_at = ? WHERE id = ?",
                       (digest, now_iso(), upload_id))
    await audit(conn, user, "upload_done", "ok", target=name, ip=ip, id=upload_id, size=upload["size_bytes"])
    await conn.commit()


async def purge_abandoned(conn: aiosqlite.Connection, settings: Settings, roots: dict[str, Root]) -> int:
    """Retira las subidas sin trozos nuevos en `upload_abandon_days`. Devuelve cuántas."""
    if unavailable(settings, roots) is not None:
        return 0
    cutoff = iso(utcnow() - datetime.timedelta(days=settings.upload_abandon_days))
    async with conn.execute("SELECT * FROM uploads WHERE status = 'active' AND updated_at < ?", (cutoff,)) as cur:
        rows = await cur.fetchall()
    purged = 0
    for upload in rows:
        # Bajo el lock de la subida y con la condición repetida: si mientras tanto ha
        # llegado un trozo, la subida ya no es vieja y no se toca.
        async with _lock(upload["id"]):
            cur = await conn.execute(
                "UPDATE uploads SET status = 'abandoned', updated_at = ? "
                "WHERE id = ? AND status = 'active' AND updated_at < ?", (now_iso(), upload["id"], cutoff))
            if cur.rowcount == 1:
                await asyncio.to_thread(_discard, settings, upload["id"])
                await audit(conn, upload["created_by"], "upload_abandoned", "ok", target=upload["name"],
                            id=upload["id"], size=upload["size_bytes"],
                            reason=f"sin trozos nuevos en {settings.upload_abandon_days} días")
                purged += 1
            await conn.commit()
    return purged


async def purge_once(settings: Settings, roots: dict[str, Root]) -> None:
    try:
        async with connect(settings.main_db) as conn:
            await purge_abandoned(conn, settings, roots)
    except Exception:
        log.exception("fallo en la limpieza de subidas abandonadas")


async def purge_loop(settings: Settings, roots: dict[str, Root]) -> None:
    while True:
        await asyncio.sleep(PURGE_EVERY_S)
        await purge_once(settings, roots)


def _read_reason(path: Path) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return "(no se puede leer el motivo)"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "(no se puede leer el motivo)"
        data = os.read(fd, _REASON_MAX)
    finally:
        os.close(fd)
    lines = data.decode(errors="replace").splitlines()
    return "".join(c for c in lines[0] if c.isprintable()) if lines else ""


def _listdir(path: Path) -> list[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _inbox_listing(settings: Settings) -> dict[str, list[dict[str, Any]]]:
    inbox = _listdir(settings.upload_inbox)
    present = set(inbox)
    rejected = [{"name": n.removesuffix(".rechazado"),
                 "reason": _read_reason(settings.upload_inbox / n)}
                for n in inbox if n.endswith(".rechazado") and valid_name(n.removesuffix(".rechazado"))]
    waiting = [{"name": n, "marker": f"{n}.sha256" in present}
               for n in inbox if valid_name(n) and f"{n}.rechazado" not in present]
    processing = [{"name": n} for n in _listdir(settings.upload_processing) if valid_name(n)]
    return {"waiting": waiting, "processing": processing, "rejected": rejected}


async def inbox_listing(settings: Settings) -> dict[str, list[dict[str, Any]]]:
    """Lo que espera en la entrada, lo que el host está comprobando y lo rechazado."""
    return await asyncio.to_thread(_inbox_listing, settings)
