"""Lógica de `uploads.py` sin pasar por las rutas (las rutas, en test_upload.py)."""
import ast
import asyncio
import datetime
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from media_management import uploads
from media_management.db import connect, init_main, iso, utcnow
from media_management.roots import load_roots
from tests.conftest import USER, Env
from tests.helpers import sql

NAME = "DJI_20261207101500_0001_D.MP4"
SRC = Path(__file__).parent.parent / "src" / "media_management" / "uploads.py"


def run(env: Env, fn: Callable[[Any], Awaitable[Any]]) -> Any:
    async def go() -> Any:
        await init_main(env.settings)
        async with connect(env.settings.main_db) as conn:
            return await fn(conn)
    return asyncio.run(go())


def create(env: Env, name: str = NAME, size: int = 10) -> str:
    out = run(env, lambda c: uploads.create(c, env.settings, load_roots(env.settings), name, size, USER, "203.0.113.5"))
    upload_id: str = out["upload_id"]
    return upload_id


def age(env: Env, upload_id: str, days: int) -> None:
    when = iso(utcnow() - datetime.timedelta(days=days))
    sql(env, "UPDATE uploads SET updated_at = ? WHERE id = ?", (when, upload_id))


@pytest.mark.parametrize("name", [
    "DJI_20261207101500_0001_D.MP4", "DJI_20261207101500_0001_D.JPG"])
def test_camera_names_are_valid(name: str) -> None:
    assert uploads.valid_name(name)


@pytest.mark.parametrize("name", [
    "DJI_20261207101500_0001_D.LRF", "DJI_20261207101500_0001_D.SRT", "dji_20261207101500_0001_d.mp4",
    "DJI_20261207101500_0001_D.mp4", "buceo/DJI_20261207101500_0001_D.MP4", "../DJI_20261207101500_0001_D.MP4",
    "..\\DJI_20261207101500_0001_D.MP4", "DJI_20261207101500_0001_D.MP4\x00", "DJI_20261207101500_0001_D .MP4",
    " DJI_20261207101500_0001_D.MP4", "DJI_20261207101500_0001_D.MP4\n", "DJI_20261207101500_0001_D.MP4\r",
    "DJI_٢٠٢٦١٢٠٧١٠١٥٠٠_0001_D.MP4", "DJI_2026120710150_0001_D.MP4", ""])
def test_everything_else_is_rejected(name: str) -> None:
    assert not uploads.valid_name(name)


def test_existing_looks_at_every_folder(env: Env) -> None:
    s = env.settings
    names = [f"DJI_2026120710150{i}_0001_D.MP4" for i in range(7)]
    (env.root("buceo") / "2026" / "palau").mkdir(parents=True)
    (env.root("buceo") / names[0]).write_bytes(b"x")
    (env.root("buceo") / "2026" / "palau" / names[1]).write_bytes(b"x")
    (env.root("originales-120fps") / names[2]).write_bytes(b"x")
    (s.upload_inbox / names[3]).write_bytes(b"x")
    (s.upload_inbox / f"{names[4]}.sha256").write_text("x")
    (s.upload_processing / names[5]).write_bytes(b"x")
    found = asyncio.run(uploads.existing(s, names))
    assert found == {names[0]: "buceo/", names[1]: "buceo/", names[2]: "originales-120fps/",
                     names[3]: "entrada-buceo/", names[4]: "entrada-buceo/", names[5]: ".entrada-proceso/"}


def test_create_writes_only_its_own_part(env: Env) -> None:
    upload_id = create(env)
    assert sorted(os.listdir(env.settings.upload_parts)) == [f"{upload_id}.part"]
    assert os.stat(env.settings.upload_parts / f"{upload_id}.part").st_mode & 0o777 == 0o640
    assert create(env) == upload_id


def test_purge_only_removes_old_uploads_and_never_other_files(env: Env) -> None:
    old = create(env, "DJI_20261207101500_0001_D.MP4")
    recent = create(env, "DJI_20261207101500_0002_D.MP4")
    age(env, old, 8)
    age(env, recent, 6)
    parts = env.settings.upload_parts
    (parts / "ajeno.part").write_bytes(b"no es de la app")
    (parts / f"{'0' * 32}.part").write_bytes(b"con forma de id pero sin fila")
    (env.root("buceo") / "DJI_20261207101500_0003_D.MP4").write_bytes(b"biblioteca")
    (env.settings.upload_inbox / "DJI_20261207101500_0004_D.MP4").write_bytes(b"entrada")
    assert run(env, lambda c: uploads.purge_abandoned(c, env.settings, load_roots(env.settings))) == 1
    assert sorted(os.listdir(parts)) == sorted([f"{'0' * 32}.part", "ajeno.part", f"{recent}.part"])
    assert (env.root("buceo") / "DJI_20261207101500_0003_D.MP4").exists()
    assert (env.settings.upload_inbox / "DJI_20261207101500_0004_D.MP4").exists()
    assert sql(env, "SELECT id, status FROM uploads ORDER BY status") == [(old, "abandoned"), (recent, "active")]
    assert sql(env, "SELECT actor, action, target FROM audit WHERE action = 'upload_abandoned'") == [
        (USER, "upload_abandoned", "DJI_20261207101500_0001_D.MP4")]


def test_purge_does_nothing_without_the_library(env: Env) -> None:
    old = create(env)
    age(env, old, 30)
    env.settings.sentinel.unlink()
    assert run(env, lambda c: uploads.purge_abandoned(c, env.settings, load_roots(env.settings))) == 0
    assert (env.settings.upload_parts / f"{old}.part").exists()


def test_purge_waits_for_the_upload_and_leaves_it_alone_if_it_moved(env: Env) -> None:
    upload_id = create(env)
    age(env, upload_id, 8)
    part = env.settings.upload_parts / f"{upload_id}.part"

    async def go() -> None:
        await init_main(env.settings)
        async with connect(env.settings.main_db) as conn:
            async with uploads._lock(upload_id):
                task = asyncio.create_task(uploads.purge_abandoned(conn, env.settings, load_roots(env.settings)))
                await asyncio.sleep(0.2)
                assert not task.done() and part.exists()
                # Llega un trozo mientras la limpieza espera el lock.
                async with connect(env.settings.main_db) as other:
                    await other.execute("UPDATE uploads SET updated_at = ? WHERE id = ?", (iso(utcnow()), upload_id))
                    await other.commit()
            assert await task == 0
    asyncio.run(go())
    assert part.exists()
    assert sql(env, "SELECT status FROM uploads") == [("active",)]


def test_discard_refuses_anything_but_an_id(env: Env) -> None:
    for bad in ("../x", "ajeno", "A" * 32, ""):
        with pytest.raises(ValueError):
            uploads._discard(env.settings, bad)


def test_unlink_only_inside_discard() -> None:
    tree = ast.parse(SRC.read_text())
    discard = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_discard")
    inside = {id(n) for n in ast.walk(discard)}
    deleting = {"unlink", "remove", "rmdir", "rmtree", "removedirs", "truncate", "move"}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", getattr(n.func, "id", None)) in deleting]
    assert calls and all(id(c) in inside for c in calls)
