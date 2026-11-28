import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useFeed, useHealth, useOverview } from "../../api/hooks";
import type { Overview } from "../../api/schemas";
import { LiveDot } from "../../components/Market";
import { EmptyState, ErrorState, Skeleton } from "../../components/States";
import { EVENT_TYPES } from "../../lib/enums";
import { fmtInt, fmtSigned, fmtTime, humanize } from "../../lib/format";
import { useUrlState } from "../../lib/useUrlState";
import { FeedCard } from "./FeedCard";
import { Breadth, HighImpact, MostAffected, Movers, SectorHeatmap, SentimentPulse, StoryMix } from "./Rail";

const KEYS = ["q", "type", "sent", "src", "win", "sort", "symbol", "sector", "scope"] as const;
const WINDOWS = [
  { k: "24h", label: "24 h", hours: 24, days: 1 },
  { k: "7d", label: "7 days", hours: 168, days: 7 },
  { k: "30d", label: "30 days", hours: 720, days: 30 },
  { k: "all", label: "All", hours: undefined, days: 30 },
] as const;

function Kpis({ ov }: { ov: Overview }) {
  const tiles = [
    { label: `Stories, last ${ov.window_days} d`, value: fmtInt(ov.stories), sub: "fused across filings & news" },
    {
      label: "First seen in",
      value: `${fmtInt(ov.by_source.filing ?? 0)} / ${fmtInt(ov.by_source.media ?? 0)}`,
      sub: `filings / news${ov.by_source.regulator ? ` · ${ov.by_source.regulator} regulator` : ""}`,
    },
    {
      label: "Mean tone",
      value: fmtSigned(ov.sentiment.mean_score),
      sub: `n=${fmtInt(ov.sentiment.n)} company mentions`,
      tone: (ov.sentiment.mean_score ?? 0) > 0.05 ? "text-up" : (ov.sentiment.mean_score ?? 0) < -0.05 ? "text-down" : "",
    },
    {
      label: "Breadth (adv / dec)",
      value: `${fmtInt(ov.breadth.advancing)} / ${fmtInt(ov.breadth.declining)}`,
      sub: "Nifty 500, last session",
    },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {tiles.map((t) => (
        <div key={t.label} className="panel px-4 py-3 transition-shadow hover:shadow-lg">
          <div className="label">{t.label}</div>
          <div className={`num mt-1 text-xl font-medium ${t.tone ?? ""}`}>{t.value}</div>
          <div className="text-[11px] text-muted">{t.sub}</div>
        </div>
      ))}
    </div>
  );
}

function ActiveFilters({ f, set }: { f: Record<(typeof KEYS)[number], string>; set: (p: Record<string, string | null>) => void }) {
  const tags: [string, string][] = [];
  if (f.symbol) tags.push(["symbol", `Stock: ${f.symbol}`]);
  if (f.sector) tags.push(["sector", `Sector: ${f.sector}`]);
  if (f.type) tags.push(["type", humanize(f.type)]);
  if (f.sent) tags.push(["sent", `${humanize(f.sent)} tone`]);
  if (f.src) tags.push(["src", `First seen: ${humanize(f.src)}`]);
  if (f.q) tags.push(["q", `“${f.q}”`]);
  if (!tags.length) return null;
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
      {tags.map(([k, l]) => (
        <button key={k} type="button" onClick={() => set({ [k]: null })} className="rounded-full border border-accent/40 bg-accent-soft px-2.5 py-0.5 text-accent-strong hover:bg-accent hover:text-white">
          {l} <span aria-hidden="true">×</span>
          <span className="sr-only">remove filter</span>
        </button>
      ))}
      <button type="button" className="text-muted underline" onClick={() => set(Object.fromEntries(tags.map(([k]) => [k, null])))}>
        Clear all
      </button>
    </div>
  );
}

export function PulsePage() {
  const [f, setF] = useUrlState(KEYS);
  const set = (p: Record<string, string | null>) => setF(p);
  const win = WINDOWS.find((w) => w.k === (f.win || "7d")) ?? WINDOWS[1];
  const [text, setText] = useState(f.q);
  useEffect(() => setText(f.q), [f.q]);
  useEffect(() => {
    const t = setTimeout(() => {
      if (text.trim() !== f.q) setF({ q: text.trim() || null });
    }, 450);
    return () => clearTimeout(t);
  }, [text, f.q, setF]);

  const filters = useMemo(
    () => ({
      q: f.q || undefined,
      event_type: f.type || undefined,
      sentiment: f.sent || undefined,
      source: f.src || undefined,
      hours: win.hours,
      symbol: f.symbol || undefined,
      sector: f.sector || undefined,
      sort: f.sort || "latest",
      include_untyped: f.scope === "all",
    }),
    [f.q, f.type, f.sent, f.src, win.hours, f.symbol, f.sector, f.sort, f.scope],
  );
  const feed = useFeed(filters);
  const ov = useOverview(win.days);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);

  const items = feed.data?.pages.flatMap((p) => p.items) ?? [];
  const total = feed.data?.pages[0]?.total ?? 0;

  const lite = useHealth().data?.lite_mode ?? false;     // online snapshot: no live updates there

  return (
    <div>
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.14em] text-brand-strong">{lite ? "News & market intelligence" : "Live news & market intelligence"}</p>
          <h1 className="mt-1 text-[44px] font-bold leading-none tracking-tight text-ink md:text-[56px]">News Pulse</h1>
          <p className="mt-2 max-w-2xl text-md text-muted">
            Exchange filings, news and regulator releases grouped into stories, with the companies they affect, their tone, the impact model's
            probability of a large move, and end-of-day prices.
          </p>
        </div>
        <Link to="/alerts" className="btn btn-brand">
          My alerts →
        </Link>
      </header>

      {ov.data ? <Kpis ov={ov.data} /> : <Skeleton rows={1} height={78} />}

      <div className="mt-6 flex flex-wrap items-center gap-x-3 gap-y-2 text-[11px] font-semibold uppercase tracking-[0.12em]">
        {lite ? (
          <span className="text-brand-strong">Snapshot</span>
        ) : (
          <>
            <span className="flex items-center gap-1.5 text-down">
              <LiveDot /> Live
            </span>
            <span className="text-brand-strong">· 60 s refresh</span>
          </>
        )}
        <span className="font-normal normal-case tracking-normal text-muted">
          {fmtInt(total)} stories match · updated {feed.dataUpdatedAt ? fmtTime(new Date(feed.dataUpdatedAt).toISOString()) : "–"} IST
          {feed.isFetching && " · refreshing…"}
        </span>
        <span className="ml-auto seg" role="group" aria-label="Which stories" title="Events: stories with a recognised financial event. All news adds headlines with no event type (price commentary, quote pages).">
          {[
            ["", "Events"],
            ["all", "All news"],
          ].map(([k, l]) => (
            <button key={k} type="button" aria-pressed={(f.scope || "") === k} onClick={() => setF({ scope: k || null })}>
              {l}
            </button>
          ))}
        </span>
        <span className="seg" role="group" aria-label="Sort">
          {[
            ["latest", "Newest"],
            ["impact", "Highest impact"],
          ].map(([k, l]) => (
            <button key={k} type="button" aria-pressed={(f.sort || "latest") === k} onClick={() => setF({ sort: k === "latest" ? null : k })}>
              {l}
            </button>
          ))}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <label className="sr-only" htmlFor="feedq">
          Search headlines or a stock symbol
        </label>
        <input id="feedq" className="input min-w-[220px] flex-1" placeholder="Search headlines or a stock symbol (e.g. order, TCS)…" value={text} onChange={(e) => setText(e.target.value)} />
        <select className="input" aria-label="Event type" value={f.type} onChange={(e) => setF({ type: e.target.value || null })}>
          <option value="">All event types</option>
          {EVENT_TYPES.filter((t) => t !== "routine").map((t) => (
            <option key={t} value={t}>
              {humanize(t)}
            </option>
          ))}
        </select>
        <select className="input" aria-label="Sentiment" value={f.sent} onChange={(e) => setF({ sent: e.target.value || null })}>
          <option value="">All sentiment</option>
          <option value="positive">Positive</option>
          <option value="neutral">Neutral</option>
          <option value="negative">Negative</option>
        </select>
        <select className="input" aria-label="First source" value={f.src} onChange={(e) => setF({ src: e.target.value || null })}>
          <option value="">All sources</option>
          <option value="filing">Exchange filings</option>
          <option value="media">News</option>
          <option value="regulator">Regulators</option>
        </select>
        <span className="seg" role="group" aria-label="Time window">
          {WINDOWS.map((w) => (
            <button key={w.k} type="button" aria-pressed={win.k === w.k} onClick={() => setF({ win: w.k === "7d" ? null : w.k })}>
              {w.label}
            </button>
          ))}
        </span>
      </div>

      <div className="mt-5 grid gap-8 lg:grid-cols-[minmax(0,1fr)_360px]">
        <section aria-label="News feed">
          <ActiveFilters f={f} set={set} />
          {feed.isPending ? (
            <Skeleton rows={6} height={120} />
          ) : feed.isError ? (
            <ErrorState error={feed.error} onRetry={() => void feed.refetch()} />
          ) : items.length === 0 ? (
            <EmptyState title="No stories match these filters">Try a longer time window or remove a filter.</EmptyState>
          ) : (
            <>
              <div className="border-t border-line">
                {items.map((it) => (
                  <FeedCard key={it.story_id} item={it} now={now} />
                ))}
              </div>
              {feed.hasNextPage && (
                <div className="mt-4 text-center">
                  <button type="button" className="btn btn-primary" disabled={feed.isFetchingNextPage} onClick={() => void feed.fetchNextPage()}>
                    {feed.isFetchingNextPage ? "Loading…" : `Load more (${fmtInt(total - items.length)} left)`}
                  </button>
                </div>
              )}
            </>
          )}
        </section>

        <aside aria-label="Market overview" className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:self-start lg:overflow-y-auto lg:pr-1">
          {ov.isPending ? (
            <Skeleton rows={8} height={48} />
          ) : ov.isError || !ov.data ? (
            <ErrorState error={ov.error} onRetry={() => void ov.refetch()} />
          ) : (
            <>
              <MostAffected ov={ov.data} setFilter={(p) => set(p)} />
              <SentimentPulse ov={ov.data} active={f.sent} setFilter={set} />
              <SectorHeatmap ov={ov.data} active={f.sector} setFilter={set} />
              <StoryMix ov={ov.data} active={f.type} setFilter={set} />
              <Movers ov={ov.data} setFilter={set} />
              <Breadth ov={ov.data} />
              <HighImpact ov={ov.data} />
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
