/* Pinto Estimating - no-build single page app. */
"use strict";

const S = { token: localStorageGet("token"), me: null, project: null, tab: "overview", poll: null };

function localStorageGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function localStorageSet(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) { /* ignore */ } }

// ------------------------------------------------------------------ helpers
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
  return el;
}
const $ = (s) => document.querySelector(s);
const money = (v) => v == null || v === "" ? "" : "$" + Number(v).toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const num = (v, d = 2) => v == null || v === "" ? "" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d });
function badge(text, kind) { return h("span", { class: "badge " + (kind ? "b-" + kind : "") }, text); }
function sevBadge(s) { return badge(s, { blocking: "bad", warning: "warn", info: "info" }[s]); }
function statusBadge(s) {
  const k = { approved: "ok", accepted: "ok", current: "ok", processed: "ok", succeeded: "ok", resolved: "ok", included: "ok", final: "ok", submitted: "ok", reviewed: "ok",
    pending: "warn", drafted: "info", needs_review: "warn", blocked: "bad", failed: "bad", rejected: "bad", superseded: "", draft: "info", open: "warn",
    clarification_required: "warn", partial: "warn", excluded: "bad", by_others: "info", queued: "info", running: "info", processing: "info" }[s];
  return badge(s, k);
}
function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.add("hidden"), err ? 9000 : 3500);
}
async function api(method, path, body, raw) {
  const opts = { method, headers: {} };
  if (S.token) opts.headers.Authorization = "Bearer " + S.token;
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  if (r.status === 401 && path !== "/api/login") { logout(); throw new Error("Signed out"); }
  if (!r.ok) {
    let d = await r.text();
    try { d = JSON.parse(d).detail; } catch (e) { /* text */ }
    if (d && typeof d === "object") d = (d.message || "") + "\n" + (d.failed_checks || []).map((c) => "• " + c.message).join("\n");
    throw new Error(d || r.statusText);
  }
  if (raw) return r;
  return r.headers.get("content-type")?.includes("json") ? r.json() : r;
}
async function act(fn, ok) {
  try { const r = await fn(); if (ok) toast(ok); return r; } catch (e) { toast(e.message, true); throw e; }
}
async function blobUrl(path) { const r = await api("GET", path, undefined, true); return URL.createObjectURL(await r.blob()); }
async function download(path, filename) {
  const url = await blobUrl(path); const a = h("a", { href: url, download: filename }); document.body.append(a); a.click(); a.remove();
}
function ask(label, def = "") { const v = window.prompt(label, def); return v == null ? null : v.trim(); }

// ------------------------------------------------------------------ shell
function logout() { S.token = null; localStorageSet("token", null); render(); }

async function render() {
  const app = $("#app"); app.innerHTML = "";
  $("#topnav").innerHTML = "";
  if (!S.token) return renderLogin(app);
  try { S.me = S.me || await api("GET", "/api/me"); } catch (e) { return; }
  $("#company").textContent = S.me.company.name + " · " + S.me.user.name + " (" + S.me.user.role + ")";
  if (!S.version) { try { S.version = (await api("GET", "/api/version")).version; } catch (e) { S.version = "?"; } }
  $("#company").title = "App version " + S.version;
  $("#topnav").append(
    h("button", { class: "secondary", onclick: () => { S.project = null; render(); } }, "Projects"), " ",
    h("button", { class: "secondary", onclick: () => renderSettings() }, "Rates & settings"), " ",
    h("button", { class: "secondary", onclick: logout }, "Sign out"));
  if (S.project) return renderProject(app);
  renderProjects(app);
}

function renderLogin(app) {
  const email = h("input", { placeholder: "email", value: "estimator@pinto.example" });
  const pw = h("input", { placeholder: "password", type: "password", value: "" });
  const go = async () => {
    const r = await act(() => api("POST", "/api/login", { email: email.value, password: pw.value }));
    S.token = r.token; localStorageSet("token", r.token); S.me = null; render();
  };
  pw.addEventListener("keydown", (e) => e.key === "Enter" && go());
  app.append(h("div", { class: "panel login" }, h("h1", {}, "Sign in"), email, pw, h("button", { onclick: go }, "Sign in"),
    h("p", { class: "muted small" }, "Demo accounts: estimator@pinto.example / pinto-demo · estimator@bayline.example / bayline-demo (second fictional tenant)")));
}

async function renderProjects(app) {
  const projects = await api("GET", "/api/projects");
  const caps = await api("GET", "/api/capabilities");
  const name = h("input", { placeholder: "Project name" }), gc = h("input", { placeholder: "General contractor" });
  const mode = h("select", {}, h("option", { value: "labor_only" }, "Labor only"), h("option", { value: "labor_materials" }, "Labor + materials"));
  const trades = await api("GET", "/api/trades");
  const trade = h("select", {}, trades.map((t) => h("option", { value: t.code }, t.name)));
  app.append(h("h1", {}, "Projects"),
    h("div", { class: "panel" }, h("div", { class: "row" }, name, gc, trade, mode,
      h("button", { onclick: async () => { const p = await act(() => api("POST", "/api/projects", { name: name.value, gc_name: gc.value, pricing_mode: mode.value, trade_code: trade.value })); open(p); } }, "New project"),
      h("button", { class: "secondary", onclick: async () => { const p = await act(() => api("POST", "/api/projects/sample")); open(p); } }, "New FICTIONAL sample project"))),
    h("div", { class: "panel" }, projects.length ? h("table", {}, h("tr", {}, h("th", {}, "Project"), h("th", {}, "GC"), h("th", {}, "Trade"), h("th", {}, "Bid due"), h("th", {}, "Mode"), h("th", {}, "Status")),
      projects.map((p) => h("tr", {}, h("td", {}, h("button", { class: "link", onclick: () => open(p) }, p.name), p.is_sample ? " " : "", p.is_sample ? badge("FICTIONAL SAMPLE", "warn") : ""),
        h("td", {}, p.gc_name), h("td", {}, (trades.find((t) => t.code === p.trade_code) || {}).name || p.trade_code), h("td", {}, p.bid_due_at || ""), h("td", {}, p.pricing_mode), h("td", {}, statusBadge(p.status)))))
      : h("p", { class: "muted" }, "No projects yet.")),
    capsPanel(caps));
  function open(p) { S.project = p; S.tab = "overview"; render(); }
}

function capsPanel(caps) {
  return h("div", { class: "panel" }, h("h2", {}, "Recognition features in this install"),
    h("table", {}, Object.entries(caps).map(([k, c]) => h("tr", {}, h("td", {}, k.replaceAll("_", " ")),
      h("td", {}, c.operational ? badge("operational", "ok") : badge("requires configuration", "warn")), h("td", { class: "small muted" }, c.detail)))));
}

const TABS = [["overview", "Overview"], ["documents", "Documents"], ["viewer", "Drawings & takeoff"], ["addenda", "Addenda / revision impact"],
  ["takeoff", "Quantities"], ["estimate", "Estimate"], ["scope", "GC scope & bid form"], ["proposal", "Proposal"], ["issues", "Issues & RFIs"],
  ["package", "Reconcile & export"], ["audit", "Audit log"]];

async function renderProject(app) {
  const d = await api("GET", "/api/projects/" + S.project.id);
  S.project = d.project;
  const p = d.project;
  const trades = await api("GET", "/api/trades");
  const tradeSel = h("select", { onchange: async () => {
    if (!confirm("Change this project's trade? The GC scope documents will be re-read for the new trade.")) { tradeSel.value = p.trade_code; return; }
    await act(() => api("PATCH", `/api/projects/${p.id}`, { trade_code: tradeSel.value }), "Trade changed; re-reading scope documents"); pollJobs(); render();
  } }, trades.map((t) => h("option", { value: t.code, selected: t.code === p.trade_code }, t.name)));
  const modeSel = h("select", { onchange: async () => { await act(() => api("PATCH", `/api/projects/${p.id}`, { pricing_mode: modeSel.value }), "Pricing mode changed"); render(); } },
    h("option", { value: "labor_only", selected: p.pricing_mode === "labor_only" }, "Labor only"), h("option", { value: "labor_materials", selected: p.pricing_mode === "labor_materials" }, "Labor + materials"));
  app.append(h("h1", {}, p.name), h("div", { class: "muted small row" }, `GC: ${p.gc_name || "-"} · Bid due: ${p.bid_due_at || "not set"} · Trade:`, tradeSel, "Pricing:", modeSel));
  if (p.is_sample) app.append(h("div", { class: "sample-banner" }, h("b", {}, "FICTIONAL SAMPLE PROJECT. "),
    "All documents are invented for demonstration. Upload them through the Documents tab; every result shown comes from processing those uploads, not from seeded results."));
  const tabs = h("div", { class: "tabs" }, TABS.map(([k, label]) => h("button", { class: S.tab === k ? "active" : "", onclick: () => { S.tab = k; $("#drawer").classList.add("hidden"); render(); } }, label)));
  const body = h("div", {});
  app.append(tabs, body);
  const fn = { overview: tabOverview, documents: tabDocuments, viewer: tabViewer, addenda: tabAddenda, takeoff: tabTakeoff, estimate: tabEstimate,
    scope: tabScope, proposal: tabProposal, issues: tabIssues, package: tabPackage, audit: tabAudit }[S.tab];
  try { await fn(body, d); } catch (e) { body.append(h("div", { class: "panel" }, h("b", {}, "Error: "), e.message)); }
}
const pid = () => S.project.id;
function refresh() { render(); }

// ------------------------------------------------------------------ overview
async function tabOverview(el, d) {
  const w = d.workflow;
  const step = (tab, title, lines) => h("div", { class: "step", onclick: () => { S.tab = tab; render(); } }, h("b", {}, title), ...lines.map((l) => h("div", { class: "small" }, l)));
  el.append(h("div", { class: "panel" }, h("h2", {}, "Bid workflow"), h("div", { class: "steps" },
    step("documents", "1. GC bid package", [`${w.documents.count} documents`, w.documents.processing ? `${w.documents.processing} processing…` : "", w.documents.failed ? `${w.documents.failed} failed` : ""]),
    step("addenda", "2. Addendum review", [`${w.addenda.changes} suggested changes`, `${w.addenda.pending} awaiting decision`]),
    step("viewer", "3. Traceable takeoff", [`${w.takeoff.items} current items`]),
    step("estimate", "4. Internal estimate", [w.estimate.version ? `v${w.estimate.version} ${w.estimate.status}` : "not started", w.estimate.base_price ? "Base " + money(w.estimate.base_price) : ""]),
    step("proposal", "5. Proposal", [w.proposal.version ? `v${w.proposal.version} ${w.proposal.status}` : "not drafted", w.proposal.stale ? "STALE" : ""]),
    step("scope", "6. GC scope sheet", [`${w.scope.approved}/${w.scope.rows} rows approved`, w.scope.stale ? `${w.scope.stale} stale` : ""]),
    step("issues", "Issues", [`${w.issues.open} open`, w.issues.blocking ? `${w.issues.blocking} BLOCKING` : ""]),
    step("package", "7. Estimator approval", ["Reconcile, export, sign off"]))));
  if (d.project.is_sample) {
    const files = await api("GET", "/api/sample/files");
    const stages = {};
    files.forEach((f) => (stages[f.stage] = stages[f.stage] || []).push(f));
    el.append(h("div", { class: "panel" }, h("h2", {}, "Fictional sample package"),
      h("p", { class: "small muted" }, "Upload these in stage order to walk through the workflow. Each goes through the same processing as a user upload."),
      Object.entries(stages).map(([st, fs]) => h("div", {}, h("h3", {}, st), fs.map((f) => h("div", { class: "row small" },
        h("button", { class: "secondary", disabled: !f.available, onclick: async () => {
          const r = await act(() => api("POST", `/api/projects/${pid()}/sample-upload`, { filename: f.filename }));
          toast(r.duplicate ? "Duplicate upload detected - nothing new stored." : "Uploaded; processing in background."); pollJobs();
        } }, "Upload"), h("span", {}, f.filename), h("span", { class: "muted" }, f.description)))))));
  }
  el.append(await jobsPanel());
}
async function jobsPanel() {
  const jobs = await api("GET", `/api/projects/${pid()}/jobs`);
  return h("div", { class: "panel" }, h("h2", {}, "Background jobs"), jobs.length ? h("table", {}, h("tr", {}, h("th", {}, "Job"), h("th", {}, "Status"), h("th", {}, "Progress"), h("th", {}, "Message"), h("th", {}, "Attempts")),
    jobs.slice(0, 12).map((j) => h("tr", {}, h("td", {}, j.kind), h("td", {}, statusBadge(j.status)), h("td", {}, h("progress", { max: 100, value: j.progress }), " ", j.progress + "%"),
      h("td", { class: "small" }, j.message), h("td", {}, `${j.attempts}/${j.max_attempts}`)))) : h("p", { class: "muted" }, "No jobs."));
}
function pollJobs() {
  clearInterval(S.poll);
  S.poll = setInterval(async () => {
    if (!S.project) return clearInterval(S.poll);
    const jobs = await api("GET", `/api/projects/${pid()}/jobs`);
    if (!jobs.some((j) => j.status === "queued" || j.status === "running")) { clearInterval(S.poll); toast("Processing finished"); }
    if (["overview", "documents"].includes(S.tab)) render();
  }, 1500);
}

// ------------------------------------------------------------------ documents
const DOC_TYPES = ["drawings", "specifications", "invitation_to_bid", "bid_instructions", "scope_of_work", "addendum", "bid_form", "unknown"];
async function tabDocuments(el) {
  const docs = await api("GET", `/api/projects/${pid()}/documents`);
  const input = h("input", { type: "file", multiple: true, accept: ".pdf,.xlsx,.xlsm,.docx" });
  el.append(h("div", { class: "panel" }, h("h2", {}, "Upload GC bid documents"),
    h("p", { class: "small muted" }, "Supported now: PDF (drawings, specs, ITB, addenda, scope), XLSX bid forms, DOCX scope documents. Other types are rejected with an explanation. Originals are kept byte-for-byte; duplicates are detected by content hash."),
    h("div", { class: "row" }, input, h("button", { onclick: async () => {
      for (const f of input.files) {
        const fd = new FormData(); fd.append("file", f);
        try { const r = await api("POST", `/api/projects/${pid()}/documents`, fd); toast(f.name + ": " + r.message); } catch (e) { toast(f.name + ": " + e.message, true); }
      }
      pollJobs(); render();
    } }, "Upload"))));
  el.append(h("div", { class: "panel scroll" }, h("table", {}, h("tr", {}, ["File", "Type", "Addendum", "Pages", "Status", "Job", "Notes", ""].map((t) => h("th", {}, t))),
    docs.map((d) => {
      const sel = h("select", { onchange: async () => { await act(() => api("PATCH", `/api/documents/${d.id}`, { doc_type: sel.value }), "Type set; reprocessing"); pollJobs(); } },
        DOC_TYPES.map((t) => h("option", { value: t, selected: t === d.doc_type }, t)));
      return h("tr", {}, h("td", {}, h("button", { class: "link", onclick: () => openDocument(d.id) }, d.filename), d.is_sample ? " " : "", d.is_sample ? badge("sample", "warn") : "",
        h("div", { class: "small muted" }, d.sha256.slice(0, 12) + "… · " + Math.round(d.size / 1024) + " KB")),
        h("td", {}, sel, " ", badge(d.doc_type_confidence, d.doc_type_confidence === "low" ? "warn" : "")),
        h("td", {}, d.addendum_number ?? ""), h("td", {}, d.page_count), h("td", {}, statusBadge(d.status)),
        h("td", { class: "small" }, d.job ? [h("progress", { max: 100, value: d.job.progress }), " ", d.job.message] : ""),
        h("td", { class: "small" }, (d.processing_notes || []).join(" ")),
        h("td", {}, h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/documents/${d.id}/reprocess`), "Reprocessing"); pollJobs(); } }, "Reprocess")));
    }))));
  const sheets = await api("GET", `/api/projects/${pid()}/sheets`);
  el.append(h("div", { class: "panel scroll" }, h("h2", {}, "Drawing sheet index"), h("table", {}, h("tr", {}, ["Sheet", "Title", "Versions (rev · date · status · scale · source)"].map((t) => h("th", {}, t))),
    sheets.map((s) => h("tr", {}, h("td", {}, s.sheet_number), h("td", {}, s.title),
      h("td", {}, s.versions.map((v) => h("div", { class: "small" }, h("button", { class: "link", onclick: () => openPage(v.page_id) }, `rev ${v.revision ?? "?"}`), ` · ${v.issue_date || ""} · `, statusBadge(v.status), ` · ${v.scale_text || "no scale"} · ${v.document} p.${v.page_index + 1}`, v.unreadable ? badge("unreadable", "bad") : ""))))))));
}

async function openDocument(id, highlight) {
  const d = await api("GET", "/api/documents/" + id);
  const dr = $("#drawer"); dr.classList.remove("hidden"); dr.innerHTML = "";
  dr.append(h("div", { class: "row" }, h("h2", { class: "grow" }, d.document.filename), h("button", { class: "secondary", onclick: () => dr.classList.add("hidden") }, "Close")),
    h("div", { class: "small muted" }, `Document version ${d.document.id.slice(0, 8)} · sha256 ${d.document.sha256.slice(0, 16)}… · ${d.document.doc_type}`),
    h("button", { class: "secondary", onclick: () => download(`/api/documents/${id}/file`, d.document.filename) }, "Download original"));
  if (d.document.file_kind === "pdf") {
    dr.append(h("h3", {}, "Pages"), h("table", {}, d.pages.map((p) => h("tr", {}, h("td", {}, h("button", { class: "link", onclick: () => { dr.classList.add("hidden"); openPage(p.id); } }, `p.${p.page_index + 1}`)),
      h("td", {}, p.sheet_number || "", " ", p.sheet_title || ""), h("td", {}, p.unreadable ? badge("unreadable - " + p.ocr_status, "bad") : p.is_scanned ? badge("OCR", "warn") : ""),
      h("td", { class: "small muted" }, (p.text_preview || "").slice(0, 120))))));
  } else if (d.document.file_kind === "xlsx") {
    for (const pg of d.pages) {
      const g = await api("GET", `/api/documents/${id}/sheet/${encodeURIComponent(pg.label)}`);
      dr.append(h("h3", {}, "Sheet: " + pg.label), gridTable(g, new Set(highlight && highlight.sheet === pg.label ? [highlight.cell] : [])));
    }
  } else {
    const dx = await api("GET", `/api/documents/${id}/docx`);
    dr.append(h("h3", {}, "Paragraphs"), ...dx.paragraphs.filter((p) => p.text.trim()).map((p) => h("p", { class: highlight && highlight.paragraph === p.index ? "excerpt" : "", id: "para-" + p.index }, h("span", { class: "muted small" }, `¶${p.index + 1} `), p.text)),
      ...dx.tables.map((t) => h("table", {}, t.rows.map((r) => h("tr", { class: highlight && highlight.table === t.index && highlight.row === r.index ? "excerpt" : "" }, r.cells.map((c) => h("td", {}, c)))))));
    if (highlight && highlight.paragraph != null) setTimeout(() => document.getElementById("para-" + highlight.paragraph)?.scrollIntoView({ block: "center" }), 50);
  }
  if (d.facts.length) dr.append(h("h3", {}, "Indexed facts"), h("table", {}, d.facts.map((f) => h("tr", {}, h("td", {}, f.kind), h("td", {}, f.key), h("td", { class: "small" }, JSON.stringify(f.value).slice(0, 160)),
    h("td", {}, f.source_ref_id ? h("button", { class: "link", onclick: () => openRef(f.source_ref_id) }, "source") : "")))));
}

function gridTable(g, hl) {
  return h("div", { class: "scroll" }, h("table", { class: "grid" }, g.rows.map((r) => h("tr", {}, r.map((c) => h("td", { class: [c.written ? "w" : "", c.formula ? "f" : "", hl.has(c.ref) ? "hl" : ""].join(" "), title: c.ref }, c.v))))));
}

// a source reference opens the document at the exact location
async function openRef(refId) {
  const r = await api("GET", "/api/refs/" + refId);
  if (r.kind === "pdf_region" && r.page_id) return openPage(r.page_id, r.locator.bbox, r.label + ": " + r.excerpt);
  return openDocument(r.document_id, r.locator);
}
function refButtons(ids) { return (ids || []).filter(Boolean).map((id) => h("button", { class: "link small", onclick: () => openRef(id) }, "source")); }

// ------------------------------------------------------------------ drawing viewer
const V = { pageId: null, highlight: null, note: null, zoom: 1, tool: "select", pts: [], showCandidates: false };
function openPage(pageId, bbox, note) { V.pageId = pageId; V.highlight = bbox || null; V.note = note || null; V.pts = []; S.tab = "viewer"; $("#drawer").classList.add("hidden"); render(); }

async function tabViewer(el) {
  if (!V.pageId) {
    const sheets = await api("GET", `/api/projects/${pid()}/sheets`);
    const cur = sheets.flatMap((s) => s.versions.filter((v) => v.status === "current"));
    if (!cur.length) return el.append(h("div", { class: "panel" }, "Upload drawings first."));
    V.pageId = (cur.find((v) => v.scale_text && !/NOT TO SCALE/.test(v.scale_text)) || cur[0]).page_id;
  }
  const d = await api("GET", "/api/pages/" + V.pageId);
  const t = await api("GET", `/api/projects/${pid()}/takeoff`);
  const pg = d.page, W = Number(pg.width), H = Number(pg.height), rot = pg.rotation || 0;
  const sheets = await api("GET", `/api/projects/${pid()}/sheets`);
  const pick = h("select", { onchange: () => openPage(pick.value) }, sheets.flatMap((s) => s.versions.map((v) => h("option", { value: v.page_id, selected: v.page_id === V.pageId }, `${s.sheet_number} rev ${v.revision ?? "?"} (${v.status})`))),
    d.siblings.filter((x) => !x.sheet_number).map((x) => h("option", { value: x.id, selected: x.id === V.pageId }, `${d.document.filename} p.${x.index + 1} (no sheet no.)`)));
  const toolBtn = (k, label) => h("button", { class: V.tool === k ? "on" : "", onclick: () => { V.tool = k; V.pts = []; render(); } }, label);
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  const vw = rot % 180 ? H : W, vh = rot % 180 ? W : H;
  svg.setAttribute("viewBox", `0 0 ${vw} ${vh}`); svg.style.width = vw * V.zoom + "px"; svg.style.height = vh * V.zoom + "px";
  const g = document.createElementNS(NS, "g");
  g.setAttribute("transform", { 0: "", 90: `translate(${H},0) rotate(90)`, 180: `translate(${W},${H}) rotate(180)`, 270: `translate(0,${W}) rotate(270)` }[rot]);
  svg.append(g);
  const img = document.createElementNS(NS, "image");
  img.setAttribute("width", W); img.setAttribute("height", H);
  blobUrl(`/api/pages/${pg.id}/image`).then((u) => img.setAttribute("href", u)).catch(() => {});
  g.append(img);
  const add = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); g.append(e); return e; };
  const color = { siding: "#1f6fd1", trim: "#e07b00", opening: "#d12f1f" };
  for (const it of d.items) {
    const pts = it.geometry.map((p) => p.join(",")).join(" ");
    const c = color[it.category] || "#3a8a3a";
    const e = it.measure_type === "area" ? add("polygon", { points: pts, fill: c, "fill-opacity": it.deduct ? .35 : .15, stroke: c, "stroke-width": 1.5 })
      : it.measure_type === "linear" ? add("polyline", { points: pts, fill: "none", stroke: c, "stroke-width": 3 })
        : it.geometry.forEach((p) => add("circle", { cx: p[0], cy: p[1], r: 5, fill: c }));
    if (e) { const tt = document.createElementNS(NS, "title"); tt.textContent = `${it.label} ${num(it.effective_quantity)} ${it.unit}`; e.append(tt); }
  }
  if (V.showCandidates) {
    const cand = await api("GET", `/api/pages/${pg.id}/candidates`);
    for (const c of cand.candidates) {
      const e = add("polygon", { points: c.points.map((p) => p.join(",")).join(" "), fill: "#22aa55", "fill-opacity": .08, stroke: "#22aa55", "stroke-dasharray": "4 3", "stroke-width": 1 });
      e.style.cursor = "pointer";
      e.addEventListener("click", (ev) => { ev.stopPropagation(); V.pts = c.points; V.tool = "area"; V.assisted = true; finishShape(d, t); });
    }
  }
  for (const c of d.calibrations) if (c.viewport_bbox) add("rect", { x: c.viewport_bbox[0], y: c.viewport_bbox[1], width: c.viewport_bbox[2] - c.viewport_bbox[0], height: c.viewport_bbox[3] - c.viewport_bbox[1], fill: "none", stroke: "#7a3fc0", "stroke-dasharray": "6 4" });
  if (V.highlight) { const [x0, y0, x1, y1] = V.highlight; add("rect", { x: x0 - 3, y: y0 - 3, width: x1 - x0 + 6, height: y1 - y0 + 6, fill: "#ffd000", "fill-opacity": .35, stroke: "#e0a000", "stroke-width": 2 }); }
  const draft = add("polyline", { points: V.pts.map((p) => p.join(",")).join(" "), fill: "none", stroke: "#000", "stroke-width": 1.5, "stroke-dasharray": "4 2" });
  const toPage = (ev) => { const p = svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY; const q = p.matrixTransform(g.getScreenCTM().inverse()); return [Math.round(q.x * 100) / 100, Math.round(q.y * 100) / 100]; };
  svg.addEventListener("click", (ev) => {
    if (V.tool === "select") return;
    let pt = toPage(ev);
    if (ev.shiftKey && V.pts.length) { const last = V.pts[V.pts.length - 1]; if (Math.abs(pt[0] - last[0]) > Math.abs(pt[1] - last[1])) pt[1] = last[1]; else pt[0] = last[0]; }
    V.pts.push(pt); draft.setAttribute("points", V.pts.map((p) => p.join(",")).join(" "));
    if (V.tool === "calibrate" && V.pts.length === 2) calibrate(pg);
    if (V.tool === "viewport" && V.pts.length === 2) viewportCal(pg);
  });
  svg.addEventListener("dblclick", (ev) => { ev.preventDefault(); if (["area", "linear", "count"].includes(V.tool)) { V.pts.pop(); finishShape(d, t); } });
  const viewer = h("div", { class: "viewer" }, svg);
  setTimeout(() => {
    if (V.highlight) { const r = svg.getBoundingClientRect(); viewer.scrollTop = (V.highlight[1] / H) * r.height - 120; viewer.scrollLeft = (V.highlight[0] / W) * r.width - 120; }
  }, 60);
  const sv = d.sheet_version;
  el.append(h("div", { class: "toolbar" }, pick,
    h("button", { class: "secondary", onclick: () => { V.zoom *= 1.25; render(); } }, "Zoom +"), h("button", { class: "secondary", onclick: () => { V.zoom /= 1.25; render(); } }, "Zoom −"),
    h("button", { class: "secondary", onclick: async () => { await api("PATCH", `/api/pages/${pg.id}`, { rotation: (rot + 90) % 360 }); render(); } }, "Rotate 90°"),
    " | ", toolBtn("select", "Select"), toolBtn("calibrate", "Calibrate (2 pts)"), toolBtn("viewport", "Viewport scale"), toolBtn("area", "Area"), toolBtn("linear", "Linear"), toolBtn("count", "Count"),
    h("button", { class: V.showCandidates ? "on" : "secondary", onclick: () => { V.showCandidates = !V.showCandidates; render(); } }, "Assisted: detect areas"),
    V.pts.length ? h("button", { onclick: () => finishShape(d, t) }, "Finish shape") : "", V.pts.length ? h("button", { class: "secondary", onclick: () => { V.pts = []; render(); } }, "Clear") : ""),
    h("div", { class: "small muted" }, "Click to place points; double-click or 'Finish shape' to save. Shift-click snaps horizontal/vertical. Coordinates are stored in PDF points against this exact document version."),
    V.note ? h("div", { class: "excerpt small" }, V.note) : "",
    h("div", { class: "viewer-wrap" }, viewer, h("div", { class: "viewer-side panel" },
      h("div", { class: "kv small" }, [["Document", d.document.filename], ["Page", String(pg.page_index + 1)], ["Sheet", `${pg.sheet_number || "?"} rev ${pg.revision ?? "?"}`], ["Title", pg.sheet_title || ""],
        ["Issue date", pg.issue_date || ""], ["Version status", sv ? statusBadge(sv.status) : "-"], ["Scale (title block)", pg.scale_text || "none"], ["Typical detail", pg.is_typical_detail ? "yes - multiplier required" : "no"]]
        .flatMap(([k, v]) => [h("b", {}, k), h("span", {}, v)])),
      pg.unreadable ? h("div", { class: "excerpt small" }, "No readable text on this page (" + pg.ocr_status + "). Review the image and trace scope manually.") : "",
      h("button", { class: "secondary", onclick: async () => {
        const sn = ask("Sheet number (e.g. A-201):", pg.sheet_number || ""); if (sn == null) return;
        const title = ask("Sheet title (e.g. EXTERIOR ELEVATIONS):", pg.sheet_title || ""); if (title == null) return;
        const rev = ask("Revision (e.g. 0, 1, A):", pg.revision || ""); if (rev == null) return;
        const sc = ask("Scale as printed (e.g. 1/8\" = 1'-0\") or NOT TO SCALE:", pg.scale_text || ""); if (sc == null) return;
        await act(() => api("PATCH", `/api/pages/${pg.id}`, { sheet_number: sn.toUpperCase(), sheet_title: title, revision: rev, scale_text: sc }), "Sheet info saved");
        render();
      } }, "Edit sheet info"),
      h("h3", {}, "Calibrations"),
      d.calibrations.length ? d.calibrations.map((c) => h("div", { class: "small" }, `${c.name} · ${c.method} · ${(1 / Number(c.feet_per_point)).toFixed(3)} pt/ft `, c.confirmed ? badge("confirmed", "ok") : [badge("UNCONFIRMED", "warn"), " ", h("button", { class: "link", onclick: async () => { await act(() => api("POST", `/api/calibrations/${c.id}/confirm`), "Confirmed"); render(); } }, "confirm")],
        " ", h("button", { class: "link", onclick: async () => { await act(() => api("DELETE", `/api/calibrations/${c.id}`)); render(); } }, "delete")))
        : h("div", { class: "small muted" }, "None. Measurements are blocked until this sheet (or viewport) is calibrated."),
      h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/pages/${pg.id}/calibrations`, { method: "title_block" }), "Suggested from title block - confirm before use"); render(); } }, "Suggest from title block"),
      h("h3", {}, "Measurements on this sheet"),
      h("table", {}, d.items.map((it) => h("tr", {}, h("td", { class: "small" }, it.label), h("td", { class: "small" }, `${num(it.effective_quantity)} ${it.unit}`), h("td", {}, it.source === "scripted_demo" ? badge("scripted demo", "warn") : "")))))));
}

async function calibrate(pg) {
  const ft = ask("Known dimension between the two points, in feet (e.g. 60 or 12.5):");
  if (!ft) { V.pts = []; return render(); }
  const r = await act(() => api("POST", `/api/pages/${pg.id}/calibrations`, { p1: V.pts[0], p2: V.pts[1], real_length_ft: Number(ft), name: "Sheet" }), "Calibrated");
  if (r.warning) toast(r.warning, true);
  V.pts = []; V.tool = "select"; render();
}
async function viewportCal(pg) {
  const bbox = [Math.min(V.pts[0][0], V.pts[1][0]), Math.min(V.pts[0][1], V.pts[1][1]), Math.max(V.pts[0][0], V.pts[1][0]), Math.max(V.pts[0][1], V.pts[1][1])];
  const name = ask("Viewport name (e.g. Detail 5)") || "Viewport";
  toast("Now click two points of a known dimension inside the viewport.");
  V.pendingViewport = { bbox, name }; V.pts = []; V.tool = "calibrate";
  const orig = calibrate;
  // next calibrate call will include viewport
  calibrate = async function (p) {
    const ft = ask(`Known dimension in feet for ${name}:`);
    if (ft) { const r = await act(() => api("POST", `/api/pages/${p.id}/calibrations`, { p1: V.pts[0], p2: V.pts[1], real_length_ft: Number(ft), name, viewport_bbox: bbox }), "Viewport calibrated"); if (r.warning) toast(r.warning, true); }
    calibrate = orig; V.pts = []; V.tool = "select"; render();
  };
  render();
}

async function finishShape(d, t) {
  const mt = V.tool === "count" ? "count" : V.tool;
  if ((mt === "area" && V.pts.length < 3) || (mt === "linear" && V.pts.length < 2) || !V.pts.length) return toast("Not enough points", true);
  const dr = $("#drawer"); dr.classList.remove("hidden"); dr.innerHTML = "";
  const parents = t.items.filter((i) => i.is_current && i.measure_type === "area" && !i.deduct);
  const f = {
    label: h("input", { placeholder: "Label (e.g. North wall)" }), category: h("select", {}, [...new Set([...t.categories, "opening", "other"])].map((c) => h("option", { selected: (mt === "linear" && c === "trim") || (mt === "area" && c === "siding") }, c))),
    assembly: h("select", {}, h("option", { value: "" }, "(assembly)"), t.assemblies.map((a) => h("option", { value: a.code }, `${a.code} - ${a.description} (${a.unit})`))),
    material: h("input", { placeholder: "Material as documented (finish tag, schedule, spec)" }), building: h("input", { placeholder: "Building", value: "B" }),
    elevation: h("input", { placeholder: "Elevation" }), level: h("input", { placeholder: "Level" }),
    deduct: h("input", { type: "checkbox" }), parent: h("select", {}, h("option", { value: "" }, "(deduct from…)"), parents.map((p) => h("option", { value: p.id }, p.label))),
    mult: h("input", { value: "1", size: 4 }), multReason: h("input", { placeholder: "Why repeated? (required if ≠1 or typical detail)" }),
    dedupe: h("input", { placeholder: "Element key to prevent double counting, e.g. corner:NE" }), waste: h("input", { placeholder: "Waste % override (e.g. 0.10)" }),
  };
  dr.append(h("h2", {}, `Save ${mt} measurement`), h("div", { class: "kv" }, [["Label", f.label], ["Category", f.category], ["Assembly", f.assembly], ["Material", f.material], ["Building", f.building],
    ["Elevation", f.elevation], ["Level", f.level], ["Opening deduct", h("span", {}, f.deduct, " ", f.parent)], ["Multiplier", h("span", {}, f.mult, " ", f.multReason)], ["Element key", f.dedupe], ["Waste", f.waste]]
    .flatMap(([k, v]) => [h("span", {}, k), v])),
    h("div", { class: "row" }, h("button", { onclick: async () => {
      const body = { page_id: d.page.id, measure_type: mt, geometry: V.pts, label: f.label.value, category: f.deduct.checked ? "opening" : f.category.value, assembly_code: f.assembly.value,
        material: f.material.value, building: f.building.value, elevation: f.elevation.value, level: f.level.value, deduct: f.deduct.checked, parent_id: f.parent.value || null,
        multiplier: f.mult.value || 1, multiplier_reason: f.multReason.value, dedupe_key: f.dedupe.value || null, waste_pct: f.waste.value || null, source: V.assisted ? "assisted" : "manual" };
      const r = await act(() => api("POST", `/api/projects/${pid()}/takeoff`, body), "Saved");
      toast(`Saved ${num(r.effective_quantity)} ${r.unit}`); V.pts = []; V.assisted = false; dr.classList.add("hidden"); render();
    } }, "Save"), h("button", { class: "secondary", onclick: () => { dr.classList.add("hidden"); } }, "Cancel")));
}

// ------------------------------------------------------------------ addenda
async function tabAddenda(el) {
  const a = await api("GET", `/api/projects/${pid()}/addenda`);
  el.append(h("div", { class: "panel" }, h("h2", {}, "Addendum acknowledgment list"),
    h("p", { class: "small muted" }, "Built only from addenda actually uploaded. An addendum is acknowledged in the proposal once every suggested change from it has a decision."),
    a.acknowledgments.length ? h("table", {}, a.acknowledgments.map((x) => h("tr", {}, h("td", {}, "Addendum " + x.addendum_number), h("td", {}, x.date || ""), h("td", {}, x.filename),
      h("td", {}, x.reviewed ? badge("reviewed", "ok") : badge(`${x.undecided_changes} undecided`, "warn"))))) : h("p", { class: "muted" }, "No addenda received.")));
  const rows = [];
  for (const ins of a.instructions) for (const c of ins.changes) rows.push([ins, c]);
  el.append(h("div", { class: "panel scroll" }, h("h2", {}, "Revision impact (one row per change)"),
    h("table", {}, h("tr", {}, ["Add./item", "Change", "Original → revised", "Sources", "Takeoff", "Labor hrs / $", "Price", "Proposal / GC rows", "Status", "Decision"].map((x) => h("th", {}, x))),
      rows.map(([ins, c]) => {
        const im = c.impact || {}, lab = im.labor, pr = im.price;
        const reason = h("input", { placeholder: "Reason (required)", size: 18 });
        return h("tr", {}, h("td", {}, `${ins.addendum_number} / ${ins.item_identifier}`, h("div", {}, ins.trade_relevant ? "" : badge("not trade", ""))),
          h("td", {}, h("b", {}, c.title), h("div", { class: "small muted" }, im.summary || ""), (c.open_questions || []).map((q) => h("div", { class: "small excerpt" }, "? " + q)),
            c.params && c.params.excerpts ? h("div", { class: "side-by-side" }, c.params.excerpts.map((x) => h("div", { class: "excerpt small" }, h("b", {}, x.label), h("div", {}, x.text), x.ref ? h("button", { class: "link", onclick: () => openRef(x.ref) }, "open") : x.page_id ? h("button", { class: "link", onclick: () => openPage(x.page_id) }, "open") : ""))) : ""),
          h("td", { class: "small" }, c.original_condition, h("div", {}, "→ ", c.revised_condition)),
          h("td", {}, refButtons(c.source_ref_ids)),
          h("td", { class: "small" }, (im.takeoff || []).slice(0, 3).map((x) => h("div", {}, `${x.label}: ${num(x.quantity_before)}→${num(x.quantity_after)} ${x.unit}`)), (im.takeoff || []).length > 3 ? `+${im.takeoff.length - 3} more` : "",
            (im.takeoff_on_superseded_sheet || []).length ? `${im.takeoff_on_superseded_sheet.length} items to re-verify` : ""),
          h("td", { class: "small" }, lab ? [h("div", {}, `${lab.productivity_before} → ${lab.productivity_after}`), h("div", {}, `${num(lab.person_hours_before)} → ${num(lab.person_hours_after)} PH`), h("div", {}, `${money(lab.labor_cost_before)} → ${money(lab.labor_cost_after)}`), h("b", {}, "Δ " + money(lab.labor_cost_delta))] : ""),
          h("td", { class: "small" }, pr && pr.before ? `${money(pr.before)} → ${money(pr.after)} (Δ ${money(pr.delta)})` : pr ? "Δ " + money(pr.delta) : ""),
          h("td", { class: "small" }, (im.proposal_sections || []).join(", "), h("div", {}, (im.gc_rows || []).map((r) => `${r.form} ${r.row_key}`).join(", "))),
          h("td", {}, statusBadge(c.status), c.reviewer ? h("div", { class: "small" }, c.reviewer) : "", c.decision_reason ? h("div", { class: "small muted" }, c.decision_reason) : ""),
          h("td", {}, ["pending", "blocked"].includes(c.status) ? [reason,
            h("button", { disabled: c.status === "blocked", onclick: async () => { await act(() => api("POST", `/api/changes/${c.id}/decide`, { accept: true, reason: reason.value }), "Accepted; affected drafts recalculated"); render(); } }, "Accept"),
            h("button", { class: "danger", onclick: async () => { await act(() => api("POST", `/api/changes/${c.id}/decide`, { accept: false, reason: reason.value }), "Rejected"); render(); } }, "Reject")] : ""));
      }))));
  el.append(h("div", { class: "panel" }, h("h2", {}, "Extracted instructions"), a.instructions.map((ins) => h("div", { class: "panel" },
    h("b", {}, `Addendum ${ins.addendum_number} item ${ins.item_identifier}`), " ", ins.action_types.map((t) => badge(t, "info")), " ", ins.explicit_supersession ? badge("explicit supersession", "ok") : badge("no supersession language", "warn"),
    " ", refButtons([ins.source_ref_id]), h("div", { class: "pre small" }, ins.text),
    h("div", { class: "small muted" }, `Sheets: ${ins.referenced_sheets.join(", ") || "-"} · Specs: ${ins.referenced_specs.join(", ") || "-"} · Attachments: ${ins.referenced_attachments.map((x) => x.ref).join(", ") || "-"} · New deadline: ${ins.new_deadline || "-"} · Acknowledgment: ${ins.requires_acknowledgment ? "required" : "-"}`),
    h("div", { class: "small muted" }, "Precedence: " + ins.precedence_basis)))));
}

// ------------------------------------------------------------------ takeoff table
async function tabTakeoff(el) {
  const t = await api("GET", `/api/projects/${pid()}/takeoff`);
  el.append(h("div", { class: "panel scroll" }, h("h2", {}, "Quantities by assembly"),
    h("table", {}, h("tr", {}, ["Assembly", "Material", "Gross", "Deducted openings", "Net installed", "Waste", "Purchase qty", "Items"].map((x) => h("th", {}, x))),
      t.rollup.map((g) => h("tr", {}, h("td", {}, g.assembly_code), h("td", { class: "small" }, g.material), h("td", {}, `${num(g.gross)} ${g.unit}`), h("td", {}, num(g.deducts)), h("td", {}, h("b", {}, `${num(g.installed)} ${g.unit}`)),
        h("td", {}, (Number(g.waste_pct) * 100).toFixed(1) + "%"), h("td", {}, `${num(g.purchase, 0)} ${g.unit}`), h("td", {}, g.items.length)))),
    h("p", { class: "small muted" }, "Installed quantity drives labor. Purchase quantity (installed + waste, rounded up) drives material and is shown separately.")));
  const add = { label: h("input", { placeholder: "Label" }), cat: h("select", {}, t.categories.map((c) => h("option", {}, c))), mt: h("select", {}, ["area", "linear", "count"].map((c) => h("option", {}, c))),
    asm: h("select", { onchange: (ev) => { const a = t.assemblies.find((x) => x.code === ev.target.value); if (a) add.mt.value = { SF: "area", LF: "linear", EA: "count" }[a.unit] || add.mt.value; } },
      t.assemblies.map((a) => h("option", { value: a.code }, `${a.code} (${a.unit}) - ${a.description}`))), qty: h("input", { placeholder: "Qty", size: 6 }), reason: h("input", { placeholder: "Basis (e.g. scaled from A-501 by hand)" }) };
  if (t.assemblies.length) add.mt.value = { SF: "area", LF: "linear", EA: "count" }[t.assemblies[0].unit] || "area";
  el.append(h("div", { class: "panel" }, h("h3", {}, "Manual quantity (no geometry) - e.g. from a scanned page or a door schedule"), h("div", { class: "row" }, add.label, add.cat, add.mt, add.asm, add.qty, add.reason,
    h("button", { onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/takeoff`, { label: add.label.value, category: add.cat.value, measure_type: add.mt.value, assembly_code: add.asm.value, quantity: add.qty.value, override_reason: add.reason.value }), "Added"); render(); } }, "Add"))));
  el.append(h("div", { class: "panel scroll" }, h("h2", {}, "Takeoff items (audit trail)"),
    h("table", {}, h("tr", {}, ["Label", "Elev.", "Cat.", "Assembly", "Measured", "Override", "×", "Effective", "Sheet", "Source", "State", ""].map((x) => h("th", {}, x))),
      t.items.map((i) => h("tr", { style: i.is_current ? "" : "opacity:.5" }, h("td", {}, i.label, i.deduct ? " " : "", i.deduct ? badge("deduct", "bad") : ""), h("td", {}, i.elevation), h("td", {}, i.category), h("td", {}, i.assembly_code),
        h("td", {}, `${num(i.measured_quantity)} ${i.unit}`), h("td", { class: "small" }, i.override_quantity != null ? `${num(i.override_quantity)} - ${i.override_reason}` : ""), h("td", {}, num(i.multiplier)),
        h("td", {}, h("b", {}, num(i.effective_quantity))), h("td", {}, i.page_id ? h("button", { class: "link", onclick: () => openPage(i.page_id) }, i.sheet || "page") : "-"),
        h("td", {}, i.source === "scripted_demo" ? badge("scripted demo", "warn") : i.source), h("td", {}, i.is_current ? "current" : "superseded"),
        h("td", {}, i.is_current ? [h("button", { class: "link", onclick: async () => {
          const q = ask("Override quantity (blank to clear):", i.override_quantity || ""); if (q == null) return;
          const why = ask("Reason for the correction (required):"); if (!why) return;
          await act(() => api("PATCH", `/api/takeoff/${i.id}`, { override_quantity: q === "" ? null : q, reason: why }), "Correction saved"); render();
        } }, "correct"), h("button", { class: "link", onclick: async () => { const why = ask("Reason for removal:"); if (!why) return; await act(() => api("DELETE", `/api/takeoff/${i.id}?reason=${encodeURIComponent(why)}`)); render(); } }, "remove")] : ""))))));
}

// ------------------------------------------------------------------ estimate
async function tabEstimate(el) {
  const e = await api("GET", `/api/projects/${pid()}/estimate`);
  el.append(h("div", { class: "row" }, h("button", { onclick: async () => { const r = await act(() => api("POST", `/api/projects/${pid()}/estimate/sync`), "Synced from takeoff"); if (r.report.unpriced.length) toast("No production rate for: " + r.report.unpriced.join(", "), true); render(); } }, "Sync lines from takeoff"),
    e.estimate && e.estimate.status === "draft" ? h("button", { onclick: async () => { await act(() => api("POST", `/api/estimates/${e.estimate.id}/approve`), "Estimate approved"); render(); } }, "Approve estimate") : "",
    e.estimate && e.estimate.status !== "draft" ? h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/estimate/new-version`, { reason: ask("Reason for new version:") || "Revision" })); render(); } }, "New draft version") : ""));
  if (!e.estimate) return el.append(h("div", { class: "panel" }, "No estimate yet. Measure quantities, then sync."));
  const parts = e.estimate.totals.parts || {};
  el.append(h("div", { class: "panel" }, h("h2", {}, `Estimate v${e.estimate.version_no} `, statusBadge(e.estimate.status)), h("div", { class: "small muted" }, e.estimate.reason),
    h("div", { class: "small" }, `Mode: ${e.estimate.pricing_mode} · overhead ${(e.estimate.overhead_pct * 100).toFixed(1)}% · target margin ${(e.estimate.margin_pct * 100).toFixed(1)}% (margin = profit ÷ price; equivalent markup ${((e.estimate.margin_pct / (1 - e.estimate.margin_pct)) * 100).toFixed(1)}% on cost)`),
    (e.estimate.totals.unapproved_lines || []).length ? h("div", { class: "excerpt small" }, "Lines not yet approved carry no money: " + e.estimate.totals.unapproved_lines.join(", ")) : "",
    h("div", { class: "scroll" }, h("table", {}, h("tr", {}, ["Bid part", "Labor", "Material", "Equip.", "Superv.", "Person-hrs", "Direct", "Overhead", "Cost", "Price", "Profit", "Margin"].map((x) => h("th", {}, x))),
      Object.entries(parts).map(([k, p]) => h("tr", {}, h("td", {}, h("b", {}, k)), [p.labor, p.material, p.equipment, p.supervision].map((v) => h("td", {}, money(v))), h("td", {}, num(p.person_hours)),
        h("td", {}, money(p.direct_cost)), h("td", {}, money(p.overhead)), h("td", {}, money(p.total_cost)), h("td", {}, h("b", {}, money(p.price))), h("td", {}, money(p.profit)), h("td", {}, (p.margin_pct * 100).toFixed(1) + "%")))))));
  const locked = e.estimate.status !== "draft";
  el.append(h("div", { class: "panel scroll" }, h("h2", {}, "Lines"), h("table", {}, h("tr", {}, ["Key", "Part", "Description / assumptions", "Qty", "Productivity", "Rate $/PH", "PH", "Purchase", "Unit $", "By", "Cost", "Status", ""].map((x) => h("th", {}, x))),
    e.lines.map((l) => h("tr", {}, h("td", { class: "small" }, l.line_key), h("td", {}, l.bid_part), h("td", {}, l.description, h("div", { class: "small muted" }, Object.values(l.assumptions || {}).join(" · ")),
      Object.keys(l.manual_overrides || {}).filter((k) => k !== "manual_line").length ? badge("override", "warn") : ""),
      h("td", {}, `${num(l.quantity)} ${l.unit}`), h("td", {}, l.productivity ? `${num(l.productivity)} ${l.unit}/${(l.productivity_basis || "").replace("_", "-")}` : ""), h("td", {}, money(l.labor_rate)), h("td", {}, num(l.person_hours)),
      h("td", {}, l.purchase_quantity ? num(l.purchase_quantity, 0) : ""), h("td", {}, money(l.unit_cost)), h("td", {}, l.furnished_by), h("td", {}, h("b", {}, money(l.cost))), h("td", {}, statusBadge(l.status)),
      h("td", {}, locked ? "" : [l.status !== "approved" ? h("button", { class: "link", onclick: async () => { await act(() => api("PATCH", `/api/estimate-lines/${l.id}`, { status: "approved" })); render(); } }, "approve") : "",
        l.cost_type === "labor" ? h("button", { class: "link", onclick: async () => { const v = ask("Productivity (units per " + (l.productivity_basis || "person_hour") + "):", l.productivity); if (!v) return; const r = ask("Reason:"); if (!r) return; await act(() => api("PATCH", `/api/estimate-lines/${l.id}`, { productivity: v, reason: r })); render(); } }, "productivity") : "",
        h("button", { class: "link", onclick: async () => { if (!confirm("Delete line?")) return; await act(() => api("DELETE", `/api/estimate-lines/${l.id}`)); render(); } }, "delete")]))))));
  const f = { desc: h("input", { placeholder: "Description" }), type: h("select", {}, ["equipment", "labor", "supervision", "material", "other"].map((x) => h("option", {}, x))), part: h("input", { placeholder: "bid part (base / alternate:1)", value: "base" }),
    cat: h("input", { placeholder: "scope category (access, siding…)" }), qty: h("input", { placeholder: "qty", size: 5 }), unit: h("input", { placeholder: "unit", size: 4 }), uc: h("input", { placeholder: "unit $", size: 6 }),
    prod: h("input", { placeholder: "productivity (labor)", size: 8 }), basis: h("select", {}, h("option", { value: "person_hour" }, "per person-hr"), h("option", { value: "crew_hour" }, "per crew-hr")),
    crew: h("select", {}, h("option", { value: "" }, "(crew for labor)"), (await api("GET", "/api/settings")).crews.map((c) => h("option", { value: c.code }, `${c.code} ${money(c.burdened_rate)}/person-hr`))),
    rate: h("input", { placeholder: "or $/person-hr", size: 8 }) };
  el.append(h("div", { class: "panel" }, h("h3", {}, "Add line (labor by quantity or by hours, equipment, supervision, alternates)"), h("div", { class: "row" }, Object.values(f),
    h("button", { onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/estimate/lines`, { description: f.desc.value, cost_type: f.type.value, bid_part: f.part.value, scope_category: f.cat.value, quantity: f.qty.value || 0, unit: f.unit.value, unit_cost: f.uc.value || null, productivity: f.prod.value || null, productivity_basis: f.basis.value, crew_code: f.crew.value || null, labor_rate: f.rate.value || null }), "Line added"); render(); } }, "Add")),
      h("p", { class: "small muted" }, "Labor by quantity: unit SF/LF/EA + productivity + crew. Labor by time: type 'labor', unit HR, quantity = hours (e.g. 16 HR cleanup); no productivity needed.")),
    h("div", { class: "panel" }, h("h3", {}, "Versions"), e.versions.map((v) => h("div", { class: "small" }, `v${v.version_no} `, statusBadge(v.status), ` ${money(v.base_price)} - ${v.reason}`))));
}

// ------------------------------------------------------------------ scope
async function tabScope(el) {
  const s = await api("GET", `/api/projects/${pid()}/scope`);
  el.append(h("div", { class: "row" }, h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/scope/redraft`), "Re-drafted from approved estimate, takeoff and proposal"); render(); } }, "Re-draft answers"),
    h("button", { onclick: () => formPreview() }, "Preview completed GC form")));
  el.append(h("p", { class: "small muted" }, "Answers are drafted from the approved estimate (plus estimator dispositions). A takeoff quantity is not treated as acceptance of responsibility, and absence from the takeoff is not treated as an exclusion. Only the GC's own answer choices can be used."));
  for (const f of s.forms) {
    el.append(h("div", { class: "panel scroll" }, h("h2", {}, `${f.source === "form" ? "GC bid form" : "GC narrative scope"}: ${f.filename} (v${f.version_no}) `, statusBadge(f.status)),
      f.status === "superseded" ? h("div", { class: "small muted" }, "Preserved for the record. Cannot be answered or exported as the submission form.") : "",
      f.format === "xlsx" && !f.response_mapping_confirmed ? h("div", { class: "excerpt small" }, "Some response cells are unconfirmed and will not be written until approved.") : "",
      h("table", {}, h("tr", {}, ["#", "GC wording", "Status / obligations", "Proposed answer", "Basis", ""].map((x) => h("th", {}, x))),
        f.rows.filter((r) => r.row_kind !== "header").map((r) => scopeRow(r, f)))));
  }
}
function scopeRow(r, f) {
  const editable = f.is_current;
  const ans = r.response_type === "choice" ? h("select", {}, h("option", { value: "" }, "(pending)"), r.answer_choices.map((c) => h("option", { selected: c === r.proposed_answer }, c)))
    : r.response_type === "amount" ? h("input", { value: r.proposed_amount ?? "", size: 9, disabled: true }) : null;
  const note = h("textarea", { placeholder: "Qualification / comment" }, r.proposed_note || "");
  const status = h("select", {}, h("option", { value: "" }, "(keep status)"), ["included", "excluded", "by_others", "alternate", "allowance", "not_applicable", "partial", "clarification_required"].map((x) => h("option", {}, x)));
  return h("tr", { style: r.trade_relevant ? "" : "opacity:.6" },
    h("td", {}, h("b", {}, r.row_key), h("div", {}, r.change_flag && r.change_flag !== "unchanged" ? badge(r.change_flag, "warn") : ""), r.stale ? badge("stale", "bad") : ""),
    h("td", { style: "max-width:320px" }, r.original_text, " ", refButtons([r.source_ref_id]), h("div", { class: "small muted" }, `${r.row_kind} · ${r.response_type || ""} ${r.response_cell || r.amount_cell || ""}`),
      (r.response_cell || r.amount_cell) && !r.response_cell_confirmed && editable ? h("button", { class: "link small", onclick: async () => { const c = ask("Confirm target cell (Sheet!C12):", r.response_cell || r.amount_cell); if (c == null) return; await act(() => api("POST", `/api/scope-rows/${r.id}/mapping`, { cell: c }), "Mapping confirmed"); render(); } }, "confirm cell mapping") : "",
      r.stale ? h("div", { class: "small excerpt" }, r.stale_reason) : ""),
    h("td", { class: "small" }, statusBadge(r.internal_status), " ", r.trade_relevant ? "" : badge("not trade", ""), (r.categories || []).length ? h("div", { class: "muted" }, r.categories.join(", ")) : "",
      (r.obligations || []).map((o) => h("div", { class: "ob" }, o.covered === true ? badge("✓", "ok") : o.covered === false ? badge("✗", "bad") : badge("?", "warn"), `${o.verb} ${o.object}`, o.disposition ? badge(o.disposition, "info") : "",
        editable && r.answer_status !== "approved" ? h("select", { onchange: async (ev) => { if (!ev.target.value) return; const why = ask("Reason:"); if (!why) return; await act(() => api("POST", `/api/scope-rows/${r.id}/disposition`, { obligation_key: o.key, disposition: ev.target.value, reason: why }), "Disposition saved"); render(); } },
          h("option", { value: "" }, "disposition…"), ["included", "excluded", "by_others"].map((x) => h("option", {}, x))) : ""))),
    h("td", {}, ans || "", r.response_type === "amount" && r.included_in_base ? h("div", { class: "small" }, badge("included in base - not additive", "info")) : "",
      r.row_kind === "breakout" ? h("div", { class: "small" }, r.disclosure_approved ? badge("disclosure approved", "ok") : badge("disclosure needs approval", "warn")) : "", note),
    h("td", { class: "small", style: "max-width:300px" }, r.answer_basis, (r.linked_estimate_line_keys || []).length ? h("div", { class: "muted" }, "Lines: " + r.linked_estimate_line_keys.join(", ")) : "", r.proposal_section ? h("div", { class: "muted" }, "Proposal: " + r.proposal_section) : ""),
    h("td", {}, statusBadge(r.answer_status), editable && r.trade_relevant ? h("div", {}, status, h("button", { onclick: async () => {
      const body = { note: note.value, internal_status: status.value || null, reason: "Reviewed in scope matrix" };
      if (r.response_type === "choice") body.answer = ans.value || null;
      if (r.response_type === "amount") body.amount = r.proposed_amount;
      if (r.row_kind === "breakout" && !r.disclosure_approved) { if (!confirm(`This discloses ${money(r.proposed_amount)} as a breakout to the GC (included in the base bid). Approve disclosure?`)) return; body.approve_disclosure = true; }
      await act(() => api("POST", `/api/scope-rows/${r.id}/approve`, body), "Approved"); render();
    } }, r.answer_status === "approved" ? "Re-approve" : "Approve")) : ""));
}
async function formPreview() {
  const p = await act(() => api("GET", `/api/projects/${pid()}/scope/preview`));
  const dr = $("#drawer"); dr.classList.remove("hidden"); dr.innerHTML = "";
  dr.append(h("div", { class: "row" }, h("h2", { class: "grow" }, "Completed GC form preview (draft copy)"), h("button", { class: "secondary", onclick: () => dr.classList.add("hidden") }, "Close")));
  if (p.format === "docx") {
    const written = new Set(p.written);
    return dr.append(h("p", { class: "small" }, `${p.filename} - Word table filled in place (green = written by this app, approved answers only).`),
      p.skipped.length ? h("div", { class: "excerpt small" }, "Not written: " + p.skipped.join("; ")) : "",
      ...p.tables.map((t) => h("div", { class: "scroll" }, h("table", { class: "grid" }, t.rows.map((r) => h("tr", {}, r.cells.map((c, ci) => h("td", { class: written.has(`T${t.index}R${r.index}C${ci}`) ? "w" : "" }, c))))))));
  }
  if (p.format === "pdf_fillable") {
    const written = new Set(p.writes.map((w) => w.cell.replace("pdf:", "")));
    return dr.append(h("p", { class: "small" }, `${p.filename} - fillable PDF; values below are read back from the filled copy.`),
      p.skipped.length ? h("div", { class: "excerpt small" }, "Not written: " + p.skipped.join("; ")) : "",
      h("table", { class: "grid" }, h("tr", {}, h("th", {}, "Field"), h("th", {}, "Type"), h("th", {}, "Options"), h("th", {}, "Value")),
        p.fields.map((f) => h("tr", {}, h("td", {}, f.name), h("td", {}, f.type), h("td", {}, f.options.join(" / ")), h("td", { class: written.has(f.name) ? "w" : "" }, f.value)))));
  }
  if (p.format !== "xlsx") return dr.append(h("div", { class: "excerpt" }, p.message));
  dr.append(h("p", { class: "small" }, `${p.filename} - green cells are written by this app (approved answers only); purple are the GC's formulas, untouched. Print area ${p.print_area || "-"}, ${p.orientation || ""}; ${p.validations.length} validations and ${p.merged.length} merged ranges preserved.`),
    p.skipped.length ? h("div", { class: "excerpt small" }, "Not written: " + p.skipped.join("; ")) : "", gridTable(p, new Set()));
}

// ------------------------------------------------------------------ proposal
async function tabProposal(el) {
  const p = await api("GET", `/api/projects/${pid()}/proposal`);
  el.append(h("div", { class: "row" }, h("button", { onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/proposal/draft`), "Proposal drafted from the approved estimate"); render(); } }, p ? "Regenerate draft" : "Draft proposal"),
    p && p.status === "draft" ? h("button", { onclick: async () => { await act(() => api("POST", `/api/proposals/${p.id}/approve`), "Approved"); render(); } }, "Approve proposal") : ""));
  if (!p) return el.append(h("div", { class: "panel" }, "Approve the estimate, then draft the proposal."));
  const c = p.content;
  el.append(h("div", { class: "panel" }, p.stale ? h("div", { class: "excerpt" }, h("b", {}, "STALE: "), p.stale_reason, " - regenerate before approval.") : "",
    h("div", {}, `v${p.version_no} `, statusBadge(p.status), ` · built from estimate v${c.estimate_version}`),
    h("h2", {}, c.company), h("div", {}, `To: ${c.gc} · Project: ${c.project} · Bid date: ${c.bid_date || ""}`), h("h2", {}, "BASE BID: " + money(c.base_price)),
    c.scope.map((s) => h("div", {}, h("h3", {}, s.title), h("ul", {}, s.items.map((i) => h("li", {}, i))))),
    c.breakouts.length ? [h("h3", {}, "Breakouts (included in base, not additive)"), h("ul", {}, c.breakouts.map((b) => h("li", {}, `${b.row_key}: ${b.text} - ${money(b.amount)}`)))] : "",
    c.alternates.length ? [h("h3", {}, "Alternates"), h("ul", {}, c.alternates.map((a) => h("li", {}, `${a.name}: ${a.description} - ADD ${money(a.price)}`)))] : "",
    h("h3", {}, "Exclusions"), h("ul", {}, c.exclusions.map((x) => h("li", {}, x))), h("h3", {}, "Clarifications"), h("ul", {}, c.clarifications.map((x) => h("li", {}, x))),
    h("h3", {}, "Addenda acknowledged"), h("ul", {}, c.addenda.map((a) => h("li", {}, `Addendum ${a.number} (${a.date || ""}) - ${a.filename}`)))));
}

// ------------------------------------------------------------------ issues
async function tabIssues(el) {
  const list = await api("GET", `/api/projects/${pid()}/issues`);
  const t = h("input", { placeholder: "New RFI / decision title", size: 40 }), cat = h("select", {}, h("option", {}, "rfi"), h("option", {}, "decision"));
  el.append(h("div", { class: "panel row" }, t, cat, h("button", { onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/issues`, { title: t.value, category: cat.value })); render(); } }, "Add")));
  el.append(h("div", { class: "panel scroll" }, h("table", {}, h("tr", {}, ["Severity", "Category", "Item", "Status", "Resolve"].map((x) => h("th", {}, x))),
    list.map((i) => {
      const res = h("input", { placeholder: i.severity === "blocking" ? "Authorized resolution: who, when, how" : "Resolution", size: 28 });
      return h("tr", { style: i.status === "open" ? "" : "opacity:.55" }, h("td", {}, sevBadge(i.severity)), h("td", {}, i.category, h("div", { class: "small muted" }, i.kind)),
        h("td", {}, h("b", {}, i.title), h("div", { class: "small pre" }, i.detail), i.suggestion ? h("div", { class: "small excerpt" }, "Suggested: " + i.suggestion) : "", refButtons(i.source_ref_ids),
          i.related_type === "page" ? h("button", { class: "link small", onclick: () => openPage(i.related_id) }, "open page") : ""),
        h("td", {}, statusBadge(i.status), i.resolution ? h("div", { class: "small muted" }, `${i.resolution_type || ""}: ${i.resolution}`) : ""),
        h("td", {}, i.status === "open" ? [res, h("button", { onclick: async () => { await act(() => api("POST", `/api/issues/${i.id}/resolve`, { resolution: res.value, resolution_type: i.severity === "blocking" ? "authorized_resolution" : "estimator_decision" }), "Resolved"); render(); } }, "Resolve"),
          i.category !== "rfi" ? h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/issues/${i.id}/rfi`), "Marked as RFI"); render(); } }, "→ RFI") : ""] : ""));
    }))));
}

// ------------------------------------------------------------------ package
async function tabPackage(el) {
  const checks = await api("GET", `/api/projects/${pid()}/reconcile`);
  const pk = await api("GET", `/api/projects/${pid()}/packages`);
  const ok = checks.every((c) => c.ok);
  const stmt = h("textarea", { placeholder: "Estimator sign-off statement (required for final)" });
  el.append(h("div", { class: "panel" }, h("h2", {}, "Reconciliation (estimate ↔ proposal ↔ GC form ↔ scope)"),
    h("table", {}, checks.map((c) => h("tr", {}, h("td", {}, c.ok ? badge("OK", "ok") : badge("FAIL", "bad")), h("td", {}, c.message))))),
    h("div", { class: "panel" }, h("h2", {}, "Export"),
      h("p", { class: "small muted" }, "Draft exports are always allowed and are visibly labelled DRAFT. A final package requires every check to pass and an estimator sign-off. Nothing is sent to the GC automatically: download and send it yourself."),
      h("button", { class: "secondary", onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/packages`, { final: false }), "Draft package generated"); render(); } }, "Generate DRAFT package"),
      h("div", { style: "margin-top:8px" }, stmt, h("button", { disabled: !ok, onclick: async () => { await act(() => api("POST", `/api/projects/${pid()}/packages`, { final: true, signoff_statement: stmt.value }), "Final package signed off"); render(); } }, "Sign off FINAL package"))),
    h("div", { class: "panel" }, h("h2", {}, "Packages"), pk.map((p) => h("div", { class: "panel" }, h("b", {}, p.status.toUpperCase()), ` ${new Date(p.created_at).toLocaleString()} `, p.signoff_statement ? h("div", { class: "small" }, "Sign-off: " + p.signoff_statement) : "",
      h("table", {}, p.files.map((f) => h("tr", {}, h("td", {}, f.audience === "client" ? badge("client-facing", "info") : badge("internal", "warn")), h("td", {}, f.kind),
        h("td", {}, h("button", { class: "link", onclick: () => download(`/api/exports/${f.id}/download`, f.filename) }, f.filename)))))))));
}

async function tabAudit(el) {
  const a = await api("GET", `/api/projects/${pid()}/audit`);
  el.append(h("div", { class: "panel scroll" }, h("table", {}, h("tr", {}, ["When", "Entity", "Action", "Reason", "Before → after"].map((x) => h("th", {}, x))),
    a.map((x) => h("tr", {}, h("td", { class: "small" }, new Date(x.at).toLocaleString()), h("td", {}, x.entity), h("td", {}, x.action), h("td", { class: "small" }, x.reason),
      h("td", { class: "small muted" }, x.before ? JSON.stringify(x.before).slice(0, 120) : "", x.after ? " → " + JSON.stringify(x.after).slice(0, 160) : ""))))));
}

// ------------------------------------------------------------------ settings
async function renderSettings() {
  const s = await api("GET", "/api/settings");
  const app = $("#app"); app.innerHTML = ""; S.project = null;
  const oh = h("input", { value: s.company.overhead_pct, size: 6 }), mg = h("input", { value: s.company.target_margin_pct, size: 6 });
  app.append(h("h1", {}, "Rates & settings - " + s.company.name), h("p", { class: "small muted" }, "Private to your company. Wages, burden, productivity and margin never appear in client-facing exports."),
    h("div", { class: "panel row" }, "Overhead %", oh, "Target margin (profit ÷ price)", mg, h("button", { onclick: async () => { await act(() => api("PATCH", "/api/settings/company", { overhead_pct: oh.value, target_margin_pct: mg.value }), "Saved"); } }, "Save")),
    h("div", { class: "panel scroll" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "Crews (who does the work and what an hour costs)"), h("button", { onclick: () => crewForm(null) }, "+ New crew")),
      h("table", {}, h("tr", {}, ["Code", "Crew", "People", "Base wage $/hr", "Burden", "Cost per person-hour", "Cost per crew-hour", ""].map((x) => h("th", {}, x))),
        s.crews.map((c) => h("tr", {}, h("td", {}, c.code), h("td", {}, c.name), h("td", {}, c.size), h("td", {}, money(c.base_wage)), h("td", {}, (c.burden_pct * 100).toFixed(1) + "%"),
          h("td", {}, h("b", {}, money(c.burdened_rate))), h("td", {}, money(c.burdened_rate * c.size)), h("td", {}, h("button", { class: "link", onclick: () => crewForm(c) }, "edit")))))),
    h("div", { class: "panel scroll" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "Production rates (how fast the work goes)"), h("button", { onclick: () => rateForm(null, s.crews) }, "+ New rate")),
      h("p", { class: "small muted" }, "Each rate says how much work is done in one hour: per PERSON (e.g. 10 SF per person-hour) or per whole CREW (e.g. 200 SF per crew-hour). Units: SF = square feet (areas), LF = linear feet (trim), EA = each (counted items), HR = hours (time-based work)."),
      h("table", {}, h("tr", {}, ["Trade", "Code", "Description", "Productivity", "Crew", "Example: 1,000 units", "Waste", "Material $/unit", "Addendum keywords", ""].map((x) => h("th", {}, x))),
        [...s.rates].sort((a, b) => (a.trade_code + a.assembly_code).localeCompare(b.trade_code + b.assembly_code)).map((r) => {
          const crew = s.crews.find((c) => c.code === r.crew_code);
          const ph = crew ? (r.basis === "crew_hour" ? (1000 / r.rate) * crew.size : 1000 / r.rate) : null;
          return h("tr", {}, h("td", { class: "small" }, r.trade_code === "finish_carpentry" ? "Finish carpentry" : r.trade_code === "siding_trim" ? "Siding & trim" : r.trade_code), h("td", {}, r.assembly_code), h("td", {}, r.description, r.notes ? h("div", { class: "small muted" }, r.notes) : ""),
            h("td", {}, h("b", {}, `${num(r.rate)} ${r.unit}`), ` per ${r.basis === "crew_hour" ? "crew-hour" : "person-hour"}`), h("td", {}, r.crew_code),
            h("td", { class: "small" }, ph != null ? `${num(ph, 1)} person-hrs = ${money(ph * crew.burdened_rate)}` : "crew missing"),
            h("td", {}, (r.waste_pct * 100).toFixed(1) + "%"), h("td", {}, money(r.material_unit_cost)), h("td", { class: "small" }, (r.material_keywords || []).join(", ")),
            h("td", {}, h("button", { class: "link", onclick: () => rateForm(r, s.crews) }, "edit")));
        }))),
    h("div", { class: "panel" }, h("h2", {}, "Equipment"), s.equipment.map((e) => h("div", {}, `${e.code} - ${e.description}: ${money(e.rate)}/${e.unit}`))));
  if (S.me.user.role === "admin") app.append(await usersPanel());
}

function formDrawer(title, fields, help, onSave) {
  const dr = $("#drawer"); dr.classList.remove("hidden"); dr.innerHTML = "";
  dr.append(h("div", { class: "row" }, h("h2", { class: "grow" }, title), h("button", { class: "secondary", onclick: () => dr.classList.add("hidden") }, "Close")),
    help ? h("div", { class: "excerpt small" }, help) : "",
    h("div", { class: "kv", style: "margin:10px 0" }, fields.flatMap(([label, el, hint]) => [h("b", {}, label), h("div", {}, el, hint ? h("div", { class: "small muted" }, hint) : "")])),
    h("button", { onclick: async () => { await act(onSave, "Saved"); dr.classList.add("hidden"); renderSettings(); } }, "Save"));
}

function crewForm(c) {
  const f = { code: h("input", { value: c ? c.code : "", disabled: !!c, placeholder: "e.g. SID" }), name: h("input", { value: c ? c.name : "", placeholder: "e.g. Siding installer" }),
    size: h("input", { type: "number", min: 1, value: c ? c.size : 1 }), wage: h("input", { value: c ? c.base_wage : "", placeholder: "e.g. 50.00" }),
    burden: h("input", { value: c ? (c.burden_pct * 100).toFixed(1) : "", placeholder: "e.g. 25" }) };
  const out = h("div", { class: "small" });
  const upd = () => { const r = Number(f.wage.value) * (1 + Number(f.burden.value) / 100); out.textContent = isFinite(r) && r ? `Cost per person-hour: ${money(r)} · per crew-hour (${f.size.value} people): ${money(r * Number(f.size.value))}` : ""; };
  Object.values(f).forEach((e) => e.addEventListener("input", upd)); upd();
  formDrawer(c ? `Edit crew ${c.code}` : "New crew", [["Code", f.code], ["Name", f.name], ["People in crew", f.size, "Used when a rate is per crew-hour"],
    ["Base wage $/hour", f.wage, "Per person, before taxes and benefits"], ["Burden %", f.burden, "Payroll taxes, insurance, benefits. 25 = 25%"], ["Result", out]],
    "Example: base $50/hr + 25% burden = $62.50 per person-hour.",
    () => { const body = { name: f.name.value, size: Number(f.size.value), base_wage: f.wage.value, burden_pct: Number(f.burden.value) / 100 };
      return c ? api("PATCH", `/api/settings/crews/${c.id}`, body) : api("POST", "/api/settings/crews", { ...body, code: f.code.value }); });
}

function rateForm(r, crews) {
  const opt = (v, label, cur) => h("option", { value: v, selected: v === cur }, label);
  const f = { trade: h("select", { disabled: !!r }, h("option", { value: "siding_trim", selected: r?.trade_code === "siding_trim" }, "Siding & exterior trim"), h("option", { value: "finish_carpentry", selected: r?.trade_code === "finish_carpentry" }, "Finish carpentry")),
    code: h("input", { value: r ? r.assembly_code : "", disabled: !!r, placeholder: "e.g. SID-LAP-HARDIE or FC-BASE-MDF" }), desc: h("input", { value: r ? r.description : "", placeholder: "e.g. fiber cement lap siding" }),
    unit: h("select", {}, opt("SF", "SF - square feet (wall areas)", r?.unit), opt("LF", "LF - linear feet (trim, corners)", r?.unit), opt("EA", "EA - each (counted items)", r?.unit), opt("HR", "HR - hours (time-based work)", r?.unit)),
    rate: h("input", { value: r ? Number(r.rate) : "", placeholder: "e.g. 10" }),
    basis: h("select", {}, opt("person_hour", "per PERSON per hour", r?.basis || "person_hour"), opt("crew_hour", "per CREW per hour (whole team)", r?.basis)),
    crew: h("select", {}, crews.map((c) => opt(c.code, `${c.code} - ${c.name} (${c.size} people, ${money(c.burdened_rate)}/person-hr)`, r?.crew_code))),
    waste: h("input", { value: r ? (r.waste_pct * 100).toFixed(1) : "0", placeholder: "e.g. 10" }), mat: h("input", { value: r ? r.material_unit_cost : "0" }),
    kw: h("input", { value: r ? (r.material_keywords || []).join(", ") : "", placeholder: "e.g. fiber cement, hardie" }), reason: h("input", { placeholder: "Why is this changing? (kept in the audit log)" }) };
  const out = h("div", { class: "small" });
  const upd = () => {
    const c = crews.find((x) => x.code === f.crew.value); const q = Number(f.rate.value);
    if (f.unit.value === "HR") { out.textContent = "Hours: the quantity entered IS the time. 8 HR = 8 person-hours."; return; }
    if (!c || !q) { out.textContent = ""; return; }
    const ph = f.basis.value === "crew_hour" ? (1000 / q) * c.size : 1000 / q;
    out.textContent = `1,000 ${f.unit.value} → ${num(ph, 1)} person-hours → ${money(ph * c.burdened_rate)} labor` + (f.basis.value === "crew_hour" ? ` (${num(1000 / q, 1)} crew-hours × ${c.size} people)` : "");
  };
  Object.values(f).forEach((e) => { e.addEventListener("input", upd); e.addEventListener("change", upd); }); upd();
  formDrawer(r ? `Edit rate ${r.assembly_code}` : "New production rate", [["Trade", f.trade], ["Code", f.code], ["Description", f.desc, "Shown on estimate lines and the proposal scope"],
    ["Unit", f.unit], ["Productivity", f.rate, "How many units are installed in one hour"], ["Basis", f.basis, "Per person-hour or per crew-hour"], ["Crew", f.crew],
    ["Check", out], ["Waste %", f.waste, "10 = 10% extra material to buy"], ["Material $/unit", f.mat, "Only charged in labor + materials projects"],
    ["Addendum keywords", f.kw, "Words that identify this material in specs, comma separated"], ["Reason", f.reason]],
    "After changing a rate, open each draft estimate and click 'Sync lines from takeoff'. Changed lines go back to 'proposed' and must be approved again. Approved and submitted estimates are never changed.",
    () => { const body = { description: f.desc.value, unit: f.unit.value, rate: f.unit.value === "HR" ? 1 : f.rate.value, basis: f.basis.value, crew_code: f.crew.value,
      waste_pct: Number(f.waste.value) / 100, material_unit_cost: f.mat.value, material_keywords: f.kw.value, reason: f.reason.value };
      return r ? api("PATCH", `/api/settings/rates/${r.id}`, body) : api("POST", "/api/settings/rates", { ...body, assembly_code: f.code.value, trade_code: f.trade.value }); });
}

async function usersPanel() {
  const users = await api("GET", "/api/users");
  const f = { email: h("input", { placeholder: "email" }), name: h("input", { placeholder: "name" }),
    role: h("select", {}, ["estimator", "viewer", "admin"].map((r) => h("option", {}, r))), pw: h("input", { type: "password", placeholder: "initial password (10+ chars)" }) };
  return h("div", { class: "panel scroll" }, h("h2", {}, "Users (company administrator)"),
    h("table", {}, h("tr", {}, ["Email", "Name", "Role", "Status", ""].map((x) => h("th", {}, x))),
      users.map((u) => {
        const role = h("select", { onchange: async () => { await act(() => api("PATCH", `/api/users/${u.id}`, { role: role.value }), "Role updated"); renderSettings(); } },
          ["admin", "estimator", "viewer"].map((r) => h("option", { selected: r === u.role }, r)));
        return h("tr", {}, h("td", {}, u.email), h("td", {}, u.name), h("td", {}, role), h("td", {}, u.active ? badge("active", "ok") : badge("deactivated", "bad")),
          h("td", {}, h("button", { class: "secondary", onclick: async () => { await act(() => api("PATCH", `/api/users/${u.id}`, { active: !u.active }), u.active ? "Deactivated and signed out" : "Reactivated"); renderSettings(); } }, u.active ? "Deactivate" : "Reactivate"),
            " ", h("button", { class: "link", onclick: async () => { const pw = ask("New password (10+ characters):"); if (!pw) return; await act(() => api("PATCH", `/api/users/${u.id}`, { password: pw }), "Password reset; user signed out"); } }, "reset password")));
      })),
    h("h3", {}, "Add user"), h("div", { class: "row" }, Object.values(f),
      h("button", { onclick: async () => { await act(() => api("POST", "/api/users", { email: f.email.value, name: f.name.value, role: f.role.value, password: f.pw.value }), "User created"); renderSettings(); } }, "Create")));
}

render();
