"""The web page (served by ui/web/server.py). One file, no CDN, plain JS; a .py so an
installer ships it (they only pack .py / .json / .sh). Layout: alert banner, live job card (progress,
top-view toolpath, feed / spindle / load, positions), Hold / Abort, then the job files.
"""

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>gDeck</title>
<style>
:root { --bg:#16191d; --card:#1f252b; --card2:#262e35; --line:#2f3840; --text:#e8ecef; --dim:#9aa7b2;
        --go:#138a6a; --warn:#c98a1b; --bad:#b3362c; --busy:#2f6db3; --cut:#4ea3ff; --done:#56606a; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:16px/1.45 system-ui, sans-serif; }
main { max-width:980px; margin:0 auto; padding:14px 16px 60px; }
header { display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
h1 { font-size:22px; margin:0; } h2 { font-size:17px; margin:0 0 10px; }
.dim { color:var(--dim); } .small { font-size:14px; }
.pill { padding:4px 12px; border-radius:999px; font-weight:600; background:var(--card2); }
.pill.ready { background:var(--go); } .pill.busy { background:var(--busy); }
.pill.warn { background:var(--warn); } .pill.bad { background:var(--bad); }
.spacer { flex:1; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; margin-bottom:14px; }
button { font:inherit; background:var(--card2); color:var(--text); border:1px solid var(--line);
         border-radius:8px; padding:8px 14px; cursor:pointer; }
button:hover:not(:disabled) { border-color:#4a5a68; }
button:disabled { opacity:.45; cursor:default; }
button.go { background:var(--go); border-color:var(--go); color:#fff; }
button.hold { background:var(--warn); border-color:var(--warn); color:#111; font-weight:700; }
button.abort { background:var(--bad); border-color:var(--bad); color:#fff; font-weight:700; }
button.big { font-size:20px; padding:14px 0; flex:1; }
#alert { display:none; border-radius:10px; padding:14px 16px; margin-bottom:14px; background:#3d2c0f;
         border:1px solid var(--warn); }
#alert.bad { background:#3a1714; border-color:var(--bad); } #alert.ok { background:#123026; border-color:var(--go); }
#alert b { display:block; font-size:18px; margin-bottom:4px; } #alert p { margin:0; white-space:pre-line; }
.bar { height:12px; background:#0d0f12; border-radius:6px; overflow:hidden; margin:10px 0 6px; }
.bar > div { height:100%; width:0; background:var(--go); transition:width .4s; }
.grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin-top:12px; }
.tile { background:var(--card2); border-radius:8px; padding:10px 12px; }
.tile .k { color:var(--dim); font-size:13px; } .tile .v { font-size:20px; font-weight:600; }
.load { height:8px; border-radius:4px; background:#0d0f12; overflow:hidden; margin-top:6px; }
.load > div { height:100%; width:0; }
table { width:100%; border-collapse:collapse; }
td, th { padding:7px 6px; border-bottom:1px solid var(--line); text-align:left; }
th { color:var(--dim); font-weight:500; font-size:14px; }
td.r, th.r { text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
#pos td.r { font-size:18px; }
canvas { width:100%; height:360px; background:#0f1215; border-radius:8px; display:block; margin-top:12px; touch-action:none; }
.stops { display:flex; gap:12px; margin-top:12px; }
.toolbar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:10px; }
.crumbs a { color:var(--cut); cursor:pointer; text-decoration:none; } .crumbs span { color:var(--dim); }
#drop { border:2px dashed #3a4b59; border-radius:10px; padding:16px; text-align:center; color:var(--dim); margin-bottom:10px; }
#drop.over { border-color:var(--go); background:#13261f; color:var(--text); }
tr.sel { background:#22313d; } tr.row:hover { background:#1b2228; }
td.name a { color:var(--text); cursor:pointer; } td.name a.dir { color:var(--cut); font-weight:600; }
.tag { font-size:12px; padding:1px 7px; border-radius:6px; background:var(--go); color:#fff; margin-left:6px; }
.tag.warn { background:var(--warn); color:#111; }
input[type=checkbox] { width:20px; height:20px; vertical-align:middle; }
#bulk { display:none; } #log div { padding:4px 0; font-size:14px; }
.ok { color:#6fd58a; } .err { color:#ff8a7e; }
.modal { position:fixed; inset:0; background:rgba(0,0,0,.6); display:none; align-items:center; justify-content:center; padding:16px; z-index:10; }
.modal > div { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; width:100%; max-width:520px; max-height:85vh; overflow:auto; }
.modal h3 { margin:0 0 12px; } .modal .acts { display:flex; gap:10px; justify-content:flex-end; margin-top:14px; }
.modal input[type=text] { width:100%; font:inherit; padding:9px; background:#0f1215; color:var(--text); border:1px solid var(--line); border-radius:8px; }
#toast { position:fixed; bottom:16px; left:50%; transform:translateX(-50%); background:var(--card2); border:1px solid var(--line);
         padding:10px 16px; border-radius:10px; display:none; z-index:20; max-width:90vw; }
@media (max-width:600px) { canvas { height:260px; } td.hide { display:none; } }
</style></head><body><main>
<header>
  <h1>gDeck</h1><span id="state" class="pill">Connecting…</span>
  <span id="tool" class="dim small"></span><span class="spacer"></span>
  <button id="sound" title="Beep when the job needs you">🔕 Sound off</button>
</header>
<div id="alert"><b id="alertTitle"></b><p id="alertText"></p></div>

<div class="card" id="live">
  <h2 id="file">No file loaded</h2>
  <div class="bar"><div id="prog"></div></div>
  <div id="progText" class="dim small">&nbsp;</div>
  <div class="grid">
    <div class="tile"><div class="k">Feed</div><div class="v" id="feed">–</div><div class="k" id="feedOv"></div></div>
    <div class="tile"><div class="k">Spindle</div><div class="v" id="spin">–</div>
      <div class="load"><div id="loadBar"></div></div><div class="k" id="spinOv"></div></div>
    <div class="tile"><div class="k">Position (work / machine)</div>
      <table id="pos"></table></div>
  </div>
  <canvas id="tp"></canvas>
  <div class="dim small" id="tpNote">Top view. Grey = already cut, blue = still to cut, orange = the bit.</div>
  <div class="stops">
    <button class="big hold" id="hold" disabled>❚❚ Hold</button>
    <button class="big abort" id="abort" disabled>■ Abort</button>
  </div>
  <p class="dim small">Start and Resume only on the touchscreen. These buttons are <b>not an E-stop</b>:
    they need the Wi-Fi, the touchscreen and gDeck working. The red button on the machine is the real stop.</p>
</div>

<div class="card" id="filesCard">
  <h2>Job files</h2>
  <div class="toolbar">
    <span class="crumbs" id="crumbs"></span><span class="spacer"></span>
    <button id="newFolder">New folder</button>
    <button id="upFiles" class="go">Upload files</button>
    <button id="upFolder">Upload folder</button>
    <button id="trashBtn">Trash</button>
  </div>
  <input id="fileIn" type="file" multiple hidden accept=".nc,.gcode,.ngc,.tap,.cnc,.gc,.txt">
  <input id="dirIn" type="file" multiple hidden webkitdirectory>
  <div id="drop">Drop G-code files or folders here (they go into this folder)
    <label style="display:block;margin-top:8px"><input type="checkbox" id="loadAfter"> Load the last one on the touchscreen when it arrives (only if no job is running)</label></div>
  <div id="log"></div>
  <div class="toolbar" id="bulk"><span id="bulkN"></span><span class="spacer"></span>
    <button id="bulkMove">Move to…</button><button id="bulkDel">Delete</button><button id="bulkNone">Clear</button></div>
  <table id="list"></table>
</div>
<p class="dim small">Delete goes to the trash (restorable here or on the touchscreen). Del key deletes the selected files.</p>
</main>

<div class="modal" id="modal"><div><h3 id="mTitle"></h3><div id="mBody"></div><div class="acts" id="mActs"></div></div></div>
<div id="toast"></div>

<script>
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const size = n => n < 1024 ? n + " B" : n < 1048576 ? (n/1024).toFixed(1) + " KB" : (n/1048576).toFixed(1) + " MB";
const when = t => new Date(t * 1000).toLocaleString([], {dateStyle:"short", timeStyle:"short"});
const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };
let S = null;                // last status

async function api(path, body) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json", "X-gDeck":"1"},
                                body:JSON.stringify(body || {})});
  let j = {}; try { j = await r.json(); } catch (e) {}
  if (!r.ok || j.ok === false) throw new Error(j.message || ("HTTP " + r.status));
  return j.message;
}
function toast(text, bad) {
  const t = $("#toast"); t.textContent = text; t.className = bad ? "err" : ""; t.style.display = "block";
  clearTimeout(toast.h); toast.h = setTimeout(() => t.style.display = "none", 4000);
}

// ---------------------------------------------------------------- sound alerts
let audio = null, soundOn = store("gdeck-sound") === "1";
function soundLabel() { $("#sound").textContent = soundOn ? "🔔 Sound on" : "🔕 Sound off"; }
$("#sound").onclick = () => { soundOn = !soundOn; store("gdeck-sound", soundOn ? "1" : "0"); soundLabel(); if (soundOn) beep(1); };
function beep(times) {
  if (!soundOn) return;
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    for (let i = 0; i < times; i++) {
      const o = audio.createOscillator(), g = audio.createGain(), t0 = audio.currentTime + i * 0.35;
      o.frequency.value = 880; o.connect(g); g.connect(audio.destination);
      g.gain.setValueAtTime(0.0001, t0); g.gain.exponentialRampToValueAtTime(0.3, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.25); o.start(t0); o.stop(t0 + 0.3);
    }
  } catch (e) {}
}
soundLabel();

// ---------------------------------------------------------------- live status
function showAlert(title, text, cls) {
  const a = $("#alert");
  if (!title) { a.style.display = "none"; document.title = "gDeck"; return; }
  a.className = cls || ""; a.style.display = "block";
  $("#alertTitle").textContent = title; $("#alertText").textContent = text || "";
  document.title = "● " + title + " · gDeck";
}
async function poll() {
  try {
    const r = await fetch("/api/status"); S = await r.json();
    if (!r.ok) throw new Error(S.message);
  } catch (e) { $("#state").textContent = "Touchscreen not answering"; $("#state").className = "pill bad"; return; }
  $("#state").textContent = S.state; $("#state").className = "pill " + (S.tone || "");
  $("#tool").textContent = (S.tool ? "Tool: " + S.tool + " · " : "") + (S.wcs || "") + " · " + (S.units || "");
  const p = S.progress || {};
  $("#file").textContent = S.file || "No file loaded";
  $("#prog").style.width = ((p.fraction || 0) * 100) + "%";
  const bits = [];
  if (p.total) bits.push("Line " + p.line + " / " + p.total, Math.round((p.fraction || 0) * 100) + " %");
  if (p.operation) bits.push(p.operation);
  if (p.elapsed_text) bits.push(S.result === "complete" ? "finished in " + p.elapsed_text : p.elapsed_text + " elapsed");
  if (p.left_text && S.running) bits.push("about " + p.left_text + " left");
  if (S.paused) bits.push("PAUSED");
  if (S.routine) bits.push(S.routine);
  $("#progText").textContent = bits.join(" · ") || " ";
  if (S.feed) {
    $("#feed").textContent = Math.round(S.feed.actual) + " " + S.feed.unit;
    $("#feedOv").textContent = "target " + Math.round(S.feed.target) + " · override " + S.feed.override + " %";
    const sp = S.spindle;
    $("#spin").textContent = sp.on ? sp.rpm + " rpm" : "off";
    const ld = sp.on && sp.load != null ? sp.load : 0;
    const lb = $("#loadBar"); lb.style.width = Math.min(100, ld) + "%";
    lb.style.background = ld >= 90 ? "var(--bad)" : ld >= 75 ? "var(--warn)" : "var(--go)";
    $("#spinOv").textContent = (sp.on && sp.load != null ? "load " + Math.round(sp.load) + " % · " : "") + "override " + sp.override + " %";
  }
  $("#pos").innerHTML = (S.axes || []).map(a => "<tr><td>" + a.axis + "</td><td class=r>" + esc(a.work) +
    "</td><td class='r dim'>" + esc(a.machine) + "</td></tr>").join("");
  $("#hold").disabled = !S.can_stop || S.paused; $("#abort").disabled = !S.can_stop;
  const pr = S.prompt;
  if (pr && pr.kind !== "confirm") showAlert(pr.title, pr.text + (pr.kind === "complete" ? "" : "\n\nAnswer it on the touchscreen."),
                                       pr.kind === "error" ? "bad" : pr.kind === "complete" ? "ok" : "");
  else showAlert(null);
  if (S.file_path !== tpFor) loadToolpath();
  drawToolpath();
  if (S.file_path !== lastLoaded) { lastLoaded = S.file_path; if (!trashView) listDir(cwd, true); }
}
$("#hold").onclick = async () => { if (!confirm("Hold the job? Resume it on the touchscreen.")) return;
  try { toast(await api("/api/hold")); } catch (e) { toast(e.message, true); } poll(); };
$("#abort").onclick = async () => { if (!confirm("Abort the job? This can't be undone; you'd restart the file from the touchscreen.")) return;
  try { toast(await api("/api/abort")); } catch (e) { toast(e.message, true); } poll(); };

// events: beep + alert even between polls
const ALERT = {toolchange_waiting:["Tool change waiting", 3], m0_pause:["Program paused (M0)", 3], job_finished:["Job finished", 2],
               job_aborted:["Job aborted", 2], error:["Controller error", 3], estop:["E-stop pressed", 3]};
function listen() {
  let after = 0;
  const es = new EventSource("/api/events?after=" + (Number(store("gdeck-ev")) || 0));
  for (const k of Object.keys(ALERT)) es.addEventListener(k, m => {
    const ev = JSON.parse(m.data); store("gdeck-ev", ev.id);
    if (Date.now() / 1000 - ev.time > 120) return;          // old news after a reconnect
    const [title, n] = ALERT[k];
    beep(n);
    const text = ev.message || ev.text || ev.file || "";
    toast(title + (text ? ": " + text : "") + (ev.again ? " (still waiting)" : ""), k === "error" || k === "estop");
    poll();
  });
  es.onerror = () => {};
}

// ---------------------------------------------------------------- toolpath (top view)
let TP = null, tpFor = undefined, lastLoaded = undefined;
async function loadToolpath() {
  tpFor = S.file_path; TP = null;
  if (!S.file) { drawToolpath(); return; }
  try {
    const meta = await (await fetch("/api/toolpath")).json();
    if (!meta.id) { drawToolpath(); return; }
    const buf = await (await fetch("/api/toolpath.bin")).arrayBuffer();
    const n = meta.segments;
    TP = {meta, n, x0:new Float32Array(buf, 0, n), y0:new Float32Array(buf, 4*n, n), x1:new Float32Array(buf, 8*n, n),
          y1:new Float32Array(buf, 12*n, n), line:new Int32Array(buf, 16*n, n), kind:new Uint8Array(buf, 20*n, n)};
  } catch (e) { TP = null; }
  drawToolpath();
}
function drawToolpath() {
  const c = $("#tp"), dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
  if (c.width !== w * dpr || c.height !== h * dpr) { c.width = w * dpr; c.height = h * dpr; }
  const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  if (!TP || !TP.n) { g.fillStyle = "#56606a"; g.font = "15px system-ui"; g.fillText(S && S.file ? "No moves to draw" : "No file loaded", 16, 28); return; }
  let lx = Infinity, ly = Infinity, hx = -Infinity, hy = -Infinity;
  for (let i = 0; i < TP.n; i++) { if (!TP.kind[i]) continue;
    lx = Math.min(lx, TP.x0[i], TP.x1[i]); hx = Math.max(hx, TP.x0[i], TP.x1[i]);
    ly = Math.min(ly, TP.y0[i], TP.y1[i]); hy = Math.max(hy, TP.y0[i], TP.y1[i]); }
  if (lx === Infinity) { lx = ly = 0; hx = hy = 1; }
  const pad = 16, sx = (w - 2 * pad) / Math.max(hx - lx, 1e-3), sy = (h - 2 * pad) / Math.max(hy - ly, 1e-3), s = Math.min(sx, sy);
  const ox = pad + (w - 2 * pad - (hx - lx) * s) / 2, oy = pad + (h - 2 * pad - (hy - ly) * s) / 2;
  const X = x => ox + (x - lx) * s, Y = y => h - (oy + (y - ly) * s);
  const cur = S && (S.running || S.result) ? (S.progress.line || 0) : 0;
  const pass = (pred, style, width, dash) => {
    g.beginPath(); g.strokeStyle = style; g.lineWidth = width; g.setLineDash(dash || []);
    for (let i = 0; i < TP.n; i++) if (pred(i)) { g.moveTo(X(TP.x0[i]), Y(TP.y0[i])); g.lineTo(X(TP.x1[i]), Y(TP.y1[i])); }
    g.stroke(); };
  pass(i => !TP.kind[i] && TP.line[i] > cur, "#3a4652", 1, [4, 4]);
  pass(i => TP.kind[i] && TP.line[i] > cur, getComputedStyle(document.body).getPropertyValue("--cut"), 1.4);
  pass(i => TP.kind[i] && TP.line[i] <= cur, "#56606a", 1.4);
  g.setLineDash([]);
  if (S && S.tool_pos) {
    const k = TP.meta.scale || 1, x = X(S.tool_pos[0] * k), y = Y(S.tool_pos[1] * k);
    if (x > -20 && x < w + 20 && y > -20 && y < h + 20) { g.fillStyle = "#ff9a3c"; g.beginPath(); g.arc(x, y, 6, 0, 7); g.fill(); }
  }
}
window.addEventListener("resize", drawToolpath);

// ---------------------------------------------------------------- files
let cwd = store("gdeck-dir") || "", listing = null, sel = new Set(), trashView = false;
const join = (d, n) => d ? d + "/" + n : n;
function crumbs() {
  const parts = cwd ? cwd.split("/") : [];
  let html = "<a data-d=''>Job files</a>";
  parts.forEach((p, i) => html += " <span>/</span> <a data-d='" + esc(parts.slice(0, i + 1).join("/")) + "'>" + esc(p) + "</a>");
  if (trashView) html += " <span>/</span> Trash";
  $("#crumbs").innerHTML = html;
  $("#crumbs").querySelectorAll("a").forEach(a => a.onclick = () => { trashView = false; listDir(a.dataset.d); });
}
async function listDir(d, quiet) {
  try {
    const r = await fetch("/api/ls?dir=" + encodeURIComponent(d)); const j = await r.json();
    if (!r.ok) throw new Error(j.message);
    if (d !== cwd) sel.clear();
    cwd = j.dir; listing = j; store("gdeck-dir", cwd);
  } catch (e) { if (!quiet) toast(e.message, true); if (d) return listDir(""); return; }
  render();
}
function render() {
  crumbs();
  $("#trashBtn").textContent = trashView ? "Back to files" : "Trash";
  if (trashView) return renderTrash();
  const j = listing, rows = [];
  rows.push("<tr><th><input type=checkbox id=all></th><th>Name</th><th class='r hide'>Size</th><th class='r hide'>Changed</th><th></th></tr>");
  if (cwd) rows.push("<tr class=row><td></td><td class=name><a class=dir data-up=1>⬑ Up</a></td><td class=hide></td><td class=hide></td><td></td></tr>");
  for (const f of j.folders) { const p = join(cwd, f.name);
    rows.push("<tr class='row" + (sel.has(p) ? " sel" : "") + "'><td><input type=checkbox data-p='" + esc(p) + "'" + (sel.has(p) ? " checked" : "") +
      "></td><td class=name><a class=dir data-d='" + esc(p) + "'>📁 " + esc(f.name) + "</a></td><td class='r hide'></td><td class='r hide dim'>" +
      when(f.mtime) + "</td><td class=r><button data-ren='" + esc(p) + "'>Rename</button></td></tr>"); }
  for (const f of j.files) { const p = join(cwd, f.name);
    const tags = (p === j.loaded ? "<span class=tag>" + (j.running ? "running" : "loaded") + "</span>" : "") +
                 (f.copying ? "<span class='tag warn'>copying</span>" : "");
    rows.push("<tr class='row" + (sel.has(p) ? " sel" : "") + "'><td><input type=checkbox data-p='" + esc(p) + "'" + (sel.has(p) ? " checked" : "") +
      "></td><td class=name><a data-i='" + esc(p) + "'>" + esc(f.name) + "</a>" + tags + "</td><td class='r hide'>" + size(f.size) +
      "</td><td class='r hide dim'>" + when(f.mtime) + "</td><td class=r><button class=go data-l='" + esc(p) + "'" +
      (j.running || f.copying ? " disabled" : "") + ">Load</button> <button data-i='" + esc(p) + "'>⋯</button></td></tr>"); }
  if (!j.folders.length && !j.files.length) rows.push("<tr><td></td><td class=dim colspan=4>Empty folder</td></tr>");
  $("#list").innerHTML = rows.join("");
  $("#list").querySelectorAll("[data-d]").forEach(a => a.onclick = () => listDir(a.dataset.d));
  $("#list").querySelectorAll("[data-up]").forEach(a => a.onclick = () => listDir(cwd.split("/").slice(0, -1).join("/")));
  $("#list").querySelectorAll("[data-i]").forEach(a => a.onclick = () => info(a.dataset.i));
  $("#list").querySelectorAll("[data-ren]").forEach(a => a.onclick = () => rename(a.dataset.ren));
  $("#list").querySelectorAll("[data-l]").forEach(a => a.onclick = async () => {
    try { toast(await api("/api/load", {path:a.dataset.l})); } catch (e) { toast(e.message, true); } poll(); listDir(cwd, true); });
  $("#list").querySelectorAll("input[data-p]").forEach(c => c.onchange = () => { c.checked ? sel.add(c.dataset.p) : sel.delete(c.dataset.p); render(); });
  const all = $("#all"), here = [...j.folders, ...j.files].map(f => join(cwd, f.name));
  all.checked = here.length && here.every(p => sel.has(p));
  all.onchange = () => { here.forEach(p => all.checked ? sel.add(p) : sel.delete(p)); render(); };
  $("#bulk").style.display = sel.size ? "flex" : "none";
  $("#bulkN").textContent = sel.size + " selected";
}
async function renderTrash() {
  $("#bulk").style.display = "none";
  let items = [];
  try { items = await (await fetch("/api/trash")).json(); } catch (e) {}
  const rows = ["<tr><th>Name</th><th class='hide'>From</th><th class='r hide'>Deleted</th><th></th></tr>"];
  for (const t of items) rows.push("<tr class=row><td>" + esc(t.name) + "</td><td class='hide dim'>" + esc(t.from || "Job files") +
    "</td><td class='r hide dim'>" + when(t.deleted) + "</td><td class=r><button class=go data-r='" + esc(t.id) +
    "'>Restore</button> <button data-x='" + esc(t.id) + "'>Delete forever</button></td></tr>");
  if (!items.length) rows.push("<tr><td class=dim colspan=4>The trash is empty</td></tr>");
  $("#list").innerHTML = rows.join("");
  $("#list").querySelectorAll("[data-r]").forEach(b => b.onclick = async () => {
    try { toast(await api("/api/restore", {ids:[b.dataset.r]})); } catch (e) { toast(e.message, true); } renderTrash(); });
  $("#list").querySelectorAll("[data-x]").forEach(b => b.onclick = async () => {
    if (!confirm("Delete it for good? This can't be undone.")) return;
    try { toast(await api("/api/purge", {ids:[b.dataset.x]})); } catch (e) { toast(e.message, true); } renderTrash(); });
}
$("#trashBtn").onclick = () => { trashView = !trashView; trashView ? render() : listDir(cwd); };

// modal
function modal(title, html, acts) {
  $("#mTitle").textContent = title; $("#mBody").innerHTML = html; const a = $("#mActs"); a.innerHTML = "";
  for (const [label, cls, fn] of acts) { const b = document.createElement("button"); b.textContent = label; if (cls) b.className = cls;
    b.onclick = async () => { if (fn && (await fn()) === false) return; closeModal(); }; a.appendChild(b); }
  $("#modal").style.display = "flex";
  const inp = $("#mBody").querySelector("input[type=text]"); if (inp) { inp.focus(); inp.select(); }
}
const closeModal = () => $("#modal").style.display = "none";
$("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
function ask(title, label, value, ok) {
  modal(title, "<p>" + esc(label) + "</p><input type=text id=askIn value='" + esc(value) + "'>",
        [["Cancel", "", null], ["OK", "go", async () => { try { toast(await ok($("#askIn").value)); } catch (e) { toast(e.message, true); return false; } listDir(cwd, true); }]]);
  $("#askIn").onkeydown = e => { if (e.key === "Enter") $("#mActs").lastChild.click(); };
}
$("#newFolder").onclick = () => ask("New folder", "Name for the folder in " + (cwd || "Job files") + ":", "", n => api("/api/mkdir", {dir:cwd, name:n}));
function rename(p) { const name = p.split("/").pop(); ask("Rename", "New name for " + name + ":", name, n => api("/api/rename", {path:p, name:n})); }
async function info(p) {
  modal(p.split("/").pop(), "<p class=dim>Reading the file…</p>", [["Close", "", null]]);
  let j; try { const r = await fetch("/api/info?path=" + encodeURIComponent(p)); j = await r.json(); if (!r.ok) throw new Error(j.message); }
  catch (e) { $("#mBody").innerHTML = "<p class=err>" + esc(e.message) + "</p>"; return; }
  const u = S && S.units === "in" ? 25.4 : 1, un = S && S.units === "in" ? "in" : "mm", d = un === "in" ? 3 : 1;
  const rows = [["Size", size(j.size)], ["Lines", j.lines]];
  if (j.size_mm) rows.push(["Cut size", j.size_mm.map(v => (v / u).toFixed(d)).join(" × ") + " " + un], ["Lowest Z", (j.lowest_z_mm / u).toFixed(d + 1) + " " + un]);
  if (j.time_text) rows.push(["Time (about)", j.time_text]);
  if (j.tools && j.tools.length) rows.push(["Tools", j.tools.map(t => "T" + t).join(", ")]);
  let html = "<table>" + rows.map(r => "<tr><td class=dim>" + r[0] + "</td><td>" + esc(r[1]) + "</td></tr>").join("") + "</table>";
  if (j.error_count) html += "<p class=err>" + j.error_count + " line(s) the controller can't run:<br>" + j.errors.map(esc).join("<br>") + "</p>";
  $("#mBody").innerHTML = html;
  const a = $("#mActs"); a.innerHTML = "";
  const mk = (label, cls, fn) => { const b = document.createElement("button"); b.textContent = label; if (cls) b.className = cls; b.onclick = fn; a.appendChild(b); };
  mk("Delete", "", async () => { if (!confirm("Move " + p + " to the trash?")) return; try { toast(await api("/api/delete", {paths:[p]})); } catch (e) { toast(e.message, true); } closeModal(); listDir(cwd, true); });
  mk("Rename", "", () => { closeModal(); rename(p); });
  mk("Download", "", () => { location.href = "/api/download?path=" + encodeURIComponent(p); });
  mk("Load", "go", async () => { try { toast(await api("/api/load", {path:p})); } catch (e) { toast(e.message, true); } closeModal(); poll(); listDir(cwd, true); });
  mk("Close", "", closeModal);
}
// move-to: browse folders in the modal
async function moveTo(paths, d) {
  let j; try { j = await (await fetch("/api/ls?dir=" + encodeURIComponent(d))).json(); } catch (e) { return; }
  const up = d ? "<p><a class=dir data-m='" + esc(d.split("/").slice(0, -1).join("/")) + "'>⬑ Up</a></p>" : "";
  const list = j.folders.map(f => "<p><a class=dir data-m='" + esc(join(d, f.name)) + "'>📁 " + esc(f.name) + "</a></p>").join("") || "<p class=dim>No folders here</p>";
  modal("Move " + paths.length + " item" + (paths.length === 1 ? "" : "s") + " to…", "<p><b>" + esc(d || "Job files") + "</b></p>" + up +
        "<div class=name>" + list + "</div>",
        [["Cancel", "", null], ["Move here", "go", async () => { try { toast(await api("/api/move", {paths, to:d})); } catch (e) { toast(e.message, true); }
          sel.clear(); listDir(cwd, true); }]]);
  $("#mBody").querySelectorAll("[data-m]").forEach(a => { a.style.cursor = "pointer"; a.style.color = "var(--cut)"; a.onclick = () => moveTo(paths, a.dataset.m); });
}
$("#bulkMove").onclick = () => moveTo([...sel], cwd);
async function deleteSel() {
  if (!sel.size || !confirm("Move " + sel.size + " item(s) to the trash?")) return;
  try { toast(await api("/api/delete", {paths:[...sel]})); } catch (e) { toast(e.message, true); }
  sel.clear(); listDir(cwd, true);
}
$("#bulkDel").onclick = deleteSel;
$("#bulkNone").onclick = () => { sel.clear(); render(); };
document.addEventListener("keydown", e => {
  if (e.key === "Escape") closeModal();
  if ((e.key === "Delete" || e.key === "Backspace") && sel.size && $("#modal").style.display !== "flex" &&
      !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); deleteSel(); }
});

// uploads (files and whole folders, keeping subfolders)
const loadAfter = $("#loadAfter");
loadAfter.checked = store("gdeck-load") === "1";
loadAfter.onchange = () => store("gdeck-load", loadAfter.checked ? "1" : "0");
function log(text, cls) { const d = document.createElement("div"); d.className = cls || ""; d.textContent = text; $("#log").prepend(d);
  while ($("#log").children.length > 8) $("#log").lastChild.remove(); }
function put(rel, file, load) {
  return new Promise(res => {
    const x = new XMLHttpRequest();
    x.open("PUT", "/api/upload?dir=" + encodeURIComponent(cwd) + "&name=" + encodeURIComponent(rel) + "&load=" + (load ? 1 : 0));
    x.upload.onprogress = e => { if (e.lengthComputable) $("#drop").firstChild.textContent = "Uploading " + rel + " " + Math.round(100 * e.loaded / e.total) + " %"; };
    x.onload = () => { let r = {}; try { r = JSON.parse(x.responseText); } catch (e) {} log(r.message || (rel + ": " + x.status), r.ok ? "ok" : "err"); res(); };
    x.onerror = () => { log(rel + ": upload failed", "err"); res(); };
    x.send(file);
  });
}
async function send(items) {          // [[relative path, File]]
  const g = items.filter(([rel]) => /\.(nc|gcode|ngc|tap|cnc|gc|txt)$/i.test(rel));
  if (items.length && !g.length) log("No G-code files in that (.nc, .gcode, .ngc, .tap …)", "err");
  for (let i = 0; i < g.length; i++) await put(g[i][0], g[i][1], loadAfter.checked && i === g.length - 1);
  $("#drop").firstChild.textContent = "Drop G-code files or folders here (they go into this folder)";
  listDir(cwd, true);
}
$("#upFiles").onclick = () => $("#fileIn").click();
$("#upFolder").onclick = () => $("#dirIn").click();
$("#fileIn").onchange = e => { send([...e.target.files].map(f => [f.name, f])); e.target.value = ""; };
$("#dirIn").onchange = e => { send([...e.target.files].map(f => [f.webkitRelativePath || f.name, f])); e.target.value = ""; };
async function walk(entry, prefix, out) {
  if (entry.isFile) { out.push([prefix + entry.name, await new Promise((res, rej) => entry.file(res, rej))]); return; }
  const reader = entry.createReader();
  for (;;) { const batch = await new Promise((res, rej) => reader.readEntries(res, rej)); if (!batch.length) break;
    for (const e of batch) await walk(e, prefix + entry.name + "/", out); }
}
const drop = $("#drop");
drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = async e => {
  e.preventDefault(); drop.classList.remove("over");
  const entries = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!entries.length) return send([...e.dataTransfer.files].map(f => [f.name, f]));
  const out = []; for (const en of entries) await walk(en, "", out); send(out);
};

listDir(cwd); poll(); setInterval(poll, 1000); listen();
setInterval(() => { if (!trashView && $("#modal").style.display !== "flex") listDir(cwd, true); }, 5000);
</script></body></html>
"""
