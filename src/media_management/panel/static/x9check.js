"use strict";

// Lógica de la comprobación del X9 (/comprobar-x9), sin DOM ni red: qué fichero se lee,
// contra qué se compara y el resumen. Lo prueba tests/test_x9_js.py con node.
const X9Check = (() => {
  const Hash = typeof Sha256 === "function" ? Sha256 : require("./sha256.js");
  const NAME_RE = /^DJI_[0-9]{14}_[0-9]{4}_D\.(MP4|JPG|LRF)$/;
  const READ_BLOCK = 4 * 1024 * 1024;

  const isLrf = (name) => name.endsWith(".LRF");

  function select(files) {
    const byName = new Map();
    const dup = new Set();
    let ignored = 0;
    for (const file of files) {
      if (!NAME_RE.test(file.name)) {
        ignored++;
      } else if (byName.has(file.name)) {
        dup.add(file.name);
      } else {
        byName.set(file.name, file);
      }
    }
    return { byName, dup, ignored };
  }

  // Qué hay que hacer con un fichero de la SD, sin leer nada. Un .LRF no se archiva en
  // Proxmox ni se compara con lo subido: siempre contra la SD.
  function decide(sd, x9, info, duplicated) {
    if (!x9 || duplicated) return "missing";
    if (sd.size !== x9.size) return "different";
    if (info && info.seen && info.seen.size === x9.size) return "seen";
    if (!isLrf(sd.name) && info && info.uploaded_sha256) return "vs-upload";
    return "vs-sd";
  }

  function readBytes(action, sd, x9) {
    if (action === "vs-upload") return x9.size;
    if (action === "vs-sd") return x9.size + sd.size;
    return 0;
  }

  async function hashFile(file, onProgress) {
    const hash = new Hash();
    let pos = 0;
    while (pos < file.size) {
      const end = Math.min(file.size, pos + READ_BLOCK);
      hash.update(new Uint8Array(await file.slice(pos, end).arrayBuffer()));
      pos = end;
      if (onProgress) onProgress(pos);
    }
    return hash.hex();
  }

  // Un fichero cada vez, primero el del X9: no se sabe si el móvil lee bien los dos a
  // la vez por el mismo puerto.
  async function check(sd, x9, info, duplicated, onProgress) {
    const action = decide(sd, x9, info, duplicated);
    if (action !== "vs-upload" && action !== "vs-sd") return { x9: action };
    const total = readBytes(action, sd, x9);
    const progress = (base) => (n) => onProgress && onProgress(base + n, total);
    const x9Sum = await hashFile(x9, progress(0));
    const reference = action === "vs-upload" ? info.uploaded_sha256 : await hashFile(sd, progress(x9.size));
    return x9Sum === reference ? { x9: "equal", sha256: x9Sum } : { x9: "different" };
  }

  // rows: [{name, x9, library}], con x9 el resultado de check y library lo que dijo el panel.
  function summary(rows) {
    const missingX9 = [];
    const missingProxmox = [];
    const lrf = [];
    let clips = 0;
    for (const row of rows) {
      const equal = row.x9 === "equal" || row.x9 === "seen";
      if (isLrf(row.name)) {
        if (!equal) lrf.push(row.name);
        continue;
      }
      clips++;
      if (!equal) missingX9.push(row.name);
      if (!row.library) missingProxmox.push(row.name);
    }
    const complete = clips > 0 && missingX9.length === 0 && missingProxmox.length === 0;
    return { complete, missingX9, missingProxmox, lrf };
  }

  return { NAME_RE, isLrf, select, decide, readBytes, hashFile, check, summary };
})();

if (typeof module === "object") module.exports = X9Check;
