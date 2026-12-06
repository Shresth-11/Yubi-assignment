// Number and date formatting. Indian digit grouping for money (₹10,38,456.12),
// fixed decimals for prices and yields so columns line up.

const inrFmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const intFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const minus = (s) => s.replace("-", "−");

export const inr = (x) => minus("₹" + inrFmt.format(x)).replace("₹−", "−₹");
export const whole = (x) => intFmt.format(x);

// Desk shorthand for big rupee amounts: 1 cr, 3.59 L.
export function short(x) {
  const a = Math.abs(x);
  if (a >= 1e7) return `${+(x / 1e7).toFixed(2)} cr`;
  if (a >= 1e5) return `${+(x / 1e5).toFixed(2)} L`;
  return inrFmt.format(x);
}
export const fixed = (x, dp = 4) => minus(x.toFixed(dp));
export const pct = (x, dp = 4) => fixed(x, dp) + "%";
export const bp = (x, dp = 1) => fixed(x, dp) + " bp";

export function parseISO(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function longDate(iso) {
  const d = parseISO(iso);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

export function shortDate(iso) {
  const d = parseISO(iso);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${String(d.getUTCFullYear()).slice(2)}`;
}

export const daysBetween = (a, b) => Math.round((parseISO(b) - parseISO(a)) / 86400000);

export function todayISO() {
  const now = new Date();
  const d = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()));
  while (d.getUTCDay() === 0 || d.getUTCDay() === 6) d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}
