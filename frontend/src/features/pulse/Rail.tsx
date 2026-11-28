/** Right-hand rail of the pulse page. Every widget can filter the feed on click. */
import { useState } from "react";
import { Link } from "react-router-dom";
import type { Mover, Overview } from "../../api/schemas";
import { Avatar, Change, Sparkline } from "../../components/Market";
import { EVENT_GROUP } from "../../lib/enums";
import { fmtInt, fmtSigned, humanize } from "../../lib/format";
import { GROUP_COLOR } from "./FeedCard";

export type SetFilter = (patch: Record<string, string | null>) => void;

function Section({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="mb-7">
      <div className="rail-title flex items-center justify-between">
        <h2>{title}</h2>
        {right}
      </div>
      {children}
    </section>
  );
}

function MoverRow({ m, onPick, extra }: { m: Mover; onPick: () => void; extra?: React.ReactNode }) {
  return (
    <li>
      <button type="button" onClick={onPick} className="flex w-full items-center gap-3 border-b border-wash py-2.5 text-left transition-colors hover:bg-paper" title="Show this stock's stories in the feed">
        <Avatar symbol={m.symbol} size={28} />
        <span className="min-w-0 flex-1">
          <span className="num block text-sm font-semibold">{m.symbol}</span>
          <span className="block truncate text-[11px] text-muted">{extra ?? m.name}</span>
        </span>
        <span className="text-right">
          <span className="num block text-sm">{m.last_close === null ? "–" : `₹${m.last_close.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`}</span>
          <Change value={m.change_1d} className="block text-[11px]" />
        </span>
        <Sparkline values={m.spark} width={64} height={26} />
      </button>
    </li>
  );
}

export function MostAffected({ ov, setFilter }: { ov: Overview; setFilter: SetFilter }) {
  return (
    <Section title="Most affected stocks" right={<span className="text-[11px] font-normal normal-case tracking-normal text-muted">last {ov.window_days} d</span>}>
      <ul>
        {ov.most_affected.slice(0, 8).map((m) => (
          <MoverRow
            key={m.symbol}
            m={m}
            onPick={() => setFilter({ symbol: m.symbol })}
            extra={
              <>
                {m.stories} {m.stories === 1 ? "story" : "stories"} · relevance {m.relevance_sum?.toFixed(1)}
                {m.sentiment_score !== null && m.sentiment_score !== undefined && <> · tone {fmtSigned(m.sentiment_score)}</>}
              </>
            }
          />
        ))}
      </ul>
    </Section>
  );
}

export function Movers({ ov, setFilter }: { ov: Overview; setFilter: SetFilter }) {
  const [tab, setTab] = useState<"gainers" | "losers">("gainers");
  const rows = tab === "gainers" ? ov.gainers : ov.losers;
  return (
    <Section
      title="Top movers · Nifty 500"
      right={
        <span className="seg" role="group" aria-label="Movers">
          <button type="button" aria-pressed={tab === "gainers"} onClick={() => setTab("gainers")}>
            Gainers
          </button>
          <button type="button" aria-pressed={tab === "losers"} onClick={() => setTab("losers")}>
            Losers
          </button>
        </span>
      }
    >
      <ul>
        {rows.map((m) => (
          <MoverRow key={m.symbol} m={m} onPick={() => setFilter({ symbol: m.symbol })} extra={m.industry ?? m.name} />
        ))}
      </ul>
    </Section>
  );
}

export function Breadth({ ov }: { ov: Overview }) {
  const { advancing = 0, declining = 0, unchanged = 0, universe = 0 } = ov.breadth;
  const pct = (x: number) => (universe ? (x / universe) * 100 : 0);
  return (
    <Section title="Market breadth">
      <div className="grid grid-cols-3 gap-2">
        {[
          ["Advancing", advancing, "text-up"],
          ["Unchanged", unchanged, "text-ink"],
          ["Declining", declining, "text-down"],
        ].map(([l, v, c]) => (
          <div key={l as string} className="rounded border border-line bg-surface px-3 py-2">
            <div className={`num text-xl ${c}`}>{fmtInt(v as number)}</div>
            <div className="text-[11px] text-muted">{l}</div>
          </div>
        ))}
      </div>
      <div className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-wash" aria-hidden="true">
        <span className="bg-up transition-all duration-700" style={{ width: `${pct(advancing)}%` }} />
        <span className="bg-faint/50" style={{ width: `${pct(unchanged)}%` }} />
        <span className="bg-down transition-all duration-700" style={{ width: `${pct(declining)}%` }} />
      </div>
      <p className="mt-1 text-[11px] text-muted">Nifty 500 stocks on the last session ({fmtInt(universe)} with a price).</p>
    </Section>
  );
}

const SENT_COLORS = { positive: "#1E8E3E", neutral: "#B8B8B8", negative: "#D0342C" } as const;

type SentName = keyof typeof SENT_COLORS;

/** SVG donut: one arc per sentiment label; arcs are buttons that filter the feed. */
function Donut({ data, active, onPick }: { data: { name: SentName; value: number }[]; active: string; onPick: (n: SentName) => void }) {
  const total = data.reduce((a, d) => a + d.value, 0) || 1;
  const r = 44;
  const c = 2 * Math.PI * r;
  let offset = 0;
  return (
    <svg viewBox="0 0 112 112" className="h-28 w-28 -rotate-90" role="img" aria-label="Sentiment split">
      <circle cx="56" cy="56" r={r} fill="none" stroke="#EEEEEE" strokeWidth="14" />
      {data.map((d) => {
        const len = (d.value / total) * c;
        const el = (
          <circle
            key={d.name}
            cx="56"
            cy="56"
            r={r}
            fill="none"
            stroke={SENT_COLORS[d.name]}
            strokeWidth={active === d.name ? 18 : 14}
            strokeDasharray={`${Math.max(0, len - 1.5)} ${c}`}
            strokeDashoffset={-offset}
            opacity={active && active !== d.name ? 0.3 : 1}
            className="cursor-pointer transition-all duration-300 hover:opacity-80"
            onClick={() => onPick(d.name)}
          >
            <title>{`${humanize(d.name)}: ${fmtInt(d.value)} (${Math.round((d.value / total) * 100)}%)`}</title>
          </circle>
        );
        offset += len;
        return el;
      })}
    </svg>
  );
}

export function SentimentPulse({ ov, active, setFilter }: { ov: Overview; active: string; setFilter: SetFilter }) {
  const s = ov.sentiment;
  const data = (["positive", "neutral", "negative"] as const).map((k) => ({ name: k, value: s[k] }));
  return (
    <Section title="Sentiment pulse">
      <div className="flex items-center gap-4">
        <div className="relative h-28 w-28 shrink-0">
          <Donut data={data} active={active} onPick={(name) => setFilter({ sent: active === name ? null : name })} />
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <span className="num text-md font-semibold">{fmtSigned(s.mean_score)}</span>
            <span className="text-[10px] text-muted">mean</span>
          </div>
        </div>
        <div className="grid flex-1 gap-1.5">
          {data.map((d) => (
            <button
              key={d.name}
              type="button"
              onClick={() => setFilter({ sent: active === d.name ? null : d.name })}
              aria-pressed={active === d.name}
              className={`flex items-center justify-between rounded border px-2.5 py-1 text-left text-sm transition-colors hover:border-accent ${active === d.name ? "border-accent bg-accent-soft" : "border-line bg-surface"}`}
            >
              <span className="flex items-center gap-2">
                <span className="h-2 w-2 rounded-full" style={{ background: SENT_COLORS[d.name] }} aria-hidden="true" />
                {humanize(d.name)}
              </span>
              <span className="num">{fmtInt(d.value)}</span>
            </button>
          ))}
        </div>
      </div>
      <p className="mt-2 text-[11px] text-muted">
        Story-level tone per named company, n={fmtInt(s.n)} over {ov.window_days} d. Click to filter the feed.
      </p>
    </Section>
  );
}

function heatColor(score: number | null): string {
  if (score === null) return "#F1F1F1";
  const a = Math.min(1, Math.abs(score) / 0.4);
  return score >= 0 ? `rgba(30,142,62,${0.12 + a * 0.55})` : `rgba(208,52,44,${0.12 + a * 0.55})`;
}

export function SectorHeatmap({ ov, active, setFilter }: { ov: Overview; active: string; setFilter: SetFilter }) {
  return (
    <Section title="Sector heat">
      <div className="grid grid-cols-2 gap-1.5">
        {ov.sector_heat.slice(0, 12).map((h) => (
          <button
            key={h.sector}
            type="button"
            onClick={() => setFilter({ sector: active === h.sector ? null : h.sector })}
            aria-pressed={active === h.sector}
            title={`${h.sector}: ${h.stories} stories, tone ${fmtSigned(h.sentiment_score)} (n=${h.sentiment_n}), average 1-day move ${h.change_1d === null ? "–" : `${(h.change_1d * 100).toFixed(2)}%`} across ${h.n_stocks} Nifty 500 stocks`}
            className={`rounded px-2.5 py-2 text-left transition-transform hover:-translate-y-px hover:shadow-card ${active === h.sector ? "ring-2 ring-accent" : ""}`}
            style={{ background: heatColor(h.sentiment_score) }}
          >
            <span className="block truncate text-xs font-semibold text-ink">{h.sector}</span>
            <span className="mt-0.5 flex items-center justify-between text-[11px]">
              <span className="text-ink/70">{h.stories} stories</span>
              <Change value={h.change_1d} />
            </span>
          </button>
        ))}
      </div>
      <p className="mt-2 text-[11px] text-muted">Colour: mean story tone (green positive, red negative). Figure: average 1-day move of the sector's Nifty 500 stocks.</p>
    </Section>
  );
}

export function StoryMix({ ov, active, setFilter }: { ov: Overview; active: string; setFilter: SetFilter }) {
  const rows = Object.entries(ov.by_event_type).filter(([k]) => k !== "untyped");
  const max = Math.max(1, ...rows.map(([, v]) => v));
  return (
    <Section title="What's happening" right={<span className="num text-[11px] font-normal tracking-normal text-muted">{fmtInt(ov.stories)} stories</span>}>
      <ul className="space-y-1">
        {rows.map(([k, v]) => {
          const color = GROUP_COLOR[EVENT_GROUP[k] ?? "other"];
          return (
            <li key={k}>
              <button
                type="button"
                onClick={() => setFilter({ type: active === k ? null : k })}
                aria-pressed={active === k}
                className={`group flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-xs hover:bg-paper ${active === k ? "bg-accent-soft" : ""}`}
              >
                <span className="w-32 shrink-0 truncate">{humanize(k)}</span>
                <span className="relative h-3 flex-1 overflow-hidden rounded-sm bg-wash">
                  <span className="absolute inset-y-0 left-0 rounded-sm transition-all duration-700 group-hover:opacity-80" style={{ width: `${(v / max) * 100}%`, background: color }} />
                </span>
                <span className="num w-8 text-right text-muted">{v}</span>
              </button>
            </li>
          );
        })}
      </ul>
      <div className="mt-2 flex flex-wrap gap-x-3 text-[11px] text-muted">
        {Object.entries(ov.by_source).map(([k, v]) => (
          <span key={k}>
            {humanize(k)} first: <span className="num text-ink">{fmtInt(v)}</span>
          </span>
        ))}
      </div>
    </Section>
  );
}

export function HighImpact({ ov }: { ov: Overview }) {
  return (
    <Section title="Highest model impact">
      <ul>
        {ov.high_impact.map((h) => (
          <li key={`${h.story_id}-${h.symbol}`} className="border-b border-wash py-2.5">
            <Link to={`/stories/${h.story_id}`} className="line-clamp-2 text-sm font-medium text-ink hover:text-accent-strong">
              {h.headline}
            </Link>
            <div className="mt-1 flex items-center gap-2 text-[11px] text-muted">
              <span className="num font-semibold text-ink">{h.symbol}</span>
              <span>{humanize(h.event_type)}</span>
              <span className="ml-auto flex items-center gap-1.5">
                <span className="h-1 w-14 overflow-hidden rounded-full bg-wash" aria-hidden="true">
                  <span className="block h-full bg-brand" style={{ width: `${Math.min(100, h.p_large * 100 * 1.6)}%` }} />
                </span>
                <span className="num text-ink">{Math.round(h.p_large * 100)}%</span>
              </span>
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[11px] text-muted">Calibrated P(large move) from the impact model; base rate ≈ 22%. The model beats event type alone only modestly (test AUC 0.641 vs 0.624).</p>
    </Section>
  );
}
