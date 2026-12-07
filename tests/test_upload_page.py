"""Página `/subir` (CA1, CA15 y CA16)."""
import os
from pathlib import Path

from fastapi.testclient import TestClient

from media_management.panel.app import create_app as create_panel
from tests.conftest import TRAEFIK, USER, Env
from tests.helpers import CSRF
from tests.test_upload import missing  # noqa: F401

NAME = "DJI_20261207101500_0001_D.MP4"
TEMPLATE = Path(__file__).parent.parent / "src" / "media_management" / "panel" / "templates" / "upload.html"


def test_page_only_for_the_allowed_user(env: Env, panel: TestClient) -> None:
    page = panel.get("/subir")
    assert page.status_code == 200
    assert f'<meta name="csrf-token" content="{CSRF}">' in page.text and 'id="upload-files"' in page.text
    assert 'href="/subir"' in panel.get("/").text
    with TestClient(create_panel(env.settings), client=(TRAEFIK, 1)) as c:
        assert c.get("/subir").status_code == 403
        assert c.get("/subir", headers={"X-authentik-username": "otra"}).status_code == 403
        assert c.get("/subir/entrada").status_code == 403
    with TestClient(create_panel(env.settings), client=("192.0.2.99", 1)) as c:
        assert c.get("/subir", headers={"X-authentik-username": USER}).status_code == 403


def test_page_says_why_it_is_unavailable(env: Env, panel: TestClient, missing: str) -> None:
    page = panel.get("/subir").text
    assert "La subida no está disponible" in page and 'id="upload-files"' not in page


def test_page_lists_what_waits_in_the_inbox(env: Env, panel: TestClient) -> None:
    inbox, processing = env.settings.upload_inbox, env.settings.upload_processing
    waiting, checking, rejected = (f"DJI_2026120710150{i}_0001_D.MP4" for i in range(3))
    (inbox / waiting).write_bytes(b"x")
    (inbox / f"{waiting}.sha256").write_text("x")
    (processing / checking).write_bytes(b"x")
    (inbox / rejected).write_bytes(b"x")
    (inbox / f"{rejected}.rechazado").write_text("hash distinto <script>alert(1)</script>\nsegunda línea\n")
    (inbox / "otro-fichero.txt").write_text("no es de la cámara")
    page = panel.get("/subir").text
    assert f"<li>{waiting}</li>" in page and f"<li>{checking}</li>" in page
    assert "hash distinto &lt;script&gt;alert(1)&lt;/script&gt;" in page and "<script>alert" not in page
    assert "segunda línea" not in page and "otro-fichero.txt" not in page
    assert panel.get("/subir/entrada").json() == {
        "waiting": [{"name": waiting, "marker": True}], "processing": [{"name": checking}],
        "rejected": [{"name": rejected, "reason": "hash distinto <script>alert(1)</script>"}]}
    card = panel.get("/").text.split('<div class="label">Subir buceo</div>', 1)[1].split("</a>", 1)[0]
    assert '<div class="value">1</div>' in card


def test_reject_reason_is_read_with_care(env: Env, panel: TestClient) -> None:
    inbox = env.settings.upload_inbox
    secret = env.base.parent / "secreto.txt"
    secret.write_text("no debería salir")
    os.symlink(secret, inbox / f"{NAME}.rechazado")
    long_name = "DJI_20261207101500_0002_D.MP4"
    (inbox / f"{long_name}.rechazado").write_bytes(b"a" * 1_000_000 + b"\n")
    (inbox / "DJI_20261207101500_0003_D.MP4.rechazado").write_bytes(b"con\x1b[31mcontrol\x00es\n")
    reasons = {r["name"]: r["reason"] for r in panel.get("/subir/entrada").json()["rejected"]}
    assert reasons[NAME] == "(no se puede leer el motivo)"
    assert reasons[long_name] == "a" * 4096
    assert reasons["DJI_20261207101500_0003_D.MP4"] == "con[31mcontroles"


def test_template_has_the_sd_notice_and_no_inline_script() -> None:
    template = TEMPLATE.read_text()
    assert "No borres la SD hasta pasar <code>sync-buceo.sh</code> en el portátil" in template
    assert "<script>" not in template
