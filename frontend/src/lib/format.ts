/** Formatting: IST times, Indian number grouping, signed percentages. */

const IST = "Asia/Kolkata";

const dateTimeFmt = new Intl.DateTimeFormat("en-IN", {
  timeZone: IST,
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const dateFmt = new Intl.DateTimeFormat("en-IN", { timeZone: IST, day: "2-digit", month: "short", year: "numeric" });
const timeFmt = new Intl.DateTimeFormat("en-IN", { timeZone: IST, hour: "2-digit", minute: "2-digit", hour12: false });
const intFmt = new Intl.NumberFormat("en-IN");
const inrFmt = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });

/** "03 Mar 2025, 10:30 IST". The API sends UTC ISO strings (with or without Z). */
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = parseUtc(iso);
  return Number.isNaN(d.getTime()) ? "–" : `${dateTimeFmt.format(d)} IST`;
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  return timeFmt.format(parseUtc(iso));
}

/** Calendar dates (YYYY-MM-DD) are already exchange dates: format without shifting. */
export function fmtDate(isoDate: string | null | undefined): string {
  if (!isoDate) return "–";
  const [y, m, d] = isoDate.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return "–";
  return dateFmt.format(new Date(Date.UTC(y, m - 1, d, 6, 0)));
}

export function parseUtc(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
}

export function fmtInt(n: number | null | undefined): string {
  return n === null || n === undefined ? "–" : intFmt.format(n);
}

export function fmtInr(n: number | null | undefined): string {
  return n === null || n === undefined ? "–" : inrFmt.format(n);
}

/** ₹ in crore / lakh where natural. */
export function fmtInrCompact(n: number | null | undefined): string {
  if (n === null || n === undefined) return "–";
  const a = Math.abs(n);
  if (a >= 1e7) return `₹${intFmt.format(Math.round((n / 1e7) * 100) / 100)} cr`;
  if (a >= 1e5) return `₹${intFmt.format(Math.round((n / 1e5) * 100) / 100)} lakh`;
  return fmtInr(n);
}

/** Log-return fraction -> "+1.04%". Always signed; "–" for missing. */
export function fmtPct(x: number | null | undefined, digits = 2): string {
  if (x === null || x === undefined || !Number.isFinite(x)) return "–";
  const v = x * 100;
  const s = Math.abs(v).toFixed(digits);
  if (Number(s) === 0) return `${(0).toFixed(digits)}%`;
  return `${v > 0 ? "+" : "−"}${s}%`;
}

export function fmtCi(lo: number | null | undefined, hi: number | null | undefined): string {
  if (lo === null || lo === undefined || hi === null || hi === undefined) return "–";
  return `[${fmtPct(lo)}, ${fmtPct(hi)}]`;
}

export function fmtScore(x: number | null | undefined, digits = 2): string {
  return x === null || x === undefined || !Number.isFinite(x) ? "–" : x.toFixed(digits);
}

export function fmtSigned(x: number | null | undefined, digits = 2): string {
  if (x === null || x === undefined || !Number.isFinite(x)) return "–";
  if (Number(Math.abs(x).toFixed(digits)) === 0) return (0).toFixed(digits);
  return `${x > 0 ? "+" : "−"}${Math.abs(x).toFixed(digits)}`;
}

export type Direction = "up" | "down" | "flat";

export function directionOf(x: number | null | undefined, eps = 0): Direction {
  if (x === null || x === undefined || !Number.isFinite(x) || Math.abs(x) <= eps) return "flat";
  return x > 0 ? "up" : "down";
}

/** media_lead_minutes = first filing time − first media time: positive means media came first. */
export function minutesLabel(lead: number | null | undefined): string {
  if (lead === null || lead === undefined) return "–";
  const a = Math.abs(lead);
  if (a < 1) return "media and filing in the same minute";
  const txt = a < 60 ? `${Math.round(a)} min` : a < 2880 ? `${(a / 60).toFixed(1)} h` : `${(a / 1440).toFixed(1)} days`;
  return lead > 0 ? `media ${txt} before the filing` : `media ${txt} after the filing`;
}

export function humanize(s: string | null | undefined): string {
  if (!s) return "–";
  const t = s.replace(/_/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** Publication time, or "date only" when the source gave no time of day (time_precision=approximate). */
export function fmtPublished(iso: string | null | undefined, precision: string | null | undefined): string {
  if (!iso) return "–";
  return precision === "approximate" ? `${fmtDate(iso.slice(0, 10))} (date only)` : fmtDateTime(iso);
}
