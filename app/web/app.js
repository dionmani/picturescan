"use strict";

/* ------------------------------------------------------------ utilities -- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const SVGNS = "http://www.w3.org/2000/svg";

async function api(method, url, body) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(url, opts);
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) {
    const d = data?.detail;
    const err = new Error(typeof d === "string" ? d : d?.message || (Array.isArray(d) ? d[0]?.msg : null) || `Something went wrong (${r.status}).`);
    err.status = r.status; err.detail = d;
    throw err;
  }
  return data;
}

function toast(msg, kind = "", ms = 4000) {
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), ms);
}

const debounce = (fn, ms) => { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; };
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const fmtDay = (iso) => new Date(iso).toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });

/* ---------------------------------------------------------------- state -- */
const state = {
  scan: null,
  selectedId: null,
  drawMode: false,
  thumbVer: {},           // photoId -> cache-buster
  settings: JSON.parse(localStorage.getItem("ps-settings") || '{"dpi":300,"color":"color"}'),
};

/* ----------------------------------------------------------- navigation -- */
$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.id !== `view-${b.dataset.view}`));
  if (b.dataset.view === "library") loadLibrary(true);
}));

function setStage(name) {
  $$("#view-scan .stage").forEach((s) => s.classList.toggle("hidden", s.id !== `stage-${name}`));
  window.scrollTo({ top: 0 });
}

/* --------------------------------------------------------------- status -- */
async function refreshStatus() {
  try {
    const s = await api("GET", "/api/status");
    const sc = $("#pill-scanner"), st = $("#pill-storage");
    const busy = s.scanner.busy || s.scanner.state === "Processing";
    sc.className = "pill " + (!s.scanner.online ? "bad" : busy ? "busy" : "ok");
    $("span", sc).textContent = !s.scanner.online ? "Scanner offline" : busy ? "Scanner busy" : "Scanner ready";
    sc.title = s.scanner.model || "Scanner";
    st.className = "pill " + (s.storage.ok ? "ok" : "bad");
    $("span", st).textContent = s.storage.ok ? "Folder connected" : "Folder unreachable";
    st.title = s.storage.root;
    $("#btn-scan").disabled = !s.scanner.online;
  } catch { /* server restarting; try again next tick */ }
}
refreshStatus();
setInterval(refreshStatus, 5000);

/* ------------------------------------------------------- scan settings -- */
function initSeg(id, key) {
  const seg = $(id);
  const sync = () => $$("button", seg).forEach((b) => b.classList.toggle("on", String(state.settings[key]) === b.dataset.value));
  $$("button", seg).forEach((b) => b.addEventListener("click", () => {
    state.settings[key] = key === "dpi" ? Number(b.dataset.value) : b.dataset.value;
    localStorage.setItem("ps-settings", JSON.stringify(state.settings));
    sync();
  }));
  sync();
}
initSeg("#opt-dpi", "dpi");
initSeg("#opt-color", "color");

/* ------------------------------------------------------------- scanning -- */
let scanTimer;
async function runScan(promiseFactory, title) {
  setStage("scanning");
  $("#scanning-title").textContent = title;
  const t0 = Date.now();
  $("#scan-elapsed").textContent = "0:00";
  scanTimer = setInterval(() => {
    const s = Math.floor((Date.now() - t0) / 1000);
    $("#scan-elapsed").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }, 500);
  try {
    const scan = await promiseFactory();
    showReview(scan);
    refreshStatus();
  } catch (e) {
    setStage("ready");
    toast(e.message, "bad", 6000);
  } finally {
    clearInterval(scanTimer);
  }
}

$("#btn-scan").addEventListener("click", () =>
  runScan(() => api("POST", "/api/scans", state.settings), "Scanning…"));

$("#file-import").addEventListener("change", (ev) => {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append("file", f);
  fd.append("dpi", String(state.settings.dpi));
  ev.target.value = "";
  runScan(() => api("POST", "/api/scans/import", fd), "Finding your photos…");
});

/* --------------------------------------------------------------- review -- */
function showReview(scan) {
  state.scan = scan;
  state.selectedId = null;
  setDrawMode(false);
  setStage("review");
  const img = $("#bed-img");
  img.src = `/api/scans/${scan.id}/image?max=1600`;
  $("#bed-svg").setAttribute("viewBox", `0 0 ${scan.width} ${scan.height}`);
  renderAll();
  // Jump straight into naming the first photo.
  setTimeout(() => $(".photo-card .f-name")?.focus(), 50);
}

function renderAll() {
  renderBoxes();
  renderCards();
}

function photoIndex(id) { return state.scan.photos.findIndex((p) => p.id === id); }
function photoById(id) { return state.scan.photos.find((p) => p.id === id); }

function updateCounts() {
  const n = state.scan.photos.length;
  $("#found-title").textContent = n ? `We found ${plural(n, "photo")}` : "No photos yet";
  $("#no-photos").classList.toggle("hidden", n > 0);
  $("#btn-save").textContent = n ? `Save ${plural(n, "photo")}` : "Save";
  $("#btn-save").disabled = n === 0;
  $(".all-date").classList.toggle("hidden", n < 2);
}

/* ---- the full-bed overlay ---- */
function renderBoxes() {
  const svg = $("#bed-svg");
  svg.replaceChildren();
  const { width } = state.scan;
  const r = width / 34;
  state.scan.photos.forEach((p, i) => {
    const g = document.createElementNS(SVGNS, "g");
    g.dataset.id = p.id;
    const poly = document.createElementNS(SVGNS, "polygon");
    poly.setAttribute("points", p.quad.map((pt) => pt.join(",")).join(" "));
    poly.setAttribute("class", "box" + (p.id === state.selectedId ? " selected" : ""));
    poly.addEventListener("pointerdown", (e) => { if (!state.drawMode) { e.stopPropagation(); select(p.id, true); } });
    poly.addEventListener("pointerenter", () => hover(p.id, true));
    poly.addEventListener("pointerleave", () => hover(p.id, false));
    const [cx, cy] = centroid(p.quad);
    const dot = document.createElementNS(SVGNS, "circle");
    Object.entries({ cx, cy, r, class: "box-dot" + (p.id === state.selectedId ? " selected" : "") }).forEach(([k, v]) => dot.setAttribute(k, v));
    const label = document.createElementNS(SVGNS, "text");
    Object.entries({ x: cx, y: cy, class: "box-label", "font-size": r * 1.15 }).forEach(([k, v]) => label.setAttribute(k, v));
    label.textContent = i + 1;
    g.append(poly, dot, label);
    if (p.id === state.selectedId && !state.drawMode) {
      p.quad.forEach((pt, k) => g.append(makeHandle(p, k, r * 0.45)));
    }
    svg.append(g);
  });
}

function centroid(q) {
  return [q.reduce((s, p) => s + p[0], 0) / 4, q.reduce((s, p) => s + p[1], 0) / 4];
}

function svgPoint(evt) {
  const svg = $("#bed-svg");
  const pt = svg.createSVGPoint();
  pt.x = evt.clientX; pt.y = evt.clientY;
  const m = svg.getScreenCTM().inverse();
  const p = pt.matrixTransform(m);
  return [Math.max(0, Math.min(state.scan.width - 1, p.x)), Math.max(0, Math.min(state.scan.height - 1, p.y))];
}

function makeHandle(photo, k, r) {
  const h = document.createElementNS(SVGNS, "circle");
  h.setAttribute("class", "handle");
  h.setAttribute("cx", photo.quad[k][0]);
  h.setAttribute("cy", photo.quad[k][1]);
  h.setAttribute("r", r);
  h.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    h.setPointerCapture(e.pointerId);
    const orig = photo.quad.map((p) => [...p]);
    const move = (ev) => {
      photo.quad[k] = svgPoint(ev);
      h.setAttribute("cx", photo.quad[k][0]);
      h.setAttribute("cy", photo.quad[k][1]);
      h.parentNode.querySelector("polygon").setAttribute("points", photo.quad.map((pt) => pt.join(",")).join(" "));
    };
    const up = async () => {
      h.removeEventListener("pointermove", move);
      h.removeEventListener("pointerup", up);
      try {
        const updated = await api("PATCH", `/api/photos/${photo.id}`, { quad: photo.quad });
        Object.assign(photo, updated);
        bumpThumb(photo.id);
      } catch (err) {
        photo.quad = orig;
        toast(err.message, "bad");
      }
      renderBoxes();
    };
    h.addEventListener("pointermove", move);
    h.addEventListener("pointerup", up);
  });
  return h;
}

function select(id, scrollCard) {
  state.selectedId = state.selectedId === id && !scrollCard ? null : id;
  renderBoxes();
  $$(".photo-card").forEach((c) => c.classList.toggle("selected", Number(c.dataset.id) === state.selectedId));
  if (scrollCard) {
    const card = $(`.photo-card[data-id="${id}"]`);
    card?.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function hover(id, on) {
  $(`#bed-svg g[data-id="${id}"] polygon`)?.classList.toggle("hover", on);
  $(`.photo-card[data-id="${id}"]`)?.classList.toggle("hover", on);
}

/* ---- "Add a photo": drag a box on the scan ---- */
function setDrawMode(on) {
  state.drawMode = on;
  $("#btn-draw").setAttribute("aria-pressed", String(on));
  $("#bed-wrap").classList.toggle("drawing", on);
  $("#bed-hint").innerHTML = on
    ? "<b>Drag a box</b> around the photo on the scan. Press <b>Esc</b> to cancel."
    : "Click a photo to adjust its corners. Missed one? Use <b>Add a photo</b> and drag a box around it.";
  if (state.scan) renderBoxes();
}
$("#btn-draw").addEventListener("click", () => setDrawMode(!state.drawMode));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && state.drawMode) setDrawMode(false);
});

$("#bed-svg").addEventListener("pointerdown", (e) => {
  if (!state.drawMode) { select(null); return; }
  const svg = e.currentTarget;
  svg.setPointerCapture(e.pointerId);
  const start = svgPoint(e);
  const rect = document.createElementNS(SVGNS, "rect");
  rect.setAttribute("class", "draft");
  svg.append(rect);
  let end = start;
  const move = (ev) => {
    end = svgPoint(ev);
    rect.setAttribute("x", Math.min(start[0], end[0]));
    rect.setAttribute("y", Math.min(start[1], end[1]));
    rect.setAttribute("width", Math.abs(end[0] - start[0]));
    rect.setAttribute("height", Math.abs(end[1] - start[1]));
  };
  const up = async () => {
    svg.removeEventListener("pointermove", move);
    svg.removeEventListener("pointerup", up);
    rect.remove();
    const [x0, x1] = [Math.min(start[0], end[0]), Math.max(start[0], end[0])];
    const [y0, y1] = [Math.min(start[1], end[1]), Math.max(start[1], end[1])];
    if (x1 - x0 < 20 || y1 - y0 < 20) return;
    try {
      const p = await api("POST", `/api/scans/${state.scan.id}/photos`, { quad: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]] });
      state.scan.photos.push(p);
      setDrawMode(false);
      state.selectedId = p.id;
      renderAll();
      $(`.photo-card[data-id="${p.id}"] .f-name`)?.focus();
      toast("Photo added. Drag its corners to fine-tune.", "ok");
    } catch (err) { toast(err.message, "bad"); }
  };
  svg.addEventListener("pointermove", move);
  svg.addEventListener("pointerup", up);
});

/* ---- the photo cards ---- */
function bumpThumb(id) {
  state.thumbVer[id] = (state.thumbVer[id] || 0) + 1;
  const img = $(`.photo-card[data-id="${id}"] .thumb img`);
  if (img) setThumb(img, id);
}

function setThumb(img, id) {
  img.classList.add("loading");
  img.onload = () => img.classList.remove("loading");
  img.src = `/api/photos/${id}/image?max=500&v=${state.thumbVer[id] || 0}`;
}

function renderCards() {
  const wrap = $("#cards");
  wrap.replaceChildren();
  state.scan.photos.forEach((p, i) => wrap.append(buildCard(p, i)));
  updateCounts();
}

function wireDateInput(input, fb, onValid) {
  const check = debounce(async () => {
    const q = input.value.trim();
    if (!q) { fb.textContent = ""; fb.className = "date-feedback"; input.classList.remove("invalid"); return; }
    const r = await api("GET", `/api/dates/parse?q=${encodeURIComponent(q)}`);
    if (input.value.trim() !== q) return;
    input.classList.toggle("invalid", !r.ok);
    fb.className = "date-feedback " + (r.ok ? "ok" : "bad");
    fb.textContent = r.ok ? `✓ ${r.label}` : r.error;
    input.dataset.valid = r.ok ? "1" : "0";
    if (r.ok && onValid) onValid(r);
  }, 250);
  input.addEventListener("input", () => { input.dataset.valid = ""; check(); });
  return check;
}

function buildCard(p, i) {
  const card = $("#card-tpl").content.firstElementChild.cloneNode(true);
  card.dataset.id = p.id;
  card.classList.toggle("selected", p.id === state.selectedId);
  $(".badge", card).textContent = i + 1;
  setThumb($(".thumb img", card), p.id);
  const name = $(".f-name", card), taken = $(".f-taken", card), fb = $(".date-feedback", card);
  name.value = p.name || "";
  taken.value = p.taken || "";
  if (p.taken_label) { fb.textContent = `✓ ${p.taken_label}`; fb.className = "date-feedback ok"; }

  name.addEventListener("change", async () => {
    try { Object.assign(p, await api("PATCH", `/api/photos/${p.id}`, { name: name.value })); }
    catch (e) { toast(e.message, "bad"); }
  });
  wireDateInput(taken, fb);
  taken.addEventListener("change", async () => {
    try {
      const u = await api("PATCH", `/api/photos/${p.id}`, { taken: taken.value });
      Object.assign(p, u);
    } catch { /* feedback line already explains */ }
  });

  // Enter moves on: name -> date -> next photo's name -> Save button.
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); taken.focus(); } });
  taken.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const next = card.nextElementSibling?.querySelector(".f-name");
    (next || $("#btn-save")).focus();
  });

  const rotate = async (d) => {
    try {
      Object.assign(p, await api("PATCH", `/api/photos/${p.id}`, { rotation: p.rotation + d }));
      bumpThumb(p.id);
    } catch (e) { toast(e.message, "bad"); }
  };
  $(".rot-l", card).addEventListener("click", () => rotate(-90));
  $(".rot-r", card).addEventListener("click", () => rotate(90));
  $(".remove", card).addEventListener("click", async () => {
    try {
      await api("DELETE", `/api/photos/${p.id}`);
      card.classList.add("removing");
      state.scan.photos = state.scan.photos.filter((x) => x.id !== p.id);
      setTimeout(renderAll, 180);
    } catch (e) { toast(e.message, "bad"); }
  });

  card.addEventListener("pointerenter", () => hover(p.id, true));
  card.addEventListener("pointerleave", () => hover(p.id, false));
  card.addEventListener("focusin", () => { if (state.selectedId !== p.id) { state.selectedId = p.id; renderBoxes(); $$(".photo-card").forEach((c) => c.classList.toggle("selected", c === card)); } });
  return card;
}

/* ---- same date for every photo ---- */
const allDate = $("#all-date");
$("#btn-all-date").addEventListener("click", async () => {
  const q = allDate.value.trim();
  if (!q) { allDate.focus(); return; }
  const r = await api("GET", `/api/dates/parse?q=${encodeURIComponent(q)}`);
  if (!r.ok) { toast(r.error, "bad"); allDate.classList.add("invalid"); return; }
  allDate.classList.remove("invalid");
  await Promise.all(state.scan.photos.map(async (p) => {
    Object.assign(p, await api("PATCH", `/api/photos/${p.id}`, { taken: r.text }));
  }));
  renderCards();
  toast(`All photos set to ${r.label}`, "ok");
});
allDate.addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btn-all-date").click(); });

/* ---- save / discard ---- */
$("#btn-save").addEventListener("click", async () => {
  const bad = $$(".photo-card .f-taken").find((i) => i.dataset.valid === "0");
  if (bad) { bad.focus(); toast("One of the dates needs fixing first.", "bad"); return; }
  const photos = $$(".photo-card").map((c) => ({
    id: Number(c.dataset.id),
    name: $(".f-name", c).value,
    taken: $(".f-taken", c).value,
  }));
  const btn = $("#btn-save");
  btn.disabled = true;
  btn.textContent = "Saving…";
  try {
    const scan = await api("POST", `/api/scans/${state.scan.id}/save`, { photos });
    showSaved(scan);
  } catch (e) {
    if (e.detail?.photos) {
      Object.entries(e.detail.photos).forEach(([id, msg]) => {
        const c = $(`.photo-card[data-id="${id}"]`);
        if (!c) return;
        $(".f-taken", c).classList.add("invalid");
        Object.assign($(".date-feedback", c), { textContent: msg, className: "date-feedback bad" });
      });
    }
    toast(e.message, "bad", 6000);
    updateCounts();
  } finally {
    btn.disabled = false;
  }
});

function showSaved(scan) {
  state.scan = null;
  setStage("saved");
  $("#saved-title").textContent = `Saved ${plural(scan.photos.length, "photo")}!`;
  const folder = scan.photos[0]?.file_path?.replace(/[\\/][^\\/]+$/, "") || "";
  $("#saved-path").textContent = folder;
  const strip = $("#saved-strip");
  strip.replaceChildren(...scan.photos.map((p) => {
    const im = new Image();
    im.src = `/api/photos/${p.id}/image?max=300`;
    im.alt = p.name || "";
    im.title = p.name || "";
    return im;
  }));
  $("#btn-again").focus();
}

$("#btn-again").addEventListener("click", () => setStage("ready"));

$("#btn-discard").addEventListener("click", async () => {
  const typed = $$(".photo-card input").some((i) => i.value.trim());
  if (typed && !confirm("Throw away this scan and the names you typed?")) return;
  try {
    await api("POST", `/api/scans/${state.scan.id}/discard`);
    state.scan = null;
    setStage("ready");
    $("#btn-scan").focus();
  } catch (e) { toast(e.message, "bad"); }
});

/* -------------------------------------------------------------- library -- */
const lib = { offset: 0, limit: 120, q: "", photos: [] };

async function loadLibrary(reset) {
  if (reset) { lib.offset = 0; lib.photos = []; }
  try {
    const r = await api("GET", `/api/library?offset=${lib.offset}&limit=${lib.limit}&q=${encodeURIComponent(lib.q)}`);
    lib.photos.push(...r.photos);
    lib.offset += r.photos.length;
    $("#lib-more").classList.toggle("hidden", !r.has_more);
    renderLibrary();
  } catch (e) { toast(e.message, "bad"); }
}

function renderLibrary() {
  const groups = new Map();
  for (const p of lib.photos) {
    const key = p.scanned_at.slice(0, 10);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }
  const root = $("#lib-groups");
  root.replaceChildren();
  $("#lib-empty").classList.toggle("hidden", lib.photos.length > 0);
  for (const [day, photos] of groups) {
    const sec = document.createElement("section");
    sec.className = "lib-group";
    const h = document.createElement("h2");
    h.textContent = fmtDay(day + "T12:00:00");
    const small = document.createElement("small");
    small.textContent = plural(photos.length, "photo");
    h.append(small);
    const grid = document.createElement("div");
    grid.className = "lib-grid";
    for (const p of photos) grid.append(libItem(p));
    sec.append(h, grid);
    root.append(sec);
  }
}

function libItem(p) {
  const a = document.createElement("div");
  a.className = "lib-item card";
  a.tabIndex = 0;
  const box = document.createElement("div");
  box.className = "img";
  const im = new Image();
  im.loading = "lazy";
  im.src = `/api/photos/${p.id}/image?max=400&v=${state.thumbVer[p.id] || 0}`;
  im.alt = p.name || "";
  box.append(im);
  const b = document.createElement("b");
  b.textContent = p.name || "Untitled";
  const s = document.createElement("span");
  s.textContent = p.taken_label ? `Taken ${p.taken_label}` : "Date taken not set";
  a.append(box, b, s);
  a.addEventListener("click", () => openEdit(p));
  a.addEventListener("keydown", (e) => { if (e.key === "Enter") openEdit(p); });
  return a;
}

$("#lib-search").addEventListener("input", debounce((e) => { lib.q = e.target.value; loadLibrary(true); }, 300));
$("#lib-more").addEventListener("click", () => loadLibrary(false));

/* ---- edit dialog ---- */
let editing = null, editRot = 0;
const dlg = $("#edit-dialog");
const editCheck = wireDateInput($("#edit-taken"), $("#edit-taken-fb"));

function openEdit(p) {
  editing = p;
  editRot = 0;
  const img = $("#edit-img");
  img.style.transform = "";
  img.src = `/api/photos/${p.id}/image?max=1400&v=${state.thumbVer[p.id] || 0}`;
  $("#edit-name").value = p.name || "";
  $("#edit-taken").value = p.taken || "";
  const fb = $("#edit-taken-fb");
  fb.textContent = p.taken_label ? `✓ ${p.taken_label}` : "";
  fb.className = "date-feedback" + (p.taken_label ? " ok" : "");
  $("#edit-taken").classList.remove("invalid");
  $("#edit-taken").dataset.valid = "";
  $("#edit-path").textContent = p.file_path || "";
  dlg.showModal();
  $("#edit-name").focus();
}

const spin = (d) => { editRot += d; $("#edit-img").style.transform = `rotate(${editRot}deg)`; };
$("#edit-rot-l").addEventListener("click", () => spin(-90));
$("#edit-rot-r").addEventListener("click", () => spin(90));

$("#edit-save").addEventListener("click", async () => {
  if ($("#edit-taken").dataset.valid === "0") { $("#edit-taken").focus(); return; }
  const btn = $("#edit-save");
  btn.disabled = true;
  try {
    const body = { name: $("#edit-name").value, taken: $("#edit-taken").value };
    if (editRot % 360) body.rotation = editing.rotation + editRot;
    const u = await api("PATCH", `/api/photos/${editing.id}`, body);
    Object.assign(editing, u);
    state.thumbVer[editing.id] = (state.thumbVer[editing.id] || 0) + 1;
    dlg.close();
    renderLibrary();
    toast("Saved", "ok", 2000);
  } catch (e) {
    toast(e.message, "bad");
  } finally {
    btn.disabled = false;
  }
});
$("#edit-taken").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#edit-save").click(); } });
$("#edit-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#edit-taken").focus(); } });

/* ---------------------------------------------------------------- start -- */
(async () => {
  try {
    const current = await api("GET", "/api/scans/current");
    if (current) { showReview(current); toast("Picked up where you left off.", "", 2500); }
  } catch (e) { toast(e.message, "bad"); }
})();
