// JobRadar front-end helpers (no framework)
async function post(url, data) {
  const body = data instanceof FormData ? data : new URLSearchParams(data || {});
  const r = await fetch(url, { method: "POST", body, headers: { "Accept": "application/json" } });
  let j = {};
  try { j = await r.json(); } catch (e) { j = { error: "Unerwartete Antwort (" + r.status + ")" }; }
  if (!r.ok && !j.error) j.error = "Fehler " + r.status;
  return j;
}

function busy(btn, on, label) {
  if (!btn) return;
  if (on) { btn.dataset.label = btn.textContent; btn.textContent = label || "Bitte warten …"; btn.disabled = true; }
  else { btn.textContent = btn.dataset.label || btn.textContent; btn.disabled = false; }
}

// ---- background tasks ----
let pollTimer = null;
function toggleLog() { const l = document.getElementById("tasklog"); l.hidden = !l.hidden; }

async function pollTask(reloadWhenDone) {
  const bar = document.getElementById("taskbar");
  if (!bar) return;
  bar.hidden = false;
  clearTimeout(pollTimer);
  const r = await fetch("/tasks/latest", { headers: { "Accept": "application/json" } });
  const j = await r.json();
  const t = j.task;
  if (!t) { bar.hidden = true; return; }
  const kinds = { crawl: "Suche läuft", ai: "KI-Bewertung läuft", rescore: "Neubewertung läuft" };
  document.getElementById("tasktitle").textContent = (kinds[t.kind] || "Aufgabe") + " …";
  const log = document.getElementById("tasklog");
  log.textContent = t.log || "";
  log.scrollTop = log.scrollHeight;
  if (t.status === "running") { pollTimer = setTimeout(() => pollTask(reloadWhenDone), 2000); return; }
  document.getElementById("tasktitle").textContent = t.status === "error" ? "Aufgabe mit Fehler beendet" : "Fertig";
  bar.querySelector(".spinner").style.display = "none";
  if (reloadWhenDone && location.pathname === "/jobs") setTimeout(() => location.reload(), 800);
}

async function startCrawl() {
  const j = await post("/crawl");
  if (j.error || !j.ok) { alert(j.error || j.msg); return; }
  document.getElementById("tasklog").hidden = false;
  pollTask(true);
}

async function startAiBatch(n) {
  if (!confirm(`Die ersten ${n} noch nicht bewerteten Stellen dieser Ansicht (mit deinen Filtern und deiner Sortierung) mit KI bewerten? Das verursacht Kosten bei deinem KI-Anbieter.`)) return;
  const params = Object.fromEntries(new URLSearchParams(location.search));
  const j = await post("/ai-batch", { ...params, n });
  if (j.error || !j.ok) { alert(j.error || j.msg); return; }
  document.getElementById("tasklog").hidden = false;
  pollTask(true);
}

// ---- jobs ----
async function setStatus(id, status, el) {
  const j = await post(`/jobs/${id}/status`, { status });
  if (j.error) { alert(j.error); return; }
  const card = el && el.closest("article.job");
  if (card) {
    card.querySelector(".newbadge")?.remove();
    card.classList.add("saved");
    setTimeout(() => card.classList.remove("saved"), 1200);
  }
}

async function saveNotes(id) {
  const sel = document.querySelector("select.status");
  const j = await post(`/jobs/${id}/status`, { status: sel.value, notes: document.getElementById("notes").value });
  if (j.error) alert(j.error); else flashInline("Notiz gespeichert");
}

function el(tag, text) { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; return e; }
function list(title, items) {
  const frag = document.createDocumentFragment();
  if (!items || !items.length) return frag;
  frag.appendChild(el("h4", title));
  const ul = el("ul");
  items.forEach(x => ul.appendChild(el("li", x)));
  frag.appendChild(ul);
  return frag;
}

async function runAi(id, btn) {
  busy(btn, true, "KI bewertet …");
  const j = await post(`/jobs/${id}/ai`);
  busy(btn, false);
  if (j.error) { alert(j.error); return; }
  const r = j.result, box = document.getElementById("airesult");
  box.replaceChildren();
  box.appendChild(el("p", r.summary || ""));
  box.appendChild(list("Stärken", r.strengths));
  box.appendChild(list("Lücken", r.gaps));
  box.appendChild(list("Fehlende Muss-Kriterien", r.must_haves_missing));
  if (r.language_requirements) box.appendChild(el("p", "Sprachen: " + r.language_requirements));
  if (r.seniority) box.appendChild(el("p", "Stufe: " + r.seniority));
  if (r.pitch) box.appendChild(el("p", "Ansatz fürs Anschreiben: " + r.pitch));
  const s = document.getElementById("aiscore");
  s.className = "gauge big " + (r.fit >= 70 ? "hi" : r.fit >= 50 ? "mid" : "lo");
  s.style.setProperty("--p", Math.round(r.fit));
  s.querySelector("b").textContent = Math.round(r.fit);
  document.getElementById("prio").textContent = Math.round(j.priority);
}

async function genLetter(ev, id) {
  ev.preventDefault();
  const f = ev.target, fd = new FormData(f);
  fd.set("swiss", f.swiss.checked ? "1" : "0");
  const btn = document.getElementById("genbtn");
  busy(btn, true, "Schreibe Anschreiben …");
  const j = await post(`/jobs/${id}/letter`, fd);
  busy(btn, false);
  if (j.error) { alert(j.error); return; }
  const box = document.getElementById("letterbox");
  box.classList.remove("is-empty");
  box.querySelector(".letter-empty")?.remove();
  const ta = document.getElementById("letter");
  ta.value = j.text; autogrow(ta);
  btn.textContent = "Neu erzeugen";
}

async function saveLetter(id) {
  const j = await post(`/jobs/${id}/letter/save`, { text: document.getElementById("letter").value });
  if (j.error) alert(j.error); else flashInline("Anschreiben gespeichert");
}

async function downloadLetter(id, ext) {
  const text = document.getElementById("letter").value;
  if (!text.trim()) { alert("Erzeuge oder schreibe zuerst ein Anschreiben."); return; }
  const j = await post(`/jobs/${id}/letter/save`, { text });   // download exactly what is on screen
  if (j.error) { alert(j.error); return; }
  window.location.href = `/jobs/${id}/letter.${ext}`;
}

async function copyLetter() {
  await navigator.clipboard.writeText(document.getElementById("letter").value);
  flashInline("In die Zwischenablage kopiert");
}

function flashInline(msg) {
  const d = el("div", msg); d.className = "toast"; document.body.appendChild(d);
  setTimeout(() => d.remove(), 2200);
}

// ---- settings ----
// ---- model pickers: common models per provider, plus "Andere…" for any name ----
let loadedModels = [];
function fillModelSelects() {
  const data = JSON.parse(document.getElementById("modeldata")?.textContent || "{}");
  const prov = document.getElementById("provider")?.value || "anthropic";
  document.querySelectorAll("select.modelsel").forEach(sel => {
    const custom = sel.parentElement.querySelector(".modelcustom");
    const current = sel.dataset.current || "";
    const known = [...(data[prov] || [])];
    loadedModels.forEach(id => { if (!known.some(([k]) => k === id)) known.push([id, id]); });
    sel.replaceChildren();
    if (sel.dataset.allowEmpty) sel.append(new Option("wie Bewertungen", ""));
    known.forEach(([id, label]) => sel.append(new Option(label === id ? id : `${label} (${id})`, id)));
    sel.append(new Option("Andere…", "__other"));
    const match = known.some(([k]) => k === current);
    sel.value = match ? current : (current ? "__other" : (sel.dataset.allowEmpty ? "" : (known[0]?.[0] || "__other")));
    custom.hidden = sel.value !== "__other";
    sel.onchange = () => { custom.hidden = sel.value !== "__other"; if (!custom.hidden) custom.focus(); };
  });
}
document.addEventListener("DOMContentLoaded", () => {
  const prov = document.getElementById("provider");
  if (!prov) return;
  prov.addEventListener("change", () => {
    loadedModels = [];
    document.querySelectorAll("select.modelsel").forEach(s => s.dataset.current = "");
    fillModelSelects();
  });
  fillModelSelects();
});

async function loadModels(btn) {
  busy(btn, true, "Lade …");
  const f = document.getElementById("aiform");
  const j = await post("/settings/ai/models", { ai_provider: f.ai_provider.value, base_url: f.base_url.value, api_key: f.api_key.value });
  busy(btn, false);
  const msg = document.getElementById("aimsg");
  if (j.error) { msg.textContent = j.error; msg.className = "small bad"; return; }
  document.querySelectorAll("select.modelsel").forEach(s => s.dataset.current = s.value === "__other"
    ? s.parentElement.querySelector(".modelcustom").value : s.value);
  loadedModels = j.models;
  fillModelSelects();
  msg.textContent = j.models.length + " Modelle vom Anbieter geladen und in die Auswahl übernommen. Danach speichern.";
  msg.className = "small ok";
}

async function testAi(btn) {
  busy(btn, true, "Teste …");
  const j = await post("/settings/ai/test");
  busy(btn, false);
  const msg = document.getElementById("aimsg");
  msg.textContent = j.error ? j.error : "Antwort: " + j.answer;
  msg.className = "small " + (j.error ? "bad" : "ok");
}

// ---- sources ----
async function testSource(key, btn) {
  busy(btn, true, "Teste …");
  const out = document.getElementById("t-" + key);
  out.textContent = "";
  const j = await post(`/sources/test/${key}`);
  busy(btn, false);
  out.className = "small testout " + (j.ok ? "ok" : "bad");
  out.textContent = j.error || j.msg || "";
  if (j.sample) {
    const s = j.sample;
    out.appendChild(el("div", `Beispiel: ${s.title} – ${s.company} (${s.location}) · ${s.description_chars} Zeichen Beschreibung`));
    if (s.apply_url) out.appendChild(el("div", "Bewerbungslink: " + s.apply_url));
  }
}

async function runAssessment(btn) {
  // two-step confirmation without a blocking browser dialog
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1"; btn.dataset.orig = btn.textContent;
    btn.textContent = "Kostet eine KI-Anfrage. Nochmal klicken zum Starten";
    setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.orig; } }, 6000);
    return;
  }
  delete btn.dataset.armed;
  busy(btn, true, "Ordne ein … (etwa eine Minute)");
  const j = await post("/profile/assessment");
  busy(btn, false); btn.textContent = btn.dataset.orig;
  if (j.error) { alert(j.error); return; }
  location.reload();
}

// ---- job map: select, zoom, pan ----
document.addEventListener("DOMContentLoaded", () => {
  const map = document.querySelector(".jobmap");
  if (!map) return;
  const pick = (k) => {
    document.querySelectorAll(".mapgroup").forEach(g => g.hidden = g.dataset.k !== k);
    map.querySelectorAll(".mk").forEach(m => m.classList.toggle("sel", m.dataset.k === k));
  };
  let vb = { x: -500, y: -500, w: 1000 };
  const fixed = [...map.querySelectorAll(".fix")];
  const apply = () => {
    map.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.w}`);
    const k = vb.w / 1000 * Math.min(1.7, Math.max(1, 720 / (map.clientWidth || 720)));
    fixed.forEach(g => g.setAttribute("transform", `translate(${g.dataset.x} ${g.dataset.y}) scale(${k})`));
    map.classList.toggle("zoomed", vb.w < 550);
  };
  const toMap = (cx, cy) => {
    const r = map.getBoundingClientRect();
    return { x: vb.x + (cx - r.left) / r.width * vb.w, y: vb.y + (cy - r.top) / r.height * vb.w };
  };
  const zoomAt = (f, cx, cy) => {
    const p = cx === undefined ? { x: vb.x + vb.w / 2, y: vb.y + vb.w / 2 } : toMap(cx, cy);
    const w = Math.min(1600, Math.max(70, vb.w * f));
    vb.x = p.x - (p.x - vb.x) * w / vb.w; vb.y = p.y - (p.y - vb.y) * w / vb.w; vb.w = w;
    apply();
  };
  map.addEventListener("wheel", e => { e.preventDefault(); zoomAt(Math.exp(e.deltaY * 0.0015), e.clientX, e.clientY); }, { passive: false });
  map.addEventListener("dblclick", e => zoomAt(0.5, e.clientX, e.clientY));
  const ptrs = new Map(); let last = null, moved = 0, pinch = null;
  map.addEventListener("pointerdown", e => { ptrs.set(e.pointerId, e); moved = 0; last = e;
    if (ptrs.size === 2) { const [a, b] = [...ptrs.values()]; pinch = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY); } });
  map.addEventListener("pointermove", e => {
    if (!ptrs.has(e.pointerId)) return;
    ptrs.set(e.pointerId, e);
    if (ptrs.size === 2) {
      const [a, b] = [...ptrs.values()];
      const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      if (pinch) zoomAt(pinch / d, (a.clientX + b.clientX) / 2, (a.clientY + b.clientY) / 2);
      pinch = d; moved += 10; return;
    }
    const r = map.getBoundingClientRect();
    const dx = (e.clientX - last.clientX) / r.width * vb.w, dy = (e.clientY - last.clientY) / r.height * vb.w;
    moved += Math.abs(e.clientX - last.clientX) + Math.abs(e.clientY - last.clientY);
    vb.x -= dx; vb.y -= dy; last = e; apply();
  });
  const up = e => { ptrs.delete(e.pointerId); if (ptrs.size < 2) pinch = null; if (ptrs.size === 1) last = [...ptrs.values()][0]; };
  map.addEventListener("pointerup", up); map.addEventListener("pointercancel", up); map.addEventListener("pointerleave", up);
  map.querySelectorAll(".mk").forEach(m => {
    m.addEventListener("click", () => { if (moved < 6) pick(m.dataset.k); });
    m.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(m.dataset.k); } });
  });
  document.querySelectorAll(".mapctl button").forEach(b => b.addEventListener("click", () => {
    if (b.dataset.zoom === "in") zoomAt(0.6); else if (b.dataset.zoom === "out") zoomAt(1 / 0.6);
    else { vb = { x: -500, y: -500, w: 1000 }; apply(); }
  }));
  window.addEventListener("resize", apply);
  apply();
  pick("0");
});

// collapse the filter box on phones
document.addEventListener("DOMContentLoaded", () => {
  if (window.matchMedia("(max-width: 760px)").matches)
    document.querySelectorAll("details.filterbox").forEach(d => { d.open = false; });
});

async function tailorCv(id, btn) {
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1"; btn.dataset.orig = btn.textContent;
    btn.textContent = "Kostet eine KI-Anfrage. Nochmal klicken";
    setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.orig; } }, 6000);
    return;
  }
  delete btn.dataset.armed;
  busy(btn, true, "Schneide zu … (1 bis 2 Minuten)");
  const lang = document.getElementById("cvlang").value;
  const j = await post(`/jobs/${id}/cv`, { lang, swiss: "1" });
  busy(btn, false); btn.textContent = btn.dataset.orig;
  if (j.error) { alert(j.error); return; }
  location.reload();
}

// ---- textareas that grow with their text (up to data-max px, then scroll) ----
function autogrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight + 2, +ta.dataset.max || 600) + "px";
}
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("textarea.autogrow").forEach(ta => {
    autogrow(ta);
    ta.addEventListener("input", () => autogrow(ta));
  });
});

// ---- notes save themselves shortly after typing ----
let notesTimer = null;
function notesChanged(id) {
  const st = document.getElementById("notestate");
  st.textContent = "…";
  clearTimeout(notesTimer);
  notesTimer = setTimeout(async () => {
    const sel = document.querySelector("select.status");
    const j = await post(`/jobs/${id}/status`, { status: sel.value, notes: document.getElementById("notes").value });
    st.textContent = j.error ? "nicht gespeichert" : "gespeichert";
  }, 900);
}

async function copyField(btn) {
  try { await navigator.clipboard.writeText(btn.textContent.trim()); }
  catch (e) { const r = document.createRange(); r.selectNodeContents(btn); getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand("copy"); }
  btn.classList.add("copied"); setTimeout(() => btn.classList.remove("copied"), 900);
}
