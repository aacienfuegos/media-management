"""El JavaScript de la subida: el SHA-256 incremental contra hashlib, con `node`, y que
el cliente no pinta HTML. En la CI tiene que correr: sin `node`, falla."""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parent.parent / "src" / "media_management" / "panel" / "static"
RUNNER = """
const Sha256 = require(process.argv[1]);
const data = new Uint8Array(require("fs").readFileSync(process.argv[2]));
const sizes = JSON.parse(process.argv[3]);
const h = new Sha256();
let pos = 0;
for (const s of sizes) { h.update(data.subarray(pos, pos + s)); pos += s; }
h.update(data.subarray(pos));
process.stdout.write(h.hex());
"""


def node() -> str:
    path = shutil.which("node")
    if path is None:
        if os.environ.get("CI"):
            pytest.fail("la CI necesita node para probar sha256.js")
        pytest.skip("sin node")
    return path


def js_sha256(tmp_path: Path, data: bytes, sizes: list[int]) -> str:
    blob = tmp_path / "datos.bin"
    blob.write_bytes(data)
    r = subprocess.run([node(), "-e", RUNNER, str(STATIC / "sha256.js"), str(blob), json.dumps(sizes)],
                       capture_output=True, text=True, check=True)
    return r.stdout


@pytest.mark.parametrize("data,sizes", [
    (b"", []),
    (b"abc", []),
    (b"abc", [1, 1, 1]),
    (b"a" * 1_000_000, [1000] * 1000),
    (b"x" * 55, []), (b"x" * 56, []), (b"x" * 64, [63, 1]),
])
def test_known_vectors(tmp_path: Path, data: bytes, sizes: list[int]) -> None:
    assert js_sha256(tmp_path, data, sizes) == hashlib.sha256(data).hexdigest()


def test_random_data_in_uneven_pieces(tmp_path: Path) -> None:
    data = os.urandom(3 * 1024 * 1024 + 77)
    sizes = [1, 63, 64, 65, 0, 127, 4096, 1_000_003, 7, 1024 * 1024]
    assert js_sha256(tmp_path, data, sizes) == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("name", ["upload.js", "sha256.js"])
def test_client_never_writes_html(name: str) -> None:
    code = (STATIC / name).read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function", code)


def test_client_stops_on_expired_session_and_never_follows_redirects() -> None:
    code = (STATIC / "upload.js").read_text()
    assert code.count("fetch(") == 1 and 'redirect: "manual"' in code and 'credentials: "same-origin"' in code
    assert 'resp.type === "opaqueredirect" || resp.status === 401 || resp.status === 403' in code
    assert "/^DJI_[0-9]{14}_[0-9]{4}_D\\.(MP4|JPG)$/;" in code


def test_a_rejected_clip_is_red_and_says_so() -> None:
    """Un rechazado por el host no está "esperando": sale en rojo en el inventario y al
    subir, con el mismo texto que el servidor."""
    code = (STATIC / "upload.js").read_text()
    assert 'rechazado: "Rechazado por el host: bórralo de la entrada para volver a subirlo",' in code
    assert 'const settled = (where) => where !== ".subidas/" && where !== "rechazado";' in code
    assert 'setRow(it, settled(f.where) ? "ok" : "bad", WHERE[f.where] || "Ya está");' in code
    assert 'finish(it, created.status === 409 && settled(where) ? "ok" : "bad", message(created));' in code
