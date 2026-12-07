"""Rutas de la subida de buceo (CA1 a CA9, CA15 y CA17). La lógica suelta, en
test_uploads_logic.py; la página, en test_upload_page.py."""
import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from media_management import uploads
from media_management.panel.app import create_app as create_panel
from tests.conftest import PANEL_HEADERS, TRAEFIK, USER, Env
from tests.helpers import CSRF, sql

NAME = "DJI_20261207101500_0001_D.MP4"
MiB = 1024 * 1024
OK = {"X-CSRF-Token": CSRF, "Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
SRC = Path(__file__).parent.parent / "src" / "media_management"


def post(panel: TestClient, path: str, json: Any = None, content: bytes | None = None,
         headers: dict[str, str] | None = None, **params: int) -> httpx.Response:
    return panel.post(path, json=json, content=content, params=params, headers=OK if headers is None else headers)


def create(panel: TestClient, name: str = NAME, size: int = 10) -> httpx.Response:
    return post(panel, "/subir/crear", {"name": name, "size": size})


def send(panel: TestClient, upload_id: str, data: bytes, start: int = 0, step: int = MiB) -> None:
    for offset in range(start, len(data), step):
        r = post(panel, f"/subir/{upload_id}/trozo", content=data[offset:offset + step], offset=offset)
        assert r.status_code == 200, r.text
        assert r.json() == {"received": min(offset + step, len(data))}


def finish(panel: TestClient, upload_id: str, data: bytes) -> httpx.Response:
    return post(panel, f"/subir/{upload_id}/terminar", {"sha256": hashlib.sha256(data).hexdigest()})


def started(panel: TestClient, data: bytes, name: str = NAME) -> str:
    r = create(panel, name, len(data))
    assert r.status_code == 200, r.text
    upload_id: str = r.json()["upload_id"]
    return upload_id


def snapshot(env: Env) -> dict[str, list[str]]:
    return {d: sorted(os.listdir(env.base / d)) for d in ("entrada-buceo", ".subidas")}


def status(env: Env, upload_id: str) -> tuple[str, str | None]:
    row = sql(env, "SELECT status, reason FROM uploads WHERE id = ?", (upload_id,))[0]
    return row[0], row[1]


@pytest.fixture
def data() -> bytes:
    return os.urandom(3 * MiB + 1234)


def test_upload_routes_only_exist_in_the_panel(env: Env) -> None:
    for process in ("api", "public"):
        code = "".join(p.read_text() for p in (SRC / process).rglob("*.py"))
        assert "subir" not in code and "uploads" not in code
    with TestClient(create_panel(env.settings), client=(TRAEFIK, 1)) as c:
        assert c.post("/subir/crear", json={"name": NAME, "size": 1}, headers=OK).status_code == 403
        other = {**OK, "X-authentik-username": "otra"}
        assert c.post("/subir/crear", json={"name": NAME, "size": 1}, headers=other).status_code == 403
    with TestClient(create_panel(env.settings), client=("192.0.2.99", 1), headers=PANEL_HEADERS) as c:
        assert c.post("/subir/crear", json={"name": NAME, "size": 1}, headers=OK).status_code == 403
    assert snapshot(env) == {"entrada-buceo": [], ".subidas": []}


def test_inventory_says_what_would_happen_without_writing(env: Env, panel: TestClient) -> None:
    n = [f"DJI_2026120710150{i}_0001_D.MP4" for i in range(10)]
    (env.root("buceo") / "2026").mkdir()
    (env.root("buceo") / n[1]).write_bytes(b"x")
    (env.root("buceo") / "2026" / n[2]).write_bytes(b"x")
    (env.root("originales-120fps") / n[3]).write_bytes(b"x")
    (env.settings.upload_inbox / n[4]).write_bytes(b"x")
    (env.settings.upload_inbox / f"{n[5]}.sha256").write_text("x")
    (env.settings.upload_processing / n[6]).write_bytes(b"x")
    partial = started(panel, b"y" * 100, n[7])
    send(panel, partial, b"y" * 40)
    started(panel, b"z" * 100, n[8])
    before = snapshot(env)
    files = [{"name": name, "size": 100} for name in n[:9]] + [
        {"name": "DJI_20261207101500_0001_D.LRF", "size": 5}, {"name": n[9], "size": 0}]
    r = post(panel, "/subir/inventario", {"files": files[:8] + [{"name": n[8], "size": 99}] + files[9:]})
    assert r.status_code == 200, r.text
    body = r.json()
    states = [(f["state"], f.get("where")) for f in body["files"]]
    assert states == [("new", None), ("exists", "buceo/"), ("exists", "buceo/"), ("exists", "originales-120fps/"),
                      ("exists", "entrada-buceo/"), ("exists", "entrada-buceo/"), ("exists", ".entrada-proceso/"),
                      ("partial", None), ("conflict", None), ("invalid", None), ("empty", None)]
    assert body["files"][7]["upload_id"] == partial and body["files"][7]["received"] == 40
    assert body["needed"] == 100 + 60 + 100 and body["min_free"] == 0 and body["fits"] is True
    assert snapshot(env) == before


def test_a_clip_rejected_by_the_host_is_not_waiting_and_is_not_uploaded(env: Env, panel: TestClient) -> None:
    """El host lo ha devuelto con su `.rechazado`: no va a pasar a buceo/ hasta que se
    borre a mano, así que ni se sube ni sale como "esperando"."""
    inbox = env.settings.upload_inbox
    (inbox / NAME).write_bytes(b"x")
    (inbox / f"{NAME}.rechazado").write_text("hash distinto\n")
    r = post(panel, "/subir/inventario", {"files": [{"name": NAME, "size": 10}]})
    assert r.status_code == 200, r.text
    assert [(f["state"], f.get("where")) for f in r.json()["files"]] == [("exists", "rechazado")]
    r = create(panel)
    assert r.status_code == 409
    assert r.json()["where"] == "rechazado" and r.json()["error"] == uploads.REJECTED_MESSAGE
    assert os.listdir(env.settings.upload_parts) == []
    assert sorted(os.listdir(inbox)) == [NAME, f"{NAME}.rechazado"]


def test_a_rejection_appearing_before_the_end_fails_the_upload(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data)
    (env.settings.upload_inbox / NAME).write_bytes(b"del host")
    (env.settings.upload_inbox / f"{NAME}.rechazado").write_text("ffprobe\n")
    r = finish(panel, upload_id, data)
    assert r.status_code == 409
    assert r.json()["status"] == "failed" and r.json()["reason"] == "rechazado por el host"
    assert r.json()["where"] == "rechazado" and r.json()["error"] == uploads.REJECTED_MESSAGE
    assert (env.settings.upload_inbox / NAME).read_bytes() == b"del host"
    assert os.listdir(env.settings.upload_parts) == []


@pytest.mark.parametrize("name", [
    "DJI_20261207101500_0001_D.LRF", "DJI_20261207101500_0001_D.SRT", "dji_20261207101500_0001_d.mp4",
    "buceo/DJI_20261207101500_0001_D.MP4", "../DJI_20261207101500_0001_D.MP4", "..",
    "..\\DJI_20261207101500_0001_D.MP4", "DJI_20261207101500_0001_D.MP4\x00", "DJI_20261207101500_0001_D .MP4",
    "DJI_20261207101500_0001_D.MP4\n", "DJI_20261207101500_0001_D.MP4\r", "DJI_٢٠٢٦١٢٠٧١٠١٥٠٠_0001_D.MP4"])
def test_invalid_names_are_refused_without_writing(env: Env, panel: TestClient, name: str) -> None:
    r = create(panel, name)
    assert r.status_code == 422
    assert snapshot(env) == {"entrada-buceo": [], ".subidas": []}
    assert sql(env, "SELECT COUNT(*) FROM uploads") == [(0,)]


@pytest.mark.parametrize("where", ["buceo", "buceo/2026/palau", "originales-120fps", "entrada-buceo",
                                   "entrada-buceo/.sha256", ".entrada-proceso"])
def test_create_refuses_what_is_already_there(env: Env, panel: TestClient, where: str) -> None:
    folder, _, marker = where.partition("/.")
    path = env.base / folder / (f"{NAME}.sha256" if marker else NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    r = create(panel)
    assert r.status_code == 409 and r.json()["error"].startswith("Ya está en")
    assert os.listdir(env.settings.upload_parts) == []


def test_space_counts_partial_uploads(env: Env, panel: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    free = {"bytes": 2500}

    async def fake_free(_: object) -> int:
        return free["bytes"]
    monkeypatch.setattr(uploads, "free_bytes", fake_free)
    monkeypatch.setattr(uploads, "GB", 1000)
    monkeypatch.setattr(env.settings, "upload_min_free_gb", 1)
    partial = started(panel, b"a" * 1000)
    r = create(panel, "DJI_20261207101500_0002_D.MP4", 600)
    assert r.status_code == 507
    assert r.json()["free"] == 2500 and r.json()["needed"] == 1600 and "hacen falta" in r.json()["error"]
    assert create(panel, "DJI_20261207101500_0002_D.MP4", 400).status_code == 200
    free["bytes"] = 900
    r = post(panel, f"/subir/{partial}/trozo", content=b"a" * 10, offset=0)
    assert r.status_code == 507
    assert (env.settings.upload_parts / f"{partial}.part").stat().st_size == 0


def test_resume_from_another_client(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data[:3 * MiB])
    with TestClient(create_panel(env.settings), client=(TRAEFIK, 40001), headers=PANEL_HEADERS) as other:
        r = create(other, NAME, len(data))
        assert r.json() == {"upload_id": upload_id, "received": 3 * MiB}
        send(other, upload_id, data, start=3 * MiB)
        assert finish(other, upload_id, data).json() == {"status": "done"}
    assert (env.settings.upload_inbox / NAME).read_bytes() == data


def test_chunks_must_start_where_the_server_is_and_fit(env: Env, panel: TestClient) -> None:
    upload_id = started(panel, b"x" * (40 * MiB))
    part = env.settings.upload_parts / f"{upload_id}.part"
    send(panel, upload_id, b"x" * MiB)
    for offset in (0, MiB + 1, 5 * MiB):
        r = post(panel, f"/subir/{upload_id}/trozo", content=b"x" * 10, offset=offset)
        assert r.status_code == 409 and r.json()["received"] == MiB
    r = post(panel, f"/subir/{upload_id}/trozo", content=b"x" * (16 * MiB + 1), offset=MiB)
    assert r.status_code == 413 and r.json()["received"] == MiB
    assert part.stat().st_size == MiB
    small = started(panel, b"y" * 100, "DJI_20261207101500_0002_D.MP4")
    assert post(panel, f"/subir/{small}/trozo", content=b"y" * 101, offset=0).status_code == 413
    assert (env.settings.upload_parts / f"{small}.part").stat().st_size == 0
    assert post(panel, f"/subir/{'0' * 32}/trozo", content=b"y", offset=0).status_code == 404
    assert post(panel, "/subir/no-es-un-id/trozo", content=b"y", offset=0).status_code == 404


def test_a_cut_chunk_is_dropped_on_the_next_write(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data[:MiB])
    with open(env.settings.upload_parts / f"{upload_id}.part", "ab") as f:
        f.write(b"cola de un trozo cortado")
    send(panel, upload_id, data, start=MiB)
    assert finish(panel, upload_id, data).status_code == 200


def test_complete_moves_file_and_marker(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data)
    assert finish(panel, upload_id, data).json() == {"status": "done"}
    digest = hashlib.sha256(data).hexdigest()
    assert (env.settings.upload_inbox / NAME).read_bytes() == data
    assert (env.settings.upload_inbox / f"{NAME}.sha256").read_bytes() == f"{digest}  {NAME}\n".encode()
    assert os.listdir(env.settings.upload_parts) == []
    assert sql(env, "SELECT status, sha256 FROM uploads") == [("done", digest)]


def test_complete_with_another_hash_fails_and_discards(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data)
    r = finish(panel, upload_id, b"otra cosa")
    assert r.status_code == 422 and r.json()["reason"] == "hash"
    assert snapshot(env) == {"entrada-buceo": [], ".subidas": []}
    assert status(env, upload_id) == ("failed", "hash")
    assert post(panel, f"/subir/{upload_id}/terminar", {"sha256": "0" * 64}).status_code == 404


def test_complete_notices_a_part_changed_on_disk(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data)
    part = env.settings.upload_parts / f"{upload_id}.part"
    with open(part, "r+b") as f:
        f.write(b"X")
    r = finish(panel, upload_id, data)
    assert r.status_code == 422 and r.json()["status"] == "failed"
    assert snapshot(env) == {"entrada-buceo": [], ".subidas": []}
    assert status(env, upload_id)[0] == "failed"


def test_complete_before_all_bytes_is_refused(env: Env, panel: TestClient, data: bytes) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data[:MiB])
    r = finish(panel, upload_id, data)
    assert r.status_code == 409 and r.json()["received"] == MiB
    assert status(env, upload_id) == ("active", None)
    assert os.listdir(env.settings.upload_inbox) == []


@pytest.mark.parametrize("where", ["entrada-buceo", "entrada-buceo/.sha256", ".entrada-proceso", "buceo",
                                   "originales-120fps"])
def test_something_appearing_before_the_end_is_never_overwritten(env: Env, panel: TestClient, data: bytes,
                                                                 where: str) -> None:
    upload_id = started(panel, data)
    send(panel, upload_id, data)
    folder, _, marker = where.partition("/.")
    placed = env.base / folder / (f"{NAME}.sha256" if marker else NAME)
    placed.write_bytes(b"del host")
    r = finish(panel, upload_id, data)
    assert r.status_code == 409 and r.json()["status"] == "failed" and r.json()["reason"].startswith("ya está")
    assert placed.read_bytes() == b"del host"
    assert sorted(os.listdir(env.settings.upload_inbox)) == ([placed.name] if folder == "entrada-buceo" else [])
    assert os.listdir(env.settings.upload_parts) == []


def test_rename_noreplace_is_the_last_word(env: Env, panel: TestClient, data: bytes,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """Lo que aparece entre la comprobación y el rename tampoco se pisa."""
    async def nothing(*_: object) -> dict[str, str]:
        return {}
    monkeypatch.setattr(uploads, "existing", nothing)
    inbox = env.settings.upload_inbox
    first = started(panel, data)
    send(panel, first, data)
    (inbox / NAME).write_bytes(b"del host")
    r = finish(panel, first, data)
    assert r.status_code == 409 and r.json()["reason"] == "ya está en entrada-buceo/"
    assert (inbox / NAME).read_bytes() == b"del host" and os.listdir(env.settings.upload_parts) == []
    (inbox / NAME).unlink()
    second = started(panel, data)
    send(panel, second, data)
    (inbox / f"{NAME}.sha256").write_text("marcador ajeno")
    r = finish(panel, second, data)
    assert r.status_code == 409 and r.json()["reason"] == "el marcador ya existía"
    assert (inbox / f"{NAME}.sha256").read_text() == "marcador ajeno" and (inbox / NAME).read_bytes() == data
    assert os.listdir(env.settings.upload_parts) == []


BAD_HEADERS = [
    {k: v for k, v in OK.items() if k != "X-CSRF-Token"},
    {**OK, "X-CSRF-Token": "x"},
    {k: v for k, v in OK.items() if k != "Origin"},
    {**OK, "Origin": "https://evil.example"},
    {k: v for k, v in OK.items() if k != "Sec-Fetch-Site"},
    {**OK, "Sec-Fetch-Site": "cross-site"},
    {**OK, "Sec-Fetch-Site": "none"},
]


@pytest.mark.parametrize("headers", BAD_HEADERS)
def test_every_write_route_needs_the_csrf_headers(env: Env, panel: TestClient, headers: dict[str, str]) -> None:
    data = b"d" * 100
    upload_id = started(panel, data)
    before = (snapshot(env), sql(env, "SELECT * FROM uploads"))
    attempts = [
        ("/subir/inventario", {"json": {"files": [{"name": NAME, "size": 1}]}}),
        ("/subir/crear", {"json": {"name": "DJI_20261207101500_0002_D.MP4", "size": 1}}),
        (f"/subir/{upload_id}/trozo", {"content": data, "offset": 0}),
        (f"/subir/{upload_id}/terminar", {"json": {"sha256": hashlib.sha256(data).hexdigest()}}),
    ]
    for path, kwargs in attempts:
        assert post(panel, path, headers=headers, **kwargs).status_code == 403, path
    assert (snapshot(env), sql(env, "SELECT * FROM uploads")) == before
    assert (env.settings.upload_parts / f"{upload_id}.part").stat().st_size == 0


@pytest.mark.parametrize("path", ["/subir/inventario", "/subir/crear", f"/subir/{'a' * 32}/terminar"])
def test_json_bodies_have_a_cap(panel: TestClient, path: str) -> None:
    body = b"{" + b" " * (256 * 1024) + b"}"
    assert post(panel, path, content=body[:256 * 1024 + 1]).status_code == 413
    assert post(panel, path, content=b"no es json").status_code in (404, 422)


@pytest.fixture(params=["centinela", "entrada-buceo", ".subidas", ".subidas-enlace"])
def missing(request: pytest.FixtureRequest, env: Env) -> Iterator[str]:
    what: str = request.param
    if what == "centinela":
        env.settings.sentinel.unlink()
    elif what == ".subidas-enlace":
        env.settings.upload_parts.rmdir()
        (env.base / "otro").mkdir()
        os.symlink(env.base / "otro", env.settings.upload_parts)
    else:
        (env.base / what).rmdir()
    yield what


def test_create_without_folders_creates_nothing(env: Env, panel: TestClient, missing: str) -> None:
    before = sorted(str(p.relative_to(env.base)) for p in env.base.rglob("*"))
    r = create(panel)
    assert r.status_code == 503 and "no está disponible" in r.json()["error"]
    assert post(panel, "/subir/inventario", {"files": [{"name": NAME, "size": 1}]}).status_code == 503
    assert sorted(str(p.relative_to(env.base)) for p in env.base.rglob("*")) == before


def test_each_step_lands_in_the_audit_log(env: Env, panel: TestClient, data: bytes) -> None:
    xff = {**OK, "X-Forwarded-For": "203.0.113.9"}
    good = post(panel, "/subir/crear", {"name": NAME, "size": len(data)}, headers=xff).json()["upload_id"]
    send(panel, good, data)
    post(panel, f"/subir/{good}/terminar", {"sha256": hashlib.sha256(data).hexdigest()}, headers=xff)
    other = "DJI_20261207101500_0002_D.MP4"
    bad = post(panel, "/subir/crear", {"name": other, "size": len(data)}, headers=xff).json()["upload_id"]
    send(panel, bad, data)
    post(panel, f"/subir/{bad}/terminar", {"sha256": "0" * 64}, headers=xff)
    rows = sql(env, "SELECT actor, action, target, ip FROM audit WHERE action LIKE 'upload_%' ORDER BY id")
    assert rows == [(USER, "upload_created", NAME, "203.0.113.9"), (USER, "upload_done", NAME, "203.0.113.9"),
                    (USER, "upload_created", other, "203.0.113.9"), (USER, "upload_failed", other, "203.0.113.9")]
    page = panel.get("/audit").text
    assert ">Subida terminada<" in page and ">Subida fallida<" in page and "motivo" in page
