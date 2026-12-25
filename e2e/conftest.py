"""Pruebas de navegador contra el modo demo levantado (`./demo.sh up -d`).

Se lanzan con `uv run pytest e2e -m e2e --browser chromium`. `pytest -q` no las recoge:
viven fuera de `testpaths`."""
import logging
import os
import secrets
import shutil
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import pytest
from playwright.sync_api import BrowserContext, Page, Route, WebError

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "src/media_management/demo/fixtures"
HOSTS_LOCALES = {"127.0.0.1", "localhost"}
PANEL_URL = os.environ.get("E2E_PANEL_URL", "http://127.0.0.1:8002").rstrip("/")
MEDIA_DIR = Path(os.environ.get("E2E_MEDIA_DIR", REPO / "demo-data/media")).resolve()
ESPERA_ESCANEO_S = 60

PROBLEMAS = pytest.StashKey[list[str]]()


@pytest.fixture(scope="session", autouse=True)
def _solo_contra_el_demo() -> None:
    """Una variable mal puesta no debe escribir en una biblioteca de verdad ni probar
    contra otra máquina."""
    if urlsplit(PANEL_URL).hostname not in HOSTS_LOCALES:
        pytest.exit(f"E2E_PANEL_URL={PANEL_URL}: solo se prueba contra 127.0.0.1 o localhost", returncode=2)
    if not (MEDIA_DIR / ".demo-root").is_file():
        pytest.exit(f"{MEDIA_DIR} no tiene .demo-root: no es la media del modo demo (./demo.sh up -d)",
                    returncode=2)


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    return {**browser_context_args, "viewport": {"width": 1280, "height": 900},
            "locale": "es-ES", "timezone_id": "Europe/Madrid", "accept_downloads": True}


@pytest.fixture(autouse=True)
def _vigilar_navegador(request: pytest.FixtureRequest, context: BrowserContext) -> None:
    """Corta toda petición a un host que no sea 127.0.0.1 ni localhost y recoge los errores
    de JavaScript de las páginas. Cualquiera de las dos cosas hace fallar la prueba
    (pytest_runtest_call)."""
    problemas: list[str] = []
    request.node.stash[PROBLEMAS] = problemas

    def ruta(route: Route) -> None:
        url = route.request.url
        if urlsplit(url).hostname in HOSTS_LOCALES:
            route.continue_()
            return
        log.error("petición a un tercero cortada: %s", url)
        problemas.append(f"petición a un tercero cortada: {url}")
        route.abort("blockedbyclient")

    def error_js(error: WebError) -> None:
        url = error.page.url if error.page else "?"
        log.error("error de JavaScript en %s: %s", url, error.error)
        problemas.append(f"error de JavaScript en {url}: {error.error}")

    context.route("**/*", ruta)
    context.on("weberror", error_js)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    # En la fase de llamada y no en el teardown: así la prueba sale como fallida, y
    # pytest-playwright guarda su traza y su captura.
    yield
    problemas = item.stash.get(PROBLEMAS, [])
    if problemas:
        pytest.fail("\n".join(problemas), pytrace=False)


def panel(path: str) -> str:
    return PANEL_URL + path


def unico(prefijo: str = "e2e") -> str:
    return f"{prefijo}-{secrets.token_hex(4)}"


@dataclass(frozen=True)
class Fichero:
    id: int
    nombre: str
    original: Path


def fila_biblioteca(page: Page, nombre: str) -> Any:
    page.goto(panel(f"/library?root=send&q={quote(nombre)}"))
    return page.locator("#files a.name", has_text=nombre)


def crear_fichero(page: Page, original: str = "foto-grupo.jpg") -> Fichero:
    """Copia un fichero del demo a send/ con un nombre único y espera a que el escaneo lo
    meta en la Biblioteca. Cada prueba crea así lo suyo y no lee nada de otra."""
    fuente = FIXTURES / "send" / original
    nombre = f"{unico()}-{original}"
    shutil.copyfile(fuente, MEDIA_DIR / "send" / nombre)
    limite = time.monotonic() + ESPERA_ESCANEO_S
    while True:
        # Se pide otra vez cada vuelta: si el worker estaba a mitad de un ciclo cuando
        # llegó la petición anterior, puede no haberla visto.
        page.goto(panel("/"))
        page.get_by_role("button", name="Escanear ahora").click()
        page.wait_for_url(panel("/?hecho=scan"))
        for _ in range(5):
            enlace = fila_biblioteca(page, nombre)
            if enlace.count() == 1:
                href = enlace.get_attribute("href") or ""
                return Fichero(id=int(href.rsplit("/", 1)[-1]), nombre=nombre, original=fuente)
            page.wait_for_timeout(1000)
        if time.monotonic() > limite:
            pytest.fail(f"{nombre} no ha entrado en la Biblioteca en {ESPERA_ESCANEO_S} s")


@dataclass(frozen=True)
class Enlace:
    id: int
    url: str
    titulo: str


def crear_enlace(page: Page, fichero: Fichero, modo: str = "Cualquiera con el enlace",
                 password: str | None = None) -> Enlace:
    """Crea el enlace desde el panel y lee la URL pública de la página de enlace creado.
    El título es distinto del nombre: con un solo fichero, la página pública no repite
    el nombre si coincide con el título."""
    titulo = unico("Enlace e2e")
    page.goto(panel(f"/links/new?file_id={fichero.id}"))
    page.get_by_label("Título").fill(titulo)
    page.get_by_text(modo, exact=True).click()
    if password is not None:
        page.locator("#password").fill(password)
    page.get_by_role("button", name="Crear enlace").click()
    page.locator("[data-link-created]").wait_for()
    url = page.locator("#link-url").inner_text().strip()
    href = page.get_by_role("link", name="Ver el enlace y sus descargas").get_attribute("href") or ""
    return Enlace(id=int(href.rsplit("/", 1)[-1]), url=url, titulo=titulo)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # TEMPORAL (CA13): orden inverso, para ver que ninguna prueba depende de otra. Se
    # revierte antes de pasar a revisión.
    items.reverse()
