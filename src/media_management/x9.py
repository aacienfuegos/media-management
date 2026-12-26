"""Lo que la página "Comprobar X9" pregunta al panel: por nombre, el SHA-256 de la última
subida terminada, si está en la biblioteca y lo ya visto igual en el X9.

Solo lee la biblioteca por su índice de nombres y solo escribe en `x9_seen`: ningún
nombre del cliente compone una ruta."""
import asyncio
import json
import re
from typing import Any

import aiosqlite

from media_management import uploads
from media_management.db import now_iso
from media_management.settings import Settings

NAME_RE = re.compile(r"DJI_[0-9]{14}_[0-9]{4}_D\.(MP4|JPG|LRF)")
MAX_NAMES = 1000


async def lookup(conn: aiosqlite.Connection, settings: Settings, names: list[str]) -> dict[str, dict[str, Any]]:
    wanted = json.dumps(names)
    uploaded: dict[str, str] = {}
    async with conn.execute(
            "SELECT name, sha256 FROM uploads WHERE status = 'done' AND name IN (SELECT value FROM json_each(?)) "
            "ORDER BY updated_at, rowid", (wanted,)) as cur:
        for row in await cur.fetchall():
            uploaded[row["name"]] = row["sha256"]
    seen: dict[str, dict[str, Any]] = {}
    async with conn.execute(
            "SELECT name, size_bytes, sha256, seen_at FROM x9_seen WHERE name IN (SELECT value FROM json_each(?))",
            (wanted,)) as cur:
        for row in await cur.fetchall():
            seen[row["name"]] = {"at": row["seen_at"], "size": row["size_bytes"], "sha256": row["sha256"]}
    # El índice solo tiene .MP4 y .JPG: un .LRF nunca sale en la biblioteca.
    index = await asyncio.to_thread(uploads._library_index, settings)
    return {name: {"uploaded_sha256": uploaded.get(name), "library": index.get(name), "seen": seen.get(name)}
            for name in names}


async def record_seen(conn: aiosqlite.Connection, user: str, files: list[tuple[str, int, str]]) -> None:
    now = now_iso()
    await conn.executemany(
        "INSERT INTO x9_seen (name, size_bytes, sha256, seen_at, seen_by) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (name) DO UPDATE SET size_bytes = excluded.size_bytes, sha256 = excluded.sha256, "
        "seen_at = excluded.seen_at, seen_by = excluded.seen_by",
        [(name, size, sha256, now, user) for name, size, sha256 in files])
    await conn.commit()
