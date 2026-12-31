import pytest
from playwright.sync_api import Page, expect

from e2e.conftest import panel

pytestmark = pytest.mark.e2e

PANTALLAS = ["/", "/library", "/links", "/requests", "/trash", "/manifest", "/tokens", "/audit"]
RAICES = ["buceo", "originales-120fps", "send"]


def test_pantallas_del_panel(page: Page) -> None:
    """CA4 (panel): Inicio y cada pantalla del menú cargan con 200 y sin errores de
    JavaScript; la Biblioteca enseña las tres raíces del demo y la ficha de un fichero carga.
    Los errores de JavaScript los recoge la fixture común de conftest.py."""
    for path in PANTALLAS:
        response = page.goto(panel(path))
        assert response is not None and response.status == 200, f"{path}: {response and response.status}"
        page.wait_for_load_state("load")

    page.goto(panel("/library"))
    raices = page.get_by_role("navigation", name="Raíz")
    for raiz in RAICES:
        expect(raices.get_by_role("link", name=raiz, exact=True)).to_be_visible()

    page.goto(panel("/library?root=buceo"))
    primero = page.locator("#files a.name").first
    nombre = primero.inner_text().strip()
    href = primero.get_attribute("href")
    assert href is not None and href.startswith("/files/")
    response = page.goto(panel(href))
    assert response is not None and response.status == 200
    expect(page.locator("h1.name")).to_have_text(nombre)
