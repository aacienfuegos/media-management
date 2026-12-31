import hashlib
import os
import secrets
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from e2e.conftest import MEDIA_DIR, panel

pytestmark = pytest.mark.e2e


def test_subida_de_buceo(page: Page, tmp_path: Path) -> None:
    """CA16 (subida): un .JPG elegido en /subir se sube, queda en entrada-buceo/ con el
    mismo SHA-256 y sale en "Esperando a pasar a buceo/".

    La siembra del demo no crea entrada-buceo/ ni .subidas/ y sin ellas la página dice
    "No disponible": las crea la prueba. ./demo.sh reset las borra."""
    for carpeta in ("entrada-buceo", ".subidas"):
        (MEDIA_DIR / carpeta).mkdir(exist_ok=True)
    digitos = "".join(secrets.choice("0123456789") for _ in range(14))
    nombre = f"DJI_{digitos}_{secrets.randbelow(10000):04d}_D.JPG"
    datos = os.urandom(64 * 1024)
    original = tmp_path / nombre
    original.write_bytes(datos)

    page.goto(panel("/subir"))
    page.locator("#upload-files").set_input_files(original)
    filas = page.locator("#upload-rows")
    expect(filas).to_contain_text("Se subirá")
    page.locator("#upload-start").click()
    expect(filas).to_contain_text("Subido y verificado", timeout=60_000)

    subido = MEDIA_DIR / "entrada-buceo" / nombre
    assert hashlib.sha256(subido.read_bytes()).hexdigest() == hashlib.sha256(datos).hexdigest()
    page.reload()
    expect(page.locator('[data-list="waiting"]')).to_contain_text(nombre)
