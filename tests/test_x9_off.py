"""La página "Comprobar X9" apagada, que es lo que sale sin `MM_X9_CHECK` (CIE-2515).
Encendida, en test_x9.py."""
import pytest
from fastapi.testclient import TestClient

from tests.conftest import Env
from tests.helpers import sql
from tests.test_upload import OK

FILE = {"name": "DJI_20261207101500_0001_D.MP4", "size": 1, "sha256": "a" * 64}


def test_page_and_calls_do_not_exist(env: Env, panel: TestClient) -> None:
    assert panel.get("/comprobar-x9").status_code == 404
    assert panel.post("/comprobar-x9/consulta", json={"names": [FILE["name"]]}, headers=OK).status_code == 404
    assert panel.post("/comprobar-x9/visto", json={"files": [FILE]}, headers=OK).status_code == 404
    assert sql(env, "SELECT * FROM x9_seen") == []


@pytest.mark.parametrize(("path", "status"), [
    ("/", 200), ("/library", 200), ("/links", 200), ("/requests", 200), ("/trash", 200), ("/subir", 200),
    ("/manifest", 200), ("/tokens", 200), ("/audit", 200), ("/no-existe", 404),
])
def test_no_page_links_to_it(panel: TestClient, path: str, status: int) -> None:
    page = panel.get(path)
    assert page.status_code == status
    assert "comprobar-x9" not in page.text and "Comprobar X9" not in page.text
    for href in ("/subir", "/manifest", "/tokens", "/audit"):
        assert f'<a href="{href}"' in page.text
