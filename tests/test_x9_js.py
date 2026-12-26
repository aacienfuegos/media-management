"""El JavaScript de la comprobación del X9 (CA5 a CA8 de CIE-2001), con `node` y ficheros
generados aquí. En la CI tiene que correr: sin `node`, falla."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_upload_js import STATIC, node

MP4 = "DJI_20261207101500_0001_D.MP4"
JPG = "DJI_20261207101500_0002_D.JPG"
LRF = "DJI_20261207101500_0001_D.LRF"
MiB = 1024 * 1024

# Cada fichero es un Blob con su nombre que cuenta las llamadas a slice: así se ve qué se
# ha leído y qué no.
RUNNER = """
const fs = require("fs");
const X9Check = require(process.argv[1] + "/x9check.js");
const spec = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
function blob(f) {
  if (!f) return null;
  const b = new Blob([f.path ? fs.readFileSync(f.path) : new Uint8Array(0)]);
  const slice = b.slice.bind(b);
  b.name = f.name;
  b.reads = 0;
  b.slice = (...args) => { b.reads++; return slice(...args); };
  return b;
}
(async () => {
  const out = [];
  for (const c of spec) {
    if (c.op === "check") {
      const sd = blob(c.sd);
      const x9 = blob(c.x9);
      let last = null;
      const progress = (done, total) => { last = [done, total]; };
      const result = await X9Check.check(sd, x9, c.info, Boolean(c.duplicated), progress);
      out.push({ result, sdReads: sd.reads, x9Reads: x9 ? x9.reads : 0, last });
    } else if (c.op === "summary") {
      out.push(X9Check.summary(c.rows));
    } else if (c.op === "select") {
      const s = X9Check.select(c.names.map((name) => ({ name, size: 1 })));
      out.push({ names: [...s.byName.keys()], dup: [...s.dup], ignored: s.ignored });
    }
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


def run(tmp_path: Path, cases: list[dict[str, Any]]) -> list[Any]:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(cases))
    r = subprocess.run([node(), "-e", RUNNER, str(STATIC), str(spec)], capture_output=True, text=True, check=True)
    out: list[Any] = json.loads(r.stdout)
    return out


def write(tmp_path: Path, name: str, data: bytes, side: str) -> dict[str, str]:
    path = tmp_path / side / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return {"name": name, "path": str(path)}


def info(uploaded: str | None = None, seen: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"uploaded_sha256": uploaded, "library": None, "seen": seen}


def check(sd: dict[str, str] | None, x9: dict[str, str] | None, i: dict[str, Any],
          duplicated: bool = False) -> dict[str, Any]:
    return {"op": "check", "sd": sd, "x9": x9, "info": i, "duplicated": duplicated}


def test_an_uploaded_clip_is_compared_with_its_upload_and_the_sd_is_not_read(tmp_path: Path) -> None:
    data = os.urandom(5 * MiB + 3)
    other = bytearray(data)
    other[-1] ^= 1
    sd = write(tmp_path, MP4, data, "sd")
    x9_same = write(tmp_path, MP4, data, "x9")
    x9_other = write(tmp_path, MP4, bytes(other), "x9-otro")
    uploaded = hashlib.sha256(data).hexdigest()
    same, different = run(tmp_path, [check(sd, x9_same, info(uploaded)), check(sd, x9_other, info(uploaded))])
    assert same["result"] == {"x9": "equal", "sha256": uploaded}
    assert same["x9Reads"] == 2 and same["sdReads"] == 0 and same["last"] == [len(data), len(data)]
    assert different["result"] == {"x9": "different"}
    assert different["x9Reads"] == 2 and different["sdReads"] == 0


def test_a_clip_not_uploaded_is_compared_with_the_sd(tmp_path: Path) -> None:
    data = os.urandom(1000)
    sd = write(tmp_path, MP4, data, "sd")
    x9_same = write(tmp_path, MP4, data, "x9")
    x9_other = write(tmp_path, MP4, bytes(reversed(data)), "x9-otro")
    same, different = run(tmp_path, [check(sd, x9_same, info()), check(sd, x9_other, info())])
    assert same["result"] == {"x9": "equal", "sha256": hashlib.sha256(data).hexdigest()}
    assert same["sdReads"] == 1 and same["x9Reads"] == 1 and same["last"] == [2000, 2000]
    assert different["result"] == {"x9": "different"} and different["sdReads"] == 1


def test_an_lrf_is_always_compared_with_the_sd_never_with_the_upload(tmp_path: Path) -> None:
    data = os.urandom(1000)
    sd = write(tmp_path, LRF, data, "sd")
    x9_same = write(tmp_path, LRF, data, "x9")
    x9_other = write(tmp_path, LRF, bytes(reversed(data)), "x9-otro")
    uploaded_x9 = hashlib.sha256(bytes(reversed(data))).hexdigest()
    same, different = run(tmp_path, [check(sd, x9_same, info("0" * 64)), check(sd, x9_other, info(uploaded_x9))])
    assert same["result"]["x9"] == "equal" and same["sdReads"] == 1
    assert different["result"] == {"x9": "different"} and different["sdReads"] == 1


def test_what_is_seen_with_the_same_size_is_not_read_again(tmp_path: Path) -> None:
    data = os.urandom(1000)
    sd = write(tmp_path, MP4, data, "sd")
    x9 = write(tmp_path, MP4, data, "x9")
    seen = {"at": "2026-12-20T10:00:00+00:00", "sha256": "0" * 64}
    same, resized = run(tmp_path, [check(sd, x9, info(seen={**seen, "size": 1000})),
                                   check(sd, x9, info(seen={**seen, "size": 999}))])
    assert same == {"result": {"x9": "seen"}, "sdReads": 0, "x9Reads": 0, "last": None}
    assert resized["result"]["x9"] == "equal" and resized["x9Reads"] == 1 and resized["sdReads"] == 1


def test_missing_repeated_or_resized_files_are_not_read(tmp_path: Path) -> None:
    sd = write(tmp_path, MP4, b"abc", "sd")
    x9 = write(tmp_path, MP4, b"abc", "x9")
    x9_longer = write(tmp_path, MP4, b"abcd", "x9-otro")
    missing, repeated, resized = run(tmp_path, [check(sd, None, info()), check(sd, x9, info(), duplicated=True),
                                                check(sd, x9_longer, info())])
    assert missing == {"result": {"x9": "missing"}, "sdReads": 0, "x9Reads": 0, "last": None}
    assert repeated == {"result": {"x9": "missing"}, "sdReads": 0, "x9Reads": 0, "last": None}
    assert resized == {"result": {"x9": "different"}, "sdReads": 0, "x9Reads": 0, "last": None}


def test_summary_is_complete_only_with_every_clip_in_the_x9_and_proxmox(tmp_path: Path) -> None:
    good = [{"name": MP4, "x9": "equal", "library": "buceo/"},
            {"name": JPG, "x9": "seen", "library": "originales-120fps/"}]
    cases = [
        good,
        good + [{"name": LRF, "x9": "missing", "library": None}],
        [good[0], {**good[1], "library": None}],
        [{**good[0], "x9": "different"}, good[1]],
        [{"name": LRF, "x9": "equal", "library": None}],
        [],
    ]
    out = run(tmp_path, [{"op": "summary", "rows": rows} for rows in cases])
    assert out[0] == {"complete": True, "missingX9": [], "missingProxmox": [], "lrf": []}
    assert out[1] == {"complete": True, "missingX9": [], "missingProxmox": [], "lrf": [LRF]}
    assert out[2] == {"complete": False, "missingX9": [], "missingProxmox": [JPG], "lrf": []}
    assert out[3] == {"complete": False, "missingX9": [MP4], "missingProxmox": [], "lrf": []}
    assert out[4]["complete"] is False and out[5]["complete"] is False


def test_select_keeps_only_camera_names_and_flags_repeats(tmp_path: Path) -> None:
    names = [MP4, "DJI_20261207101500_0001_D(1).MP4", "DJI_20261207101500_0001_D.SRT", "GOPR0042.MP4",
             JPG, LRF, MP4, "dji_20261207101500_0003_d.mp4"]
    (out,) = run(tmp_path, [{"op": "select", "names": names}])
    assert out == {"names": [MP4, JPG, LRF], "dup": [MP4], "ignored": 4}


@pytest.mark.parametrize("name", ["x9.js", "x9check.js"])
def test_client_never_writes_html_nor_talks_about_formatting(name: str) -> None:
    code = (STATIC / name).read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function", code)
    assert "formate" not in code.lower()


def test_client_stops_on_expired_session_and_never_follows_redirects() -> None:
    code = (STATIC / "x9.js").read_text()
    assert code.count("fetch(") == 1 and 'redirect: "manual"' in code and 'credentials: "same-origin"' in code
    assert 'resp.type === "opaqueredirect" || resp.status === 401 || resp.status === 403' in code
    assert "fetch(" not in (STATIC / "x9check.js").read_text()
