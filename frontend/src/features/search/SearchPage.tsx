import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useHealth, useSearch, useSectors } from "../../api/hooks";
import { Badge, EventTypeBadge, PageTitle, Pager } from "../../components/Bits";
import { EmptyState, ErrorState, Skeleton } from "../../components/States";
import { EVENT_TYPES, SENTIMENTS } from "../../lib/enums";
import { fmtPublished, humanize } from "../../lib/format";
import { num, useUrlState } from "../../lib/useUrlState";

const KEYS = ["q", "mode", "sort", "symbol", "sector", "event_type", "sentiment", "source", "date_from", "date_to", "offset"] as const;
const LIMIT = 20;

/** FTS5 snippets mark matches with [ ]; render those as <mark> without injecting HTML. */
export function Highlight({ text }: { text: string }) {
  const parts = text.split(/(\[[^\]]*\])/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("[") && p.endsWith("]") ? (
          <mark key={i} className="bg-warn-soft px-0.5 text-ink">
            {p.slice(1, -1)}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}

export function SearchPage() {
  const [f, set] = useUrlState(KEYS);
  const [draft, setDraft] = useState(f.q);
  const sectors = useSectors();
  // the lite deployment has no embedding model: meaning-based modes are unavailable there
  const semanticOn = useHealth().data?.semantic_search ?? true;
  const mode = semanticOn ? f.mode || "hybrid" : "keyword";
  useEffect(() => {
    const t = setTimeout(() => {
      if (draft !== f.q) set({ q: draft, offset: null });
    }, 250);
    return () => clearTimeout(t);
  }, [draft, f.q, set]);
  const offset = num(f.offset, 0);
  const q = useSearch({
    q: f.q,
    mode,
    symbol: f.symbol || undefined,
    sector: f.sector || undefined,
    event_type: f.event_type || undefined,
    sentiment: f.sentiment || undefined,
    source: f.source || undefined,
    date_from: f.date_from || undefined,
    date_to: f.date_to || undefined,
    sort: f.sort || "recent",
    limit: LIMIT,
    offset,
  });
  const filter = (k: (typeof KEYS)[number]) => (e: { target: { value: string } }) => set({ [k]: e.target.value, offset: null });

  return (
    <section>
      <PageTitle
        title="Search"
        sub="Search filings, news and regulator releases. Keyword finds your exact words; semantic finds the same meaning in other words; hybrid combines both."
      />
      <form role="search" onSubmit={(e) => e.preventDefault()} className="mb-4 space-y-3">
        <div className="flex flex-wrap gap-2">
          <label htmlFor="q" className="sr-only">Search text</label>
          <input id="q" className="input min-w-[260px] flex-1 !text-base" placeholder="e.g. order win railway, auditor resignation, repo rate" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
          <div role="radiogroup" aria-label="Mode" className="flex gap-1">
            {["hybrid", "keyword", "semantic"].map((m) => {
              const off = !semanticOn && m !== "keyword";
              return (
                <button
                  key={m}
                  type="button"
                  role="radio"
                  aria-checked={mode === m}
                  disabled={off}
                  title={off ? "Not available on the online snapshot (no embedding model there). Run the full version with Docker." : undefined}
                  className={`btn ${mode === m ? "!border-accent !text-accent" : ""} ${off ? "cursor-not-allowed opacity-40" : ""}`}
                  onClick={() => set({ mode: m === "hybrid" ? null : m, offset: null })}
                >
                  {humanize(m)}
                </button>
              );
            })}
          </div>
          <div role="radiogroup" aria-label="Order" className="flex gap-1">
            {[
              ["recent", "Newest first", "Documents that match, most recent at the top"],
              ["relevance", "Best match", "Closest match to your words and meaning at the top"],
            ].map(([k, l, t]) => (
              <button key={k} type="button" role="radio" title={t} aria-checked={(f.sort || "recent") === k} className={`btn ${(f.sort || "recent") === k ? "!border-accent !text-accent" : ""}`} onClick={() => set({ sort: k === "recent" ? null : k, offset: null })}>
                {l}
              </button>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-end gap-3 text-sm">
          <label className="flex flex-col gap-1"><span className="label">Symbol</span><input className="input num w-28 uppercase" value={f.symbol} onChange={(e) => set({ symbol: e.target.value.toUpperCase(), offset: null })} /></label>
          <label className="flex flex-col gap-1"><span className="label">Sector</span>
            <select className="input w-48" value={f.sector} onChange={filter("sector")}><option value="">Any</option>{sectors.data?.map((s) => <option key={s.sector} value={s.sector}>{s.sector}</option>)}</select>
          </label>
          <label className="flex flex-col gap-1"><span className="label">Event type</span>
            <select className="input w-44" value={f.event_type} onChange={filter("event_type")}><option value="">Any</option>{EVENT_TYPES.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}</select>
          </label>
          <label className="flex flex-col gap-1"><span className="label">Sentiment</span>
            <select className="input w-32" value={f.sentiment} onChange={filter("sentiment")}><option value="">Any</option>{SENTIMENTS.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}</select>
          </label>
          <label className="flex flex-col gap-1"><span className="label">Source</span>
            <select className="input w-36" value={f.source} onChange={filter("source")}>
              <option value="">Any</option><option value="filing">Exchange filings</option><option value="media">Media</option><option value="regulator">Regulators</option>
              <option value="nse_announcement">NSE only</option><option value="bse_announcement">BSE only</option>
            </select>
          </label>
          <label className="flex flex-col gap-1"><span className="label">From</span><input type="date" className="input" value={f.date_from} onChange={filter("date_from")} /></label>
          <label className="flex flex-col gap-1"><span className="label">To</span><input type="date" className="input" value={f.date_to} onChange={filter("date_to")} /></label>
        </div>
      </form>
      {f.q.trim().length < 2 ? (
        <EmptyState title="Type at least two characters">Try a company and an event, such as “Larsen order”, or a policy term such as “repo rate”.</EmptyState>
      ) : q.isPending ? (
        <Skeleton rows={8} height={56} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <EmptyState title={`No documents match “${f.q}”`}>Remove a filter, or switch to semantic mode for related wording.</EmptyState>
      ) : (
        <>
          <p className="mb-2 text-sm text-muted"><span className="num">{q.data.total.toLocaleString("en-IN")}</span> results</p>
          <ol className="divide-y divide-line border-y border-line">
            {q.data.items.map((h) => (
              <li key={h.document.id} className="py-3">
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                  <time className="num" dateTime={h.document.published_at ?? undefined}>{fmtPublished(h.document.published_at, h.document.time_precision)}</time>
                  <Badge tone={h.document.source_group === "filing" ? "accent" : "neutral"}>{humanize(h.document.source_group)}</Badge>
                  {h.event_types.map((t) => <EventTypeBadge key={t} type={t} />)}
                  {h.symbols.map((s) => <Link key={s} to={`/stocks/${s}`} className="num">{s}</Link>)}
                  <span className="num ml-auto text-faint" title="Reciprocal rank fusion score; ranks in each list">
                    {h.keyword_rank ? `kw #${h.keyword_rank}` : ""} {h.semantic_rank ? `sem #${h.semantic_rank}` : ""}
                  </span>
                </div>
                <p className="mt-1 font-medium">
                  {h.document.url ? <a href={h.document.url} target="_blank" rel="noopener noreferrer nofollow">{h.document.title}</a> : h.document.title}
                </p>
                {h.snippet && <p className="mt-0.5 text-sm text-muted"><Highlight text={h.snippet} /></p>}
              </li>
            ))}
          </ol>
          <Pager total={q.data.total} limit={LIMIT} offset={offset} onChange={(o) => set({ offset: o })} />
        </>
      )}
    </section>
  );
}
