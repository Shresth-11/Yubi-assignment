// Hand-drawn SVG charts. No chart library: each picture is small, and drawing
// it directly keeps every mark deliberate.

import { daysBetween, fixed, inr, longDate, parseISO, pct, short, whole } from "./format.js";

const NS = "http://www.w3.org/2000/svg";
const C = {
  ink: "#1c2541", soft: "#5b6377", rule: "#dadde4", ruleSoft: "#eceef2",
  green: "#1f4fbf", pale: "#c8d4f0", wash: "#eef2fb", stamp: "#b3261e",
};

function el(name, attrs = {}, parent) {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

function text(parent, x, y, str, attrs = {}) {
  const t = el("text", { x, y, fill: C.soft, "font-size": 11.5, ...attrs }, parent);
  t.textContent = str;
  return t;
}

function reset(svg, width, height) {
  svg.replaceChildren();
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("font-family", "Fira Sans, sans-serif");
}

function niceTicks(lo, hi, target = 5) {
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= target + 1);
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) ticks.push(+v.toFixed(10));
  return ticks;
}

// ------------------------------------------------------------------ tooltip

const tip = () => document.getElementById("tip");

function showTip(evt, html) {
  const t = tip();
  t.innerHTML = html;
  t.hidden = false;
  const pad = 14;
  const { innerWidth: w } = window;
  const r = t.getBoundingClientRect();
  let x = evt.clientX + pad;
  if (x + r.width > w - 8) x = evt.clientX - r.width - pad;
  t.style.left = `${x}px`;
  t.style.top = `${evt.clientY - r.height - 10}px`;
}

const hideTip = () => { tip().hidden = true; };

// ------------------------------------------------------------------ cash-flow ladder

/**
 * One bar per payment. The outline is the amount paid on that date; the
 * solid part is what that payment is worth at settlement. The redemption bar
 * is drawn broken, otherwise it would flatten every coupon to a sliver.
 */
export function drawLadder(svg, r) {
  const width = Math.max(svg.parentElement.clientWidth, 320);
  const height = 210;
  const m = { top: 30, right: 4, bottom: 26, left: 4 };
  const plotW = width - m.left - m.right;
  const plotH = height - m.top - m.bottom;
  reset(svg, width, height);

  const flows = r.cashflows;
  const start = r.current_period.start;
  const end = flows[flows.length - 1].payment_date;
  const span = Math.max(daysBetween(start, end), 1);
  const x = (iso) => m.left + (daysBetween(start, iso) / span) * plotW;
  const base = m.top + plotH;

  const scale = r.face / 100;
  const maxCoupon = Math.max(0, ...flows.map((f) => f.coupon * scale));
  const hasCoupons = maxCoupon > 0;
  const couponH = plotH * 0.42;
  const barW = Math.min(16, Math.max(1.5, (plotW / flows.length) * 0.55));

  const defs = el("defs", {}, svg);
  const hatch = el("pattern", { id: "hatch", width: 5, height: 5, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
  el("rect", { width: 5, height: 5, fill: C.wash }, hatch);
  el("line", { x1: 0, y1: 0, x2: 0, y2: 5, stroke: C.pale, "stroke-width": 2 }, hatch);
  const hatchRed = el("pattern", { id: "hatch-red", width: 5, height: 5, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
  el("line", { x1: 0, y1: 0, x2: 0, y2: 5, stroke: "#e8b4b0", "stroke-width": 2 }, hatchRed);

  // Year ticks
  const y0 = parseISO(start).getUTCFullYear() + 1;
  const y1 = parseISO(end).getUTCFullYear();
  const years = y1 - y0 + 1;
  const every = years > 40 ? 10 : years > 18 ? 5 : years > 9 ? 2 : 1;
  for (let y = y0; y <= y1; y++) {
    const xi = x(`${y}-01-01`);
    el("line", { x1: xi, x2: xi, y1: base, y2: base + (y % every === 0 ? 6 : 3), stroke: C.rule }, svg);
    if (y % every === 0) text(svg, xi, base + 19, String(y), { "text-anchor": "middle" });
  }
  el("line", { x1: m.left, x2: width - m.right, y1: base, y2: base, stroke: C.ink }, svg);

  // Accrued interest belongs to the seller: hatch the elapsed part of the period.
  const xs = x(r.settlement_date);
  const accH = hasCoupons ? couponH * 0.6 : 14;
  if (!r.ex_coupon && r.accrued > 0 && xs - x(start) > 2) {
    el("rect", { x: x(start), y: base - accH, width: xs - x(start), height: accH, fill: "url(#hatch)" }, svg);
    if (xs - x(start) > 44) text(svg, x(start) + 3, base - accH - 5, "accrued");
  }
  if (r.ex_coupon) {
    // The coupon on the current period end goes to the seller: show it as a
    // dashed outline so it is clear why the buyer pays negative accrued.
    const xe = x(r.current_period.end);
    const regular = flows.find((f) => f.coupon > 0);
    const h = regular ? (regular.coupon * scale / maxCoupon) * couponH : accH;
    el("rect", { x: xs, y: base - 10, width: Math.max(xe - xs, 1), height: 10, fill: "url(#hatch-red)" }, svg);
    el("rect", { x: xe - barW / 2, y: base - h, width: barW, height: h, fill: "none", stroke: C.stamp, "stroke-dasharray": "3 2" }, svg);
    const right = xe < width * 0.6;
    text(svg, xe + (right ? barW : -barW), base - h - 8, `ex: ${longDate(r.current_period.end)} coupon stays with seller`,
      { fill: C.stamp, "text-anchor": right ? "start" : "end" });
  }

  // Settlement marker
  el("line", { x1: xs, x2: xs, y1: m.top - 22, y2: base, stroke: C.ink, "stroke-dasharray": "2 3" }, svg);
  const anchor = xs > width * 0.75 ? "end" : "start";
  text(svg, xs + (anchor === "start" ? 5 : -5), m.top - 13, `settle ${longDate(r.settlement_date)}`, { fill: C.ink, "text-anchor": anchor });

  // Bars
  const hits = el("g", {}, svg);
  for (const f of flows) {
    const xi = x(f.payment_date);
    const amount = f.amount;
    const isRedemption = f.principal > 0;
    let h;
    if (!hasCoupons) h = plotH;
    else if (isRedemption) h = plotH;
    else h = (f.coupon * scale / maxCoupon) * couponH;

    el("rect", { x: xi - barW / 2, y: base - h, width: barW, height: h, fill: C.wash, stroke: C.pale, "stroke-width": barW > 3 ? 1 : 0 }, svg);
    const pvH = h * (f.present_value / amount);
    el("rect", { x: xi - barW / 2, y: base - pvH, width: barW, height: pvH, fill: C.green }, svg);

    if (isRedemption && hasCoupons) {
      // Break marks: this bar is not to scale.
      const yb = base - h * 0.55;
      for (const dy of [0, 6]) {
        el("line", { x1: xi - barW, x2: xi + barW, y1: yb + dy + 3, y2: yb + dy - 3, stroke: "#fff", "stroke-width": 3 }, svg);
      }
      const txt = `₹${short(f.principal * scale)} + ${short(f.coupon * scale)}`;
      const a = xi > width - 160 ? "end" : "middle";
      text(svg, a === "end" ? xi + barW / 2 : xi, base - h - 8, txt, { fill: C.ink, "text-anchor": a });
    } else if (isRedemption) {
      text(svg, xi, base - h - 8, `₹${short(amount)}`, { fill: C.ink, "text-anchor": xi > width - 80 ? "end" : "middle" });
    }

    const hit = el("rect", { x: xi - Math.max(barW, 8) / 2, y: m.top, width: Math.max(barW, 8), height: plotH, fill: "transparent" }, hits);
    hit.addEventListener("mousemove", (evt) => showTip(evt,
      `<b>${longDate(f.payment_date)}</b><br>` +
      (f.coupon ? `Coupon ${inr(f.coupon * scale)}<br>` : "") +
      (f.principal ? `Redemption ${inr(f.principal * scale)}<br>` : "") +
      `PV ${inr(f.present_value)}, DF ${fixed(f.discount_factor, 6)}`));
    hit.addEventListener("mouseleave", hideTip);
  }
  svg.appendChild(hits);

  const accrued = Math.abs(r.accrued_amount);
  const days = daysBetween(r.current_period.start, r.settlement_date);
  svg.setAttribute("aria-label",
    `${flows.length} payments from ${longDate(flows[0].payment_date)} to ${longDate(end)}. ` +
    `Accrued interest ${inr(accrued)} over ${days} days.`);
}

// ------------------------------------------------------------------ price / yield

export function drawPriceYield(svg, r) {
  const width = Math.max(svg.parentElement.clientWidth, 300);
  const height = 230;
  const m = { top: 12, right: 8, bottom: 30, left: 44 };
  reset(svg, width, height);

  const pts = r.price_yield_curve;
  const ys = pts.map((p) => p[0]);
  const ps = pts.map((p) => p[1]);
  const slope = -r.dv01 * 100; // clean price change per 1 % of yield
  const tangent = (y) => r.clean_price + slope * (y - r.yield_pct);
  const loP = Math.min(...ps, tangent(ys[0]), tangent(ys[ys.length - 1]));
  const hiP = Math.max(...ps);
  const pTicks = niceTicks(loP, hiP, 5);
  const yTicks = niceTicks(ys[0], ys[ys.length - 1], 6);

  const sx = (v) => m.left + ((v - ys[0]) / (ys[ys.length - 1] - ys[0])) * (width - m.left - m.right);
  const pMin = Math.min(pTicks[0], loP), pMax = Math.max(pTicks[pTicks.length - 1], hiP);
  const sy = (v) => m.top + (1 - (v - pMin) / (pMax - pMin)) * (height - m.top - m.bottom);

  for (const t of pTicks) {
    el("line", { x1: m.left, x2: width - m.right, y1: sy(t), y2: sy(t), stroke: C.ruleSoft }, svg);
    text(svg, m.left - 8, sy(t) + 4, fixed(t, t % 1 ? 1 : 0), { "text-anchor": "end" });
  }
  for (const t of yTicks) {
    text(svg, sx(t), height - m.bottom + 18, `${fixed(t, t % 1 ? 1 : 0)}%`, { "text-anchor": "middle" });
  }
  el("line", { x1: m.left, x2: width - m.right, y1: height - m.bottom, y2: height - m.bottom, stroke: C.ink }, svg);

  const tl = [ys[0], ys[ys.length - 1]];
  el("line", { x1: sx(tl[0]), y1: sy(tangent(tl[0])), x2: sx(tl[1]), y2: sy(tangent(tl[1])), stroke: C.soft, "stroke-dasharray": "4 4" }, svg);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(2)},${sy(p[1]).toFixed(2)}`).join("");
  el("path", { d, fill: "none", stroke: C.green, "stroke-width": 1.75 }, svg);

  const cx = sx(r.yield_pct), cy = sy(r.clean_price);
  el("circle", { cx, cy, r: 3.5, fill: C.ink }, svg);
  const right = cx < width * 0.6;
  text(svg, cx + (right ? 10 : -10), cy - 10, `${fixed(r.clean_price, 3)} @ ${pct(r.yield_pct, 3)}`,
    { fill: C.ink, "text-anchor": right ? "start" : "end", "font-weight": 500 });
  text(svg, m.left - 8, height - m.bottom + 18, "y", { "text-anchor": "end", "font-size": 11 });
}

// ------------------------------------------------------------------ demand

export function drawDemand(svg, obs, fit, target) {
  const width = Math.min(Math.max(svg.parentElement.clientWidth, 320), 700);
  const height = 270;
  const m = { top: 26, right: 16, bottom: 38, left: 64 };
  reset(svg, width, height);

  const curve = fit.fitted_curve;
  const xsAll = [...obs.map((o) => o.price), ...curve.map((c) => c[0])];
  if (fit.clearing_price) xsAll.push(fit.clearing_price);
  const ysAll = [...obs.map((o) => o.amount), ...(target ? [target] : [])];
  const xT = niceTicks(Math.min(...xsAll), Math.max(...xsAll), 6);
  const yT = niceTicks(0, Math.max(...ysAll) * 1.1, 5);
  const xMin = Math.min(xT[0], ...xsAll), xMax = Math.max(xT[xT.length - 1], ...xsAll);
  const yMax = yT[yT.length - 1];
  const sx = (v) => m.left + ((v - xMin) / (xMax - xMin)) * (width - m.left - m.right);
  const sy = (v) => m.top + (1 - v / yMax) * (height - m.top - m.bottom);

  for (const t of yT) {
    el("line", { x1: m.left, x2: width - m.right, y1: sy(t), y2: sy(t), stroke: C.ruleSoft }, svg);
    text(svg, m.left - 8, sy(t) + 4, whole(t), { "text-anchor": "end" });
  }
  for (const t of xT) text(svg, sx(t), height - m.bottom + 18, fixed(t, t % 1 ? 1 : 0), { "text-anchor": "middle" });
  text(svg, width - m.right, height - 4, "offer price", { "text-anchor": "end", "font-size": 11 });
  text(svg, m.left - 8, 11, "taken, ₹ cr", { "text-anchor": "start", "font-size": 11 });

  const visible = curve.filter((c) => c[1] <= yMax * 1.02);
  if (visible.length > 1) {
    const d = visible.map((c, i) => `${i ? "L" : "M"}${sx(c[0]).toFixed(2)},${sy(c[1]).toFixed(2)}`).join("");
    el("path", { d, fill: "none", stroke: C.green, "stroke-width": 2 }, svg);
  }
  if (target && fit.clearing_price) {
    const cx = sx(fit.clearing_price), cy = sy(target);
    el("line", { x1: m.left, x2: cx, y1: cy, y2: cy, stroke: C.ink, "stroke-dasharray": "3 4" }, svg);
    el("line", { x1: cx, x2: cx, y1: cy, y2: height - m.bottom, stroke: C.ink, "stroke-dasharray": "3 4" }, svg);
    el("rect", { x: cx - 5, y: cy - 5, width: 10, height: 10, fill: C.ink }, svg);
  }
  for (const o of obs) {
    const dot = el("circle", { cx: sx(o.price), cy: sy(o.amount), r: 4, fill: "#fff", stroke: C.green, "stroke-width": 1.75 }, svg);
    dot.addEventListener("mousemove", (evt) => showTip(evt, `Offered at <b>${fixed(o.price, 2)}</b><br>Took ₹${whole(o.amount)} cr`));
    dot.addEventListener("mouseleave", hideTip);
  }
}

