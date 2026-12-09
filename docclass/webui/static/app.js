/* DocClass dashboard.
 *
 * SECURITY: every string that comes from a document or a model (file names,
 * reasoning, evidence, metadata) is untrusted. It is only ever inserted with
 * textContent / text nodes, never as HTML.
 */
"use strict";

(() => {
  const TOKEN = document.querySelector('meta[name="docclass-token"]').content;
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ------------------------------------------------------------------ state
  const state = {
    status: null,
    runs: [],
    runName: null,
    report: null,
    filters: { q: "", level: "", review: "" },
    job: null,
    pollTimer: null,
    lastFocus: null,
  };

  // ------------------------------------------------------------------ icons
  // Static path data only (no document content ever reaches these).
  const ICONS = {
    grid: ["M4 4h7v7H4z", "M13 4h7v7h-7z", "M4 13h7v7H4z", "M13 13h7v7h-7z"],
    scan: ["M4 8V5a1 1 0 0 1 1-1h3", "M16 4h3a1 1 0 0 1 1 1v3", "M20 16v3a1 1 0 0 1-1 1h-3", "M8 20H5a1 1 0 0 1-1-1v-3", "M7 12h10"],
    list: ["M8 6h12", "M8 12h12", "M8 18h12", "M4 6h.01", "M4 12h.01", "M4 18h.01"],
    cpu: ["M7 7h10v10H7z", "M10 3v4", "M14 3v4", "M10 17v4", "M14 17v4", "M3 10h4", "M3 14h4", "M17 10h4", "M17 14h4"],
    moon: ["M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5Z"],
    sun: ["M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8Z", "M12 2v2", "M12 20v2", "M4.9 4.9l1.4 1.4", "M17.7 17.7l1.4 1.4", "M2 12h2", "M20 12h2", "M4.9 19.1l1.4-1.4", "M17.7 6.3l1.4-1.4"],
    plus: ["M12 5v14", "M5 12h14"],
    folder: ["M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"],
    play: ["M8 5.5v13l10-6.5Z"],
    file: ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z", "M14 3v5h5"],
    search: ["M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14Z", "M20 20l-3.5-3.5"],
    refresh: ["M20 11a8 8 0 0 0-14.3-4.9L4 8", "M4 4v4h4", "M4 13a8 8 0 0 0 14.3 4.9L20 16", "M20 20v-4h-4"],
    x: ["M6 6l12 12", "M18 6L6 18"],
    alert: ["M12 3 2.5 20h19Z", "M12 10v4", "M12 17h.01"],
    octagon: ["M8.2 3h7.6L21 8.2v7.6L15.8 21H8.2L3 15.8V8.2Z", "M12 8v5", "M12 16h.01"],
    check: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18Z", "M8.5 12.3l2.3 2.3 4.7-4.9"],
    cross: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18Z", "M9 9l6 6", "M15 9l-6 6"],
    info: ["M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18Z", "M12 11v5", "M12 8h.01"],
    shield: ["M12 2.5 4.5 5.4v6.1c0 4.6 3.1 8.6 7.5 10 4.4-1.4 7.5-5.4 7.5-10V5.4Z"],
    lock: ["M6 11h12v9H6z", "M8.5 11V8a3.5 3.5 0 0 1 7 0v3"],
    gauge: ["M4 15a8 8 0 1 1 16 0", "M12 15l4-5"],
    files: ["M9 3h6l4 4v10a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z", "M5 7v12a2 2 0 0 0 2 2h8"],
    bolt: ["M13 2 4 14h7l-1 8 9-12h-7Z"],
    chevron: ["M9 6l6 6-6 6"],
    mail: ["M4 6h16v12H4z", "M4 7l8 6 8-6"],
    link: ["M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1", "M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"],
  };

  function icon(name, size = 16) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    for (const d of ICONS[name] || []) {
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", d);
      svg.appendChild(p);
    }
    return svg;
  }

  function hydrateIcons(root = document) {
    for (const node of $$("[data-icon]", root)) {
      if (node.firstChild) continue;
      node.appendChild(icon(node.dataset.icon, node.classList.contains("nav-icon") ? 18 : 16));
    }
  }

  // ------------------------------------------------------------ DOM helper
  const RTL_TEXT = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/;
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") {
        node.textContent = String(v);
        // Arabic (or other right-to-left) document text: let the browser pick the direction.
        if (RTL_TEXT.test(node.textContent) && !("dir" in attrs)) node.dir = "auto";
      }
      else if (k === "style") applyStyle(node, v);
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (k === "dataset") Object.assign(node.dataset, v);
      else node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }
  // The Content-Security-Policy forbids style="" attributes, so declarations are
  // applied through the CSSOM (allowed) instead. Inputs here are our own literals.
  function applyStyle(node, css) {
    for (const decl of String(css).split(";")) {
      const i = decl.indexOf(":");
      if (i > 0) node.style.setProperty(decl.slice(0, i).trim(), decl.slice(i + 1).trim());
    }
  }
  const clear = (node) => { while (node.firstChild) node.removeChild(node.firstChild); return node; };

  // ------------------------------------------------------------------ API
  async function api(path, { method = "GET", body } = {}) {
    const res = await fetch(path, {
      method,
      headers: { "X-DocClass-Token": TOKEN, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
    let data = null;
    try { data = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
    return data;
  }

  // ------------------------------------------------------------- storage
  const store = {
    get(key) { try { return window.localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { window.localStorage.setItem(key, value); } catch { /* unavailable */ } },
  };

  // ---------------------------------------------------------- formatting
  const LEVEL_KEY = (name) => (name || "").toLowerCase();
  const titleCase = (s) => (s || "").charAt(0) + (s || "").slice(1).toLowerCase();
  const fmtDate = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  };
  const baseName = (p) => (p || "").split(/[\\/]/).filter(Boolean).pop() || p || "";
  const pct = (n, total) => (total ? Math.round((n / total) * 100) : 0);
  const fmtInt = (n) => (typeof n === "number" ? n.toLocaleString() : "—");

  const REVIEW = {
    required: { label: "Required", icon: "octagon" },
    recommended: { label: "Recommended", icon: "alert" },
    none: { label: "Not needed", icon: "check" },
  };
  const PROCESSING = {
    classified: "Classified",
    classified_with_errors: "Classified, with errors",
    not_classified: "Not classified",
    unsupported: "Unsupported format",
  };
  const FACTORS = {
    model_self_estimate: "Model's own estimate",
    strong_rule_agrees: "Rule detector agrees",
    verified_evidence: "Evidence verified in the text",
    no_verified_evidence: "No evidence could be verified",
    unverified_evidence: "Evidence not found in the text",
    rule_floor_conflict: "Model was below a rule minimum",
    moderate_rule_conflict: "Model was below a moderate finding",
    disputed_strong_finding: "Model disputes a rule finding",
    uncorroborated_criteria: "Cited criterion not backed by detectors",
    extraction_partial: "Only part of the file could be read",
    content_truncated: "Model saw only part of the content",
    sensitivity_uncertain: "Model is unsure of the level",
    conflicting_indicators: "Credible signs of another level",
    dismissed_indicators: "Hints considered and rejected",
    prompt_injection: "Text tries to instruct the classifier",
    unknown_policy_criteria: "Model cited unknown criteria",
    output_repaired: "Model needed a retry",
    checklist_disagreement: "Label contradicts its checklist answers",
    reviewer_disagreement: "Reviewer agent reached a different level",
    deterministic_only: "Rules only (no model decision)",
    no_decision: "No decision possible",
    content_unavailable: "Content could not be read",
  };

  // Long review reasons -> short phrases for lists. Ordered by importance:
  // the first rule that matches any reason is the headline.
  const REASON_RULES = [
    [/^The two agents disagreed: first agent (\w+), reviewer (\w+)\. Raised/, (m) => `Reviewer raised it from ${titleCase(m[1])}`],
    [/^The two agents disagreed: first agent (\w+), reviewer (\w+)\. The (?:higher|level was not)/, (m) => `Reviewer suggested ${titleCase(m[2])}`],
    [/^Reviewer agent could not review/, () => "Reviewer couldn't check it"],
    [/^Content unavailable: (.+?)\./, (m) => `Couldn't be read: ${m[1].charAt(0).toLowerCase()}${m[1].slice(1)}`],
    [/instruct the classifier/, () => "Contains instructions aimed at the classifier"],
    [/^Model classification unavailable/, () => "Model unavailable, rules only"],
    [/raised to/, () => "Raised to a rule's minimum level"],
    [/false positives/, () => "Model disputes a rule finding"],
    [/^Finding\(s\) .* suggest/, () => "A rule suggests a higher level"],
    [/^Conflicting indicators/, () => "Signs of another level"],
    [/sensitivity level is uncertain/, () => "Level is uncertain"],
    [/No cited evidence could be verified/, () => "Evidence couldn't be verified"],
    [/only partially extracted/, () => "Only part of the file was readable"],
    [/truncated for analysis/, () => "Only part of the text was analysed"],
    [/^Low confidence \((\d+)/, (m) => `Low confidence (${m[1]})`],
    [/^Moderate confidence \((\d+)/, (m) => `Moderate confidence (${m[1]})`],
  ];
  // Headline review reason, e.g. "Low confidence (33)" or "Couldn't be read: unsupported file format".
  function shortReason(d) {
    const reasons = (d.review && d.review.reasons) || [];
    for (const [re, fmt] of REASON_RULES) {
      for (const r of reasons) { const m = r.match(re); if (m) return fmt(m); }
    }
    return reasons[0] || "";
  }
  const isUndetermined = (d) => state.status && d.classification === state.status.policy.undetermined_label;
  function nextStep(d) {
    if (isUndetermined(d)) return "The agent couldn't read this file, so it wasn't classified. Treat it as sensitive until a person checks it.";
    if (d.review.level === "required") return "A person should confirm this level before anyone relies on it.";
    if (d.review.level === "recommended") return "Probably right, but worth a quick check.";
    return "Confident result. No review needed.";
  }

  function levelOrder() {
    const s = state.status;
    if (!s) return ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED", "CLASSIFIED", "UNDETERMINED"];
    return [...s.policy.levels.map((l) => l.name), s.policy.undetermined_label];
  }

  // Sort key: most sensitive first; unreadable (undetermined) documents last.
  function levelRank(name) {
    const levels = state.status ? state.status.policy.levels.map((l) => l.name) : ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED", "CLASSIFIED"];
    return levels.indexOf(name);
  }

  function levelBadge(name) {
    return el("span", { class: "level" },
      el("span", { class: "level-dot", style: `background: var(--lvl-${LEVEL_KEY(name)}, var(--lvl-undetermined))` }),
      titleCase(name));
  }

  function reviewBadge(level) {
    const r = REVIEW[level] || REVIEW.none;
    const node = el("span", { class: `status status-${level}` });
    const ic = el("span", { class: "status-icon" }); ic.appendChild(icon(r.icon, 15));
    node.append(ic, r.label);
    return node;
  }

  function providerTag(p) {
    if (p.mock) return el("span", { class: "tag tag-test", text: "Test mode" });
    if (p.external) return el("span", { class: "tag tag-external", text: "External" });
    return el("span", { class: "tag tag-local", text: "Local" });
  }

  // Tag for a finished run (from its report): test mode, external or local.
  function runTag(run) {
    const p = state.status && state.status.providers.find((x) => x.name === run.provider);
    if (run.provider === "mock" || (p && p.mock) || /^mock/.test(run.model_id || "")) return el("span", { class: "tag tag-test", text: "Test mode" });
    if (run.external_processing) return el("span", { class: "tag tag-external", text: "External" });
    return el("span", { class: "tag tag-local", text: "Local" });
  }

  function confMeter(value) {
    const fill = el("span", { class: "conf-fill", style: `width: ${Math.max(0, Math.min(100, value))}%` });
    return el("span", { class: "conf" }, el("span", { class: "conf-track", "aria-hidden": "true" }, fill), el("span", { class: "conf-value", text: value }));
  }

  // ------------------------------------------------------------- feedback
  let toastTimer = null;
  function toast(message) {
    const t = $("#toast");
    t.textContent = message;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3800);
  }

  function showBanner(message) {
    const b = $("#banner");
    clear(b);
    if (!message) { b.hidden = true; return; }
    const ic = el("span"); ic.appendChild(icon("alert"));
    b.append(ic, el("span", { text: message }));
    b.hidden = false;
  }

  // --------------------------------------------------------------- theme
  // Light by default (design system: avoid dark by default); dark is opt-in and remembered.
  function applyTheme(theme) {
    const effective = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = effective;
    const btn = $("#theme-toggle");
    const iconHolder = btn.querySelector("[data-icon]");
    clear(iconHolder).appendChild(icon(effective === "dark" ? "sun" : "moon"));
    $("#theme-label").textContent = effective === "dark" ? "Light mode" : "Dark mode";
    return effective;
  }
  function initTheme() {
    let current = applyTheme(store.get("docclass-theme") || "light");
    $("#theme-toggle").addEventListener("click", () => {
      const next = current === "dark" ? "light" : "dark";
      store.set("docclass-theme", next);
      current = applyTheme(next);
    });
  }

  // -------------------------------------------------------------- router
  const VIEWS = {
    overview: { title: "Overview", subtitle: "Sensitivity of the documents you have scanned" },
    scan: { title: "New scan", subtitle: "Classify every supported document in a folder" },
    email: { title: "Email", subtitle: "Classify every attachment that arrives in Gmail" },
    results: { title: "Results", subtitle: "Every document, its level, and why" },
    providers: { title: "Models & policy", subtitle: "Where classification happens and the rules it follows" },
  };

  function route() {
    const [, view = "overview", arg, arg2] = (location.hash || "#/overview").split("/");
    const name = VIEWS[view] ? view : "overview";
    for (const s of $$(".view")) s.hidden = s.dataset.view !== name;
    for (const a of $$(".nav-item")) {
      const active = a.dataset.view === name;
      a.classList.toggle("active", active);
      if (active) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    }
    $("#page-title").textContent = VIEWS[name].title;
    $("#page-subtitle").textContent = VIEWS[name].subtitle;
    $("#topbar-scan").hidden = name === "scan";
    if (name === "results") showResults(arg ? decodeURIComponent(arg) : null, arg2 ? decodeURIComponent(arg2) : null);
    if (name === "overview") renderOverview();
    if (name === "providers") renderProviders();
    if (name === "email") showEmail(); else stopEmailPolling();
  }

  // --------------------------------------------------------------- status
  async function loadStatus() {
    state.status = await api("/api/status");
    const s = state.status;
    $("#policy-mini-name").textContent = `${s.policy.name} · v${s.policy.version}`;
    const def = s.providers.find((p) => p.name === s.default_provider);
    const chip = clear($("#model-chip"));
    chip.append("Default model ", el("strong", { text: def ? def.name : s.default_provider }));
    if (def) chip.append(providerTag(def));
    if (def && def.external && s.allow_external_processing) {
      showBanner("External processing is switched on in your settings. Scans with the default model send document content (with secrets replaced) to an outside service.");
    } else {
      showBanner(null);
    }
    renderProviderOptions();
    if (s.job && ["starting", "checking", "running"].includes(s.job.state)) {
      state.job = s.job;
      renderJob();
      startPolling();
    }
  }

  async function loadRuns() {
    const data = await api("/api/runs");
    state.runs = data.runs;
    return state.runs;
  }

  // ------------------------------------------------------------- overview
  async function renderOverview() {
    const tiles = clear($("#overview-tiles"));
    const runsBody = clear($("#runs-table tbody"));
    const mix = clear($("#overview-mix"));
    const attention = clear($("#overview-attention"));
    if (!state.runs.length) {
      tiles.append(tile("files", "Documents scanned", "0", "No scans yet"));
      tiles.append(tile("octagon", "Need review", "0", ""));
      tiles.append(tile("lock", "Restricted", "0", ""));
      tiles.append(tile("gauge", "Average confidence", "—", ""));
      mix.append(emptyState("No scans yet", "Run your first scan to see how sensitive your documents are.", true));
      attention.append(el("li", { class: "muted small", style: "cursor: default" }, "Nothing to review yet."));
      runsBody.append(el("tr", {}, el("td", { colspan: "6", class: "muted", text: "No reports in the output folder yet." })));
      $("#overview-open-run").hidden = true;
      return;
    }
    const latest = state.runs[0];
    $("#overview-open-run").hidden = false;
    $("#overview-open-run").setAttribute("href", `#/results/${encodeURIComponent(latest.name)}`);
    $("#overview-mix-sub").textContent = `Latest scan · ${baseName(latest.input_folder)} · ${fmtDate(latest.completed_at)}`;

    for (const run of state.runs.slice(0, 8)) {
      const sm = run.summary || {};
      const tr = el("tr", {},
        el("td", { class: "nowrap", text: fmtDate(run.completed_at) }),
        el("td", {}, el("div", { class: "doc-name", title: run.input_folder || "" }, el("strong", { text: baseName(run.input_folder) }))),
        el("td", {}, el("div", { class: "model-cell" }, el("span", { class: "level", text: run.model_id || run.provider || "" }), runTag(run))),
        el("td", { class: "num", text: fmtInt(sm.total_documents) }),
        el("td", { class: "num", text: fmtInt(sm.review_required) }),
        el("td", { class: "num" }, el("a", { class: "link-btn", href: `#/results/${encodeURIComponent(run.name)}`, text: "Open" })),
      );
      runsBody.append(tr);
    }

    let report;
    try { report = await getReport(latest.name); } catch (err) { mix.append(el("p", { class: "muted", text: err.message })); return; }
    renderTiles(tiles, report);
    renderMix(mix, report);
    const flagged = report.documents
      .filter((d) => d.review.required)
      .sort((a, b) => (levelRank(b.classification) - levelRank(a.classification)) || a.confidence - b.confidence)
      .slice(0, 6);
    if (!flagged.length) attention.append(el("li", { class: "muted small", style: "cursor: default" }, "Nothing needs review in the latest scan."));
    for (const d of flagged) {
      const li = el("li", { tabindex: "0", role: "button", "aria-label": `Open ${d.filename}` },
        el("span", { class: "att-name", text: d.filename }),
        levelBadge(d.classification),
        el("span", { class: "att-reason", text: isUndetermined(d) || /confidence/i.test(shortReason(d)) ? shortReason(d) : `${shortReason(d)} · confidence ${d.confidence}` }));
      const open = () => { location.hash = `#/results/${encodeURIComponent(latest.name)}`; setTimeout(() => openDrawer(d), 60); };
      li.addEventListener("click", open);
      li.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      attention.append(li);
    }
  }

  function tile(iconName, label, value, note) {
    const ic = el("span", { class: "tile-icon" }); ic.appendChild(icon(iconName, 15));
    return el("div", { class: "tile glass" },
      el("span", { class: "tile-label" }, ic, label),
      el("span", { class: "tile-value", text: value }),
      el("span", { class: "tile-note", text: note || "" }));
  }

  function renderTiles(container, report) {
    clear(container);
    const docs = report.documents;
    const s = report.summary;
    const classified = docs.filter((d) => d.classification !== state.status.policy.undetermined_label);
    const avg = classified.length ? Math.round(classified.reduce((a, d) => a + d.confidence, 0) / classified.length) : null;
    // "Most sensitive" tile follows the policy: the top two levels, whatever they are called.
    const names = state.status.policy.levels.map((l) => l.name);
    const top = names[names.length - 1], second = names[names.length - 2];
    const count = (n) => (n && s.by_classification[n]) || 0;
    container.append(
      tile("files", "Documents scanned", fmtInt(s.total_documents), `${fmtInt(classified.length)} classified · ${fmtInt(s.total_documents - classified.length)} unreadable`),
      tile("octagon", "Need review", fmtInt(s.review_required), `${fmtInt(s.review_recommended)} more recommended`),
      tile("lock", titleCase(top), fmtInt(count(top)), second ? `${fmtInt(count(second))} ${second.toLowerCase()}` : ""),
      tile("gauge", "Average confidence", avg === null ? "—" : String(avg), "Across classified documents"),
    );
  }

  function emptyState(title, text, withCta) {
    const ic = el("span", { class: "empty-icon" }); ic.appendChild(icon("shield", 24));
    return el("div", { class: "empty" }, ic, el("h2", { text: title }), el("p", { class: "muted", text }),
      withCta ? el("a", { class: "btn btn-primary", href: "#/scan" }, el("span", {}, icon("plus")), el("span", { text: "New scan" })) : null);
  }

  // --------------------------------------------------- segmented bar chart
  function renderMix(container, report) {
    clear(container);
    const counts = report.summary.by_classification;
    const total = report.summary.total_documents;
    if (!total) { container.append(el("p", { class: "mix-empty", text: "This scan found no documents." })); return; }
    const order = levelOrder();
    const bar = el("div", { class: "segbar", role: "img", "aria-label": order.map((l) => `${titleCase(l)} ${counts[l] || 0} of ${total}`).join(", ") });
    const legend = el("div", { class: "legend" });
    for (const level of order) {
      const n = counts[level] || 0;
      if (!n) continue;
      const share = pct(n, total);
      const key = LEVEL_KEY(level);
      const seg = el("div", {
        class: "seg", tabindex: "0",
        style: `flex: ${n} 1 0; background: var(--lvl-${key}); color: var(--lvl-${key}-ink)`,
        "aria-label": `${titleCase(level)}: ${n} of ${total} documents (${share}%)`,
      });
      if (share >= 9) seg.textContent = `${share}%`;
      const tip = () => [titleCase(level), `${n} document${n === 1 ? "" : "s"} · ${share}%`];
      seg.addEventListener("mouseenter", (e) => showTip(e.currentTarget, tip()));
      seg.addEventListener("focus", (e) => showTip(e.currentTarget, tip()));
      seg.addEventListener("mouseleave", hideTip);
      seg.addEventListener("blur", hideTip);
      bar.append(seg);
      legend.append(el("span", { class: "legend-item" },
        el("span", { class: "level-dot", style: `background: var(--lvl-${key})` }),
        titleCase(level)));
    }
    // Table view of the same numbers (accessible fallback for the chart).
    const reviewByLevel = {};
    for (const d of report.documents || []) if (d.review.required) reviewByLevel[d.classification] = (reviewByLevel[d.classification] || 0) + 1;
    const tbody = el("tbody");
    const undetermined = order[order.length - 1];
    for (const level of [...order.slice(0, -1).reverse(), undetermined]) {
      const n = counts[level] || 0;
      if (!n) continue;
      tbody.append(el("tr", {},
        el("td", {}, levelBadge(level)),
        el("td", { class: "num", text: n }),
        el("td", { class: "num", text: `${pct(n, total)}%` }),
        el("td", { class: "num", text: reviewByLevel[level] || 0 })));
    }
    const table = el("table", { class: "table mix-table" },
      el("caption", { class: "sr-only", text: "Documents per classification level" }),
      el("thead", {}, el("tr", {}, el("th", { text: "Level" }), el("th", { class: "num", text: "Documents" }), el("th", { class: "num", text: "Share" }), el("th", { class: "num", text: "Need review" }))),
      tbody);
    container.append(bar, legend, el("div", { class: "table-wrap mix-table-wrap" }, table));
  }

  function showTip(target, [title, line]) {
    const t = $("#tooltip");
    clear(t).append(el("strong", { text: title }), el("span", { class: "muted", text: line }));
    t.hidden = false;
    const r = target.getBoundingClientRect();
    const w = t.offsetWidth;
    const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left + r.width / 2 - w / 2));
    t.style.left = `${left}px`;
    t.style.top = `${Math.max(8, r.top - t.offsetHeight - 8)}px`;
  }
  const hideTip = () => { $("#tooltip").hidden = true; };

  // ---------------------------------------------------------------- scan
  function renderProviderOptions() {
    const s = state.status;
    const box = clear($("#provider-options"));
    const chosen = store.get("docclass-provider");
    const selected = s.providers.some((p) => p.name === chosen) ? chosen : s.default_provider;
    for (const p of s.providers) {
      const input = el("input", { type: "radio", name: "provider", value: p.name, checked: p.name === selected, disabled: !!p.error });
      input.addEventListener("change", () => { store.set("docclass-provider", p.name); updateProviderNotice(); });
      box.append(el("label", { class: "provider-option" }, input,
        el("span", { class: "po-top" }, el("strong", { text: p.name }), providerTag(p)),
        el("span", { class: "po-model", text: p.error || p.model_id || "" })));
    }
    $("#recursive-input").checked = !!s.recursive_default;
    const rv = s.reviewer || {};
    $("#review-row").hidden = !rv.provider;
    $("#review-input").checked = !!rv.enabled_default;
    updateProviderNotice();
  }

  function selectedProvider() {
    const checked = $('input[name="provider"]:checked');
    return checked ? state.status.providers.find((p) => p.name === checked.value) : null;
  }

  function updateProviderNotice() {
    const p = selectedProvider();
    const notice = clear($("#provider-notice"));
    const consentRow = $("#consent-row");
    consentRow.hidden = true;
    $("#consent-input").checked = false;
    if (!p) { notice.hidden = true; return; }
    let kind = "info", iconName = "info", text;
    if (p.mock) {
      kind = "warn"; iconName = "alert";
      text = "Test mode: canned answers built from the rule findings, not a real model. Use it to try the workflow, not to classify real documents.";
    } else if (p.external) {
      kind = "warn"; iconName = "alert";
      if (state.status.allow_external_processing) {
        text = `${p.name} sends this folder's document content to an outside service (${p.model_id}). External processing is switched on in your settings. Secret values are replaced with placeholders before anything is sent.`;
      } else {
        text = `${p.name} sends document content to an outside service (${p.model_id}). External processing is off in your settings, so you must allow it for this scan.`;
        consentRow.hidden = false;
        $("#consent-provider").textContent = p.name;
      }
    } else {
      text = `${p.name} runs on this computer (${p.model_id}). No document content leaves it.`;
    }
    const ic = el("span", { class: "notice-icon" }); ic.appendChild(icon(iconName));
    notice.className = `notice ${kind}`;
    notice.append(ic, el("span", { text }));
    notice.hidden = false;
  }

  async function browseFolder() {
    const btn = $("#browse-btn");
    btn.disabled = true;
    toast("A folder picker has opened. It may be behind your browser window.");
    try {
      const data = await api("/api/pick-folder", { method: "POST" });
      if (data.folder) { $("#folder-input").value = data.folder; store.set("docclass-folder", data.folder); }
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
    }
  }

  async function startScan(e) {
    e.preventDefault();
    const errBox = $("#scan-error");
    errBox.hidden = true;
    const folder = $("#folder-input").value.trim();
    const p = selectedProvider();
    if (!folder) return formError("Enter or browse to the folder you want to classify.");
    if (!p) return formError("Choose a model.");
    if (!$("#consent-row").hidden && !$("#consent-input").checked) return formError("Tick the box to allow sending content to this provider, or choose a local model.");
    store.set("docclass-folder", folder);
    const btn = $("#start-btn");
    btn.disabled = true;
    try {
      state.job = await api("/api/scan", {
        method: "POST",
        body: { folder, provider: p.name, recursive: $("#recursive-input").checked, allow_external: $("#consent-input").checked, review: $("#review-input").checked },
      });
      renderJob();
      startPolling();
    } catch (err) {
      formError(err.message);
      btn.disabled = false;
    }
  }

  function formError(message) {
    const box = $("#scan-error");
    box.textContent = message;
    box.hidden = false;
  }

  function startPolling() {
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(pollJob, 1000);
  }

  async function pollJob() {
    try {
      const data = await api("/api/job");
      state.job = data.job;
      renderJob();
      if (!state.job || ["done", "failed"].includes(state.job.state)) {
        clearInterval(state.pollTimer);
        $("#start-btn").disabled = false;
        if (state.job && state.job.state === "done") {
          await loadRuns();
          toast(`Scan complete: ${state.job.done} document${state.job.done === 1 ? "" : "s"} processed.`);
        }
      }
    } catch (err) {
      clearInterval(state.pollTimer);
      $("#start-btn").disabled = false;
      toast(err.message);
    }
  }

  const STATE_LABEL = { starting: "Starting", checking: "Connecting", running: "Running", done: "Complete", failed: "Failed" };

  function renderJob() {
    const job = state.job;
    if (!job) return;
    const running = ["starting", "checking", "running"].includes(job.state);
    $("#start-btn").disabled = running;
    const pill = clear($("#progress-state"));
    pill.className = `state-pill ${job.state}`;
    pill.append(el("span", { class: "dot" }), STATE_LABEL[job.state] || job.state);
    pill.hidden = false;
    $("#progress-sub").textContent = `${baseName(job.folder)} · ${job.provider} (${job.model_id})${job.mock ? " · test mode" : ""}`;
    const fill = $("#progress-fill");
    const reviewing = job.phase === "review" && running;
    if (reviewing && job.review_total) {
      fill.classList.remove("indeterminate");
      fill.style.width = `${pct(job.review_done, job.review_total)}%`;
    } else if (reviewing) {
      fill.classList.add("indeterminate");
      fill.style.width = "";
    } else if (job.total) {
      fill.classList.remove("indeterminate");
      fill.style.width = `${pct(job.done, job.total)}%`;
    } else if (running) {
      fill.classList.add("indeterminate");
      fill.style.width = "";
    } else {
      fill.classList.remove("indeterminate");
      fill.style.width = job.state === "done" ? "100%" : "0";
    }
    $("#progress-count").textContent = reviewing ? job.message : (job.total ? `${job.done} of ${job.total} · ${job.message}` : job.message);

    const feed = clear($("#progress-feed"));
    for (const r of [...job.records].reverse()) {
      feed.append(el("li", {}, el("span", { class: "feed-name", title: r.relative_path, text: r.relative_path }), levelBadge(r.classification), reviewBadge(r.review_level)));
    }
    const view = $("#progress-view");
    view.hidden = !(job.state === "done" && job.run_name);
    if (job.run_name) view.setAttribute("href", `#/results/${encodeURIComponent(job.run_name)}`);
  }

  // -------------------------------------------------------------- results
  const reportCache = new Map();
  async function getReport(name) {
    if (!reportCache.has(name)) reportCache.set(name, await api(`/api/runs/${encodeURIComponent(name)}`));
    return reportCache.get(name);
  }

  async function showResults(name, docId = null) {
    if (!state.runs.length) await loadRuns();
    const select = clear($("#run-select"));
    const tbody = clear($("#docs-table tbody"));
    if (!state.runs.length) {
      select.append(el("option", { text: "No scans yet" }));
      clear($("#results-tiles"));
      clear($("#results-mix")).append(emptyState("No results yet", "Scan a folder to see its documents here.", true));
      clear($("#run-meta"));
      return;
    }
    const target = name && state.runs.some((r) => r.name === name) ? name : state.runs[0].name;
    for (const run of state.runs) {
      select.append(el("option", { value: run.name, selected: run.name === target, text: `${fmtDate(run.completed_at)} · ${baseName(run.input_folder)} · ${run.model_id || run.provider}` }));
    }
    state.runName = target;
    try {
      state.report = await getReport(target);
    } catch (err) {
      tbody.append(el("tr", {}, el("td", { colspan: "6", class: "muted", text: err.message })));
      return;
    }
    const r = state.report;
    const meta = clear($("#run-meta"));
    meta.append(
      el("span", { class: "chip" }, el("span", {}, icon("folder", 14)), el("span", { class: "mono", text: r.input_folder })),
      el("span", { class: "chip" }, el("strong", { text: r.model_id || r.provider }), runTag(r)),
      el("span", { class: "chip", text: `Policy v${r.policy.version}` }),
      el("span", { class: "chip", text: r.recursive ? "With subfolders" : "Top folder only" }),
    );
    renderTiles($("#results-tiles"), r);
    renderMix($("#results-mix"), r);
    renderLevelFilter();
    renderDocs();
    if (docId) {   // deep link from the Email page: open that attachment's details
      const doc = r.documents.find((d) => d.document_id === docId);
      if (doc) openDrawer(doc);
    }
  }

  function renderLevelFilter() {
    const box = clear($("#level-filter"));
    const counts = state.report.summary.by_classification;
    const mk = (value, label, count) => {
      const chip = el("button", { type: "button", class: "filter-chip", "aria-pressed": String(state.filters.level === value) });
      if (value) chip.append(el("span", { class: "level-dot", style: `background: var(--lvl-${LEVEL_KEY(value)})` }));
      chip.append(label, el("span", { class: "count", text: count }));
      chip.addEventListener("click", () => { state.filters.level = value; renderLevelFilter(); renderDocs(); });
      return chip;
    };
    box.append(mk("", "All", state.report.summary.total_documents));
    for (const level of levelOrder()) if (counts[level]) box.append(mk(level, titleCase(level), counts[level]));
  }

  function renderDocs() {
    const tbody = clear($("#docs-table tbody"));
    const { q, level, review } = state.filters;
    const docs = state.report.documents
      .filter((d) => (!level || d.classification === level) && (!review || d.review.level === review) && (!q || d.relative_path.toLowerCase().includes(q.toLowerCase())))
      .sort((a, b) => levelRank(b.classification) - levelRank(a.classification) || a.relative_path.localeCompare(b.relative_path));
    $("#docs-empty").hidden = docs.length > 0;
    const total = state.report.documents.length;
    $("#docs-sub").textContent = docs.length === total
      ? `${fmtInt(total)} documents · select one to see why it got its level`
      : `Showing ${fmtInt(docs.length)} of ${fmtInt(total)} · select one to see why it got its level`;
    for (const d of docs) {
      const unread = isUndetermined(d);
      // One short line under the name: what the document is (or that it couldn't be read).
      const fromMail = d.source && d.source.type === "email" ? `Email from ${d.source.from || "unknown sender"}` : "";
      const sub = unread ? "Not classified" : [d.document_type, fromMail].filter(Boolean).join(" · ");
      const name = el("div", { class: "doc-name" }, el("strong", { text: d.filename, title: d.relative_path }), sub ? el("span", { text: sub }) : null);
      const why = d.review.level === "none" ? "" : shortReason(d);
      const review = el("div", { class: "review-cell" }, reviewBadge(d.review.level), why ? el("span", { class: "review-why", text: why }) : null);
      const tr = el("tr", { tabindex: "0", "aria-label": `${d.filename}, ${titleCase(d.classification)}, confidence ${unread ? "none" : d.confidence}, review ${REVIEW[d.review.level].label.toLowerCase()}${why ? ": " + why : ""}. Open details.` },
        el("td", {}, name),
        el("td", {}, levelBadge(d.classification)),
        el("td", { class: "num col-conf" }, unread ? el("span", { class: "muted", text: "—" }) : confMeter(d.confidence)),
        el("td", {}, review),
        el("td", { class: "col-go", "aria-hidden": "true" }, icon("chevron", 16)));
      tr.addEventListener("click", () => openDrawer(d));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDrawer(d); } });
      tbody.append(tr);
    }
    hydrateIcons(tbody);
  }

  async function openReport(kind) {
    if (!state.runName) return;
    try {
      await api(`/api/runs/${encodeURIComponent(state.runName)}/open`, { method: "POST", body: { file: kind } });
      toast(`Opening the ${kind.toUpperCase()} report in its default app.`);
    } catch (err) {
      toast(err.message);
    }
  }

  // --------------------------------------------------------------- drawer
  // Most important first (verdict, what to do, why); the supporting detail sits
  // in collapsed sections so the panel stays short until the reader asks for more.
  function section(title, ...content) {
    return el("section", { class: "d-section" }, el("h3", { text: title }), ...content);
  }

  function fold(title, note, ...content) {
    const summary = el("summary", {},
      el("span", { class: "fold-title", text: title }),
      note ? el("span", { class: "fold-note", text: note }) : null,
      el("span", { class: "fold-chevron", "aria-hidden": "true" }, icon("chevron", 16)));
    return el("details", { class: "fold" }, summary, el("div", { class: "fold-body" }, ...content));
  }

  function evidenceList(d) {
    const modelEvidence = (d.evidence || []).filter((e) => e.source === "model");
    if (!modelEvidence.length) return null;
    const found = modelEvidence.filter((e) => e.verified === true).length;
    return fold("Evidence from the document", `${found} of ${modelEvidence.length} found in the text`,
      el("ul", { class: "d-list" }, modelEvidence.map((e) => {
        const ok = e.verified === true;
        const badge = el("span", { class: `ev-verified ${ok ? "yes" : "no"}` }, el("span", {}, icon(ok ? "check" : "cross", 14)), ok ? "Found in text" : "Not found in text");
        return el("li", {},
          el("div", { class: "ev-head" }, el("strong", { text: e.description || e.criterion_id || "Evidence" }), badge),
          e.excerpt ? el("div", { class: "ev-excerpt", text: `“${e.excerpt}”` }) : null,
          el("div", { class: "meta", text: [e.criterion_id, e.location].filter(Boolean).join(" · ") }));
      })));
  }

  function scoringFold(d) {
    if (!d.confidence_factors || !d.confidence_factors.length) return null;
    const base = d.confidence_factors.find((f) => f.factor === "model_self_estimate");
    const rest = d.confidence_factors.filter((f) => f.factor !== "model_self_estimate");
    const box = el("div");
    if (base) box.append(el("div", { class: "factor-base" }, el("span", { text: "Starting point: the model's own estimate" }), el("strong", { text: base.impact })));
    const list = el("ul", { class: "d-list" });
    for (const f of rest) {
      const span = Math.min(Math.abs(f.impact) / 30, 1) * 50;
      const fill = el("span", { class: "factor-fill", style: f.impact >= 0
        ? `left: 50%; width: ${span}%; background: var(--pos)`
        : `right: 50%; width: ${span}%; background: var(--neg)` });
      list.append(el("li", { class: "factor" },
        el("div", {}, el("div", { class: "factor-name", text: FACTORS[f.factor] || f.factor.replace(/_/g, " ") }), el("div", { class: "factor-detail", text: f.detail })),
        el("div", { class: "factor-bar", "aria-hidden": "true" }, fill),
        el("div", { class: "factor-impact", text: f.impact > 0 ? `+${f.impact}` : String(f.impact) })));
    }
    box.append(list);
    const changes = rest.filter((f) => f.impact !== 0).length;
    return fold("How the confidence was scored", `final ${d.confidence}${changes ? ` · ${changes} adjustment${changes === 1 ? "" : "s"}` : ""}`, box);
  }

  function rulesFold(d) {
    const rules = d.policy_rules_triggered || [];
    const hits = d.deterministic_findings || [];
    if (!rules.length && !hits.length) return null;
    const content = [];
    if (rules.length) content.push(el("div", { class: "fold-group" }, el("p", { class: "small muted", text: "Policy criteria the decision relies on" }),
      el("div", { class: "pill-row" }, rules.map((r) => el("span", { class: "tag", text: r })))));
    if (hits.length) content.push(el("div", { class: "fold-group" }, el("p", { class: "small muted", text: "Pattern detectors that matched (values are masked)" }),
      el("ul", { class: "d-list" }, hits.map((h) => el("li", {},
        el("div", { class: "ev-head" }, el("strong", { text: h.name || h.rule_id }), el("span", { class: "tag", text: `${h.strength}${h.minimum_level ? " · min " + titleCase(h.minimum_level) : ""}` })),
        el("div", { class: "meta", text: `${h.rule_id} · ${h.match_count} match${h.match_count === 1 ? "" : "es"}${h.locations && h.locations.length ? " · " + h.locations.slice(0, 4).join(", ") : ""}` }),
        h.redacted_samples && h.redacted_samples.length ? el("div", { class: "meta mono", text: h.redacted_samples.slice(0, 3).join("  ") }) : null)))));
    const note = [rules.length ? `${rules.length} ${rules.length === 1 ? "criterion" : "criteria"}` : "", hits.length ? `${hits.length} detector${hits.length === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
    return fold("Policy rules and detectors", note, ...content);
  }

  function checklistFold(d) {
    const answers = d.checklist || {};
    const ids = Object.keys(answers);
    if (!ids.length) return null;
    const questions = new Map(((state.status && state.status.policy.checklist) || []).map((q) => [q.id, q]));
    const yes = ids.filter((id) => answers[id]);
    const list = el("ul", { class: "d-list" }, (yes.length ? yes : []).map((id) => {
      const q = questions.get(id);
      return el("li", {},
        el("div", { class: "ev-head" }, el("strong", { text: q ? q.question : id }), q ? levelBadge(q.level) : null));
    }));
    const content = [];
    if (yes.length) content.push(el("p", { class: "small muted", text: "Questions the model answered yes" }), list);
    else content.push(el("p", { class: "small muted", text: "The model answered no to every question." }));
    if (d.model_classification && d.checklist_level && d.model_classification !== d.checklist_level) {
      content.push(el("p", { class: "notice warn" }, el("span", { class: "notice-icon" }, icon("alert", 16)),
        el("span", { text: `The model labelled this ${titleCase(d.model_classification)}, but its answers point to ${titleCase(d.checklist_level)}.` })));
    }
    const note = `${yes.length} of ${ids.length} yes${d.checklist_level ? " · points to " + titleCase(d.checklist_level) : ""}`;
    return fold("Sensitivity checklist", note, ...content);
  }

  function detailsFold(d) {
    const x = d.extraction || {};
    const kv = el("dl", { class: "kv" });
    const row = (k, v) => { if (v === undefined || v === null || v === "") return; kv.append(el("dt", { text: k }), el("dd", { text: v })); };
    row("Location", d.file_path);
    row("Document type", d.document_type);
    row("Text extraction", x.status === "full" ? "Complete" : x.status === "partial" ? "Partial" : "Unavailable");
    row("Characters read", fmtInt(x.characters_extracted));
    row("Sent to the model", x.characters_analyzed_by_model ? `${fmtInt(x.characters_analyzed_by_model)} characters${x.truncated_for_analysis ? " (truncated)" : ""}` : "Nothing");
    if (x.warnings && x.warnings.length) row("Warnings", x.warnings.join("; "));
    row("Processing", PROCESSING[d.processing_status] || d.processing_status);
    if (d.processing_errors && d.processing_errors.length) row("Errors", d.processing_errors.join("; "));
    row("Model", d.model ? `${d.model.provider}${d.model.model_id ? " · " + d.model.model_id : ""}` : "");
    row("Content sent externally", d.model && d.model.external_processing ? "Yes (secrets redacted)" : "No");
    row("Model attempts", d.model ? String(d.model.attempts) : "");
    row("Classified at", fmtDate(d.classified_at));
    row("File size", d.file_size_bytes !== undefined ? `${fmtInt(d.file_size_bytes)} bytes` : "");
    row("SHA-256", d.file_hash_sha256 || "not computed");
    row("Document ID", d.document_id);
    const size = d.file_size_bytes ? (d.file_size_bytes >= 1048576 ? `${(d.file_size_bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(d.file_size_bytes / 1024))} KB`) : "";
    const readNote = x.status === "full" ? "fully read" : x.status === "partial" ? "partly read" : "not readable";
    return fold("File and processing details", [size, readNote].filter(Boolean).join(" · "), kv);
  }

  function openDrawer(d) {
    state.lastFocus = document.activeElement;
    const unread = isUndetermined(d);
    $("#drawer-title").textContent = d.filename;
    $("#drawer-path").textContent = unread ? "Not classified" : (d.document_type || "");
    const body = clear($("#drawer-body"));

    // 1. Verdict: level, confidence, review, and what to do about it.
    const stat = (label, valueNode) => el("div", { class: "d-stat" }, el("span", { class: "tile-label", text: label }), valueNode);
    const levelNode = levelBadge(d.classification); levelNode.classList.add("level-lg");
    const noteIcon = { required: "octagon", recommended: "alert", none: "check" }[d.review.level] || "info";
    body.append(el("div", { class: `verdict verdict-${d.review.level}` },
      el("div", { class: "d-summary" },
        stat("Classification", levelNode),
        stat("Confidence", unread ? el("span", { class: "d-big muted", text: "—" }) : el("span", { class: "d-big", text: d.confidence })),
        stat("Review", reviewBadge(d.review.level))),
      el("p", { class: "verdict-note" }, el("span", { class: "verdict-icon" }, icon(noteIcon, 16)), el("span", { text: nextStep(d) }))));

    // 1a. Where it came from, for email attachments.
    const src = d.source;
    if (src && src.type === "email") {
      const kv = el("dl", { class: "kv" });
      const row = (k, v) => { if (v) kv.append(el("dt", { text: k }), el("dd", { text: v })); };
      row("From", src.from);
      row("Subject", src.subject || "(no subject)");
      row("Received", src.received_at ? fmtDate(src.received_at) : "");
      row("Attachment name", src.attachment_name && src.attachment_name !== d.filename ? src.attachment_name : "");
      row("Mailbox", src.account);
      body.append(section("Received by email", kv));
    }

    // 1b. Second opinion from the reviewer agent.
    const rr = d.reviewer_result;
    if (rr) {
      const lvl = (x) => titleCase(x || "");
      const text = {
        confirmed: "A second agent re-read the file on its own and reached the same level.",
        raised: `A second agent re-read the file on its own and rated it ${lvl(rr.proposed_classification)}, so the level was raised from ${lvl(d.first_classification)}.`,
        higher_flagged: `A second agent re-read the file on its own and rated it ${lvl(rr.proposed_classification)}. The level was left at ${lvl(d.classification)} for a person to decide.`,
        higher_kept: `A second agent re-read the file on its own and suggested ${lvl(rr.proposed_classification)}. The higher level, ${lvl(d.classification)}, was kept.`,
        not_reviewed: "The reviewer agent could not check this file.",
      }[rr.outcome] || "Reviewed by a second agent.";
      body.append(section("Second opinion",
        el("p", { class: "d-text", text }),
        rr.rationale ? el("p", { class: "small muted", text: (rr.outcome === "not_reviewed" ? "" : "Reviewer's reasoning: ") + rr.rationale }) : null,
        el("p", { class: "small muted", text: [rr.reviewer_model, rr.reviewer_confidence != null ? `confidence ${rr.reviewer_confidence}` : null].filter(Boolean).join(" · ") })));
    }

    // 2. What the document is.
    const cats = (d.sensitive_data_categories || []).filter(Boolean);
    if (d.document_purpose || cats.length) {
      body.append(section("About this document",
        d.document_purpose ? el("p", { class: "d-text", text: d.document_purpose }) : null,
        cats.length ? el("div", { class: "pill-row d-cats" }, cats.map((c) => el("span", { class: "tag", text: c }))) : null));
    }

    // 3. Why it got this level.
    if (d.reasoning_summary) body.append(section(unread ? "What happened" : "Why this level", el("p", { class: "d-text", text: d.reasoning_summary })));

    // 4. What a reviewer should look at.
    if (d.review.reasons && d.review.reasons.length) {
      body.append(section("What to check", el("ul", { class: "d-list" },
        d.review.reasons.map((r) => el("li", { class: "reason" }, el("span", {}, icon("alert", 15)), el("span", { text: r }))))));
    }

    if (d.prompt_injection_suspected) {
      body.append(el("p", { class: "notice warn" }, el("span", { class: "notice-icon" }, icon("bolt", 16)),
        el("span", { text: "This document contains text that tries to instruct the classifier. It was ignored, and the document is flagged for review." })));
    }

    // 5. Supporting detail, collapsed.
    const more = [checklistFold(d), evidenceList(d), unread ? null : scoringFold(d), rulesFold(d), detailsFold(d)].filter(Boolean);
    body.append(el("div", { class: "d-more" }, el("h3", { class: "d-more-title", text: "More detail" }), ...more));

    $("#scrim").hidden = false;
    // Modal behaviour: the page behind becomes inert, so Tab stays inside the panel.
    $(".shell").inert = true;
    $("#banner").inert = true;
    const drawer = $("#drawer");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    drawer.scrollTop = 0;
    body.scrollTop = 0;
    drawer.focus();
  }

  function closeDrawer() {
    const drawer = $("#drawer");
    if (!drawer.classList.contains("open")) return;
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    $("#scrim").hidden = true;
    $(".shell").inert = false;
    $("#banner").inert = false;
    if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
  }

  // ------------------------------------------------------------ providers
  function renderProviders(checks) {
    const s = state.status;
    if (!s) return;
    const box = clear($("#provider-cards"));
    for (const p of s.providers) {
      const c = checks && checks.find((x) => x.name === p.name);
      let statusNode = el("span", { class: "pc-status", text: p.name === s.default_provider ? "Default provider" : "Not checked yet" });
      if (c) {
        const ok = c.ready === true;
        const unknown = c.ready === null;
        statusNode = el("span", { class: `pc-status status ${ok ? "status-none" : unknown ? "status-recommended" : "status-required"}` },
          el("span", { class: "status-icon" }, icon(ok ? "check" : unknown ? "info" : "octagon", 15)), el("span", { text: c.detail }));
      }
      box.append(el("div", { class: "provider-card" },
        el("div", { class: "pc-top" }, el("strong", { text: p.name }), providerTag(p)),
        el("span", { class: "mono muted", text: p.model_id || p.error || "" }),
        el("span", { class: "tiny", text: p.type }),
        statusNode));
    }
    $("#policy-sub").textContent = `${s.policy.name} · version ${s.policy.version} · review not needed at ${s.policy.high_confidence_min}+, recommended at ${s.policy.review_recommended_min}-${s.policy.high_confidence_min - 1}, required below ${s.policy.review_recommended_min}`;
    const levels = clear($("#policy-levels"));
    for (const l of s.policy.levels) levels.append(el("div", { class: "level-card" }, levelBadge(l.name), el("p", { text: l.description })));
    levels.append(el("div", { class: "level-card" }, levelBadge(s.policy.undetermined_label), el("p", { text: "Content could not be read (encrypted, scanned, corrupted or unsupported). Never treated as Public; always sent to review." })));
  }

  async function checkProviders() {
    const btn = $("#check-btn");
    const label = btn.querySelector("span:last-child");
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    label.textContent = "Checking…";
    try {
      const data = await api("/api/providers/check", { method: "POST" });
      renderProviders(data.providers);
    } catch (err) {
      toast(err.message);
    } finally {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      label.textContent = "Check connections";
    }
  }

  // ---------------------------------------------------------------- email
  const GMAIL_SETUP = [
    ["In Google Cloud Console, create a project and ", ["enable the Gmail API", "https://console.cloud.google.com/apis/library/gmail.googleapis.com"], "."],
    ["Under Google Auth Platform, set up the consent screen as External and add your Gmail address as a test user."],
    ["Under Clients, create an OAuth client of type “Desktop app” and download its JSON file."],
    ["Save that file at the path below (or set GMAIL_CREDENTIALS_FILE in .env)."],
    ["Click Check again, then Connect Gmail."],
  ];

  function showEmail() {
    state.mailSig = null;
    refreshEmail();
    clearInterval(state.mailTimer);
    state.mailTimer = setInterval(() => { if (!document.hidden) refreshEmail(); }, 5000);
  }
  function stopEmailPolling() { clearInterval(state.mailTimer); state.mailTimer = null; }

  async function refreshEmail() {
    try {
      state.mail = await api("/api/gmail/status");
    } catch (err) {
      showMailError(err.message);
      return;
    }
    $("#nav-email-dot").hidden = !(state.mail.watch && state.mail.watch.running);
    const sig = JSON.stringify(state.mail);
    if (sig === state.mailSig) return;   // nothing changed: keep focus and scroll where they are
    state.mailSig = sig;
    if (!$('section[data-view="email"]').hidden) renderEmail();
  }

  function setPill(node, cls, text) {
    clear(node);
    node.className = `state-pill ${cls}`;
    node.append(el("span", { class: "dot" }), el("span", { text }));
  }
  // An error from the person's last action stays visible until their next action;
  // otherwise the watcher's own last problem (if any) is shown.
  function showMailError(message) {
    state.mailActionError = message || null;
    paintMailError();
  }
  function paintMailError() {
    const message = state.mailActionError || ((state.mail && state.mail.watch) || {}).last_error || "";
    const box = $("#gmail-error");
    box.textContent = message;
    box.hidden = !message;
  }
  function mailButton(label, iconName, cls, onClick) {
    const b = el("button", { class: `btn ${cls}`, type: "button" }, el("span", {}, icon(iconName)), el("span", { text: label }));
    b.addEventListener("click", onClick);
    return b;
  }

  function renderEmail() {
    const m = state.mail;
    if (!m) return;
    renderMailConnection(m);
    renderMailWatch(m);
    renderMailRecent(m);
  }

  function renderMailConnection(m) {
    const body = clear($("#gmail-connect-body"));
    const pill = $("#gmail-conn-pill");
    const actions = el("div", { class: "connect-actions" });
    if (m.connected) {
      setPill(pill, "done", "Connected");
      body.append(
        el("p", { class: "d-text" }, "Connected to ", el("strong", { text: m.account || "your Gmail account" }), " (read-only)."),
        el("p", { class: "muted small", text: `Watches the ${m.label} label for mail matching “${m.query}”. Attachments are saved to ${m.download_dir}${m.keep_attachments ? "" : " and deleted once classified"}.` }),
        actions);
      actions.append(mailButton("Disconnect", "x", "btn-ghost btn-sm", disconnectGmail));
      return;
    }
    if (!m.client_file_found) {
      setPill(pill, "", "Not set up");
      const steps = el("ol", { class: "steps" });
      for (const parts of GMAIL_SETUP) {
        steps.append(el("li", {}, ...parts.map((p) => Array.isArray(p)
          ? el("a", { href: p[1], target: "_blank", rel: "noopener noreferrer", text: p[0] })
          : p)));
      }
      body.append(
        el("p", { class: "d-text", text: "DocClass needs its own read-only Google sign-in. You set it up once, in about 10 minutes:" }),
        steps,
        el("p", { class: "muted small" }, "Save the file as ", el("code", { class: "mono", text: m.client_file })),
        actions);
      actions.append(mailButton("Check again", "refresh", "btn-ghost btn-sm", () => { state.mailSig = null; refreshEmail(); }));
      return;
    }
    const c = m.connect || {};
    if (c.state === "waiting") {
      setPill(pill, "running", "Waiting for sign-in");
      body.append(el("p", { class: "d-text", text: "A Google sign-in page opened in your browser. Sign in, allow read-only Gmail access, then come back here." }), actions);
      if (c.url) actions.append(el("a", { class: "btn btn-ghost btn-sm", href: c.url, target: "_blank", rel: "noopener noreferrer" }, el("span", {}, icon("link")), el("span", { text: "Open the sign-in page again" })));
      return;
    }
    setPill(pill, c.state === "failed" ? "failed" : "", c.state === "failed" ? "Sign-in failed" : "Not connected");
    body.append(el("p", { class: "d-text", text: "Ready to connect. You sign in on Google's own page; DocClass never sees your password and only gets read-only access." }));
    if (c.error) body.append(el("p", { class: "form-error", text: c.error }));
    body.append(actions);
    actions.append(mailButton("Connect Gmail", "mail", "btn-primary", connectGmail));
  }

  function mailProvider() {
    const name = $("#gmail-provider").value;
    return (state.status.providers || []).find((p) => p.name === name) || null;
  }

  function renderMailWatch(m) {
    const w = m.watch || {};
    const running = !!w.running;
    // Model list: keep the person's pick while the watcher is off.
    const select = $("#gmail-provider");
    const keep = running ? w.provider : (select.value || m.preferred_provider || state.status.default_provider);
    clear(select);
    for (const p of state.status.providers) {
      if (p.error) continue;
      select.append(el("option", { value: p.name, selected: p.name === keep, text: `${p.name} · ${p.mock ? "test mode" : p.external ? "external" : "local"} · ${p.model_id || ""}` }));
    }
    const toggle = $("#gmail-watch-input");
    toggle.checked = running;
    toggle.disabled = !m.connected || state.mailBusy;
    setPill($("#gmail-watch-pill"), running ? (w.checking ? "checking" : "done") : "", state.mailBusy ? "Starting…" : running ? (w.checking ? "Checking…" : "On") : "Off");
    updateMailNotice();

    const facts = clear($("#gmail-watch-facts"));
    const row = (k, v) => { if (v) facts.append(el("dt", { text: k }), el("dd", { text: v })); };
    if (!m.connected) row("Status", "Connect Gmail first");
    else if (running) {
      row("Status", `On · checks every ${m.poll_seconds} s`);
      row("Model", `${w.provider}${w.model_id ? " · " + w.model_id : ""}`);
      row("On since", fmtDate(w.started_at));
      row("Last check", w.last_check ? fmtDate(w.last_check) : "starting…");
      row("This session", `${fmtInt(w.emails_this_session || 0)} email(s), ${fmtInt(w.attachments_this_session || 0)} attachment(s)`);
    } else {
      row("Status", "Off · new mail is not being classified");
      row("Last check", m.last_check ? fmtDate(m.last_check) : "never");
    }
    if (m.connected) row("Emails handled", fmtInt(m.emails_handled || 0));
    paintMailError();
    $("#gmail-check-btn").hidden = !running;
  }

  function updateMailNotice() {
    const p = mailProvider();
    const notice = clear($("#gmail-provider-notice"));
    const consentRow = $("#gmail-consent-row");
    const needsConsent = !!(p && p.external && !state.status.allow_external_processing);
    if (consentRow.hidden === needsConsent) { consentRow.hidden = !needsConsent; $("#gmail-consent-input").checked = false; }
    if (!p) { notice.hidden = true; return; }
    let kind = "info", iconName = "info", text;
    if (p.mock) { kind = "warn"; iconName = "alert"; text = "Test mode: canned answers, not a real model. Use it to try the workflow only."; }
    else if (p.external) { kind = "warn"; iconName = "alert"; text = `${p.name} sends every incoming attachment, from any sender, to an outside service (${p.model_id}). Secret values are replaced with placeholders first.`; }
    else text = `${p.name} runs on this computer (${p.model_id}). Attachments never leave it.`;
    $("#gmail-consent-provider").textContent = p.name;
    const ic = el("span", { class: "notice-icon" }); ic.appendChild(icon(iconName));
    notice.className = `notice ${kind}`;
    notice.append(ic, el("span", { text }));
    notice.hidden = false;
  }

  function renderMailRecent(m) {
    const tbody = clear($("#gmail-table tbody"));
    const items = m.recent || [];
    $("#gmail-empty").hidden = items.length > 0;
    $("#gmail-recent-sub").textContent = items.length
      ? `${fmtInt(items.length)} most recent attachment(s), newest first. Select one to see why it got its level.`
      : "Classified attachments, newest first.";
    for (const a of items) {
      const unread = a.classification === (state.status.policy.undetermined_label || "UNDETERMINED");
      // <bdi> keeps an Arabic subject from reordering the date next to it.
      const name = el("div", { class: "doc-name" }, el("strong", { text: a.filename }),
        el("span", {}, el("bdi", { text: a.subject || "(no subject)" }), a.received_at ? ` · ${fmtDate(a.received_at)}` : ""));
      const tr = el("tr", { tabindex: "0", "aria-label": `${a.filename} from ${a.from}, ${titleCase(a.classification)}. Open details.` },
        el("td", {}, name),
        el("td", { class: "mail-from", text: a.from || "", title: a.from || "" }),
        el("td", {}, levelBadge(a.classification)),
        el("td", { class: "num col-conf" }, unread ? el("span", { class: "muted", text: "—" }) : confMeter(a.confidence)),
        el("td", {}, reviewBadge(a.review_level || "none")),
        el("td", { class: "col-go", "aria-hidden": "true" }, icon("chevron", 16)));
      const open = () => { location.hash = `#/results/${encodeURIComponent(a.run)}/${encodeURIComponent(a.document_id)}`; };
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      tbody.append(tr);
    }
  }

  async function connectGmail() {
    showMailError("");
    try {
      const r = await api("/api/gmail/connect", { method: "POST" });
      if (r.state === "failed") showMailError(r.error);
      else toast("A Google sign-in page has opened in your browser.");
    } catch (err) { showMailError(err.message); }
    state.mailSig = null;
    refreshEmail();
  }

  async function disconnectGmail() {
    if (!window.confirm("Disconnect Gmail? Automatic classification stops and the saved sign-in is deleted.")) return;
    try { await api("/api/gmail/disconnect", { method: "POST" }); toast("Gmail disconnected."); }
    catch (err) { showMailError(err.message); }
    state.mailSig = null;
    refreshEmail();
  }

  async function setMailWatch(on) {
    const p = mailProvider();
    showMailError("");
    if (on && !$("#gmail-consent-row").hidden && !$("#gmail-consent-input").checked) {
      $("#gmail-watch-input").checked = false;
      showMailError("Tick the box to allow sending attachments to this provider, or choose a local model.");
      return;
    }
    state.mailBusy = true;
    state.mailSig = null;
    renderMailWatch(state.mail);
    try {
      await api("/api/gmail/watch", { method: "POST", body: { enabled: on, provider: p ? p.name : null, allow_external: $("#gmail-consent-input").checked } });
      toast(on ? "Automatic classification is on. New attachments are classified as they arrive." : "Automatic classification is off.");
    } catch (err) {
      showMailError(err.message);
    } finally {
      state.mailBusy = false;
      state.mailSig = null;
      await refreshEmail();
    }
  }

  // ----------------------------------------------------------------- init
  async function init() {
    hydrateIcons();
    initTheme();
    $("#scan-form").addEventListener("submit", startScan);
    $("#browse-btn").addEventListener("click", browseFolder);
    $("#check-btn").addEventListener("click", checkProviders);
    $("#gmail-watch-input").addEventListener("change", (e) => setMailWatch(e.target.checked));
    $("#gmail-provider").addEventListener("change", () => {
      updateMailNotice();
      if (state.mail && state.mail.watch && state.mail.watch.running) setMailWatch(true);   // switch model while on
    });
    $("#gmail-check-btn").addEventListener("click", async () => {
      try { await api("/api/gmail/check", { method: "POST" }); toast("Checking Gmail now…"); } catch (err) { showMailError(err.message); }
      setTimeout(refreshEmail, 1500);
    });
    $("#run-select").addEventListener("change", (e) => { location.hash = `#/results/${encodeURIComponent(e.target.value)}`; });
    $("#search-input").addEventListener("input", (e) => { state.filters.q = e.target.value; if (state.report) renderDocs(); });
    $("#review-filter").addEventListener("change", (e) => { state.filters.review = e.target.value; if (state.report) renderDocs(); });
    for (const b of $$("[data-open]")) b.addEventListener("click", () => openReport(b.dataset.open));
    $("#drawer-close").addEventListener("click", closeDrawer);
    $("#scrim").addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
    window.addEventListener("hashchange", () => { closeDrawer(); route(); });
    window.addEventListener("scroll", hideTip, { passive: true });
    const savedFolder = store.get("docclass-folder");
    if (savedFolder) $("#folder-input").value = savedFolder;

    try {
      await Promise.all([loadStatus(), loadRuns()]);
    } catch (err) {
      showBanner(`Could not reach the agent: ${err.message}`);
      return;
    }
    route();
    refreshEmail();   // shows the green dot on "Email" when automatic classification is on
  }

  document.addEventListener("DOMContentLoaded", init);
})();
