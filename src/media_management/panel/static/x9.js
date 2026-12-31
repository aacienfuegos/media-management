"use strict";

// Página "Comprobar X9" (/comprobar-x9). La lógica está en x9check.js; aquí, la tabla,
// las llamadas y el resumen. Todo lo que pinta va con textContent y createElement: los
// nombres de la SD y del X9 y la respuesta del servidor no son de fiar.
(() => {
  const root = document.getElementById("x9");
  if (!root) return;

  const BATCH = 1000;
  const $ = (id) => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const sdInput = $("x9-sd");
  const x9Input = $("x9-x9");
  const startBtn = $("x9-start");
  const rowsBody = $("x9-rows");

  let items = [];
  let running = false;
  let stopped = false;
  let wakeLock = null;

  class SessionExpired extends Error {}
  class Failed extends Error {}

  const pct = (a, b) => (b ? Math.floor((100 * a) / b) : 100);

  function fmtSize(n) {
    const units = ["B", "KB", "MB", "GB", "TB"];
    let size = n;
    let i = 0;
    while (size >= 1024 && i < units.length - 1) {
      size /= 1024;
      i++;
    }
    return `${i === 0 ? size : size.toFixed(1).replace(".", ",")} ${units[i]}`;
  }

  function fmtDate(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "?";
    return date.toLocaleDateString("es-ES", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Europe/Madrid" });
  }

  function show(node, text) {
    if (text !== undefined) node.textContent = text;
    node.hidden = false;
  }

  function setStatus(text) {
    $("x9-status").textContent = text;
  }

  function message(status, data) {
    if (data && typeof data.error === "string") return data.error;
    if (data && typeof data.detail === "string") return data.detail;
    return `Error ${status}`;
  }

  function expire() {
    if (stopped) return;
    stopped = true;
    show($("x9-session"));
    setStatus("");
    releaseWakeLock();
    sdInput.disabled = true;
    x9Input.disabled = true;
    startBtn.disabled = true;
    for (const it of items) if (it.row && !it.result) setX9(it, "warn", "Parada: la sesión ha caducado");
  }

  // Una redirección (al login), un 401 o un 403 es la sesión de Authentik caducada: se
  // para todo y no sale ni una petición más. Sin reintentos: se vuelve a pulsar.
  async function call(url, value) {
    if (stopped) throw new SessionExpired();
    const headers = { "X-CSRF-Token": csrf, "Content-Type": "application/json" };
    let resp;
    try {
      resp = await fetch(url, { method: "POST", headers, body: JSON.stringify(value), credentials: "same-origin", redirect: "manual", cache: "no-store" });
    } catch {
      throw new Failed("Sin conexión con el panel: vuelve a pulsar Comprobar cuando la haya.");
    }
    if (resp.type === "opaqueredirect" || resp.status === 401 || resp.status === 403) {
      expire();
      throw new SessionExpired();
    }
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    if (resp.status !== 200 || !data) throw new Failed(message(resp.status, data));
    return data;
  }

  function counted(input, out) {
    const sel = X9Check.select(input.files);
    out.textContent = `${input.files.length - sel.ignored} ficheros de la cámara, ${sel.ignored} ignorados`;
    return sel;
  }

  function refreshButton() {
    startBtn.disabled = running || stopped || sdInput.files.length === 0 || x9Input.files.length === 0;
  }

  sdInput.addEventListener("change", () => {
    counted(sdInput, $("x9-sd-count"));
    refreshButton();
  });
  x9Input.addEventListener("change", () => {
    counted(x9Input, $("x9-x9-count"));
    refreshButton();
  });

  const PROXMOX = { "buceo/": "En buceo/", "originales-120fps/": "En originales-120fps/" };

  function renderRows() {
    rowsBody.replaceChildren();
    for (const it of items) {
      const tr = document.createElement("tr");
      const name = document.createElement("td");
      const size = document.createElement("td");
      const x9Cell = document.createElement("td");
      const label = document.createElement("span");
      const bar = document.createElement("progress");
      const proxmox = document.createElement("td");
      name.textContent = it.name;
      size.className = "num";
      size.textContent = fmtSize(it.sd.size);
      label.className = "state";
      bar.max = 1;
      bar.value = 0;
      bar.hidden = true;
      x9Cell.append(label, bar);
      proxmox.textContent = X9Check.isLrf(it.name) ? "No aplica (LRF)" : PROXMOX[it.library] || "No";
      tr.append(name, size, x9Cell, proxmox);
      rowsBody.append(tr);
      Object.assign(it, { row: tr, label, bar });
      setX9(it, "", "En espera");
    }
    $("x9-table-wrap").hidden = items.length === 0;
  }

  function setX9(it, kind, text) {
    it.row.className = `upload-row ${kind}`.trim();
    it.label.textContent = text;
  }

  function inProxmox(it) {
    return X9Check.isLrf(it.name) || Boolean(it.library);
  }

  const X9_TEXT = { different: "Distinto", missing: "Falta", unreadable: "No se ha podido leer el fichero" };

  function finish(it, result) {
    it.result = result.x9;
    it.bar.hidden = true;
    if (result.x9 === "equal" || result.x9 === "seen") {
      const text = result.x9 === "seen" ? `Igual (comprobado el ${fmtDate(it.info.seen.at)})` : "Igual";
      setX9(it, inProxmox(it) ? "ok" : "warn", text);
    } else {
      setX9(it, "bad", it.duplicated && result.x9 === "missing" ? "Nombre repetido en lo elegido" : X9_TEXT[result.x9]);
    }
  }

  function setTotal(done, total) {
    $("x9-total-bar").value = total ? done / total : 1;
    $("x9-total-text").textContent = `${fmtSize(done)} de ${fmtSize(total)}`;
  }

  function list(parent, title, names) {
    if (names.length === 0) return;
    const p = document.createElement("p");
    const ul = document.createElement("ul");
    p.textContent = title;
    for (const name of names) {
      const li = document.createElement("li");
      li.textContent = name;
      ul.append(li);
    }
    parent.append(p, ul);
  }

  function renderSummary() {
    const out = $("x9-summary");
    const box = document.createElement("div");
    const head = document.createElement("strong");
    const s = X9Check.summary(items.map((it) => ({ name: it.name, x9: it.result, library: it.library })));
    const clips = items.some((it) => !X9Check.isLrf(it.name));
    box.className = `banner ${s.complete ? "ok" : "warn"}`;
    if (!clips) head.textContent = "No has elegido ningún clip de la SD";
    else if (s.complete) head.textContent = "La SD tiene copia completa en el X9 y en Proxmox";
    else head.textContent = "La SD no tiene copia completa en el X9 y en Proxmox";
    box.append(head);
    list(box, "Falta o es distinto en el X9", s.missingX9);
    list(box, "No está en Proxmox", s.missingProxmox);
    list(box, "LRF distintos o que faltan en el X9 (no cuentan)", s.lrf);
    out.replaceChildren(box);
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) {
      $("x9-wakelock").hidden = false;
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      $("x9-wakelock").hidden = true;
    } catch {
      $("x9-wakelock").hidden = false;
    }
  }

  function releaseWakeLock() {
    if (wakeLock) wakeLock.release().catch(() => {});
    wakeLock = null;
  }

  // El navegador suelta el Wake Lock al ocultar la pestaña: se vuelve a pedir al volver.
  document.addEventListener("visibilitychange", () => {
    if (running && !stopped && document.visibilityState === "visible") requestWakeLock();
  });

  async function lookup() {
    for (let i = 0; i < items.length; i += BATCH) {
      const batch = items.slice(i, i + BATCH);
      const data = await call("/comprobar-x9/consulta", { names: batch.map((it) => it.name) });
      if (!data.files || typeof data.files !== "object") throw new Failed("Respuesta del panel no válida.");
      for (const it of batch) {
        const info = data.files[it.name];
        it.info = info && typeof info === "object" ? info : null;
        it.library = it.info ? it.info.library : null;
      }
    }
  }

  async function run() {
    const sd = X9Check.select(sdInput.files);
    const x9 = X9Check.select(x9Input.files);
    items = [...sd.byName.keys()].sort().map((name) => ({
      name,
      sd: sd.byName.get(name),
      x9: x9.byName.get(name) || null,
      duplicated: sd.dup.has(name) || x9.dup.has(name),
    }));
    setStatus("Preguntando al panel qué tiene…");
    await lookup();
    renderRows();
    const plan = items.map((it) => X9Check.readBytes(X9Check.decide(it.sd, it.x9, it.info, it.duplicated), it.sd, it.x9));
    const total = plan.reduce((a, b) => a + b, 0);
    let done = 0;
    show($("x9-total"));
    setTotal(0, total);
    for (const [i, it] of items.entries()) {
      setStatus(`Comprobando ${i + 1} de ${items.length}: ${it.name}`);
      const progress = (read, size) => {
        if (stopped) throw new SessionExpired();
        it.bar.hidden = false;
        it.bar.value = size ? read / size : 1;
        setX9(it, "busy", `Comprobando… (${pct(read, size)} %)`);
        setTotal(done + read, total);
      };
      let result;
      try {
        result = await X9Check.check(it.sd, it.x9, it.info, it.duplicated, progress);
      } catch (e) {
        if (e instanceof SessionExpired) throw e;
        result = { x9: "unreadable" };
      }
      done += plan[i];
      setTotal(done, total);
      finish(it, result);
      // Se apunta en cuanto se ve igual: si la comprobación se corta, lo visto no se pierde.
      if (result.x9 === "equal") {
        await call("/comprobar-x9/visto", { files: [{ name: it.name, size: it.x9.size, sha256: result.sha256 }] });
      }
    }
    setStatus("");
    renderSummary();
  }

  startBtn.addEventListener("click", async () => {
    if (running || stopped) return;
    running = true;
    refreshButton();
    sdInput.disabled = true;
    x9Input.disabled = true;
    $("x9-error").hidden = true;
    $("x9-summary").replaceChildren();
    await requestWakeLock();
    try {
      await run();
    } catch (e) {
      if (!(e instanceof SessionExpired)) {
        setStatus("");
        show($("x9-error"), e instanceof Failed ? e.message : "No se ha podido comprobar: vuelve a pulsar Comprobar.");
        for (const it of items) if (it.row && !it.result) setX9(it, "warn", "Parada");
      }
    } finally {
      running = false;
      releaseWakeLock();
    }
    if (stopped) return;
    sdInput.disabled = false;
    x9Input.disabled = false;
    refreshButton();
  });
})();
