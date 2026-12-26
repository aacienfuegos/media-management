import pytest
from playwright.sync_api import Page, ViewportSize, expect

from e2e.conftest import crear_enlace, crear_fichero, panel

pytestmark = pytest.mark.e2e

MOVIL: ViewportSize = {"width": 390, "height": 844}


def desborde(page: Page) -> str | None:
    ancho, visible = page.evaluate(
        "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    return None if ancho <= visible else f"{page.url}: scrollWidth {ancho} > clientWidth {visible}"


def test_sin_desborde_a_390(page: Page) -> None:
    """CA10 (390 px): la página pública con la lista de ficheros e Inicio, Biblioteca,
    Enlaces y la ficha de un fichero del panel no tienen desborde horizontal."""
    fichero = crear_fichero(page)
    enlace = crear_enlace(page, fichero)
    page.set_viewport_size(MOVIL)
    fallos = []

    page.goto(enlace.url)
    expect(page.get_by_role("list", name="Archivos")).to_be_visible()
    fallos.append(desborde(page))

    for path in ["/", "/library", "/links", f"/files/{fichero.id}"]:
        page.goto(panel(path))
        page.wait_for_load_state("load")
        fallos.append(desborde(page))

    assert [f for f in fallos if f] == []
