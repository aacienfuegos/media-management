"""Página "Comprobar X9" y sus dos llamadas (CA1 a CA4, CA7, CA8 y CA9 de CIE-2001). El
JavaScript de la comparación, en test_x9_js.py; la página apagada, en test_x9_off.py."""
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from media_management import uploads
from media_management.panel.app import create_app as create_panel
from tests.conftest import PANEL_HEADERS, TRAEFIK, USER, Env, make_settings
from tests.helpers import CSRF, sql
from tests.test_upload import BAD_HEADERS, OK, SRC

MP4 = "DJI_20261207101500_0001_D.MP4"
SUM_A = "a" * 64
SUM_B = "b" * 64
TEMPLATES = SRC / "panel" / "templates"
STATIC = SRC / "panel" / "static"


@pytest.fixture
def env(tmp_path: Path) -> Env:
    settings = make_settings(tmp_path, x9_check=True)
    return Env(settings.media_base, settings.data_dir, settings)


def post(client: TestClient, path: str, json: Any, headers: dict[str, str] | None = None) -> httpx.Response:
    return client.post(path, json=json, headers=OK if headers is None else headers)


def lookup(panel: TestClient, names: list[str]) -> dict[str, Any]:
    r = post(panel, "/comprobar-x9/consulta", {"names": names})
    assert r.status_code == 200, r.text
    files: dict[str, Any] = r.json()["files"]
    return files


def add_upload(env: Env, upload_id: str, name: str, status: str, sha256: str | None, at: str) -> None:
    sql(env, "INSERT INTO uploads (id, name, size_bytes, received_bytes, status, sha256, created_by, created_at, "
             "updated_at) VALUES (?, ?, 10, 10, ?, ?, ?, ?, ?)", (upload_id, name, status, sha256, USER, at, at))


def listing(env: Env) -> list[str]:
    return sorted(str(Path(d).relative_to(env.base) / f) for d, _, fs in os.walk(env.base) for f in fs)


def test_page_only_for_the_allowed_user(env: Env, panel: TestClient) -> None:
    page = panel.get("/comprobar-x9")
    assert page.status_code == 200
    assert "Expulsar, desenchúfalo y vuelve a enchufarlo" in page.text
    assert f'<meta name="csrf-token" content="{CSRF}">' in page.text
    assert 'id="x9-sd"' in page.text and 'id="x9-x9"' in page.text
    with TestClient(create_panel(env.settings), client=(TRAEFIK, 1)) as c:
        assert c.get("/comprobar-x9").status_code == 403
        assert c.get("/comprobar-x9", headers={"X-authentik-username": "otra"}).status_code == 403
        other = {**OK, "X-authentik-username": "otra"}
        for path, body in (("/comprobar-x9/consulta", {"names": [MP4]}),
                           ("/comprobar-x9/visto", {"files": [{"name": MP4, "size": 1, "sha256": SUM_A}]})):
            assert post(c, path, body).status_code == 403
            assert post(c, path, body, other).status_code == 403
    with TestClient(create_panel(env.settings), client=("192.0.2.99", 1), headers=PANEL_HEADERS) as c:
        assert c.get("/comprobar-x9").status_code == 403
        assert post(c, "/comprobar-x9/consulta", {"names": [MP4]}).status_code == 403
        assert post(c, "/comprobar-x9/visto", {"files": [{"name": MP4, "size": 1, "sha256": SUM_A}]}).status_code == 403
    assert sql(env, "SELECT * FROM x9_seen") == []


def test_more_menu_links_to_the_page(panel: TestClient) -> None:
    assert '<a href="/comprobar-x9">Comprobar X9</a>' in panel.get("/").text
    assert '<a href="/comprobar-x9" aria-current="page">Comprobar X9</a>' in panel.get("/comprobar-x9").text


@pytest.mark.parametrize("headers", BAD_HEADERS)
def test_both_calls_need_the_csrf_headers(env: Env, panel: TestClient, headers: dict[str, str]) -> None:
    r = post(panel, "/comprobar-x9/visto", {"files": [{"name": MP4, "size": 1, "sha256": SUM_A}]}, headers)
    assert r.status_code == 403
    assert post(panel, "/comprobar-x9/consulta", {"names": [MP4]}, headers).status_code == 403
    assert sql(env, "SELECT * FROM x9_seen") == []


def test_lookup_says_what_the_server_knows(env: Env, panel: TestClient) -> None:
    n = [f"DJI_2026120710150{i}_0001_D.MP4" for i in range(6)]
    lrf = n[0].replace(".MP4", ".LRF")
    jpg = n[5].replace(".MP4", ".JPG")
    add_upload(env, "1" * 32, n[0], "done", SUM_A, "2026-12-07T10:00:00+00:00")
    add_upload(env, "2" * 32, n[0], "failed", SUM_B, "2026-12-07T11:00:00+00:00")
    add_upload(env, "3" * 32, n[1], "done", SUM_A, "2026-12-07T10:00:00+00:00")
    add_upload(env, "4" * 32, n[1], "done", SUM_B, "2026-12-07T12:00:00+00:00")
    add_upload(env, "5" * 32, n[2], "abandoned", SUM_A, "2026-12-07T10:00:00+00:00")
    (env.root("buceo") / "2026").mkdir()
    (env.root("buceo") / "2026" / n[0]).write_bytes(b"x")
    (env.root("buceo") / lrf).write_bytes(b"x")
    (env.root("originales-120fps") / n[1]).write_bytes(b"x")
    (env.settings.upload_inbox / n[2]).write_bytes(b"x")
    (env.settings.upload_processing / n[3]).write_bytes(b"x")
    (env.root("buceo") / jpg).write_bytes(b"x")
    before = listing(env)
    files = lookup(panel, [n[0], n[1], n[2], n[3], n[4], lrf, jpg])
    assert files == {
        n[0]: {"uploaded_sha256": SUM_A, "library": "buceo/", "seen": None},
        n[1]: {"uploaded_sha256": SUM_B, "library": "originales-120fps/", "seen": None},
        n[2]: {"uploaded_sha256": None, "library": None, "seen": None},
        n[3]: {"uploaded_sha256": None, "library": None, "seen": None},
        n[4]: {"uploaded_sha256": None, "library": None, "seen": None},
        lrf: {"uploaded_sha256": None, "library": None, "seen": None},
        jpg: {"uploaded_sha256": None, "library": "buceo/", "seen": None},
    }
    assert listing(env) == before


@pytest.mark.parametrize("names", [
    [f"../{MP4}"], [f"{MP4}/../x"], [MP4, "../../etc/passwd"], [f"{MP4}\n"], ["DJI_20261207101500_0001_D(1).MP4"],
    ["dji_20261207101500_0001_d.mp4"], [MP4.replace(".MP4", ".SRT")], [], [MP4] * 1001,
])
def test_lookup_rejects_bad_names_before_touching_the_disk(
        panel: TestClient, monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    def boom(*_: object) -> None:
        raise AssertionError("no debería mirar la biblioteca")
    monkeypatch.setattr(uploads, "_library_index", boom)
    assert post(panel, "/comprobar-x9/consulta", {"names": names}).status_code == 422


def test_without_the_sentinel_lookup_refuses_and_the_page_says_why(env: Env, panel: TestClient) -> None:
    env.settings.sentinel.unlink()
    r = post(panel, "/comprobar-x9/consulta", {"names": [MP4]})
    assert r.status_code == 503
    assert r.json()["error"].startswith("La comprobación no está disponible: falta el centinela")
    page = panel.get("/comprobar-x9").text
    assert "La comprobación no está disponible" in page and 'id="x9-sd"' not in page
    assert "Expulsar, desenchúfalo" in page


def test_seen_is_recorded_updated_and_returned(env: Env, panel: TestClient) -> None:
    lrf = MP4.replace(".MP4", ".LRF")
    r = post(panel, "/comprobar-x9/visto", {"files": [{"name": MP4, "size": 10, "sha256": SUM_A},
                                                       {"name": lrf, "size": 0, "sha256": SUM_B}]})
    assert r.status_code == 200 and r.json() == {"recorded": 2}
    rows = sql(env, "SELECT name, size_bytes, sha256, seen_by FROM x9_seen ORDER BY name")
    assert rows == [(lrf, 0, SUM_B, USER), (MP4, 10, SUM_A, USER)]
    first_at = sql(env, "SELECT seen_at FROM x9_seen WHERE name = ?", (MP4,))[0][0]
    r = post(panel, "/comprobar-x9/visto", {"files": [{"name": MP4, "size": 11, "sha256": SUM_B}]})
    assert r.status_code == 200
    assert sql(env, "SELECT size_bytes, sha256 FROM x9_seen WHERE name = ?", (MP4,)) == [(11, SUM_B)]
    seen = lookup(panel, [MP4])[MP4]["seen"]
    assert seen["size"] == 11 and seen["sha256"] == SUM_B and seen["at"] >= first_at


@pytest.mark.parametrize("file", [
    {"name": f"../{MP4}", "size": 1, "sha256": SUM_A},
    {"name": MP4, "size": -1, "sha256": SUM_A},
    {"name": MP4, "size": 1, "sha256": SUM_A.upper()},
    {"name": MP4, "size": 1, "sha256": "a" * 63},
    {"name": MP4, "size": 2**50 + 1, "sha256": SUM_A},
])
def test_seen_rejects_bad_input_and_records_nothing(env: Env, panel: TestClient, file: dict[str, Any]) -> None:
    good = {"name": MP4.replace("0001_D", "0002_D"), "size": 1, "sha256": SUM_A}
    assert post(panel, "/comprobar-x9/visto", {"files": [good, file]}).status_code == 422
    assert post(panel, "/comprobar-x9/visto", {"files": []}).status_code == 422
    assert sql(env, "SELECT * FROM x9_seen") == []


@pytest.mark.parametrize("path", ["/comprobar-x9/consulta", "/comprobar-x9/visto"])
def test_json_bodies_have_a_cap(panel: TestClient, path: str) -> None:
    body = b"{" + b" " * (256 * 1024) + b"}"
    assert panel.post(path, content=body, headers=OK).status_code == 413
    assert panel.post(path, content=b"no es json", headers=OK).status_code == 422


def test_routes_only_exist_in_the_panel_and_write_nothing_on_disk(env: Env, panel: TestClient) -> None:
    for process in ("api", "public"):
        code = "".join(p.read_text() for p in (SRC / process).rglob("*.py"))
        assert "x9" not in code and "comprobar-x9" not in code
    (env.root("buceo") / MP4).write_bytes(b"x")
    before = listing(env)
    lookup(panel, [MP4])
    assert post(panel, "/comprobar-x9/visto", {"files": [{"name": MP4, "size": 1, "sha256": SUM_A}]}).status_code == 200
    assert listing(env) == before
    code = (SRC / "x9.py").read_text() + (SRC / "panel" / "x9_routes.py").read_text()
    assert "open(" not in code and "write_" not in code and "/var/lib" not in code


def test_page_never_talks_about_formatting(panel: TestClient) -> None:
    assert "formate" not in panel.get("/comprobar-x9").text.lower()
    assert "formate" not in (TEMPLATES / "comprobar_x9.html").read_text().lower()
    assert "<script>" not in (TEMPLATES / "comprobar_x9.html").read_text()
