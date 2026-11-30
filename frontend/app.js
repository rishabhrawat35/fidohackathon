// Reel Studio — single-screen static frontend. Talks to the same-origin FastAPI
// backend over relative /api/edit/* paths. No framework, no build step.
"use strict";

const $ = (id) => document.getElementById(id);
const API = "/api/edit";

let selectedId = null;   // single-select style id
let pollTimer = null;
const expanded = new Set();   // creation ids currently expanded

// ---- small helpers -------------------------------------------------------
async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status}`);
  return r.json();
}

function showError(el, msg) {
  el.textContent = msg;
  el.hidden = false;
}
function clearError(el) { el.hidden = true; }

function fmtDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

// ---- styles --------------------------------------------------------------
async function loadStyles() {
  const row = $("styles");
  clearError($("styles-error"));
  let styles;
  try {
    styles = await getJSON(`${API}/styles?content_type=reel`);
  } catch (e) {
    row.innerHTML = "";
    showError($("styles-error"), "No styles available");
    return;
  }
  if (!Array.isArray(styles) || styles.length === 0) {
    row.innerHTML = "";
    showError($("styles-error"), "No styles available");
    return;
  }
  row.innerHTML = "";
  for (const s of styles) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "style-card";
    card.dataset.id = s.id;

    const img = document.createElement("img");
    img.src = s.thumbnail_url || "";
    img.alt = s.name || s.id;
    img.loading = "lazy";
    img.onerror = () => { img.style.visibility = "hidden"; };

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = s.name || s.id;

    const stack = document.createElement("div");
    stack.className = "stack";
    stack.textContent = (s.engine_stack || []).join(" · ");

    card.append(img, name, stack);
    card.addEventListener("click", () => selectStyle(s.id));
    row.appendChild(card);
  }
  applySelection();
}

function selectStyle(id) {
  selectedId = (selectedId === id) ? null : id;  // click selected one again to deselect
  applySelection();
}

function applySelection() {
  for (const card of document.querySelectorAll(".style-card")) {
    card.classList.toggle("selected", card.dataset.id === selectedId);
  }
  const n = selectedId ? 1 : 0;
  $("cart-label").textContent = `Cart · ${n} style selected`;
  $("build").disabled = n !== 1;
}

// ---- build ---------------------------------------------------------------
async function build() {
  if (!selectedId) return;
  clearError($("build-error"));
  // Build always renders: with no key it uses the built-in baseline, with a key it is AI-authored.
  const captions = $("feat-captions").checked;
  const script = $("script").value;
  const body = {
    style_ids: [selectedId],
    prompt: script,
    content_type: "reel",
    target_aspect: "9:16",   // reels are vertical (1080x1920)
    captions_enabled: captions,
    mode: "specific",
    script: script,
    tidy_enabled: $("feat-trim").checked,
    captions_mode: captions ? "from_timing" : "authored_in",
    best_take: $("feat-besttake").checked,
  };
  $("build").disabled = true;
  try {
    const r = await fetch(`${API}/build`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`${r.status}`);
    await r.json();
  } catch (e) {
    showError($("build-error"), "Build could not start. Try again.");
    $("build").disabled = false;
    return;
  }
  $("build").disabled = false;
  await loadCreations();
  startPolling();
}

// ---- "add your key" modal (shown when Build is clicked with no key set) ---
function showKeyModal() {
  if (document.getElementById("key-modal")) return;
  const overlay = document.createElement("div");
  overlay.id = "key-modal";
  overlay.style.cssText =
    "position:fixed;inset:0;background:rgba(17,24,39,.5);display:flex;align-items:center;" +
    "justify-content:center;z-index:50;padding:16px;";
  const card = document.createElement("div");
  card.style.cssText =
    "background:#fff;border-radius:14px;max-width:460px;width:100%;padding:24px 26px;" +
    "box-shadow:0 10px 40px rgba(0,0,0,.18);";
  card.innerHTML =
    '<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">' +
    '<i class="ti ti-key" style="font-size:20px;color:#2563eb"></i>' +
    '<h3 style="margin:0;font-size:17px;font-weight:600">Add your Anthropic API key</h3></div>' +
    '<p style="margin:0 0 14px;color:#4b5563;font-size:14px;line-height:1.55">' +
    "Reel Studio uses the Anthropic API to author your reel. Add your key, then start the app again:</p>" +
    '<ol style="margin:0 0 16px;padding-left:18px;color:#111827;font-size:14px;line-height:1.7">' +
    "<li>In the project folder, copy the example file:" +
    '<br><code style="background:#f3f4f6;padding:2px 6px;border-radius:5px">cp .env.example .env</code></li>' +
    '<li>Open <code style="background:#f3f4f6;padding:2px 6px;border-radius:5px">.env</code> and set:' +
    '<br><code style="background:#f3f4f6;padding:2px 6px;border-radius:5px">ANTHROPIC_API_KEY=sk-ant-...</code></li>' +
    "<li>Restart the app:" +
    '<br><code style="background:#f3f4f6;padding:2px 6px;border-radius:5px">docker compose up</code></li></ol>' +
    '<p style="margin:0 0 16px;color:#6b7280;font-size:13px">Get a key at console.anthropic.com. ' +
    "Your style, script, and voice options above stay as you set them.</p>" +
    '<div style="text-align:right"><button id="key-modal-close" ' +
    'style="border:1px solid #2563eb;color:#2563eb;background:#fff;border-radius:8px;' +
    'padding:7px 16px;font-size:14px;cursor:pointer">Got it</button></div>';
  overlay.appendChild(card);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });
  document.body.appendChild(overlay);
  document.getElementById("key-modal-close").addEventListener("click", () => overlay.remove());
}

// ---- creations -----------------------------------------------------------
async function loadCreations() {
  const box = $("creations");
  clearError($("creations-error"));
  let items;
  try {
    items = await getJSON(`${API}/creations`);
  } catch (e) {
    showError($("creations-error"), "Could not load creations.");
    return;
  }
  if (!Array.isArray(items) || items.length === 0) {
    box.innerHTML = '<p class="muted-note">No creations yet.</p>';
    return;
  }
  box.innerHTML = "";
  for (const c of items) box.appendChild(renderCreation(c));
  maybePoll(items);
}

function renderCreation(c) {
  const el = document.createElement("div");
  el.className = "creation";

  const row = document.createElement("div");
  row.className = "creation-row";

  const meta = document.createElement("div");
  meta.className = "creation-meta";
  meta.innerHTML =
    `${fmtDate(c.created_at)}<span class="dot">·</span>` +
    `<span class="style"></span><span class="dot">·</span>` +
    `<span class="summary"></span>`;
  meta.querySelector(".style").textContent = c.style_label || "";
  meta.querySelector(".summary").textContent = c.summary || "";

  const right = document.createElement("div");
  right.style.display = "flex";
  right.style.alignItems = "center";
  right.style.gap = "8px";

  const status = document.createElement("span");
  status.className = "status " + (c.status || "");
  status.textContent = c.status || "";

  const del = document.createElement("button");
  del.className = "del-btn";
  del.title = "Delete";
  del.innerHTML = '<i class="ti ti-trash"></i>';
  del.addEventListener("click", (ev) => { ev.stopPropagation(); deleteCreation(c.id); });

  right.append(status, del);
  row.append(meta, right);
  row.addEventListener("click", () => toggle(c.id));
  el.appendChild(row);

  if (expanded.has(c.id)) el.appendChild(renderBody(c));
  return el;
}

function renderBody(c) {
  const body = document.createElement("div");
  body.className = "creation-body";

  if (c.script) {
    const pre = document.createElement("pre");
    pre.textContent = c.script;
    body.appendChild(pre);
  }

  if (c.status === "done" && c.asset && c.asset.url) {
    const v = document.createElement("video");
    v.controls = true;
    v.src = c.asset.url;
    body.appendChild(v);
  } else if (c.status === "failed") {
    const p = document.createElement("div");
    p.className = "failed-msg";
    p.textContent = "Build failed";
    body.appendChild(p);
  } else if (c.status === "pending" || c.status === "rendering") {
    const p = document.createElement("div");
    p.className = "building";
    p.textContent = "Currently building…";
    body.appendChild(p);
  }
  return body;
}

function toggle(id) {
  if (expanded.has(id)) expanded.delete(id);
  else expanded.add(id);
  loadCreations();
}

async function deleteCreation(id) {
  try {
    const r = await fetch(`${API}/creations/${id}`, { method: "DELETE" });
    if (!r.ok) throw new Error(`${r.status}`);
  } catch (e) {
    showError($("creations-error"), "Could not delete that creation.");
    return;
  }
  expanded.delete(id);
  loadCreations();
}

// ---- polling while anything is building ----------------------------------
function maybePoll(items) {
  const active = items.some((c) => c.status === "pending" || c.status === "rendering");
  if (active) startPolling();
  else stopPolling();
}
function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(loadCreations, 2000);
}
function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

// ---- footage label -------------------------------------------------------
$("footage").addEventListener("change", (e) => {
  const f = e.target.files && e.target.files[0];
  $("footage-name").textContent = f ? f.name : "";
});

$("build").addEventListener("click", build);

// ---- key-upgrade note (non-blocking; baseline renders regardless) --------
async function initKeyNote() {
  let health = {};
  try { health = await getJSON("/api/health"); } catch (e) { return; }
  if (health.ai_authoring) return;   // key present — no note needed
  const bar = $("build").closest("div");
  if (!bar || document.getElementById("key-note")) return;
  const note = document.createElement("div");
  note.id = "key-note";
  note.style.cssText =
    "display:flex;align-items:center;gap:6px;margin-top:8px;color:#6b7280;font-size:13px;";
  note.innerHTML =
    '<i class="ti ti-info-circle" style="font-size:15px"></i>' +
    "<span>No API key set — rendering the built-in baseline. " +
    '<a href="#" id="key-note-how" style="color:#2563eb;text-decoration:none">' +
    "Add an Anthropic key</a> for AI-authored reels.</span>";
  bar.parentNode.insertBefore(note, bar.nextSibling);
  document.getElementById("key-note-how").addEventListener("click", (e) => { e.preventDefault(); showKeyModal(); });
}

// ---- init ----------------------------------------------------------------
loadStyles();
loadCreations();
initKeyNote();
