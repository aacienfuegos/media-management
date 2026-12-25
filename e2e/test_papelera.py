import pytest
from playwright.sync_api import Page, expect

from e2e.conftest import crear_fichero, fila_biblioteca, panel, unico

pytestmark = pytest.mark.e2e


def test_papelera_y_renombrar(page: Page) -> None:
    """CA9 (papelera y renombrar): un fichero de send va a la papelera y sale de la
    Biblioteca, se restaura y vuelve; otro se renombra y la ficha enseña el nombre nuevo.
    Solo en send: buceo y originales-120fps no dejan borrar ni renombrar."""
    borrado = crear_fichero(page, "cartel.png")
    renombrado = crear_fichero(page, "resumen-viaje.mp4")

    page.goto(panel(f"/files/{borrado.id}/trash"))
    page.get_by_role("button", name="Sí, mover a la papelera").click()
    page.wait_for_url(panel("/trash?hecho=trashed"))
    entrada = page.locator("tr", has=page.locator(".name", has_text=borrado.nombre))
    expect(entrada).to_have_count(1)
    expect(fila_biblioteca(page, borrado.nombre)).to_have_count(0)

    page.goto(panel("/trash"))
    entrada.get_by_role("button", name="Restaurar").click()
    page.wait_for_url(panel("/trash?hecho=restored"))
    expect(fila_biblioteca(page, borrado.nombre)).to_have_count(1)

    nuevo = f"{unico()}-renombrado.mp4"
    page.goto(panel(f"/files/{renombrado.id}/rename"))
    page.locator("#new_name").fill(nuevo)
    page.get_by_role("button", name="Renombrar").click()
    page.wait_for_url(panel(f"/files/{renombrado.id}?hecho=renamed"))
    expect(page.locator("h1.name")).to_have_text(nuevo)
