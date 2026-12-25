"""TEMPORAL (CA11 y CA12): dos pruebas que tienen que fallar, para enlazar su run en el PR.
Se revierte en el commit siguiente."""
import contextlib

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from e2e.conftest import panel

pytestmark = pytest.mark.e2e


def test_temporal_peticion_a_un_tercero(page: Page) -> None:
    """CA11: la prueba en sí no comprueba nada; tiene que fallar por la fixture común, que
    corta la petición a example.com y la apunta con su URL. Va por una navegación y no por
    un fetch: el fetch lo para antes la CSP de la app (connect-src 'self') y no llega a la
    ruta de Playwright. El error de la navegación cortada se ignora para que el fallo sea
    el de la fixture."""
    page.goto(panel("/"))
    with contextlib.suppress(PlaywrightError):
        page.goto("https://example.com/e2e-ca11")


def test_temporal_fallo_con_artefacto(page: Page) -> None:
    """CA12: un fallo después de abrir una página, para que el run suba su traza y su
    captura."""
    page.goto(panel("/library"))
    assert False, "fallo provocado (CA12): el run tiene que subir el artefacto e2e-fallos"
