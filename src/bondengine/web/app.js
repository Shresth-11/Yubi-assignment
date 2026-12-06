// bondcalc front end. Plain ES modules, served as-is; no build step.

import { drawDemand, drawLadder, drawPriceYield } from "./charts.js";
import { daysBetween, fixed, inr, longDate, pct, todayISO, whole } from "./format.js";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// ------------------------------------------------------------------ plumbing

const meta = $("#status");
let version = "";
fetch("/api/health").then((r) => r.json()).then((h) => { version = h.version; meta.textContent = `v${version}`; }).catch(() => {});

function say(text, bad = false) {
  meta.textContent = text;
  meta.classList.toggle("bad", bad);
}

class ApiError extends Error {
  constructor(message, field) { super(message); this.field = field; }
}

async function api(path, body, signal) {
  const t0 = performance.now();
  let res;
  try {
    res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    say("server unreachable", true);
    throw new ApiError("Can't reach the server.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.error?.message ?? `HTTP ${res.status}`, data.error?.field);
  say(`v${version}, ${fixed(performance.now() - t0, 0)} ms`);
  return data;
}

const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function fieldError(form, field, message) {
  $$(".err", form).forEach((e) => { e.textContent = ""; });
  $$(".f.bad", form).forEach((f) => f.classList.remove("bad"));
  if (!field) return false;
  const key = { price: "quote", quote_value: "quote" }[field] ?? field;
  const slot = $(`.err[data-for="${key}"]`, form);
  if (!slot) return false;
  slot.textContent = message;
  slot.closest(".f")?.classList.add("bad");
  const more = slot.closest("[hidden]");
  if (more) reveal(more.id, true);
  return true;
}

function alertBox(id, message) {
  const el = $(id);
  el.textContent = message ?? "";
  el.hidden = !message;
}

function fillDl(dl, rows) {
  dl.replaceChildren();
  for (const r of rows.filter(Boolean)) {
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = r[0];
    dd.textContent = r[1];
    const o = r[2] ?? {};
    if (o.title) dt.title = o.title;
    if (o.neg) dd.className = "neg";
    if (o.sum) { dt.className = "sum"; dd.className = "sum"; }
    dl.append(dt, dd);
  }
}

// ------------------------------------------------------------------ tabs

const tabs = $$('[role="tab"]');
function selectTab(tab) {
  for (const t of tabs) {
    const on = t === tab;
    t.setAttribute("aria-selected", on);
    t.tabIndex = on ? 0 : -1;
    $(`#${t.getAttribute("aria-controls")}`).hidden = !on;
  }
  if (tab.id === "t-demand") runDemand();
  if (tab.id === "t-bond") redraw();
}
tabs.forEach((t, i) => {
  t.addEventListener("click", () => selectTab(t));
  t.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const next = tabs[(i + step + tabs.length) % tabs.length];
    next.focus();
    selectTab(next);
  });
});

// ------------------------------------------------------------------ price: ticket

const PRESETS = {
  gsec: { coupon_pct: 7.18, frequency: 2, issue_date: "2023-07-24", maturity_date: "2033-07-24", day_count: "30_360_bond_basis",
    ex_coupon_days: 0, face: 10000000, quote: ["yield", 6.58] },
  ncd: { coupon_pct: 8.75, frequency: 1, issue_date: "2025-03-28", maturity_date: "2030-03-28", day_count: "act_act_icma",
    ex_coupon_days: 15, face: 1000000, quote: ["clean_price", 101.15] },
  zero: { coupon_pct: 0, frequency: 1, issue_date: "2024-11-15", maturity_date: "2029-11-15", day_count: "act_365f",
    ex_coupon_days: 0, face: 500000, quote: ["yield", 7.4] },
  ust: { coupon_pct: 4.25, frequency: 2, issue_date: "2025-11-15", maturity_date: "2035-11-15", day_count: "act_act_icma",
    ex_coupon_days: 0, face: 1000000, quote: ["yield", 4.4] },
};
// Illustrative par curve, semi-annual, in percent.
const CURVE = [[0.25, 5.6], [1, 5.85], [2, 6.05], [3, 6.2], [5, 6.38], [7, 6.5], [10, 6.62], [30, 6.95]];

const ticket = $("#ticket");
const F = ticket.elements;
const QUOTES = ["yield", "clean_price", "z_spread"];
let driver = "yield";

function reveal(id, show) {
  const box = $(`#${id}`);
  box.hidden = !show;
  $(`[aria-controls="${id}"]`)?.setAttribute("aria-expanded", show);
}
$("#toggle-terms").addEventListener("click", () => reveal("terms-more", $("#terms-more").hidden));
$("#toggle-curve").addEventListener("click", () => reveal("curve-box", $("#curve-box").hidden));

// Face value is shown with Indian grouping while you are not typing in it.
const faceRaw = () => F.face.value.replace(/[,\s]/g, "");
F.face.addEventListener("focus", () => { F.face.value = faceRaw(); });
F.face.addEventListener("blur", () => {
  const v = Number(faceRaw());
  if (v > 0) F.face.value = whole(v);
});

function setDriver(type) {
  driver = type;
  for (const q of $$(".q")) q.classList.toggle("driver", q.dataset.quote === type);
}

function syncCurveState() {
  const on = F.use_curve.checked;
  $('.q[data-quote="z_spread"]').classList.toggle("off", !on);
  F.q_z_spread.disabled = !on;
  if (!on) {
    F.q_z_spread.value = "";
    if (driver === "z_spread") setDriver("yield");
  }
  $("#toggle-curve").textContent = on ? "Curve (on)" : "Curve";
}

function applyPreset(name) {
  const p = PRESETS[name];
  for (const [k, v] of Object.entries(p)) if (k !== "quote") F[k].value = v;
  F.business_day_convention.value = "following";
  F.coupon_basis.value = "fixed";
  F.redemption.value = 100;
  F.first_coupon_date.value = "";
  F.holidays.value = "";
  F.end_of_month.checked = true;
  F.face.value = whole(p.face);
  const [type, value] = p.quote;
  for (const q of QUOTES) F[`q_${q}`].value = "";
  F[`q_${type}`].value = value;
  setDriver(type);
}

function pointChip(box, tenor = "", rate = "") {
  const chip = document.createElement("span");
  chip.className = "pt";
  chip.innerHTML = `<input inputmode="decimal" aria-label="Tenor, years" title="tenor (y)"><input inputmode="decimal" aria-label="Rate, %" title="rate %"><button type="button" aria-label="Remove point">×</button>`;
  const [t, r] = $$("input", chip);
  t.value = tenor;
  r.value = rate;
  $("button", chip).addEventListener("click", () => { chip.remove(); reprice(); });
  box.insertBefore(chip, $(".add-pt", box));
}

function readBond() {
  const bond = {
    coupon_pct: F.coupon_pct.value, frequency: F.frequency.value,
    issue_date: F.issue_date.value, maturity_date: F.maturity_date.value,
    day_count: F.day_count.value, business_day_convention: F.business_day_convention.value,
    coupon_basis: F.coupon_basis.value, ex_coupon_days: F.ex_coupon_days.value || 0,
    redemption: F.redemption.value || 100, face: faceRaw() || 100,
    end_of_month: F.end_of_month.checked, holidays: F.holidays.value,
  };
  if (F.first_coupon_date.value) bond.first_coupon_date = F.first_coupon_date.value;
  return bond;
}

function readRequest() {
  const body = {
    bond: readBond(),
    settlement_date: F.settlement_date.value,
    quote: { type: driver, value: F[`q_${driver}`].value },
  };
  if (F.use_curve.checked) {
    const pts = $$("#curve-points .pt").map((c) => $$("input", c).map((i) => i.value.trim())).filter(([t, r]) => t || r);
    body.curve = { type: F.curve_type.value, interpolation: F.curve_interp.value,
      tenors: pts.map((p) => p[0]), rates_pct: pts.map((p) => p[1]) };
  }
  return body;
}

// ------------------------------------------------------------------ price: request and render

let lastBond = null;
let inflight = null;
let showAllFlows = false;

async function priceBond() {
  inflight?.abort();
  inflight = new AbortController();
  try {
    const r = await api("/api/price", readRequest(), inflight.signal);
    fieldError(ticket, null);
    alertBox("#bond-alert", null);
    lastBond = r;
    fillSolved(r);
    redraw();
  } catch (err) {
    if (err.name === "AbortError") return;
    const placed = fieldError(ticket, err.field, err.message);
    alertBox("#bond-alert", placed ? null : err.message);
  }
}

// Put the solved numbers into the two fields you didn't type in.
function fillSolved(r) {
  const solved = { yield: r.yield_pct, clean_price: r.clean_price, z_spread: r.curve?.z_spread_bp };
  for (const q of QUOTES) {
    if (q === driver) continue;
    const input = F[`q_${q}`];
    if (document.activeElement === input) continue;
    input.value = solved[q] === undefined ? "" : fixed(solved[q], q === "z_spread" ? 1 : 4).replace("−", "-");
  }
}

function redraw() {
  const r = lastBond;
  if (!r || $("#tab-bond").hidden) return;
  drawLadder($("#ladder-svg"), r);
  drawPriceYield($("#py-svg"), r);

  const since = daysBetween(r.current_period.start, r.settlement_date);
  const to = daysBetween(r.settlement_date, r.current_period.end);
  fillDl($("#nums-left"), [
    ["Clean", fixed(r.clean_price, 4)],
    r.ex_coupon
      ? ["Accrued (ex, " + to + "d)", fixed(r.accrued, 4), { neg: true, title: "Settling inside the ex-coupon window: the seller keeps the next coupon, so the buyer is paid back interest for the remaining days." }]
      : ["Accrued (" + since + "d)", fixed(r.accrued, 4), { title: `Interest from ${longDate(r.current_period.start)} to settlement, owed to the seller.` }],
    ["Dirty", fixed(r.dirty_price, 4)],
    ["Accrued ₹", inr(r.accrued_amount), { neg: r.accrued < 0 }],
    ["Consideration ₹", inr(r.settlement_amount), { sum: true, title: "What the buyer pays on settlement: dirty price times face / 100." }],
  ]);
  const c = r.curve;
  fillDl($("#nums-right"), [
    ["Mod duration", fixed(r.modified_duration, 4), { title: "% change in price for a 1% (100 bp) move in yield." }],
    ["Mac duration", fixed(r.macaulay_duration, 3) + " y"],
    ["Convexity", fixed(r.convexity, 2)],
    ["DV01 ₹", inr(r.dv01_amount), { title: "Change in value on this face for a 1 bp move in yield." }],
    ["Yield elasticity", fixed(r.yield_elasticity, 4), { title: "% change in price for a 1% relative change in yield (dP/P ÷ dy/y)." }],
    c && ["Curve price", fixed(c.curve_clean_price, 4), { title: "Clean price discounting on the zero curve with no spread." }],
    c && ["Spread DV01 ₹", inr(c.spread_dv01 * r.face / 100)],
  ]);

  const n = r.cashflows.length;
  $("#ladder-cap").textContent =
    `${n} payment${n === 1 ? "" : "s"} left. Bar = amount paid, filled part = PV at ${pct(r.yield_pct, 2)}. Hover a bar for details.`;
  drawFlows(r);
}

function drawFlows(r) {
  const scale = r.face / 100;
  const curve = Boolean(r.curve);
  const limit = showAllFlows ? r.cashflows.length : 10;
  $("#flows").innerHTML = `<thead><tr><th>Pay date</th><th>Coupon ₹</th><th>Principal ₹</th><th>DF</th>${curve ? "<th>Curve DF</th>" : ""}<th>PV ₹</th></tr></thead><tbody>` +
    r.cashflows.slice(0, limit).map((f) => `<tr><td title="accrues ${longDate(f.accrual_start)} to ${longDate(f.accrual_end)}">${longDate(f.payment_date)}</td>
      <td>${f.coupon ? inr(f.coupon * scale).slice(1) : ""}</td><td>${f.principal ? inr(f.principal * scale).slice(1) : ""}</td>
      <td>${fixed(f.discount_factor, 6)}</td>${curve ? `<td>${fixed(f.curve_discount_factor, 6)}</td>` : ""}
      <td>${inr(f.present_value).slice(1)}</td></tr>`).join("") + "</tbody>";
  const more = $("#flows-more");
  more.hidden = r.cashflows.length <= 10;
  more.textContent = showAllFlows ? "fewer" : `all ${whole(r.cashflows.length)} rows`;
}
$("#flows-more").addEventListener("click", () => { showAllFlows = !showAllFlows; drawFlows(lastBond); });

// ------------------------------------------------------------------ price: events

const reprice = debounce(priceBond, 160);

ticket.addEventListener("input", (e) => {
  const q = e.target.closest(".q");
  if (q) setDriver(q.dataset.quote);
  reprice();
});
ticket.addEventListener("change", (e) => {
  if (e.target.name === "use_curve") syncCurveState();
  reprice();
});
ticket.addEventListener("submit", (e) => { e.preventDefault(); priceBond(); });

// Arrow keys nudge a quote: 1 bp of yield or spread, 0.01 of price. Shift for 10x.
const STEP = { yield: 0.01, clean_price: 0.01, z_spread: 1 };
for (const q of $$(".q")) {
  const input = $("input", q);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); setDriver(q.dataset.quote); priceBond(); return; }
    const dir = { ArrowUp: 1, ArrowDown: -1 }[e.key];
    if (!dir) return;
    e.preventDefault();
    const type = q.dataset.quote;
    const dp = type === "z_spread" ? 1 : 4;
    const v = Number(input.value || 0) + dir * STEP[type] * (e.shiftKey ? 10 : 1);
    input.value = v.toFixed(dp);
    setDriver(type);
    priceBond();
  });
}

$("#preset").addEventListener("change", (e) => { applyPreset(e.target.value); showAllFlows = false; priceBond(); });
window.addEventListener("resize", debounce(redraw, 120));

// ------------------------------------------------------------------ book

const bookCsv = $("#book-csv");
let lastBook = null;

$("#book-cols").addEventListener("click", () => reveal("cols", $("#cols").hidden));
$("#book-file").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (file) bookCsv.value = await file.text();
});
$("#book-sample").addEventListener("click", async () => {
  const res = await fetch("/api/sample?n=5000");
  bookCsv.value = await res.text();
});

$("#book-run").addEventListener("click", async () => {
  const button = $("#book-run");
  if (!bookCsv.value.trim()) {
    alertBox("#book-alert", "Nothing to price. Paste a CSV, open a file, or load the samples.");
    return;
  }
  button.disabled = true;
  try {
    const out = await api("/api/batch", { csv: bookCsv.value });
    alertBox("#book-alert", null);
    lastBook = out;
    renderBook(out);
  } catch (err) {
    alertBox("#book-alert", err.message);
  } finally {
    button.disabled = false;
  }
});

function renderBook(out) {
  const bad = out.results.filter((r) => r.status !== "ok");
  const shown = out.results.slice(0, 50);
  $("#book-out").innerHTML = `
    <p class="book-sum"><b>${whole(out.rows - out.errors)}/${whole(out.rows)}</b> priced in ${fixed(out.elapsed_ms, 0)} ms
      (${whole(out.rows / (out.elapsed_ms / 1000))} rows/s)${bad.length ? `, <span class="red">${whole(bad.length)} rejected</span>` : ""}.
      <button type="button" class="plain" id="book-download">Download CSV</button></p>
    <div class="scroll"><table class="t">
      <thead><tr><th>ID</th><th>Settle</th><th>Yield %</th><th>Clean</th><th>Accrued</th><th>Mod dur</th><th>Convexity</th><th>DV01</th></tr></thead>
      <tbody>${shown.map(bookRow).join("")}</tbody></table></div>
    ${out.rows > 50 ? `<p class="note">First 50 rows; the download has all ${whole(out.rows)}.</p>` : ""}
    ${bad.length ? `<h3 class="sub">Rejected</h3><table class="t">
      <tbody>${bad.slice(0, 500).map((r) => `<tr class="bad"><td>${esc(r.id)}</td><td class="msg">${esc(r.message)}</td></tr>`).join("")}</tbody></table>` : ""}`;
  $("#book-download").addEventListener("click", downloadBook);
}

function bookRow(r) {
  if (r.status !== "ok") return `<tr class="bad"><td>${esc(r.id)}</td><td colspan="7" class="msg">${esc(r.message)}</td></tr>`;
  return `<tr><td>${esc(r.id)}</td><td>${longDate(r.settlement_date)}</td><td>${fixed(r.yield_pct, 4)}</td>
    <td>${fixed(r.clean_price, 4)}</td><td>${fixed(r.accrued, 4)}</td><td>${fixed(r.modified_duration, 3)}</td>
    <td>${fixed(r.convexity, 2)}</td><td>${fixed(r.dv01, 5)}</td></tr>`;
}

function downloadBook() {
  const cols = ["id", "settlement_date", "status", "yield_pct", "clean_price", "dirty_price", "accrued",
    "macaulay_duration", "modified_duration", "convexity", "dv01", "message"];
  const cell = (v) => (/[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : v);
  const lines = [cols.join(","), ...lastBook.results.map((r) => cols.map((c) => cell(r[c] ?? "")).join(","))];
  const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  Object.assign(document.createElement("a"), { href: url, download: "priced-book.csv" }).click();
  URL.revokeObjectURL(url);
}

// ------------------------------------------------------------------ demand

const demandForm = $("#demand-form");
const OFFERS = [[98.5, 1180], [99.0, 985], [99.5, 860], [100.0, 705], [100.4, 615], [100.75, 545]];

function offerRow(price = "", amount = "") {
  const tr = document.createElement("tr");
  tr.innerHTML = `<td><input inputmode="decimal" aria-label="Offer price"></td><td><input inputmode="decimal" aria-label="Amount taken, crore"></td><td><button type="button" aria-label="Remove row">×</button></td>`;
  const [p, a] = $$("input", tr);
  p.value = price;
  a.value = amount;
  $("button", tr).addEventListener("click", () => { tr.remove(); runDemand(); });
  $("#demand-table tbody").appendChild(tr);
}

async function runDemand() {
  const obs = $$("#demand-table tbody tr").map((tr) => $$("input", tr).map((i) => i.value.trim()))
    .filter(([p, a]) => p && a).map(([p, a]) => ({ price: Number(p), amount: Number(a) }));
  const target = demandForm.elements.target_amount.value.trim();
  const body = { observations: obs, target_amount: target || null };
  if (lastBond) {
    body.bond = readBond();
    body.settlement_date = F.settlement_date.value;
  }
  try {
    const fit = await api("/api/demand", body);
    fieldError(demandForm, null);
    alertBox("#demand-alert", null);
    renderDemand(obs, fit, Number(target));
  } catch (err) {
    const placed = fieldError(demandForm, err.field, err.message);
    alertBox("#demand-alert", placed ? null : err.message);
  }
}

function renderDemand(obs, fit, target) {
  const answer = $("#demand-answer");
  if (!fit.downward_sloping) {
    answer.textContent = "Demand goes up with price in these rows, so nothing clears. Probably a typo.";
  } else if (fit.clearing_price && target) {
    const y = fit.clearing_yield_pct !== undefined ? ` (YTM ${pct(fit.clearing_yield_pct, 2)})` : "";
    answer.textContent = `₹${whole(target)} cr clears at about ${fixed(fit.clearing_price, 2)}${y}.`;
  } else {
    answer.textContent = "";
  }
  const [lo, hi] = fit.ci95;
  fillDl($("#nums-demand"), [
    ["Elasticity", fixed(fit.elasticity, 2), { title: "% change in amount taken for a 1% change in offer price, from ln Q = a + e ln P." }],
    ["95% CI", `${fixed(lo, 1)} to ${fixed(hi, 1)}`],
    ["R²", fixed(fit.r_squared, 3)],
    ["n", String(fit.n)],
  ]);
  drawDemand($("#demand-svg"), obs, fit, target);
}

demandForm.addEventListener("input", debounce(runDemand, 200));
demandForm.addEventListener("submit", (e) => e.preventDefault());
$("#add-offer").addEventListener("click", () => offerRow());

// ------------------------------------------------------------------ start

const points = $("#curve-points");
const addPt = Object.assign(document.createElement("button"), { type: "button", className: "add-pt", textContent: "+ point" });
addPt.addEventListener("click", () => pointChip(points));
points.appendChild(addPt);
CURVE.forEach(([t, r]) => pointChip(points, t, r));
OFFERS.forEach(([p, a]) => offerRow(p, a));

applyPreset("gsec");
F.settlement_date.value = todayISO();
syncCurveState();
priceBond();
