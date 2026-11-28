/** Small market widgets: sparklines, company avatars, sentiment and impact meters, live dot. */
import { useId } from "react";
import { fmtPct, fmtSigned } from "../lib/format";
import { Term } from "./Term";

const UP = "#1E8E3E";
const DOWN = "#D0342C";
const FLAT = "#8C8C8C";

/** Inline SVG sparkline of closes; colour follows first-to-last change. */
export function Sparkline({ values, width = 72, height = 24, className = "" }: { values: number[]; width?: number; height?: number; className?: string }) {
  const gid = useId();
  if (values.length < 2) return <span style={{ width, height }} className={`inline-block ${className}`} aria-hidden="true" />;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const step = width / (values.length - 1);
  const pts = values.map((v, i) => [i * step, height - 2 - ((v - lo) / span) * (height - 4)] as const);
  const line = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const first = values[0] ?? 0;
  const last = values[values.length - 1] ?? 0;
  const color = last > first ? UP : last < first ? DOWN : FLAT;
  const end = pts[pts.length - 1] ?? [0, 0];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className={`shrink-0 ${className}`} aria-hidden="true">
      <defs>
        <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${line} L${width},${height} L0,${height} Z`} fill={`url(#${gid})`} />
      <path d={line} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={end[0]} cy={end[1]} r="2" fill={color} />
    </svg>
  );
}

const AVATAR_COLORS = ["#2E9A45", "#F29926", "#2F6FB2", "#8E44AD", "#C0392B", "#16A085", "#D35400", "#34495E", "#7F8C2D", "#B03A6F"];

/** Initials badge with a stable colour per symbol (no logos: we don't redistribute trademarks). */
export function Avatar({ symbol, size = 26 }: { symbol: string; size?: number }) {
  let h = 0;
  for (const c of symbol) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  const bg = AVATAR_COLORS[h % AVATAR_COLORS.length];
  return (
    <span
      aria-hidden="true"
      className="inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white"
      style={{ width: size, height: size, background: bg, fontSize: size * 0.38 }}
    >
      {symbol.replace(/[^A-Z0-9]/gi, "").slice(0, 2)}
    </span>
  );
}

/** Diverging bar for a −1…+1 sentiment score, with the value printed (colour is never the only cue). */
export function SentimentMeter({ score, n, compact = false }: { score: number | null | undefined; n?: number; compact?: boolean }) {
  const s = score ?? 0;
  const w = Math.min(1, Math.abs(s)) * 50;
  const color = s > 0.15 ? UP : s < -0.15 ? DOWN : FLAT;
  return (
    <span className="inline-flex items-center gap-2" title="Story sentiment for the named companies: −1 very negative … +1 very positive">
      <span aria-hidden="true" className={`relative h-1.5 ${compact ? "w-12" : "w-20"} overflow-hidden rounded-full bg-wash`}>
        <span className="absolute inset-y-0 left-1/2 w-px bg-faint" />
        <span
          className="absolute inset-y-0 rounded-full transition-all duration-500"
          style={{ background: color, width: `${w}%`, left: s >= 0 ? "50%" : `${50 - w}%` }}
        />
      </span>
      {!compact && <span className="text-xs text-muted"><Term id="tone">Sentiment</Term></span>}
      <span className="num text-xs font-medium" style={{ color }}>
        {score === null || score === undefined ? "–" : fmtSigned(score)}
      </span>
      {n !== undefined && n > 0 && !compact && <span className="num text-[11px] text-faint" title={`${n} company mention${n > 1 ? "s" : ""} scored`}><Term id="n">n</Term>={n}</span>}
    </span>
  );
}

/** Five-segment meter for a calibrated probability of a large move. */
export function ImpactMeter({ p, label = true, note }: { p: number | null | undefined; label?: boolean; note?: string | null }) {
  if (p === null || p === undefined) {
    if (!label) return null;
    const [short, id] = note?.startsWith("company outside")
      ? ["outside Nifty 500", "outside-nifty-500"]
      : note?.startsWith("sector")
        ? ["sector story", "sector-exposure"]
        : note?.startsWith("routine")
          ? ["routine", "et-routine"]
          : ["–", ""];
    return (
      <span className="text-xs text-faint" title={note ? `Impact ${note}` : "No impact-model score yet"}>
        <Term id="impact">Impact</Term> <span className="italic">{id ? <Term id={id}>{short}</Term> : short}</span>
      </span>
    );
  }
  const lit = Math.max(1, Math.min(5, Math.ceil(p / 0.12)));
  const color = p >= 0.35 ? "#D0342C" : p >= 0.22 ? "#F29926" : "#2E9A45";
  return (
    <span
      className="inline-flex items-center gap-1.5"
      title="Calibrated probability of a large move (|CAR[0,+1]| above 2σ of the stock's normal daily noise), impact model. Base rate ≈ 20%."
    >
      {label && <span className="text-xs text-muted"><Term id="impact">Impact</Term></span>}
      <span aria-hidden="true" className="flex items-end gap-[2px]">
        {[0, 1, 2, 3, 4].map((i) => (
          <span key={i} className="w-[4px] rounded-sm" style={{ height: 5 + i * 2, background: i < lit ? color : "#E2E2E2" }} />
        ))}
      </span>
      <span className="num text-xs font-medium" style={{ color }}>
        {Math.round(p * 100)}%
      </span>
    </span>
  );
}

export function LiveDot({ className = "" }: { className?: string }) {
  return (
    <span className={`relative inline-flex h-2 w-2 ${className}`} aria-hidden="true">
      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-down opacity-60" />
      <span className="relative inline-flex h-2 w-2 rounded-full bg-down" />
    </span>
  );
}

export function Change({ value, className = "" }: { value: number | null | undefined; className?: string }) {
  const cls = value === null || value === undefined || value === 0 ? "text-muted" : value > 0 ? "text-up" : "text-down";
  return <span className={`num whitespace-nowrap ${cls} ${className}`}>{fmtPct(value)}</span>;
}

/** "4m ago", "3h ago", "2d ago" from an ISO time. */
export function ago(iso: string, now = Date.now()): string {
  const t = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime();
  const m = Math.max(0, Math.round((now - t) / 60000));
  if (m < 60) return `${m}m ago`;
  if (m < 48 * 60) return `${Math.round(m / 60)}h ago`;
  return `${Math.round(m / 1440)}d ago`;
}
