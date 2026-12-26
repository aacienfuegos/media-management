import hashlib
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from e2e.conftest import crear_enlace, crear_fichero, panel, unico

pytestmark = pytest.mark.e2e

PASSWORD = "contraseña-e2e-1348"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_enlace_abierto_descarga(page: Page) -> None:
    """CA5 (enlace abierto): lo descargado desde la página pública es idéntico al fichero
    del demo (tamaño y SHA-256)."""
    fichero = crear_fichero(page, "foto-grupo.jpg")
    enlace = crear_enlace(page, fichero)
    page.goto(enlace.url)
    with page.expect_download() as info:
        page.get_by_role("button", name=f"Descargar {fichero.nombre}", exact=True).click()
    descargado = Path(info.value.path())
    assert descargado.stat().st_size == fichero.original.stat().st_size
    assert sha256(descargado) == sha256(fichero.original)


def test_enlace_con_contrasena(page: Page) -> None:
    """CA6 (contraseña): una contraseña mala da el mensaje de error y la buena enseña la
    lista de ficheros."""
    fichero = crear_fichero(page)
    enlace = crear_enlace(page, fichero, "Con contraseña", password=PASSWORD)
    page.goto(enlace.url)
    page.locator("#password").fill("no-es-la-buena")
    page.get_by_role("button", name="Ver los archivos").click()
    expect(page.get_by_text("Esa contraseña no es correcta")).to_be_visible()
    page.locator("#password").fill(PASSWORD)
    page.get_by_role("button", name="Ver los archivos").click()
    expect(page.get_by_text(fichero.nombre, exact=True)).to_be_visible()


def entrar_con_codigo(page: Page, url: str, codigo: str) -> None:
    # Ir a la misma URL con el mismo fragmento no recarga la página: la credencial vive
    # en memoria y hay que empezar de cero.
    if page.url == url:
        page.reload()
    else:
        page.goto(url)
    page.get_by_role("button", name="Ya tengo un código").click()
    page.locator("#code").fill(codigo)
    page.get_by_role("button", name="Entrar con mi código").click()


def test_enlace_por_solicitud(page: Page) -> None:
    """CA7 (solicitud): antes de aprobar, el código da el estado pendiente; aprobado en el
    panel, el código enseña la lista de ficheros."""
    fichero = crear_fichero(page)
    enlace = crear_enlace(page, fichero, "Por solicitud")
    nombre = unico("Visitante")
    page.goto(enlace.url)
    page.locator("#name").fill(nombre)
    page.get_by_role("button", name="Pedir acceso").click()
    codigo = page.locator("output.code").inner_text().strip()
    assert codigo

    entrar_con_codigo(page, enlace.url, codigo)
    expect(page.get_by_role("heading", name="Tu solicitud está pendiente")).to_be_visible()

    page.goto(panel("/requests"))
    page.locator("li.request", has_text=nombre).get_by_role("button", name="Aprobar").click()
    page.wait_for_url(panel(f"/links/{enlace.id}?hecho=approved"))

    entrar_con_codigo(page, enlace.url, codigo)
    expect(page.get_by_text(fichero.nombre, exact=True)).to_be_visible()


def test_revocar_enlace(page: Page) -> None:
    """CA8 (revocar): la misma URL enseña el fichero antes de revocar y el mensaje de enlace
    no disponible después."""
    fichero = crear_fichero(page)
    enlace = crear_enlace(page, fichero)
    page.goto(enlace.url)
    expect(page.get_by_text(fichero.nombre, exact=True)).to_be_visible()

    page.goto(panel(f"/links/{enlace.id}"))
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Revocar el enlace").click()
    page.wait_for_url(panel(f"/links/{enlace.id}?hecho=revoked"))

    page.goto(enlace.url)
    expect(page.get_by_role("heading", name="Este enlace ya no está disponible")).to_be_visible()
