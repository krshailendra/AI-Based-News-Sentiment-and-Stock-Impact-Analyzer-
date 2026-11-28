import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { directionOf, fmtPct, fmtScore, fmtSigned, humanize } from "../lib/format";
import { Term } from "./Term";

export function Badge({ children, tone = "neutral", title }: { children: ReactNode; tone?: "neutral" | "accent" | "warn" | "up" | "down"; title?: string }) {
  const cls = {
    neutral: "border-line bg-wash text-ink",
    accent: "border-accent/30 bg-accent-soft text-accent-strong",
    warn: "border-warn/30 bg-warn-soft text-warn",
    up: "border-up/30 bg-up-soft text-up",
    down: "border-down/30 bg-down-soft text-down",
  }[tone];
  return (
    <span title={title} className={`inline-flex items-center whitespace-nowrap rounded border px-1.5 py-px text-xs ${cls}`}>
      {children}
    </span>
  );
}

export function EventTypeBadge({ type }: { type: string | null | undefined }) {
  return <Badge>{humanize(type)}</Badge>;
}

export function LinkKindBadge({ kind }: { kind: string }) {
  if (kind === "direct") return <Badge tone="accent" title="The company is named in the story"><Term id="mentioned">Mentioned</Term></Badge>;
  if (kind === "sector") return <Badge title="Sector-level alert">Sector</Badge>;
  return (
    <Badge tone="warn" title="Not named; exposed through its sector">
      <Term id="sector-exposure">Sector exposure</Term>
    </Badge>
  );
}

/** Signed % with arrow and direction colour. Colour is never the only signal. */
export function SignedPct({ value, digits = 2 }: { value: number | null | undefined; digits?: number }) {
  // direction from the value as displayed, so "0.00%" never carries an arrow
  const shown = value === null || value === undefined ? value : Number((value * 100).toFixed(digits)) / 100;
  const d = directionOf(shown);
  const cls = d === "up" ? "text-up" : d === "down" ? "text-down" : "text-muted";
  const arrow = d === "up" ? "▲" : d === "down" ? "▼" : "";
  return (
    <span className={`num whitespace-nowrap ${cls}`}>
      {arrow && <span aria-hidden="true" className="mr-0.5 text-[9px]">{arrow}</span>}
      {fmtPct(value, digits)}
    </span>
  );
}

export function SignedNum({ value, digits = 2 }: { value: number | null | undefined; digits?: number }) {
  const d = directionOf(value);
  const cls = d === "up" ? "text-up" : d === "down" ? "text-down" : "text-muted";
  return <span className={`num ${cls}`}>{fmtSigned(value, digits)}</span>;
}

export function Direction({ dir }: { dir: string | null | undefined }) {
  if (dir === "up") return <span className="num text-up">▲ up</span>;
  if (dir === "down") return <span className="num text-down">▼ down</span>;
  return (
    <span className="text-muted" title="No directional edge: the direction model is not decisive and the news tone is neutral. Commercial news analytics (e.g. LSEG News Analytics, RavenPack) likewise report neutral rather than forcing a call.">
      ◆ <Term id="no-edge">no edge</Term>
    </span>
  );
}

/** Day-0 news tone for the company (positive / neutral / negative, score −1…+1). */
export function Tone({ tone, score, basis }: { tone: string | null | undefined; score?: number | null; basis?: string | null }) {
  if (!tone) return <span className="text-xs text-faint" title="No document in this story scored the company's tone">tone –</span>;
  const cls = tone === "positive" ? "border-up/30 bg-up-soft text-up" : tone === "negative" ? "border-down/30 bg-down-soft text-down" : "border-line bg-wash text-muted";
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-px text-xs ${cls}`} title="Day-0 news tone toward this company (trained sentiment model, −1 very negative … +1 very positive)">
      {humanize(tone)}
      {score !== null && score !== undefined && <span className="num">{fmtSigned(score)}</span>}
      {basis === "latest" && (
        <span className="text-[10px] opacity-75" title="The company's tone came from a document published after day 0, so the direction model did not use it">
          <Term id="tone-later">later</Term>
        </span>
      )}
    </span>
  );
}

/** Score as a number with a bar and its one-line meaning on hover (guideline 05). */
export function ScoreCell({ value, meaning }: { value: number; meaning: string }) {
  const w = Math.max(0, Math.min(1, value)) * 100;
  return (
    <span className="inline-flex items-center gap-2" title={meaning}>
      <span className="num w-9 text-right">{fmtScore(value)}</span>
      <span aria-hidden="true" className="h-1 w-10 overflow-hidden rounded bg-wash">
        <span className="block h-full bg-accent" style={{ width: `${w}%` }} />
      </span>
    </span>
  );
}

export function SentimentLabel({ label, prob, calibrated }: { label: string | null | undefined; prob?: number | null; calibrated?: boolean }) {
  if (!label) return <span className="text-muted">–</span>;
  const sign = label === "positive" ? "+" : label === "negative" ? "−" : "·";
  const cls = label === "positive" ? "text-up" : label === "negative" ? "text-down" : "text-muted";
  return (
    <span className="whitespace-nowrap" title={calibrated === false ? "Uncalibrated (rules fallback)" : undefined}>
      <span className={`num mr-1 ${cls}`}>{sign}</span>
      {humanize(label)}
      {prob !== undefined && prob !== null && <span className="num ml-1 text-muted">{fmtScore(prob)}</span>}
      {calibrated === false && <span className="ml-1 text-xs text-faint">uncal.</span>}
    </span>
  );
}

export function Symbol({ symbol }: { symbol: string | null | undefined }) {
  if (!symbol) return <span className="text-muted">–</span>;
  return (
    <Link to={`/stocks/${encodeURIComponent(symbol)}`} className="num font-medium">
      {symbol}
    </Link>
  );
}

export function N({ n }: { n: number | null | undefined }) {
  return <span className="num text-muted"><Term id="n">n</Term>={n ?? 0}</span>;
}

export function PageTitle({ title, sub, right }: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3 border-b border-line pb-3">
      <div>
        <h1 className="font-serif text-xl font-semibold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-sm text-muted">{sub}</p>}
      </div>
      {right}
    </div>
  );
}

export function Pager({ total, limit, offset, onChange }: { total: number; limit: number; offset: number; onChange: (o: number) => void }) {
  if (total <= limit) return null;
  const from = offset + 1;
  const to = Math.min(offset + limit, total);
  return (
    <nav aria-label="Pagination" className="mt-3 flex items-center justify-between text-sm">
      <span className="num text-muted">
        {from.toLocaleString("en-IN")}–{to.toLocaleString("en-IN")} of {total.toLocaleString("en-IN")}
      </span>
      <span className="flex gap-2">
        <button type="button" className="btn" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
          Previous
        </button>
        <button type="button" className="btn" disabled={to >= total} onClick={() => onChange(offset + limit)}>
          Next
        </button>
      </span>
    </nav>
  );
}

export function SortHeader<K extends string>({
  label,
  k,
  sort,
  setSort,
  align = "left",
}: {
  label: string;
  k: K;
  sort: { key: K; dir: "asc" | "desc" };
  setSort: (s: { key: K; dir: "asc" | "desc" }) => void;
  align?: "left" | "right";
}) {
  const active = sort.key === k;
  return (
    <th aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"} className={align === "right" ? "!text-right" : ""}>
      <button
        type="button"
        className="uppercase tracking-[0.05em] hover:text-ink"
        onClick={() => setSort({ key: k, dir: active && sort.dir === "desc" ? "asc" : "desc" })}
      >
        {label}
        <span aria-hidden="true" className="ml-1">{active ? (sort.dir === "desc" ? "↓" : "↑") : "↕"}</span>
      </button>
    </th>
  );
}
