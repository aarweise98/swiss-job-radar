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
async function setStatus(id, status) {
  const j = await post(`/jobs/${id}/status`, { status });
  if (j.error) alert(j.error);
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
  document.getElementById("letter").value = j.text;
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
async function loadModels(btn) {
  busy(btn, true, "Lade …");
  const j = await post("/settings/ai/models");
  busy(btn, false);
  const msg = document.getElementById("aimsg");
  if (j.error) { msg.textContent = j.error; msg.className = "small bad"; return; }
  const dl = document.getElementById("modellist");
  dl.replaceChildren();
  j.models.forEach(m => { const o = document.createElement("option"); o.value = m; dl.appendChild(o); });
  msg.textContent = j.models.length + " Modelle verfügbar – in ein Modell-Feld klicken zum Auswählen, dann speichern.";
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
  if (!confirm("Dein Profil mit KI einordnen lassen? Das ist eine Anfrage bei deinem KI-Anbieter und dauert etwa eine Minute.")) return;
  busy(btn, true, "Ordne ein …");
  const j = await post("/profile/assessment");
  busy(btn, false);
  if (j.error) { alert(j.error); return; }
  location.reload();
}

// ---- job map ----
document.addEventListener("DOMContentLoaded", () => {
  const map = document.querySelector(".jobmap");
  if (!map) return;
  const pick = (k) => {
    document.querySelectorAll(".mapgroup").forEach(g => g.hidden = g.dataset.k !== k);
    map.querySelectorAll(".mk").forEach(m => m.classList.toggle("sel", m.dataset.k === k));
  };
  map.querySelectorAll(".mk").forEach(m => {
    m.addEventListener("click", () => pick(m.dataset.k));
    m.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(m.dataset.k); } });
  });
  pick("0");
});
