"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const pct = x => { const v = x * 100; return (v > 0 && v < 10 ? v.toFixed(1) : Math.round(v)) + "%"; };
const LEVEL_COLOR = {none: "var(--ok)", low: "var(--ok)", moderate: "var(--mid)", high: "var(--bad)"};
const VERDICT_COLOR = {"identical": "#b42318", "near-duplicate": "#c2410c", "transformed": "#a16207", "partial copy": "#7c3aed"};
let STATUS = {formats: {documents: [], text: [], code: [], images: []}, ocr: false};
let SUPPORTED = new Set();

function toast(msg, ms = 3200) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, ms);
}
function ext(name) { const i = name.lastIndexOf("."); return i < 0 ? "" : name.slice(i).toLowerCase(); }
function typeOf(name) {
  const e = ext(name), f = STATUS.formats;
  if (f.images.includes(e)) return "image";
  if (f.code.includes(e)) return "code";
  return "doc";
}
function when(iso) {
  const d = new Date(iso); if (isNaN(d)) return iso || "";
  return d.toLocaleString(undefined, {year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
}
function size(n) { return n < 1024 ? n + " B" : n < 1 << 20 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB"; }

// ------------------------------------------------------------------ tabs
$$(".tab").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  $$(".tab").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
  $$(".view").forEach(v => v.classList.toggle("on", v.id === "tab-" + name));
  if (name === "library") loadLibrary();
  if (name === "history") loadHistory();
  if (name === "settings") loadSettings();
  if (name === "accuracy") loadBenchmark();
  history.replaceState(null, "", "#" + name);
}

// ------------------------------------------------------------------ file pickers
class FileSet {
  constructor(listEl, countEl, clearBtn) { this.files = []; this.list = listEl; this.count = countEl; this.clear = clearBtn;
    if (clearBtn) clearBtn.addEventListener("click", () => { this.files = []; this.render(); }); }
  add(fileList) {
    let skipped = 0;
    for (const f of fileList) {
      if (!SUPPORTED.has(ext(f.name))) { skipped++; continue; }
      if (!this.files.some(g => g.name === f.name && g.size === f.size && (g.webkitRelativePath || "") === (f.webkitRelativePath || ""))) this.files.push(f);
    }
    if (skipped) toast(`${skipped} file(s) of unsupported types were skipped`);
    this.render();
  }
  render() {
    if (this.list) this.list.innerHTML = this.files.slice(0, 300).map((f, i) =>
      `<li><span class="t">${typeOf(f.name)}</span><span class="n">${esc(f.webkitRelativePath || f.name)}</span>` +
      `<span class="hint">${size(f.size)}</span><button class="x" data-i="${i}" title="Remove">×</button></li>`).join("") +
      (this.files.length > 300 ? `<li class="hint">…and ${this.files.length - 300} more</li>` : "");
    if (this.list) $$(".x", this.list).forEach(b => b.addEventListener("click", e => { e.preventDefault(); this.files.splice(+b.dataset.i, 1); this.render(); }));
    if (this.count) this.count.textContent = this.files.length ? `${this.files.length} file(s), ${size(this.files.reduce((a, f) => a + f.size, 0))}` : "";
    if (this.clear) this.clear.hidden = !this.files.length;
  }
}

function single(input, chosenEl, onChange) {
  const state = {file: null};
  const render = () => {
    const f = state.file;
    if (!f) { chosenEl.innerHTML = ""; onChange && onChange(); return; }
    const img = typeOf(f.name) === "image" ? `<img src="${URL.createObjectURL(f)}" alt="">` : "";
    chosenEl.innerHTML = `<div class="f">${img}<div><b>${esc(f.name)}</b><div class="hint">${typeOf(f.name)} · ${size(f.size)}</div></div><button class="x" title="Remove">×</button></div>`;
    $(".x", chosenEl).addEventListener("click", () => { state.file = null; input.value = ""; render(); });
    onChange && onChange();
  };
  input.addEventListener("change", () => {
    const f = input.files[0];
    if (f && !SUPPORTED.has(ext(f.name))) { toast(`Unsupported file type: ${ext(f.name) || f.name}`); input.value = ""; return; }
    state.file = f || null; render();
  });
  dropTarget(input.closest(".drop"), files => {
    const f = files[0]; if (!f) return;
    if (!SUPPORTED.has(ext(f.name))) { toast(`Unsupported file type: ${ext(f.name) || f.name}`); return; }
    state.file = f; render();
  });
  return state;
}

function dropTarget(el, cb) {
  if (!el) return;
  ["dragenter", "dragover"].forEach(t => el.addEventListener(t, e => { e.preventDefault(); el.classList.add("over"); }));
  ["dragleave", "drop"].forEach(t => el.addEventListener(t, e => { e.preventDefault(); el.classList.remove("over"); }));
  el.addEventListener("drop", async e => cb(await droppedFiles(e.dataTransfer)));
}

async function droppedFiles(dt) {
  // Folders dropped from the file manager are walked recursively.
  const items = [...(dt.items || [])].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!items.length) return [...dt.files];
  const out = [];
  const walk = async (entry, path) => {
    if (entry.isFile) await new Promise(r => entry.file(f => {
      try { Object.defineProperty(f, "webkitRelativePath", {value: path + f.name}); } catch (_) {}
      out.push(f); r(); }, r));
    else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do { batch = await new Promise(r => reader.readEntries(r, () => r([]))); for (const c of batch) await walk(c, path + entry.name + "/"); } while (batch.length);
    }
  };
  for (const it of items) await walk(it, "");
  return out;
}

function multi(inputs, drop, set) {
  inputs.forEach(inp => inp && inp.addEventListener("change", () => { set.add(inp.files); inp.value = ""; }));
  dropTarget(drop, files => set.add(files));
}

// ------------------------------------------------------------------ jobs
async function post(url, form) {
  const r = await fetch(url, {method: "POST", body: form});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `Request failed (${r.status})`);
  return data;
}
async function runJob(url, form, out, button, render) {
  button.disabled = true;
  out.innerHTML = `<div class="card"><div class="progress"><div class="spin"></div><div><div class="msg">Uploading…</div><div class="log"></div></div></div></div>`;
  out.scrollIntoView({behavior: "smooth", block: "start"});
  try {
    let job = await post(url, form);
    while (job.status === "queued" || job.status === "running") {
      $(".msg", out).textContent = job.message + "…";
      $(".log", out).innerHTML = job.log.slice(-4, -1).map(esc).join("<br>");
      await new Promise(r => setTimeout(r, 600));
      const r = await fetch(`/api/jobs/${job.id}`);
      job = await r.json();
      if (!r.ok) throw new Error(job.detail || "Lost track of the job");
    }
    if (job.status === "error") throw new Error(job.error);
    render(job.result, job);
    refreshStatus();
  } catch (e) {
    out.innerHTML = `<div class="card err"><b>Something went wrong.</b><div>${esc(e.message)}</div></div>`;
  } finally { button.disabled = false; }
}

function options(form) {
  form.append("min_words", $("#optMin").value || 8);
  form.append("paraphrase", $("#optPara").checked);
  form.append("include_quotes", $("#optQuotes").checked);
  form.append("include_references", $("#optRefs").checked);
  form.append("images", $("#optImages").checked);
  form.append("ocr", $("#optOcr").checked && STATUS.ocr);
}

// ------------------------------------------------------------------ result rendering
function ring(x, level, label) {
  return `<div class="ring" style="--p:${Math.min(100, x * 100).toFixed(1)};--c:${LEVEL_COLOR[level]}"><div><div><b>${pct(x)}</b><br><span>${esc(label)}</span></div></div></div>` +
    `<span class="lvl ${level}">${level}</span>`;
}
function warnings(list) {
  if (!list || !list.length) return "";
  return `<div class="warn"><b>Notes</b><ul>${list.slice(0, 12).map(w => `<li>${esc(w)}</li>`).join("")}${list.length > 12 ? `<li>…and ${list.length - 12} more</li>` : ""}</ul></div>`;
}
function reportButtons(rep) {
  return `<div class="report-actions"><a class="btn primary" href="${rep.url}" target="_blank" rel="noopener">Open full report ↗</a>` +
    `<a class="btn" href="${rep.url}/download">Download HTML</a><a class="btn" href="/api/reports/${rep.id}" target="_blank" rel="noopener">JSON</a></div>`;
}
function renderCheck(out) {
  return r => {
    const label = r.has_text ? (r.mode === "code" ? "code similarity" : "similarity") : "image similarity";
    const stats = [];
    if (r.words) stats.push([`${r.words.toLocaleString()}`, `${r.unit} in document`], [r.sources_checked, "sources compared"]);
    if (r.has_text) {
      const names = r.mode === "code" ? {exact: "identical code", near: "lightly edited", paraphrase: "renamed identifiers"}
                                      : {exact: "identical", near: "near-identical", paraphrase: "reworded", rewrite: "rewritten sentences"};
      for (const k of ["exact", "near", "paraphrase", "rewrite"]) if (k in names && (k !== "rewrite" || r.by_kind[k])) stats.push([pct(r.by_kind[k] || 0), names[k]]);
    }
    if (r.images) stats.push([`${r.images_matched} / ${r.images}`, "images found elsewhere"], [r.images_checked, "source images compared"]);
    const sources = r.top_sources.length ? `<div class="h3">Top sources</div><ul class="bars">${r.top_sources.map(s =>
      `<li><span class="n" title="${esc(s.url || s.name)}">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.name)} ↗</a>` : esc(s.name)} <span class="hint">· ${s.passages} passage(s)</span></span><span class="b"><i style="width:${Math.min(100, s.share * 100)}%"></i></span><span class="p">${pct(s.share)}</span></li>`).join("")}</ul>` : "";
    const imgs = r.top_images.length ? `<div class="h3">Matching images</div><ul class="bars">${r.top_images.map(m =>
      `<li><span class="n" title="${esc(m.image)} ↔ ${esc(m.source)}"><span class="chip" style="background:${VERDICT_COLOR[m.verdict] || "#555"}">${esc(m.verdict)}</span>${esc(m.image)} ↔ ${esc(m.source)}<br><span class="hint">${esc(m.detail)}</span></span><span class="b"><i style="width:${m.score * 100}%;background:var(--violet)"></i></span><span class="p">${pct(m.score)}</span></li>`).join("")}</ul>` : "";
    const web = r.web_searched ? `<p class="hint">Internet searched: ${r.web_pages} web page(s) and paper(s) downloaded and compared.</p>` : "";
    const none = !sources && !imgs ? `<p class="hint">No matching passages or images were found.</p>` : "";
    const saved = r.web_sources_saved ? `<p class="hint">${r.web_sources_saved} matching web source(s) saved to your library: later checks will find them instantly.</p>` : "";
    const added = r.added_to_library === true ? `<p class="hint">Added to your library.</p>` : r.added_to_library === false ? `<p class="hint">Already in your library.</p>` : "";
    out.innerHTML = `<div class="card"><div class="result"><div>${ring(r.overall, r.level, label)}</div><div>
      <h2 style="margin:0 0 12px;overflow-wrap:anywhere">${esc(r.document)}</h2>
      <div class="stats">${stats.map(([b, s]) => `<div class="stat"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join("")}</div>
      ${sources}${imgs}${none}${web}${warnings([...(r.flags || []), ...(r.problems || [])])}${saved}${added}${reportButtons(r.report)}</div></div></div>
      <iframe class="frame" src="${r.report.url}" title="Full report"></iframe>`;
  };
}
function renderCross(out) {
  return r => {
    const rows = r.pairs.length ? r.pairs.map(p => `<tr><td class="num"><b>${pct(p.similarity)}</b></td><td class="name">${esc(p.a)}</td><td class="name">${esc(p.b)}</td><td class="num">${p.text ? pct(p.text) : ""}</td><td class="num">${p.images || ""}</td></tr>`).join("")
      : `<tr><td colspan="5" class="empty">No pair of files shares matching passages or images.</td></tr>`;
    out.innerHTML = `<div class="card"><h2>${r.files} files cross-checked</h2>
      <p class="hint">${r.boilerplate} phrases shared by most files were ignored as boilerplate.</p>
      <table class="tbl"><thead><tr><th>Similarity</th><th>File A</th><th>File B</th><th>Text</th><th>Images</th></tr></thead><tbody>${rows}</tbody></table>
      ${warnings(r.problems)}${reportButtons(r.report)}</div><iframe class="frame" src="${r.report.url}" title="Full report"></iframe>`;
  };
}

// ------------------------------------------------------------------ CHECK tab
let qMode = "file";
$$("#qMode button").forEach(b => b.addEventListener("click", () => {
  qMode = b.dataset.v;
  $$("#qMode button").forEach(x => x.classList.toggle("on", x === b));
  $("#qFileBox").hidden = qMode !== "file"; $("#qTextBox").hidden = qMode !== "text";
}));
$("#qText").addEventListener("input", () => {
  const n = ($("#qText").value.match(/\S+/g) || []).length; $("#qCount").textContent = n ? `${n} words` : "";
});
const qFile = single($("#qFile"), $("#qChosen"));
const sSet = new FileSet($("#sList"), $("#sCount"), $("#sClear"));
multi([$("#sFiles"), $("#sFolder")], $("#sDrop"), sSet);
const tSet = new FileSet(null, $("#tCount"), null);
$("#tFiles").addEventListener("change", e => { tSet.files = []; tSet.add(e.target.files); });

$("#runCheck").addEventListener("click", () => {
  const form = new FormData();
  if (qMode === "file") {
    if (!qFile.file) return toast("Choose a file to check first");
    form.append("file", qFile.file);
  } else {
    if (!$("#qText").value.trim()) return toast("Paste some text to check first");
    form.append("text", $("#qText").value);
    form.append("text_kind", $("#qTextKind").value);
  }
  const useLib = $("#useLib").checked && STATUS.library.documents > 0;
  const useWeb = $("#useWeb").checked;
  if (!sSet.files.length && !useLib && !useWeb) return toast("Turn on internet search, or add source files to compare with");
  form.append("web", useWeb);
  sSet.files.forEach(f => form.append("sources", f, f.webkitRelativePath || f.name));
  tSet.files.forEach(f => form.append("templates", f));
  form.append("use_library", useLib);
  form.append("add_to_library", $("#optAdd").checked);
  options(form);
  runJob("/api/check", form, $("#checkOut"), $("#runCheck"), renderCheck($("#checkOut")));
});

// ------------------------------------------------------------------ COMPARE tab
const aFile = single($("#aFile"), $("#aChosen"));
const bFile = single($("#bFile"), $("#bChosen"));
$("#runCompare").addEventListener("click", () => {
  if (!aFile.file || !bFile.file) return toast("Choose both files first");
  const form = new FormData();
  form.append("a", aFile.file); form.append("b", bFile.file); options(form);
  runJob("/api/compare", form, $("#compareOut"), $("#runCompare"), renderCheck($("#compareOut")));
});

// ------------------------------------------------------------------ CROSS tab
const xSet = new FileSet($("#xList"), $("#xCount"), $("#xClear"));
multi([$("#xFiles"), $("#xFolder")], $("#xDrop"), xSet);
let xTpl = [];
$("#xTpl").addEventListener("change", e => { xTpl = [...e.target.files]; toast(`${xTpl.length} file(s) will be ignored as shared material`); });
$("#runCross").addEventListener("click", () => {
  if (xSet.files.length < 2) return toast("Add at least two files");
  const form = new FormData();
  xSet.files.forEach(f => form.append("files", f, f.webkitRelativePath || f.name));
  xTpl.forEach(f => form.append("templates", f));
  options(form); form.delete("ocr");
  runJob("/api/cross", form, $("#crossOut"), $("#runCross"), renderCross($("#crossOut")));
});

// ------------------------------------------------------------------ LIBRARY tab
async function addToLibrary(files) {
  files = [...files].filter(f => SUPPORTED.has(ext(f.name)));
  if (!files.length) return toast("No supported files");
  const form = new FormData();
  files.forEach(f => form.append("files", f, f.webkitRelativePath || f.name));
  form.append("ocr", $("#lOcr").checked && STATUS.ocr);
  $("#lMsg").textContent = `Adding ${files.length} file(s)…`;
  try {
    let job = await post("/api/library", form);
    while (job.status === "queued" || job.status === "running") {
      $("#lMsg").textContent = job.message + "…";
      await new Promise(r => setTimeout(r, 600));
      job = await (await fetch(`/api/jobs/${job.id}`)).json();
    }
    if (job.status === "error") throw new Error(job.error);
    const r = job.result;
    $("#lMsg").textContent = `${r.added} added, ${r.duplicates} already present` + (r.problems.length ? `, ${r.problems.length} note(s)` : "");
    if (r.problems.length) toast(r.problems.slice(0, 3).join(" · "), 6000);
  } catch (e) { $("#lMsg").textContent = ""; toast(e.message, 6000); }
  loadLibrary(); refreshStatus();
}
["#lFiles", "#lFolder"].forEach(s => $(s).addEventListener("change", e => { addToLibrary(e.target.files); e.target.value = ""; }));
dropTarget($("#lDrop"), addToLibrary);

let LIB = [];
async function loadLibrary() {
  const r = await (await fetch("/api/library")).json();
  LIB = r.documents;
  $("#libTitle").textContent = `${LIB.length} documents · ${r.images} images`;
  renderLibrary();
}
function renderLibrary() {
  const q = $("#libFilter").value.toLowerCase();
  const rows = LIB.filter(d => !q || d.name.toLowerCase().includes(q));
  $("#libRows").innerHTML = rows.length ? rows.map(d => `<tr><td class="num">${d.id}</td><td class="name" title="${esc(d.name)}">${esc(d.name)}</td><td>${esc(d.kind)}</td>
    <td class="num">${d.words ? d.words.toLocaleString() + (d.kind === "code" ? " tokens" : " words") : ""}</td><td class="num">${d.images || ""}</td>
    <td class="hint">${esc(when(d.added_at))}</td><td><button class="btn ghost sm danger" data-id="${d.id}">Remove</button></td></tr>`).join("")
    : `<tr><td colspan="7" class="empty">${LIB.length ? "No matches" : "Your library is empty. Add past submissions, papers, code or images above."}</td></tr>`;
  $$("#libRows button").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("Remove this document from the library?")) return;
    await fetch(`/api/library/${b.dataset.id}`, {method: "DELETE"}); loadLibrary(); refreshStatus();
  }));
}
$("#libFilter").addEventListener("input", renderLibrary);

// ------------------------------------------------------------------ HISTORY tab
async function loadHistory() {
  const list = await (await fetch("/api/reports")).json();
  $("#histRows").innerHTML = list.length ? list.map(m => `<tr><td class="hint">${esc(when(m.created))}</td><td>${esc(m.kind)}</td>
    <td class="name" title="${esc(m.title)}">${esc(m.title)}</td><td><span class="lvl ${esc(m.level)}" style="margin:0">${pct(m.overall || 0)}</span></td>
    <td style="white-space:nowrap"><a class="btn ghost sm" href="${m.url}" target="_blank" rel="noopener">Open</a> <button class="btn ghost sm danger" data-id="${m.id}">Delete</button></td></tr>`).join("")
    : `<tr><td colspan="5" class="empty">No reports yet.</td></tr>`;
  $$("#histRows button").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("Delete this report?")) return;
    await fetch(`/api/reports/${b.dataset.id}`, {method: "DELETE"}); loadHistory();
  }));
}

// ------------------------------------------------------------------ ACCURACY tab
const CAT_NAME = {cut: "Copy-paste", light: "Light edit", heavy: "Heavy rewrite", non: "Written independently"};
const CAT_COLOR = {cut: "var(--bad)", light: "var(--mid)", heavy: "var(--violet)", non: "var(--ok)"};
async function loadBenchmark() {
  const r = await fetch("/api/benchmark").then(r => r.json()).catch(() => ({}));
  if (r.available) renderBenchmark(r);
}
function renderBenchmark(b) {
  const m = b.metrics, f = m.flagged, a = m.any_match;
  $("#benchTitle").textContent = `Measured ${when(new Date(b.created * 1000).toISOString())} · plagcheck ${b.version}`;
  $("#benchRun").textContent = "Run again";
  const tiles = [
    [m.auc.toFixed(3), "ROC AUC: how well scores separate copied from original (1 = perfectly)"],
    [pct(f.precision), `precision at ≥ ${pct(f.threshold)}: flagged answers that really were copied`],
    [pct(f.recall), `recall at ≥ ${pct(f.threshold)}: copied answers that were flagged`],
    [`${f.fp} / ${f.fp + f.tn}`, "independent answers wrongly flagged"],
    [`${m.source_traced.traced} / ${m.source_traced.of}`, "detected copies traced to the right source"],
    [`${m.robustness_passed.passed} / ${m.robustness_passed.of}`, "disguised copies caught"],
  ];
  const cats = Object.entries(m.categories).map(([c, v]) =>
    `<li><span class="n">${CAT_NAME[c]} <span class="hint">· ${v.n} answers · median ${pct(v.median)} · range ${pct(v.min)}–${pct(v.max)}</span></span>
     <span class="b"><i style="width:${v.mean * 100}%;background:${CAT_COLOR[c]}"></i></span><span class="p">${pct(v.mean)}</span></li>`).join("");
  const rob = b.robustness.map(r => `<tr><td><b>${esc(r.name)}</b><br><span class="hint">${esc(r.description)}</span></td>
     <td class="num">${r.passed} / ${r.scores.length}</td>
     <td>${r.scores.map((s, i) => pct(s) + (r.targets.length ? ` <span class="hint">(true ${pct(r.targets[i])})</span>` : "")).join(", ")}</td></tr>`).join("");
  const items = b.items.slice().sort((x, y) => "cut light heavy non".indexOf(x.category) - "cut light heavy non".indexOf(y.category) || y.score - x.score)
    .map(i => `<tr><td class="name">${esc(i.file)}</td><td><span class="chip" style="background:${CAT_COLOR[i.category]}">${esc(i.category)}</span></td>
     <td class="num"><b>${pct(i.score)}</b></td><td>${esc(i.top_source || "—")}${i.top_source && i.top_source !== `orig_task${i.task}.txt` ? " ⚠" : ""}</td>
     <td class="hint">${Object.entries(i.by_kind).map(([k, v]) => `${k} ${pct(v)}`).join(" · ")}</td></tr>`).join("");
  $("#benchOut").innerHTML = `<div class="stats">${tiles.map(([v, s]) => `<div class="stat"><b>${esc(v)}</b><span>${esc(s)}</span></div>`).join("")}</div>
    <div class="h3">Average score by how the answer was written</div><ul class="bars">${cats}</ul>
    <p class="hint">A good checker scores copy-paste &gt; light edit &gt; heavy rewrite, and independent work near 0%.
      Any match at all: precision ${pct(a.precision)}, recall ${pct(a.recall)}, ${a.fp} false positive(s).</p>
    <div class="h3">Disguised copies</div>
    <table class="tbl"><thead><tr><th>Trick</th><th>Caught</th><th>Scores (5 articles)</th></tr></thead><tbody>${rob}</tbody></table>
    <details class="opts" style="margin-top:14px"><summary>All ${b.items.length} scores</summary>
      <table class="tbl"><thead><tr><th>Answer</th><th>Label</th><th>Score</th><th>Top source</th><th>Kind of match</th></tr></thead><tbody>${items}</tbody></table>
      <p class="hint">⚠ = matched an article other than the one the answer was written from. Two copy-paste answers score 0% because their writers copied pages that are not among the five articles.</p></details>
    <p class="hint">Corpus: ${esc(b.corpus)} Thresholds of the sentence-level tier were chosen on this corpus, so treat these figures as an upper bound for unseen text. Checked in ${b.seconds} s.</p>`;
}
$("#benchRun").addEventListener("click", () => {
  const out = $("#benchOut");
  runJob("/api/benchmark", new FormData(), out, $("#benchRun"), r => renderBenchmark(r));
});

// ------------------------------------------------------------------ SETTINGS tab
async function loadSettings() {
  const k = await (await fetch("/api/settings")).json();
  $("#kBrave").value = k.brave; $("#kGoogle").value = k.google_key; $("#kCx").value = k.google_cx;
  $("#kOpenalex").value = k.openalex_key; $("#kContact").value = k.contact || "";
  $("#kTavily").value = k.tavily || ""; $("#kSerp").value = k.serpapi || "";
  $("#keysMsg").textContent = "Scans search: " + k.coverage.join(", ") + (k.coverage.includes("the whole web") ? "" : " (not websites)");
  const ign = await (await fetch("/api/ignore")).json();
  $("#ignCount").textContent = `${ign.length} item(s)`;
  $("#ignRows").innerHTML = ign.length ? ign.map(it => `<tr><td class="name" style="white-space:normal;max-width:none">${esc(it.text.length > 300 ? it.text.slice(0, 300) + "…" : it.text)}</td>
    <td class="hint">${esc(when(it.added))}</td><td><button class="btn ghost sm danger" data-id="${it.id}">Forget</button></td></tr>`).join("")
    : `<tr><td class="empty">Nothing yet.</td></tr>`;
  $$("#ignRows button").forEach(b => b.addEventListener("click", async () => {
    await fetch(`/api/ignore/${b.dataset.id}`, {method: "DELETE"}); loadSettings(); }));
}
$("#saveKeys").addEventListener("click", async () => {
  const form = new FormData();
  form.append("brave", $("#kBrave").value); form.append("google_key", $("#kGoogle").value); form.append("google_cx", $("#kCx").value);
  form.append("openalex_key", $("#kOpenalex").value); form.append("contact", $("#kContact").value);
  form.append("tavily", $("#kTavily").value); form.append("serpapi", $("#kSerp").value);
  try { await post("/api/settings", form); await loadSettings(); await refreshStatus(); toast("Saved"); }
  catch (e) { toast(e.message); }
});


// ------------------------------------------------------------------ SCAN page (main checker)
const SRC_COLORS = ["#d92d20", "#7c3aed", "#0e7490", "#c4320a", "#2563eb", "#be185d", "#15803d", "#a16207"];
const CHECK_NAMES = {plagiarism: "Plagiarism", grammar: "Grammar", spelling: "Spelling", punctuation: "Punctuation",
                     conciseness: "Conciseness", readability: "Readability"};
const CHECK_COLOR = {grammar: "#2563eb", spelling: "#d92d20", punctuation: "#7c3aed", conciseness: "#0e7490", readability: "#b7791f"};
const KIND_NAME = {exact: "Identical", near: "Near-identical", paraphrase: "Reworded", rewrite: "Rewritten"};
const KIND_COLOR = {exact: "#d92d20", near: "#f79009", paraphrase: "#7c3aed", rewrite: "#0e7490"};
const SCAN = {result: null, writing: null, text: "", name: "Untitled text", layer: "plagiarism", focus: -1, busy: false};

const srcColor = i => SRC_COLORS[i % SRC_COLORS.length];
const wordCount = t => (t.match(/\S+/g) || []).length;
function scCount() {
  const t = $("#scText").hidden ? SCAN.text : $("#scText").value;
  $("#scCount").textContent = `${wordCount(t).toLocaleString()} words · ${t.length.toLocaleString()} characters`;
}
$("#scText").addEventListener("input", () => { scCount(); });

function scEditing(on) {
  $("#scText").hidden = !on; $("#scView").hidden = on; $("#scEdit").hidden = on;
  if (on) { $("#scText").value = SCAN.text || $("#scText").value; $("#scText").focus(); hidePop(); }
  scCount();
}
$("#scEdit").addEventListener("click", () => scEditing(true));
$("#scClear").addEventListener("click", () => {
  Object.assign(SCAN, {result: null, writing: null, text: "", name: "Untitled text", layer: "plagiarism", focus: -1});
  $("#scText").value = ""; $("#scName").textContent = SCAN.name; scEditing(true); scEmpty();
});
async function scUpload(f) {
  if (!f) return;
  const form = new FormData(); form.append("file", f);
  toast(`Reading ${f.name}…`);
  try {
    const r = await post("/api/extract", form);
    SCAN.name = r.name; $("#scName").textContent = r.name;
    SCAN.text = ""; scEditing(true); $("#scText").value = r.text; scCount();
    if (r.truncated) toast("The file is very long: only the first part was loaded.");
  } catch (err) { toast(err.message, 5000); }
}
$("#scFile").addEventListener("change", e => { const f = e.target.files[0]; e.target.value = ""; scUpload(f); });
$("#scText").addEventListener("dragover", e => { if ([...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
$("#scText").addEventListener("drop", e => { if (e.dataTransfer.files.length) { e.preventDefault(); scUpload(e.dataTransfer.files[0]); } });

function scEmpty() {
  $("#scBody").innerHTML = `<p class="res-empty">Add your text and click <b>Scan for plagiarism</b> to see your results.</p><ul class="checks" id="scChecks"></ul>`;
  scChecks();
}
function scChecks() {
  const w = SCAN.writing, r = SCAN.result;
  const rows = [["plagiarism", r ? pct(r.overall) : "—", r ? (r.overall >= 0.15 ? "bad" : r.overall > 0 ? "" : "ok") : ""]];
  for (const c of ["grammar", "spelling", "punctuation", "conciseness", "readability"]) {
    let v = "—", cls = "";
    if (w) {
      if (c === "spelling" && !w.spelling_available) v = "off";
      else if (c === "readability") { v = w.readability.words ? `${w.readability.score}` : "—"; cls = w.counts.readability ? "bad" : "ok"; }
      else { v = w.counts[c]; cls = v ? "bad" : "ok"; }
    }
    rows.push([c, v, cls]);
  }
  const el = $("#scChecks"); if (!el) return;
  el.innerHTML = rows.map(([c, v, cls]) => `<li data-c="${c}" class="${SCAN.layer === c && (r || w) ? "on" : ""}" title="${c === "readability" && w ? esc(`Reading ease ${w.readability.score}/100 (${w.readability.label}), grade ${w.readability.grade}. ${w.counts.readability} long sentence(s).`) : ""}">
    <span>${CHECK_NAMES[c]}</span><span class="n ${cls}">${esc(String(v))}</span></li>`).join("");
  $$("li", el).forEach(li => li.addEventListener("click", () => {
    if (!SCAN.text) return;
    SCAN.layer = li.dataset.c; SCAN.focus = -1; scView(); scChecks();
    const first = $("#scView mark, #scView u"); if (first) first.scrollIntoView({block: "center", behavior: "smooth"});
  }));
}

// Highlighted, read-only view of the scanned text.
function scView() {
  const t = SCAN.text, out = [];
  let spans = [];
  if (SCAN.layer === "plagiarism" && SCAN.result)
    spans = SCAN.result.matches.map((m, i) => ({s: m.start, e: m.end, i, kind: "m"}));
  else if (SCAN.writing)
    spans = SCAN.writing.issues.map((x, i) => ({s: x.start, e: x.end, i, kind: "w", cat: x.category})).filter(x => x.cat === SCAN.layer);
  spans.sort((a, b) => a.s - b.s);
  let pos = 0;
  for (const sp of spans) {
    const s = Math.max(sp.s, pos); if (sp.e <= s) continue;
    out.push(esc(t.slice(pos, s)));
    if (sp.kind === "m") {
      const m = SCAN.result.matches[sp.i];
      const dim = SCAN.focus >= 0 && m.source !== SCAN.focus ? " dim" : "";
      out.push(`<mark class="${m.kind}${dim}" data-i="${sp.i}" style="--c:${srcColor(m.source)}">${esc(t.slice(s, sp.e))}</mark>`);
    } else {
      const x = SCAN.writing.issues[sp.i];
      out.push(`<u data-w="${sp.i}" style="--c:${CHECK_COLOR[x.category]}" title="${esc(x.message + (x.suggestion ? ` → ${x.suggestion}` : ""))}">${esc(t.slice(s, sp.e))}</u>`);
    }
    pos = sp.e;
  }
  out.push(esc(t.slice(pos)));
  $("#scView").innerHTML = out.join("");
  $$("#scView mark").forEach(el => el.addEventListener("click", e => { e.stopPropagation(); showPop(el); }));
}

let POP = null;
function hidePop() { if (POP) { POP.remove(); POP = null; } }
document.addEventListener("click", e => { if (POP && !POP.contains(e.target)) hidePop(); });
function showPop(el) {
  hidePop();
  const m = SCAN.result.matches[+el.dataset.i], src = SCAN.result.sources[m.source];
  POP = document.createElement("div"); POP.className = "pop"; POP.style.setProperty("--c", srcColor(m.source));
  POP.innerHTML = `<div class="src">${src.url ? `<a href="${esc(src.url)}" target="_blank" rel="noopener noreferrer">${esc(src.name)} ↗</a>` : esc(src.name)}<span class="k">${KIND_NAME[m.kind] || m.kind}</span></div>
    <div class="hint">${m.words} matching words. The source says:</div><blockquote>${esc(m.source_text || "(source text not available)")}</blockquote>
    ${src.host ? `<div class="hint">${esc(src.host)}</div>` : ""}`;
  document.body.appendChild(POP);
  const r = el.getBoundingClientRect(), w = Math.min(440, innerWidth - 20);
  POP.style.left = Math.max(10, Math.min(r.left, innerWidth - w - 10)) + "px";
  POP.style.top = (r.bottom + 8 + 220 > innerHeight ? Math.max(10, r.top - POP.offsetHeight - 8) : r.bottom + 8) + "px";
}

const VERDICT = {none: ["No plagiarism found", "Nothing in your text matched the sources searched."],
  low: ["A little matching text", "A few short passages match other sources. Check that they are quoted or cited."],
  moderate: ["Some plagiarism found", "Parts of your text match other sources. Review the highlighted passages."],
  high: ["Significant plagiarism found", "Large parts of your text match other sources."]};

function scRender() {
  const r = SCAN.result;
  let [title, sub] = VERDICT[r.level] || VERDICT.none;
  const where = (r.coverage || []).join(", ").replace(/, ([^,]*)$/, " and $1");
  if (!r.whole_web && r.level === "none") {
    title = "No matches found";
    sub = `Nothing matched in ${where || "the sources searched"}. Websites were not searched, so text copied from a website would not show up here.`;
  }
  const banner = r.whole_web ? "" : `<div class="cov-warn"><b>Websites were not searched.</b> This result covers ${esc(where || "only some sources")}.
    Text copied from blogs, news or study sites is only found with a web search key:
    <a href="#settings" onclick="showTab('settings');return false">add a free Tavily or SerpApi key</a>.</div>`;
  const kinds = Object.entries(r.by_kind).filter(([, v]) => v > 0);
  const split = kinds.length ? `<div class="split">${kinds.map(([k, v]) => `<i style="width:${v * 100}%;background:${KIND_COLOR[k]}"></i>`).join("")}</div>
    <div class="legend">${kinds.map(([k, v]) => `<span style="--c:${KIND_COLOR[k]}">${KIND_NAME[k]} ${pct(v)}</span>`).join("")}</div>` : "";
  const srcs = r.sources.length ? `<div class="h4">Sources (${r.sources.length})</div><ul class="srcs">${r.sources.map((s, i) => `
    <li data-s="${i}" class="${SCAN.focus === i ? "on" : ""}" style="--c:${srcColor(i)}"><span class="bar"></span>
      <div><div class="t" title="${esc(s.name)}">${esc(s.name)}</div>
      <div class="u">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.host || "open source")} ↗</a>` : "your library / files"} · ${s.passages} passage(s)</div></div>
      <span class="pc">${pct(s.share)}</span></li>`).join("")}</ul>` : "";
  const searched = `Searched ${r.web_pages} web page(s) and paper(s)${STATUS.library.documents ? ` and your library of ${STATUS.library.documents} document(s)` : ""}.`;
  const notes = (r.problems || []).filter(p => !/^websites were not searched/.test(p));
  $("#scBody").innerHTML = `
    <div class="score-box"><div class="gauge" style="--p:${Math.min(100, r.overall * 100).toFixed(1)};--c:${LEVEL_COLOR[r.level]}">
      <div><div><b>${pct(r.overall)}</b><br><span>plagiarism</span></div></div></div>
      <div class="verdict"><b>${title}</b>${sub}<div class="hint" style="margin-top:6px">${pct(1 - r.overall)} unique · ${searched}</div></div></div>
    ${banner}${split}${srcs}
    <div class="h4">Writing</div><ul class="checks" id="scChecks"></ul>
    ${notes.length ? `<details style="margin-top:12px"><summary class="hint">Notes (${notes.length})</summary><ul class="hint">${notes.slice(0, 10).map(n => `<li>${esc(n)}</li>`).join("")}</ul></details>` : ""}
    <div class="report-actions" style="margin-top:16px"><a class="btn sm" href="${r.report.url}" target="_blank" rel="noopener">Full report ↗</a>
      <a class="btn sm" href="${r.report.url}/download">Download</a></div>`;
  $$("#scBody .srcs li").forEach(li => li.addEventListener("click", e => {
    if (e.target.closest("a")) return;
    const i = +li.dataset.s; SCAN.focus = SCAN.focus === i ? -1 : i; SCAN.layer = "plagiarism";
    scRender(); scView();
    const first = $(`#scView mark:not(.dim)`); if (first) first.scrollIntoView({block: "center", behavior: "smooth"});
  }));
  scChecks();
}

async function scWriting(text) {
  const form = new FormData(); form.append("text", text);
  try { SCAN.writing = await post("/api/writing", form); } catch { SCAN.writing = null; }
}

$("#scRun").addEventListener("click", async () => {
  const text = ($("#scText").hidden ? SCAN.text : $("#scText").value).trim();
  if (wordCount(text) < 15) { toast("Enter at least 15 words to scan."); return; }
  if (SCAN.busy) return;
  SCAN.busy = true; $("#scRun").disabled = true; hidePop();
  Object.assign(SCAN, {result: null, writing: null, layer: "plagiarism", focus: -1});
  $("#scBody").innerHTML = `<div class="scan-prog"><div class="spin"></div><div><div class="msg">Starting the scan…</div><div class="log hint"></div></div></div>
    <p class="hint">Picking distinctive sentences, searching for them online and in your library, downloading what is found and comparing it with your text. This usually takes 20–60 seconds.</p>`;
  const form = new FormData();
  form.append("text", text); form.append("text_name", SCAN.name === "Untitled text" ? "" : SCAN.name);
  form.append("web", true); form.append("use_library", true); form.append("add_to_library", false);
  form.append("paraphrase", true); form.append("images", false); form.append("ocr", false);
  try {
    if (STATUS.hosted) $("#scBody .msg").textContent = "Scanning… this can take up to a minute";
    let job = await post("/api/check", form);
    while (job.status === "queued" || job.status === "running") {
      $("#scBody .msg").textContent = job.message + "…";
      $("#scBody .log").innerHTML = job.log.slice(-4, -1).map(esc).join("<br>");
      await new Promise(r => setTimeout(r, 700));
      const resp = await fetch(`/api/jobs/${job.id}`); job = await resp.json();
      if (!resp.ok) throw new Error(job.detail || "Lost track of the scan (the server may have restarted).");
    }
    if (job.status === "error") throw new Error(job.error);
    SCAN.result = job.result; SCAN.text = job.result.text || text;
    await scWriting(SCAN.text);
    scEditing(false); scView(); scRender();
  } catch (e) {
    $("#scBody").innerHTML = `<div class="card err"><b>The scan did not finish.</b><div>${esc(e.message)}</div></div><ul class="checks" id="scChecks"></ul>`;
    SCAN.text = text; await scWriting(text); if (SCAN.writing) { scEditing(false); SCAN.layer = "grammar"; scView(); }
    scChecks();
  } finally { SCAN.busy = false; $("#scRun").disabled = false; refreshStatus(); }
});

function scScope() {
  const p = STATUS.web.providers;
  const item = (on, label, fix) => `<span class="${on ? "" : "off"}">${on ? "✓" : "○"} ${label}${on ? "" : ` (<a href="#settings" onclick="showTab('settings');return false">${fix}</a>)`}</span>`;
  $("#scScope").innerHTML = "Searches: " + [
    item(p.includes("openalex"), "250M academic papers", "enable"),
    item(p.includes("wikipedia"), "Wikipedia", "add your email to turn on"),
    item(STATUS.web.whole_web, "the whole web", "add a free Tavily or SerpApi key"),
    item(true, `your library (${STATUS.library.documents})`, ""),
  ].join(" &nbsp;·&nbsp; ") + `<br>Only short excerpts are sent to search services; your full text stays on this computer.`;
}
scEmpty(); scCount();

// ------------------------------------------------------------------ status
async function refreshStatus() {
  STATUS = await (await fetch("/api/status")).json();
  const f = STATUS.formats;
  SUPPORTED = new Set([...f.documents, ...f.text, ...f.code, ...f.images]);
  $("#ver").textContent = "v" + STATUS.version;
  $("#libCount").textContent = STATUS.library.documents;
  $("#libHint").textContent = `(${STATUS.library.documents} documents, ${STATUS.library.images} images)`;
  $("#dataDir").textContent = STATUS.data_dir;
  $("#webHint").innerHTML = STATUS.web.whole_web
    ? `Whole web (${esc(STATUS.web.providers.filter(p => p !== "openalex").join(", "))}) and academic papers. Short excerpts are sent to the search service.`
    : `Academic papers${STATUS.web.providers.includes("wikipedia") ? " and Wikipedia" : " only"}. <a href="#settings" onclick="showTab('settings');return false">Add a free key</a> to search the whole web. Short excerpts are sent to the search service.`;
  scScope();
  if (!STATUS.ocr) { $("#optOcr").checked = false; $("#optOcr").disabled = true; $("#ocrHint").textContent = "(not installed: pip install rapidocr-onnxruntime)"; $("#lOcr").disabled = true; }
  const accept = [...SUPPORTED].join(",");
  ["#qFile", "#sFiles", "#aFile", "#bFile", "#xFiles", "#lFiles", "#tFiles", "#xTpl"].forEach(s => $(s).setAttribute("accept", accept));
}
refreshStatus().then(() => { const t = location.hash.slice(1); if (t && $("#tab-" + t)) showTab(t); });
