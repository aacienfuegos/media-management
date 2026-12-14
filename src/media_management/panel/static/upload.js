"use strict";

// Cliente de la subida de buceo (/subir). Todo lo que pinta va con textContent y
// createElement: los nombres de la SD, la respuesta del servidor y el motivo de un
// rechazo no son de fiar.
(() => {
  const root = document.getElementById("upload");
  if (!root) return;

  const NAME_RE = /^DJI_[0-9]{14}_[0-9]{4}_D\.(MP4|JPG)$/;
  const MiB = 1024 * 1024;
  const CHUNK_MIN = MiB;
  const CHUNK_MAX = 16 * MiB;
  const TARGET_S = 15;
  const READ_BLOCK = 4 * MiB;
  const RETRY_MAX_S = 60;

  const $ = (id) => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const input = $("upload-files");
  const startBtn = $("upload-start");
  const rowsBody = $("upload-rows");

  let items = [];
  let queue = [];
  let chunk = 4 * MiB;
  let running = false;
  let stopped = false;
  let wakeLock = null;

  class SessionExpired extends Error {}
  class Retryable extends Error {}
  class Fatal extends Error {}

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const pct = (a, b) => (b ? Math.floor((100 * a) / b) : 100);

  function fmtSize(n) {
    const units = ["B", "KB", "MB", "GB", "TB"];
    let size = n;
    let i = 0;
    while (size >= 1024 && i < units.length - 1) {
      size /= 1024;
      i++;
    }
    return `${i === 0 ? size : size.toFixed(1).replace(".", ",")} ${units[i]}`;
  }

  function show(node, text) {
    if (text !== undefined) node.textContent = text;
    node.hidden = false;
  }

  function setStatus(text) {
    $("upload-status").textContent = text;
  }

  function message(res) {
    const d = res.data;
    if (d && typeof d.error === "string") return d.error;
    if (d && typeof d.detail === "string") return d.detail;
    return `Error ${res.status}`;
  }

  function expire() {
    if (stopped) return;
    stopped = true;
    show($("upload-session"));
    setStatus("");
    releaseWakeLock();
    input.disabled = true;
    startBtn.disabled = true;
    for (const it of queue) if (!it.final) setRow(it, "warn", "Parada: la sesión ha caducado");
  }

  // Una redirección (al login), un 401 o un 403 es la sesión de Authentik caducada:
  // se para todo y no sale ni una petición más.
  async function call(method, url, body, type) {
    if (stopped) throw new SessionExpired();
    const headers = { "X-CSRF-Token": csrf };
    if (type) headers["Content-Type"] = type;
    let resp;
    try {
      resp = await fetch(url, { method, headers, body, credentials: "same-origin", redirect: "manual", cache: "no-store" });
    } catch {
      throw new Retryable("sin conexión");
    }
    if (resp.type === "opaqueredirect" || resp.status === 401 || resp.status === 403) {
      expire();
      throw new SessionExpired();
    }
    if (resp.status === 429 || (resp.status >= 500 && resp.status !== 507)) throw new Retryable(`error ${resp.status}`);
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    return { status: resp.status, data };
  }

  const postJson = (url, value) => call("POST", url, JSON.stringify(value), "application/json");

  function renderRows() {
    rowsBody.replaceChildren();
    for (const it of items) {
      const tr = document.createElement("tr");
      const name = document.createElement("td");
      const size = document.createElement("td");
      const state = document.createElement("td");
      const label = document.createElement("span");
      const bar = document.createElement("progress");
      name.textContent = it.name;
      size.className = "num";
      size.textContent = fmtSize(it.size);
      label.className = "state";
      bar.max = 1;
      bar.value = 0;
      bar.hidden = true;
      state.append(label, bar);
      tr.append(name, size, state);
      rowsBody.append(tr);
      Object.assign(it, { row: tr, label, bar });
      setRow(it, "", "Comprobando…");
    }
    $("upload-table-wrap").hidden = items.length === 0;
  }

  function setRow(it, kind, text) {
    it.row.className = `upload-row ${kind}`.trim();
    it.label.textContent = text;
  }

  function setProgress(it) {
    it.bar.hidden = false;
    it.bar.value = it.size ? it.confirmed / it.size : 1;
    const total = queue.reduce((s, q) => s + q.size, 0);
    const done = queue.reduce((s, q) => s + q.confirmed, 0);
    $("upload-total-bar").value = total ? done / total : 1;
    $("upload-total-text").textContent = `${fmtSize(done)} de ${fmtSize(total)}`;
  }

  const WHERE = {
    "buceo/": "Ya está en buceo/",
    "originales-120fps/": "Ya está en originales-120fps/",
    "entrada-buceo/": "Ya está en la entrada, esperando a pasar a buceo/",
    ".entrada-proceso/": "Ya está en la entrada, comprobándose",
    rechazado: "Rechazado por el host: bórralo de la entrada para volver a subirlo",
  };
  // Lo que ya está y llegará (o llegó) a buceo/ sale en verde; un rechazado, no.
  const settled = (where) => where !== ".subidas/" && where !== "rechazado";

  async function inventory() {
    $("upload-error").hidden = true;
    $("upload-done").hidden = true;
    $("upload-total").hidden = true;
    $("upload-space").textContent = "";
    startBtn.disabled = true;
    startBtn.textContent = "Subir";
    items = Array.from(input.files, (file) => ({ file, name: file.name, size: file.size }));
    queue = [];
    renderRows();
    if (items.length === 0) return;
    if (items.length > 1000) {
      show($("upload-error"), "Como mucho 1000 ficheros por tanda.");
      return;
    }
    setStatus("Comprobando qué hay ya en el servidor…");
    let res;
    try {
      res = await postJson("/subir/inventario", { files: items.map(({ name, size }) => ({ name, size })) });
    } catch (e) {
      if (!(e instanceof SessionExpired)) show($("upload-error"), "No se ha podido comprobar: elige los ficheros otra vez.");
      setStatus("");
      return;
    }
    setStatus("");
    if (res.status !== 200 || !res.data || !Array.isArray(res.data.files)) {
      show($("upload-error"), message(res));
      return;
    }
    res.data.files.forEach((f, i) => {
      const it = items[i];
      if (!it || f.name !== it.name) return;
      if (f.state === "new" && NAME_RE.test(it.name)) {
        it.confirmed = 0;
        queue.push(it);
        setRow(it, "", "Se subirá");
      } else if (f.state === "partial" && NAME_RE.test(it.name)) {
        it.confirmed = Number(f.received) || 0;
        queue.push(it);
        setRow(it, "warn", `A medias, ${pct(it.confirmed, it.size)} % subido`);
      } else if (f.state === "exists") {
        setRow(it, settled(f.where) ? "ok" : "bad", WHERE[f.where] || "Ya está");
      } else if (f.state === "conflict") {
        setRow(it, "bad", "Hay una subida a medias de este nombre con otro tamaño");
      } else if (f.state === "empty") {
        setRow(it, "bad", "Fichero vacío");
      } else {
        setRow(it, "bad", "Nombre no válido");
      }
    });
    const { free, needed, min_free: minFree, fits } = res.data;
    const space = `Libres ${fmtSize(free)}; esta tanda necesita ${fmtSize(needed)} y tienen que quedar ${fmtSize(minFree)}.`;
    $("upload-space").textContent = fits ? space : `No cabe. ${space}`;
    const pending = queue.reduce((s, it) => s + it.size - it.confirmed, 0);
    startBtn.textContent = `Subir ${queue.length} ${queue.length === 1 ? "fichero" : "ficheros"} (${fmtSize(pending)})`;
    startBtn.disabled = queue.length === 0 || !fits;
  }

  // Lleva el hash hasta `target` leyendo el fichero local: hacia delante sigue desde
  // donde iba; hacia atrás, o con el cálculo ya cerrado, empieza de cero.
  async function syncHash(it, target) {
    if (it.digest !== undefined && target === it.size) return;
    if (!it.hash || it.hashed > target || it.digest !== undefined) {
      it.hash = new Sha256();
      it.hashed = 0;
      it.digest = undefined;
    }
    while (it.hashed < target) {
      const end = Math.min(target, it.hashed + READ_BLOCK);
      it.hash.update(new Uint8Array(await it.file.slice(it.hashed, end).arrayBuffer()));
      it.hashed = end;
      if (stopped) throw new SessionExpired();
      setRow(it, "busy", `Comprobando lo ya subido (${pct(it.hashed, target)} %)`);
    }
  }

  function finish(it, kind, text) {
    it.final = true;
    setRow(it, kind, text);
  }

  async function attempt(it) {
    const created = await postJson("/subir/crear", { name: it.name, size: it.size });
    if (created.status === 507) throw new Fatal(message(created));
    if (created.status !== 200) {
      const where = created.data && created.data.where;
      finish(it, created.status === 409 && settled(where) ? "ok" : "bad", message(created));
      return;
    }
    const uploadId = created.data.upload_id;
    let received = created.data.received;
    await syncHash(it, received);
    while (received < it.size) {
      const size = Math.min(chunk, it.size - received);
      const buf = new Uint8Array(await it.file.slice(received, received + size).arrayBuffer());
      setRow(it, "busy", `Subiendo, ${pct(received, it.size)} %`);
      const t0 = performance.now();
      const res = await call("POST", `/subir/${uploadId}/trozo?offset=${received}`, buf, "application/octet-stream");
      if (res.status === 409 && res.data && typeof res.data.received === "number") {
        received = res.data.received;
        await syncHash(it, received);
        continue;
      }
      if (res.status === 404) throw new Retryable("la subida ya no está activa");
      if (res.status === 507) throw new Fatal(message(res));
      if (res.status !== 200) {
        finish(it, "bad", message(res));
        return;
      }
      // El hash solo avanza con lo que el servidor ha confirmado.
      it.hash.update(buf);
      it.hashed += size;
      received = res.data.received;
      if (received !== it.hashed) await syncHash(it, received);
      it.confirmed = received;
      setProgress(it);
      const secs = Math.max((performance.now() - t0) / 1000, 0.1);
      chunk = Math.min(CHUNK_MAX, Math.max(CHUNK_MIN, Math.round((size * TARGET_S) / secs / MiB) * MiB));
    }
    if (it.digest === undefined) it.digest = it.hash.hex();
    setRow(it, "busy", "Verificando en el servidor…");
    const done = await postJson(`/subir/${uploadId}/terminar`, { sha256: it.digest });
    const failed = done.data && done.data.status === "failed";
    if (done.status === 200) {
      finish(it, "ok", "Subido y verificado");
    } else if (failed && done.data.reason === "hash") {
      finish(it, "bad", "No coincide: vuelve a subirlo");
    } else if (failed && String(done.data.reason).startsWith("ya está")) {
      finish(it, "bad", "Ya está: no se ha pasado a la entrada");
    } else if (failed) {
      finish(it, "bad", message(done));
    } else if (done.status === 409 || done.status === 404) {
      throw new Retryable("la subida no estaba completa");
    } else {
      finish(it, "bad", message(done));
    }
  }

  // Cada reintento empieza por "crear", que dice dónde va el servidor. Sin límite de
  // intentos: la espera crece hasta un minuto y vuelve a empezar si hubo avance.
  async function uploadOne(it) {
    let delay = 2;
    for (;;) {
      const before = it.confirmed;
      try {
        await attempt(it);
        return;
      } catch (e) {
        if (e instanceof SessionExpired || e instanceof Fatal) throw e;
        if (!(e instanceof Retryable)) {
          finish(it, "bad", "No se ha podido leer el fichero del móvil");
          return;
        }
        if (it.confirmed > before) delay = 2;
        chunk = Math.max(CHUNK_MIN, Math.floor(chunk / 2 / MiB) * MiB);
        for (let s = delay; s > 0; s--) {
          if (stopped) throw new SessionExpired();
          setRow(it, "warn", `Sin conexión, reintento en ${s} s`);
          setStatus(`Sin conexión, reintento en ${s} s`);
          await sleep(1000);
        }
        delay = Math.min(delay * 2, RETRY_MAX_S);
      }
    }
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) {
      $("upload-wakelock").hidden = false;
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      $("upload-wakelock").hidden = true;
    } catch {
      $("upload-wakelock").hidden = false;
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

  async function refreshInbox() {
    let res;
    try {
      res = await call("GET", "/subir/entrada");
    } catch {
      return;
    }
    if (res.status !== 200 || !res.data) return;
    for (const key of ["waiting", "processing", "rejected"]) {
      const ul = document.querySelector(`[data-list="${key}"]`);
      const list = Array.isArray(res.data[key]) ? res.data[key] : [];
      ul.replaceChildren();
      if (list.length === 0) {
        const li = document.createElement("li");
        li.className = "muted";
        li.textContent = "Nada esperando";
        ul.append(li);
      }
      for (const f of list) {
        const li = document.createElement("li");
        li.textContent = f.name;
        if (key === "rejected") {
          const reason = document.createElement("span");
          reason.className = "muted";
          reason.textContent = f.reason;
          li.append(": ", reason);
        }
        ul.append(li);
      }
    }
  }

  input.addEventListener("change", () => {
    if (!running && !stopped) inventory();
  });

  startBtn.addEventListener("click", async () => {
    if (running || stopped || queue.length === 0) return;
    running = true;
    startBtn.disabled = true;
    input.disabled = true;
    $("upload-total").hidden = false;
    await requestWakeLock();
    try {
      for (const [i, it] of queue.entries()) {
        setStatus(`Subiendo ${i + 1} de ${queue.length}: ${it.name}`);
        setProgress(it);
        await uploadOne(it);
      }
    } catch (e) {
      if (e instanceof Fatal) show($("upload-error"), e.message);
    } finally {
      running = false;
      releaseWakeLock();
    }
    if (stopped) return;
    setStatus("Tanda terminada.");
    show($("upload-done"));
    input.disabled = false;
    await refreshInbox();
  });
})();
