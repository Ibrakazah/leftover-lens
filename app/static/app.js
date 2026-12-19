"use strict";
/* Leftover Lens UI. No build step. Text from the API or the model is only ever set via textContent. */

const view = document.getElementById("view");
/* JPEGs up to this size are uploaded as they are; anything else is downscaled to 1600 px first, so even a
   paired scan (two photos) stays well under the 4.5 MB request limit of the hosted demo. */
const PASS_THROUGH_MAX_BYTES = 1.5 * 1024 * 1024;
/* The server gives the model 45 s (SCAN_DEADLINE_S) and the host kills a request at 60 s. */
const SCAN_TIMEOUT_MS = 55 * 1000;
/* Phrase of the live dashboard note when money uses the menu's own prices (app/api.py MENU_PRICE_NOTE). */
const MENU_PRICE_NOTE = "from the menu's cost per portion";
const state = { source: "flic_scale", day: null, mode: "reference" };
/* Navigation counter: a screen whose data arrives after the user moved on must not replace the new screen. */
let navSeq = 0;

/* ---------- helpers ---------- */

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/* What to say when an error response has no JSON detail (a host's 413/504 page, a plain-text 500). */
function statusText(status) {
  if (status === 413) return "the photo is too large - take it again or use a smaller photo";
  if (status === 408 || status === 504) return "the model took too long - try again or try a sample";
  if (status === 429) return "too many scans for now - try a sample";
  if (status >= 500) return "server error - try again or try a sample";
  return "the request failed";
}

async function api(path, options, timeoutMs) {
  const controller = timeoutMs ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    let response;
    try {
      response = await fetch(path, controller ? { ...options, signal: controller.signal } : options);
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("The model took too long - try again or try a sample.");
      throw new Error("Network error - check the connection and try again.");
    }
    if (!response.ok) {
      let detail = null;
      try {
        const body = await response.json();
        if (typeof body.detail === "string") detail = body.detail;
        else if (body.detail) detail = JSON.stringify(body.detail);
      } catch (_) { /* not JSON: use the readable text below */ }
      throw new Error(`${response.status}: ${detail || statusText(response.status)}`);
    }
    return await response.json();
  } finally {
    if (timer) clearTimeout(timer);
  }
}

const fmt = (n, digits = 0) => (n === null || n === undefined ? "-" : Number(n).toFixed(digits));
const pct = (share) => `${fmt(share * 100, 1)}%`;
const money = (n) => `$${fmt(n, 2)}`;

function banner(text, kind) {
  return el("div", { class: `banner ${kind || ""}`, role: kind === "error" ? "alert" : null, text });
}

function badge(text, kind) {
  return el("span", { class: `badge ${kind || ""}`, text });
}

function loading(text) {
  return el("p", { class: "muted", text: text || "Loading..." });
}

function show(...nodes) {
  view.replaceChildren(...nodes);
}

/* A show() bound to the current navigation: once the user navigates again, it does nothing. Every screen
   starts with `const show = screen();`, so a slow response cannot overwrite the screen the user is on now. */
function screen() {
  const token = navSeq;
  return (...nodes) => { if (token === navSeq) view.replaceChildren(...nodes); };
}

function kpi(value, label) {
  return el("div", { class: "kpi" }, el("b", { text: value }), el("span", { text: label }));
}

/* stack: on narrow screens every row becomes a small card of "label value" lines (see styles.css). */
function table(headers, rows, numericFrom, stack) {
  const head = el("tr", {}, headers.map((h, i) => el("th", { class: numericFrom !== undefined && i >= numericFrom ? "num" : "", text: h })));
  const body = rows.map((cells) =>
    el("tr", {}, cells.map((cell, i) => el("td", { class: numericFrom !== undefined && i >= numericFrom ? "num" : "", "data-label": headers[i] }, cell))));
  return el("div", { class: "table-wrap" }, el("table", { class: stack ? "stack" : "" }, el("thead", {}, head), el("tbody", {}, body)));
}

function select(options, value, onchange, label) {
  const node = el("select", { onchange: (e) => onchange(e.target.value) },
    options.map(([val, text]) => el("option", { value: val, text, selected: val === value })));
  return el("label", {}, label, node);
}

/* ---------- image prep: downscale on the phone so uploads stay small ---------- */

async function prepareImage(file) {
  if (file.size <= PASS_THROUGH_MAX_BYTES && file.type === "image/jpeg") return file;
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
    return blob || file;
  } catch (_) {
    return file;
  }
}

/* ---------- station ---------- */

function leftClass(p) {
  return p >= 60 ? "high" : p >= 25 ? "mid" : "";
}

/* Why the model call failed, in a few words (the full reason is in meta.error). */
function failureReason(error) {
  const text = String(error || "");
  if (/\b402\b|payment required|credits/i.test(text)) return "no credits (402)";
  if (/\b429\b|rate limit|quota/i.test(text)) return "rate limit or daily quota (429)";
  if (/deadline|timeout|timed out/i.test(text)) return "timeout";
  if (/\b40[13]\b|auth|api key|permission/i.test(text)) return "provider rejected the key";
  if (/refus|content filter/i.test(text)) return "the model refused";
  if (/LLMOutputError|does not match|not json|truncated|empty answer/i.test(text)) return "unusable answer";
  return "provider error";
}

/* A live "llm" answer costs money now; cache hits, mocks and saved samples are free. A fallback is never
   called free: unusable answers before it may have been billed. */
function costLine(scan) {
  const meta = scan.meta;
  const usd = meta.cost_usd === null || meta.cost_usd === undefined ? null : `$${Number(meta.cost_usd).toFixed(4)}`;
  const model = `model ${meta.model}`;
  if (meta.source === "mock") return `Free: no model call (mock data) - ${model}`;
  if (meta.source === "fallback") {
    return `Model call failed (${failureReason(meta.error)}): typical leftovers are shown - ${usd ? `billed ${usd}` : "no known cost"} - ${model}`;
  }
  if (scan.tray_id) {
    return `Free: saved estimate, no model call now - made earlier by ${meta.model}${usd ? ` for ${usd}` : ""} in ${fmt(meta.latency_ms)} ms`;
  }
  if (meta.source === "cache") return `Free: cache hit${usd ? ` (the first call cost ${usd})` : ""} - latency ${fmt(meta.latency_ms)} ms - ${model}`;
  return `Cost ${usd || "n/a"} - latency ${fmt(meta.latency_ms)} ms - ${model}`;
}

function trayCard(scan) {
  const meta = scan.meta;
  const sourceKind = meta.source === "fallback" ? "bad" : meta.source === "mock" ? "warn" : "";
  const head = el("div", { class: "row" },
    el("h2", { text: scan.tray_id ? `Tray ${scan.tray_id}` : "Tray" }),
    badge(meta.source, sourceKind),
    scan.tray_id ? badge("sample", "neutral") : null,
    badge(scan.mode, "neutral"),
    badge(scan.day, "neutral"));
  const dishes = scan.dishes.filter((d) => d.present || d.needs_review).map((d) => {
    const left = Math.max(0, Math.min(100, d.percent_left));
    return el("div", { class: "dish" },
      el("div", { class: "dish-head" },
        el("strong", { text: d.name }),
        el("span", {}, `${fmt(d.percent_left)}% left, ~${fmt(d.grams_left)} g`)),
      el("div", { class: `bar ${leftClass(left)}`, role: "img", "aria-label": `${fmt(left)} percent left` },
        el("span", { style: `width:${left}%` })),
      el("div", { class: "row" },
        badge(`confidence ${fmt(d.confidence, 2)}`, "neutral"),
        d.needs_review ? badge("needs review", "warn") : null,
        d.present ? null : badge("not on tray", "neutral")),
      el("div", { class: "evidence", text: d.evidence }));
  });
  const absent = scan.dishes.filter((d) => !d.present && !d.needs_review);
  const parts = [head];
  if (scan.image_quality !== "ok") parts.push(banner(`Image quality: ${scan.image_quality}. Retake the photo if possible.`));
  parts.push(...dishes);
  if (absent.length) parts.push(el("p", { class: "muted", text: `Not on tray: ${absent.map((d) => d.name).join(", ")}` }));
  if (scan.unknown_items.length) {
    const list = el("ul", {}, scan.unknown_items.map((item) => el("li", { text: item })));
    parts.push(el("h2", { text: "Unknown items" }), list);
  }
  scan.warnings.forEach((w) => parts.push(banner(w)));
  parts.push(el("p", { class: "muted", id: "tray-cost", text: costLine(scan) }));
  return el("section", { class: "card", id: "tray-card" }, parts);
}

async function renderStation() {
  const show = screen();
  show(el("h1", { text: "Return station" }), loading());
  let days, samples;
  try {
    [days, samples] = await Promise.all([api("/api/days"), api("/api/samples")]);
  } catch (err) {
    show(el("h1", { text: "Return station" }), banner(err.message, "error"));
    return;
  }
  const dayOptions = days.map((d) => [d.day, d.day === "live" ? "Live menu" : `${d.day}${d.weekday ? ` (${d.weekday})` : ""}`]);
  if (!state.day || !dayOptions.some(([v]) => v === state.day)) state.day = (days.find((d) => d.split !== "live") || days[0]).day;

  const result = el("div", { id: "result" });
  const status = el("p", { class: "muted", id: "status", "aria-live": "polite" });
  const beforeInput = el("input", { type: "file", accept: "image/*", id: "before-input" });
  const beforeLabel = el("label", { id: "before-label" }, "Photo before the meal", beforeInput);
  const fileInput = el("input", { type: "file", accept: "image/*", capture: "environment", id: "file-input" });

  const syncMode = () => { beforeLabel.hidden = state.mode !== "paired"; };

  let latest = 0; /* only the newest scan may fill the card: a slow model call must not overwrite a later one */
  async function run(task) {
    const mine = ++latest;
    status.textContent = "Estimating leftovers...";
    result.replaceChildren();
    try {
      const scan = await task();
      if (mine !== latest) return;
      result.replaceChildren(trayCard(scan));
      status.textContent = "";
    } catch (err) {
      if (mine !== latest) return;
      status.textContent = "";
      result.replaceChildren(banner(err.message, "error"));
    }
    /* On a phone the card lands below the samples, off screen: bring it into view. */
    if (result.isConnected) result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    if (!file) return;
    fileInput.value = ""; /* the File object stays valid; picking the same photo again must fire "change" */
    const mode = state.mode;
    const before = mode === "paired" ? beforeInput.files[0] : null;
    /* Each tray needs its own before-photo: never compare the next tray with this one's. */
    if (mode === "paired") beforeInput.value = "";
    run(async () => {
      const form = new FormData();
      form.append("image", await prepareImage(file), "tray.jpg");
      form.append("day", state.day);
      form.append("mode", mode);
      if (mode === "paired") {
        if (!before) throw new Error("Paired mode needs the photo before the meal. Choose it first.");
        form.append("before_image", await prepareImage(before), "before.jpg");
      }
      return api("/api/scan", { method: "POST", body: form }, SCAN_TIMEOUT_MS);
    });
  });

  const gallery = el("div", { class: "gallery" }, samples.map((sample) => {
    const thumb = el("img", { alt: "", loading: "lazy", src: sample.image_url });
    const holder = el("div", {}, thumb);
    thumb.addEventListener("error", () => holder.replaceChildren(el("div", { class: "ph", text: "no photo" })));
    return el("button", { class: "thumb secondary", type: "button", title: `Scan sample ${sample.tray_id}`,
      onclick: () => run(() => api(`/api/samples/${encodeURIComponent(sample.tray_id)}/scan`, { method: "POST" })) },
      holder, el("div", { text: sample.tray_id }));
  }));

  show(
    el("h1", { text: "Return station" }),
    el("section", { class: "card" },
      el("div", { class: "row" },
        select(dayOptions, state.day, (v) => { state.day = v; }, "Menu day"),
        select([["reference", "Reference tray"], ["paired", "Paired (before + after)"]], state.mode,
          (v) => { state.mode = v; syncMode(); }, "Mode")),
      el("p", { class: "muted", text: "Frame the tray only - no faces" }),
      el("div", { class: "row" },
        beforeLabel,
        el("label", {}, "Photo after the meal", fileInput)),
      status),
    el("section", { class: "card" },
      el("h2", { text: "Try a sample" }),
      el("p", { class: "muted", text: "Instant and free: shows a prepared estimate for a real canteen tray." }),
      samples.length ? gallery : el("p", { class: "muted", text: "No samples available." })),
    result);
  syncMode();
}

/* ---------- dashboard ---------- */

function diagnosisBadge(diagnosis) {
  const label = { preference: "not liked", portion: "portion too big", ok: "ok", insufficient_data: "not enough data" }[diagnosis] || diagnosis;
  const kind = { preference: "bad", portion: "warn", ok: "", insufficient_data: "neutral" }[diagnosis];
  return badge(label, kind);
}

function sourceSwitcher(current, onPick) {
  const entries = [["flic_scale", "Scale"], ["flic_model", "Model"], ["live", "Live"]];
  return el("div", { class: "seg", role: "group", "aria-label": "Data source" },
    entries.map(([value, text]) => el("button", { type: "button", class: value === current ? "active" : "", text, onclick: () => onPick(value) })));
}

async function renderDashboard() {
  const show = screen();
  const source = state.source; /* the switcher must show the source this data belongs to */
  const head = el("h1", { text: "Waste dashboard" });
  show(head, loading());
  let data;
  try {
    data = await api(`/api/dashboard?source=${encodeURIComponent(source)}`);
  } catch (err) {
    show(head, sourceSwitcher(source, pickSource), banner(err.message, "error"));
    return;
  }
  const t = data.totals;
  const nodes = [head, sourceSwitcher(source, pickSource)];
  if (data.note) nodes.push(el("div", { style: "margin-top:12px" }, banner(data.note)));
  /* No usable estimate (every one flagged, or no scans) is "no data", not "nothing was wasted". */
  const noData = !(t.served_g > 0);
  const menuPriced = source === "live" && (data.note || "").includes(MENU_PRICE_NOTE);
  nodes.push(
    el("div", { class: "kpis", style: "margin-top:12px" },
      kpi(noData ? "-" : `${fmt(t.waste_g / 1000, 1)} kg`, `wasted over ${t.n_days} day(s)`),
      kpi(noData ? "-" : pct(t.waste_share), "share of served food"),
      kpi(noData ? "-" : `${fmt(t.waste_g_per_tray)} g`, "waste per tray"),
      kpi(noData ? "-" : money(t.money_per_month),
        `per month at ${menuPriced ? "" : "an assumed "}$${fmt(t.cost_per_kg, 2)}/kg`)));
  if (!data.dishes.length) {
    nodes.push(el("p", { class: "muted", text: "Nothing to show yet." }));
  } else {
    const TOP = 25;
    const nowrap = (text) => el("span", { class: "nowrap", text });
    const rows = data.dishes.slice(0, TOP).map((d) => [
      el("a", { href: `#dish/${encodeURIComponent(d.dish_id)}`, text: d.name }),
      nowrap(d.day),
      diagnosisBadge(d.diagnosis),
      nowrap(d.n_present === 0 ? "-" : `${fmt(d.mean_left_pct)}%`),
      nowrap(d.n_present === 0 ? "-" : `${fmt(d.waste_g / 1000, 2)} kg`),
      el("span", { text: d.recommendation || "-" }),
    ]);
    nodes.push(el("section", { class: "card" }, table(["Dish", "Day", "Diagnosis", "Mean left", "Waste", "Recommendation"], rows, undefined, true),
      data.dishes.length > TOP ? el("p", { class: "muted", text: `Top ${TOP} of ${data.dishes.length} dish-days by waste.` }) : null));
  }
  show(...nodes);
}

function pickSource(value) {
  state.source = value;
  navSeq += 1; /* an answer for the previous source must not replace this one */
  renderDashboard();
}

/* ---------- dish page ---------- */

async function renderDish(dishId) {
  const show = screen();
  const back = el("p", {}, el("a", { href: "#dashboard", text: "Back to dashboard" }));
  /* Live dish ids only exist in the live data: a reload or shared link must not look them up in FLIC data. */
  const source = dishId.startsWith("live:") ? "live" : state.source;
  show(back, loading());
  let data;
  try {
    data = await api(`/api/dashboard?source=${encodeURIComponent(source)}`);
  } catch (err) {
    show(back, banner(err.message, "error"));
    return;
  }
  const d = data.dishes.find((x) => x.dish_id === dishId);
  if (!d) {
    show(back, banner(`Dish ${dishId} is not in the ${source} data.`));
    return;
  }
  const max = Math.max(1, ...d.histogram);
  const cols = d.histogram.map((n, i) => el("div", { class: "col", title: `${i * 10}-${i * 10 + 10}%: ${n} trays` },
    el("span", { text: n }),
    el("span", { class: "fill", style: `height:${(n / max) * 100}%` })));
  const axis = d.histogram.map((_, i) => el("span", { text: `${i * 10}` }));
  const none = d.n_present === 0; /* no usable estimate: show "-", not zeros that read as "all eaten" */
  const stats = [
    ["Trays with this dish", d.n_present], ["Standard portion", `${fmt(d.portion_g)} g`],
    ["Mean left", none ? "-" : `${fmt(d.mean_left_pct, 1)}%`], ["Untouched (>= 80% left)", none ? "-" : pct(d.untouched_share)],
    ["Waste", none ? "-" : `${fmt(d.waste_g / 1000, 2)} kg`], ["Waste per tray", none ? "-" : `${fmt(d.waste_g_per_tray)} g`],
  ];
  if (d.scale_diagnosis) stats.push(["Scale diagnosis", d.scale_diagnosis], ["Scale mean left", `${fmt(d.scale_mean_left_pct, 1)}%`]);
  const advice = [];
  if (d.recommendation) advice.push(el("p", { text: d.recommendation }));
  if (d.new_portion_g) advice.push(el("p", { class: "muted", text: `Suggested portion: ${fmt(d.new_portion_g)} g` }));
  /* The saving is for one day this dish is served: most dishes are not served every day, so no monthly figure. */
  if (d.saving_g_per_day) {
    const perDay = (d.saving_g_per_day / 1000) * data.totals.cost_per_kg;
    advice.push(el("p", { class: "muted", text: `Saves about ${fmt(d.saving_g_per_day / 1000, 2)} kg, about ${money(perDay)}, each day it is served` }));
  }
  show(back,
    el("h1", { text: d.name }),
    el("div", { class: "row" }, diagnosisBadge(d.diagnosis), badge(d.course, "neutral"), badge(d.day, "neutral"), badge(source, "neutral")),
    el("section", { class: "card", style: "margin-top:12px" }, table(["Stat", "Value"], stats.map(([k, v]) => [k, String(v)]), 1)),
    el("section", { class: "card" },
      el("h2", { text: "How much was left (number of trays per 10% bin)" }),
      el("div", { class: "hist", role: "img", "aria-label": "Histogram of leftover percentages" }, cols),
      el("div", { class: "hist-axis" }, axis),
      el("p", { class: "muted", text: "Percent of the portion left, 0 on the left, 100 on the right." })),
    advice.length ? el("section", { class: "card" }, el("h2", { text: "Recommendation" }), advice) : null);
}

/* ---------- accuracy ---------- */

const SVG_NS = "http://www.w3.org/2000/svg";
/* Okabe-Ito colours: distinguishable with the common colour-vision deficiencies. */
const COURSE_COLORS = { first: "#0072B2", second: "#D55E00", side: "#009E73", bread: "#CC79A7", other: "#E69F00" };

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/* Grams left by the scale (x) against the model (y), one dot per served dish; the diagonal is a perfect estimate. */
function scatterChart(points) {
  const W = 340, H = 300, L = 46, R = 12, T = 12, B = 40;
  const top = Math.max(10, ...points.map((p) => Math.max(p.gt_g, p.pred_g)));
  const max = Math.ceil(top / 10) * 10;
  const x = (v) => L + (v / max) * (W - L - R);
  const y = (v) => H - B - (v / max) * (H - T - B);
  const ticks = [0, max / 2, max];
  const midY = (T + H - B) / 2;
  return svg("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", style: "max-width:520px;display:block", role: "img",
    "aria-label": `Scale versus model grams left for ${points.length} dishes` },
  svg("line", { x1: x(0), y1: y(0), x2: x(max), y2: y(max), stroke: "#9a978c", "stroke-dasharray": "4 4" }),
  svg("line", { x1: L, y1: y(0), x2: W - R, y2: y(0), stroke: "#6b6a63" }),
  svg("line", { x1: L, y1: T, x2: L, y2: y(0), stroke: "#6b6a63" }),
  ticks.flatMap((v) => [
    svg("text", { x: x(v), y: H - B + 16, "text-anchor": "middle", "font-size": 11, fill: "#6b6a63" }, fmt(v)),
    svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#6b6a63" }, fmt(v)),
  ]),
  svg("text", { x: (L + W - R) / 2, y: H - 6, "text-anchor": "middle", "font-size": 12, fill: "#3b3a35" }, "Scale: grams left"),
  svg("text", { x: 12, y: midY, "text-anchor": "middle", "font-size": 12, fill: "#3b3a35", transform: `rotate(-90 12 ${midY})` },
    "Model: grams left"),
  points.map((p) => svg("circle", { cx: x(p.gt_g), cy: y(p.pred_g), r: 3.2, fill: COURSE_COLORS[p.course] || "#555", "fill-opacity": 0.65 },
    svg("title", {}, `${p.tray_id} ${p.course}: scale ${fmt(p.gt_g)} g, model ${fmt(p.pred_g)} g`))));
}

function scatterSection(points) {
  const modes = [...new Set(points.map((p) => p.mode))];
  const first = modes.includes("reference") ? "reference" : modes[0];
  const box = el("div", {});
  const draw = (mode) => {
    const mine = points.filter((p) => p.mode === mode);
    const courses = [...new Set(mine.map((p) => p.course))];
    const dot = (c) => el("span", { style: `display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px;background:${COURSE_COLORS[c] || "#555"}` });
    box.replaceChildren(scatterChart(mine), el("div", { class: "row muted" }, courses.map((c) => el("span", {}, dot(c), c))));
  };
  draw(first);
  return el("section", { class: "card", id: "accuracy-scatter" },
    el("h2", { text: "Scale vs model, per dish" }),
    modes.length > 1 ? select(modes.map((m) => [m, m]), first, draw, "Mode") : null,
    box,
    el("p", { class: "muted", text: "One dot per served dish on a test tray. On the dashed line the estimate equals the scale." }));
}

async function renderAccuracy() {
  const show = screen();
  const head = el("h1", { text: "How accurate is it?" });
  show(head, loading());
  let report;
  try {
    report = await api("/api/accuracy");
  } catch (err) {
    show(head, banner(err.message, "error"));
    return;
  }
  const nodes = [head];
  if (report.is_placeholder) {
    nodes.push(banner("Placeholder numbers: the evaluation on the FLIC test trays has not been run yet. Do not quote these values."));
  }
  nodes.push(el("p", { class: "muted", text: `Model ${report.model} - prompt ${report.prompt_version} - ${report.split} split - ${report.generated_at}` }));
  const usd = (v) => (v === null || v === undefined ? "-" : `$${Number(v).toFixed(4)}`);
  const ms = (v) => (v === null || v === undefined ? "-" : `${fmt(v)} ms`);
  const share = (v) => (v === null || v === undefined ? "-" : pct(v));
  const modes = Object.entries(report.modes);
  const modeRows = modes.map(([name, m]) => [
    name, m.n_trays, `${fmt(m.mae_g, 1)} (${fmt(m.mae_g_ci[0], 1)}-${fmt(m.mae_g_ci[1], 1)})`,
    pct(m.skill_vs_zero), fmt(m.mae_g_big, 1), fmt(m.r, 2), pct(m.present_acc), pct(m.review_share), pct(m.failure_rate),
    usd(m.cost_per_tray_usd), ms(m.latency_p50_ms),
  ]);
  nodes.push(el("section", { class: "card", id: "accuracy-modes" },
    el("h2", { text: "Error against the scale, by mode" }),
    table(["Mode", "Trays", "MAE g (95% CI)", "Skill vs zero", "MAE g big", "r", "Present acc.", "Review", "Failed", "Cost / tray", "Latency p50"], modeRows, 1, true),
    el("p", { class: "muted", text: "95% CI: days resampled, then trays within each day. Cost per scored tray includes billed failed calls; latency covers successful live calls." })));
  if (modes.length) {
    const courseRows = modes.flatMap(([name, m]) => Object.entries(m.per_course).map(([course, c]) => [
      name, course, c.n_items, fmt(c.mae_g, 1), fmt(c.mae_pct, 1), fmt(c.bias_g, 1)]));
    nodes.push(el("section", { class: "card", id: "accuracy-courses" }, el("h2", { text: "Error by course" }),
      table(["Mode", "Course", "Dishes", "MAE g", "MAE p.p.", "Bias g"], courseRows, 2),
      el("p", { class: "muted", text: "MAE p.p.: error in percentage points of the standard portion." })));
  }
  if (report.points.length) nodes.push(scatterSection(report.points));
  const baseRows = report.baselines.map((b) => [
    b.name, b.note ? `${b.description} (${b.note})` : b.description,
    fmt(b.mae_g, 1), b.mae_g_ci ? `${fmt(b.mae_g_ci[0], 1)}-${fmt(b.mae_g_ci[1], 1)}` : "-", share(b.skill_vs_zero),
  ]);
  nodes.push(el("section", { class: "card" },
    el("h2", { text: "Baselines" }),
    table(["Method", "What it is", "MAE g", "95% CI", "Skill"], baseRows, 2, true)));
  /* Free-text notes go under a table: a long note in a numeric (right-aligned, no-wrap) cell overflows. */
  const notes = (rows, label) => rows.filter((r) => r.note).map((r) => el("p", { class: "muted", text: `${label(r)}: ${r.note}` }));
  if (report.published.length) {
    const rows = report.published.map((r) => [
      r.name, r.needs, fmt(r.mae_g, 2), fmt(r.zero_mae_g, 2), share(r.skill_vs_zero), fmt(r.n_items),
    ]);
    nodes.push(el("section", { class: "card", id: "accuracy-published" }, el("h2", { text: "Published numbers, on other items" }),
      el("p", { class: "muted", text: "Measured on other plates or with other inputs: compare the skill over \"predict 0\", not raw grams." }),
      table(["Method", "Needs", "MAE g", "Predict-0 MAE g", "Skill", "Dishes"], rows, 2, true),
      notes(report.published, (r) => r.name)));
  }
  if (report.dishday) {
    const dd = report.dishday;
    const classes = ["ok", "portion", "preference", "insufficient_data"];
    const recall = Object.entries(dd.recall_by_class).map(([k, v]) => [k, share(v)]);
    const seen = classes.filter((c) => dd.confusion[c] || Object.values(dd.confusion).some((row) => row[c]));
    const confusion = seen.map((truth) => [truth, ...seen.map((pred) => String((dd.confusion[truth] || {})[pred] || 0))]);
    nodes.push(el("section", { class: "card", id: "accuracy-dishday" }, el("h2", { text: "Diagnosis vs the scale, per dish-day" }),
      el("div", { class: "kpis" },
        kpi(pct(dd.diagnosis_agreement), `same diagnosis as the scale (${dd.n_labeled} dish-days)`),
        kpi(pct(dd.always_ok_agreement), "baseline: always say \"ok\""),
        kpi(`${fmt(dd.mean_left_err_g_per_tray, 1)} g`, "error of the dish-day mean waste, per tray")),
      table(["Diagnosis", "Recall"], recall, 1),
      el("p", { class: "muted", text: "Rows: diagnosis from the scale. Columns: diagnosis from the model." }),
      table(["Scale / model", ...seen], confusion, 1)));
  }
  if (report.sampling) {
    const rows = report.sampling.points.map((pt) => [pt.k, fmt(pt.mean_abs_err_g_per_tray, 1), fmt(pt.p90_abs_err_g_per_tray, 1), pct(pt.diagnosis_agreement)]);
    nodes.push(el("section", { class: "card", id: "accuracy-sampling" }, el("h2", { text: "How many trays to photograph" }),
      el("p", { text: report.sampling.conclusion }),
      table(["Trays per dish-day", "Mean error g/tray", "P90 error g/tray", "Same diagnosis"], rows, 0)));
  }
  if (report.tournament.length) {
    const rows = report.tournament.map((r) => [
      r.winner ? `${r.model} (best)` : r.model, r.n_trays, r.mae_g === null ? "-" : fmt(r.mae_g, 1),
      usd(r.cost_per_tray_usd), ms(r.latency_p50_ms), pct(r.failure_rate),
    ]);
    nodes.push(el("section", { class: "card", id: "accuracy-tournament" }, el("h2", { text: "Model tournament" }),
      table(["Model", "Trays", "MAE g", "Cost / tray", "Latency p50", "Failed"], rows, 1, true),
      notes(report.tournament, (r) => r.model)));
  }
  if (report.own_plates) {
    const op = report.own_plates;
    const rows = Object.entries(op.modes).map(([name, m]) => [name, m.n_items, fmt(m.mae_g, 1), fmt(m.mae_pct, 1)]);
    nodes.push(el("section", { class: "card", id: "accuracy-own-plates" }, el("h2", { text: "Our own weighed plates" }),
      el("p", { class: "muted", text: `${op.n_trays} trays, ${op.n_items} dishes${op.note ? ` - ${op.note}` : ""}` }),
      table(["Mode", "Dishes", "MAE g", "MAE p.p. of portion"], rows, 1, true)));
  }
  show(...nodes);
}

/* ---------- menu ---------- */

function dishFormRow() {
  const courses = ["first", "second", "side", "bread", "other"];
  const row = el("div", { class: "dish-form-row" },
    el("label", { class: "wide" }, "Name", el("input", { type: "text", name: "name", maxLength: 80, placeholder: "Rice with chicken" })),
    el("label", {}, "Course", el("select", { name: "course" }, courses.map((c) => el("option", { value: c, text: c })))),
    el("label", {}, "Portion, g", el("input", { type: "number", name: "portion_g", min: 1, step: 1, value: 150 })),
    el("label", {}, "Cost, USD", el("input", { type: "number", name: "cost", min: 0, step: 0.01, placeholder: "optional" })));
  return row;
}

function menuTable(menu) {
  return table(["Dish", "Course", "Portion"], menu.dishes.map((d) => [d.name, d.course, `${fmt(d.portion_g)} g`]), 2);
}

async function renderMenu() {
  const show = screen();
  show(el("h1", { text: "Menu" }), loading());
  let days;
  try {
    days = await api("/api/days");
  } catch (err) {
    show(el("h1", { text: "Menu" }), banner(err.message, "error"));
    return;
  }
  const flicDays = days.filter((d) => d.split !== "live");
  if (!state.menuDay || !flicDays.some((d) => d.day === state.menuDay)) state.menuDay = flicDays.length ? flicDays[0].day : null;
  const menuBox = el("div", {});
  async function loadMenu(day) {
    menuBox.replaceChildren(loading());
    try {
      const menu = await api(`/api/menu?day=${encodeURIComponent(day)}`);
      menuBox.replaceChildren(
        menuTable(menu),
        menu.reference_image_url
          ? el("div", {}, el("h2", { text: "Reference tray" }), el("img", { class: "ref-img", src: menu.reference_image_url, alt: `Reference tray for ${day}` }))
          : null);
    } catch (err) {
      menuBox.replaceChildren(banner(err.message, "error"));
    }
  }

  const rows = el("div", {}, dishFormRow());
  const refInput = el("input", { type: "file", accept: "image/*", id: "live-ref" });
  const formStatus = el("div", {});
  const saveBtn = el("button", { type: "submit", text: "Save live menu" });
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    formStatus.replaceChildren();
    const dishes = [...rows.children].map((r) => {
      const get = (n) => r.querySelector(`[name=${n}]`).value;
      const item = { name: get("name").trim(), course: get("course"), portion_g: Number(get("portion_g")) };
      if (get("cost") !== "") item.cost_per_portion = Number(get("cost"));
      return item;
    }).filter((d) => d.name);
    if (!dishes.length) { formStatus.replaceChildren(banner("Add at least one dish with a name.", "error")); return; }
    if (!refInput.files[0]) { formStatus.replaceChildren(banner("Choose the reference tray photo.", "error")); return; }
    saveBtn.disabled = true;
    try {
      const body = new FormData();
      body.append("dishes", JSON.stringify(dishes));
      body.append("reference", await prepareImage(refInput.files[0]), "reference.jpg");
      const menu = await api("/api/menu/live", { method: "PUT", body });
      formStatus.replaceChildren(banner(`Saved ${menu.dishes.length} dish(es). Pick "Live menu" at the Station.`), menuTable(menu));
    } catch (err) {
      formStatus.replaceChildren(banner(err.message, "error"));
    } finally {
      saveBtn.disabled = false;
    }
  } },
    el("h2", { text: "Live menu" }),
    el("p", { class: "muted", text: "Your own menu for today: dishes, standard portions and one photo of a reference tray with full portions." }),
    el("p", { class: "muted", text: "Saving different dishes starts a new live day: earlier live scans are archived. The live menu and scans stay on this server only; on the hosted demo they are lost when it restarts." }),
    rows,
    el("div", { class: "row", style: "margin-top:8px" },
      el("button", { type: "button", class: "secondary", text: "Add dish", onclick: () => { if (rows.children.length < 12) rows.append(dishFormRow()); } }),
      el("label", {}, "Reference tray photo", refInput),
      saveBtn),
    formStatus);

  show(
    el("h1", { text: "Menu" }),
    el("section", { class: "card" },
      el("h2", { text: "FLIC canteen day" }),
      flicDays.length ? select(flicDays.map((d) => [d.day, d.day]), state.menuDay, (v) => { state.menuDay = v; loadMenu(v); }, "Day") : null,
      menuBox),
    form);
  if (state.menuDay) loadMenu(state.menuDay);
}

/* ---------- router ---------- */

async function route() {
  navSeq += 1; /* screens still loading for the previous route stop drawing */
  const show = screen();
  const hash = location.hash.replace(/^#/, "") || "station";
  const [name, ...rest] = hash.split("/");
  let arg = rest.join("/");
  try { arg = decodeURIComponent(arg); } catch (_) { /* malformed escape: use the raw text */ }
  document.querySelectorAll("#nav a").forEach((a) => {
    const active = a.dataset.route === name || (name === "dish" && a.dataset.route === "dashboard");
    a.classList.toggle("active", active);
  });
  const screens = { station: renderStation, dashboard: renderDashboard, menu: renderMenu, accuracy: renderAccuracy, dish: () => renderDish(arg) };
  const render = screens[name];
  if (!render) { location.hash = "#station"; return; }
  window.scrollTo(0, 0);
  try {
    await render();
  } catch (err) {
    show(banner(String(err.message || err), "error"));
  }
}

/* The footer's privacy line follows the server's settings: where photos go, and whether they are kept. */
async function photoNote() {
  const note = document.getElementById("photo-note");
  if (!note) return;
  try {
    const health = await api("/health");
    const sent = health.mock
      ? "Mock mode: tray photos are not sent to any model."
      : `Tray photos are sent to the model provider (${health.model_host || health.provider}) for the estimate.`;
    const kept = health.keep_photos
      ? "Photos of live-menu scans are kept on this server."
      : "They are not stored.";
    note.textContent = `${sent} ${kept} Frame the tray only - no faces.`;
  } catch (_) { /* keep the static text */ }
}

window.addEventListener("hashchange", route);
route();
photoNote();
