import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useAlerts, useSectors } from "../../api/hooks";
import type { Alert } from "../../api/schemas";
import { Direction, EventTypeBadge, LinkKindBadge, PageTitle, Pager, ScoreCell, SortHeader, Symbol, Tone } from "../../components/Bits";
import { EmptyState, ErrorState, Skeleton } from "../../components/States";
import { Term } from "../../components/Term";
import { fmtDateTime } from "../../lib/format";
import { num, useUrlState } from "../../lib/useUrlState";

export const CONF_MEANING =
  "Confidence: 0.5 × calibrated probability of a move larger than 2σ + 0.3 × share of similar past stories that moved the predicted way + 0.2 × extraction confidence (without the impact model: 0.6 analogs + 0.4 extraction).";
export const REL_MEANING =
  "Relevance: how central the company is to the story (filer 1.0, headline 0.8, repeated in body 0.5, once 0.2) × entity-link confidence. Sector exposure uses the sector formula.";

const LIMIT = 25;
type SortKey = "time" | "confidence" | "relevance";

function AlertRowMobile({ a }: { a: Alert }) {
  return (
    <li className="border-b border-line py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          {a.symbol ? <Symbol symbol={a.symbol} /> : <span className="font-medium">{a.sector}</span>}
          <LinkKindBadge kind={a.link_kind} />
        </span>
        <span className="num text-xs text-muted">{fmtDateTime(a.first_alerted_at)}</span>
      </div>
      <Link to={`/alerts/${a.id}`} className="mt-1 block text-ink">
        {a.headline ?? "Open alert"}
      </Link>
      <div className="mt-1 flex flex-wrap items-center gap-3 text-xs">
        <EventTypeBadge type={a.event_type} />
        <span title={CONF_MEANING}>
          conf <span className="num">{a.confidence.toFixed(2)}</span>
        </span>
        <span title={REL_MEANING}>
          rel <span className="num">{a.relevance.toFixed(2)}</span>
        </span>
        <Tone tone={a.tone} score={a.tone_score} basis={a.tone_basis} />
        <Direction dir={a.direction} />
      </div>
    </li>
  );
}

export function AlertsPage() {
  const [f, set] = useUrlState(["symbol", "sector", "min_confidence", "link_kind", "offset"] as const);
  const offset = num(f.offset, 0);
  const sectors = useSectors();
  const q = useAlerts({
    symbol: f.symbol || undefined,
    sector: f.sector || undefined,
    min_confidence: f.min_confidence ? num(f.min_confidence, 0) : undefined,
    link_kind: f.link_kind || undefined,
    limit: LIMIT,
    offset,
  });
  const [sort, setSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({ key: "time", dir: "desc" });
  const rows = useMemo(() => {
    const items = [...(q.data?.items ?? [])];
    const key = (a: Alert) => (sort.key === "time" ? a.first_alerted_at : sort.key === "confidence" ? a.confidence : a.relevance);
    items.sort((x, y) => {
      const a = key(x);
      const b = key(y);
      const c = a < b ? -1 : a > b ? 1 : 0;
      return sort.dir === "asc" ? c : -c;
    });
    return items;
  }, [q.data, sort]);

  return (
    <section>
      <PageTitle
        title="Alerts"
        sub={<>Alerts for the stocks and sectors on your <Link to="/watchlists">watchlists</Link>: one per story and stock, with each watchlist's <Term id="relevance">relevance</Term> and <Term id="confidence">confidence</Term> thresholds. Refreshes every 45 seconds. New to the terms? <Link to="/glossary">Help &amp; glossary</Link>.</>}
      />
      <form className="mb-4 flex flex-wrap items-end gap-3" onSubmit={(e) => e.preventDefault()} aria-label="Filter alerts">
        <label className="flex flex-col gap-1">
          <span className="label">Symbol</span>
          <input
            className="input num w-32 uppercase"
            value={f.symbol}
            onChange={(e) => set({ symbol: e.target.value.toUpperCase(), offset: null })}
            placeholder="HDFCBANK"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">Sector</span>
          <select className="input w-56" value={f.sector} onChange={(e) => set({ sector: e.target.value, offset: null })}>
            <option value="">All sectors</option>
            {sectors.data?.map((s) => (
              <option key={s.sector} value={s.sector}>
                {s.sector}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">Min confidence</span>
          <select className="input w-28" value={f.min_confidence} onChange={(e) => set({ min_confidence: e.target.value, offset: null })}>
            <option value="">Any</option>
            {["0.3", "0.4", "0.5", "0.6", "0.7"].map((v) => (
              <option key={v} value={v}>
                ≥ {v}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className="label">Link</span>
          <select className="input w-40" value={f.link_kind} onChange={(e) => set({ link_kind: e.target.value, offset: null })}>
            <option value="">Mentioned + exposure</option>
            <option value="direct">Mentioned only</option>
            <option value="sector_exposed">Sector exposure only</option>
            <option value="sector">Sector alerts</option>
          </select>
        </label>
      </form>

      {q.isPending ? (
        <Skeleton rows={10} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No alerts yet">
          {f.symbol || f.sector || f.min_confidence || f.link_kind ? (
            "Nothing matches these filters. Clear a filter to see more."
          ) : (
            <>
              Alerts appear when a story affects a watched stock or sector. <Link to="/watchlists">Add stocks to a watchlist</Link> to start
              receiving them.
            </>
          )}
        </EmptyState>
      ) : (
        <>
          <ul className="md:hidden">{rows.map((a) => <AlertRowMobile key={a.id} a={a} />)}</ul>
          <div className="panel hidden overflow-x-auto md:block">
            <table className="table-dense w-full">
              <thead>
                <tr>
                  <SortHeader label="Alerted (IST)" k="time" sort={sort} setSort={setSort} />
                  <th>Stock</th>
                  <th>Story</th>
                  <th>Event</th>
                  <SortHeader label="Confidence" k="confidence" sort={sort} setSort={setSort} align="right" />
                  <SortHeader label="Relevance" k="relevance" sort={sort} setSort={setSort} align="right" />
                  <th title="Day-0 news tone, then the direction signal (up / down only when the direction model is decisive or the tone is clear)"><Term id="tone">Tone</Term> · <Term id="direction">direction</Term></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td className="num whitespace-nowrap text-xs text-muted">
                      {fmtDateTime(a.first_alerted_at)}
                      {a.status === "updated" && <div className="text-faint">updated</div>}
                    </td>
                    <td className="whitespace-nowrap">
                      {a.symbol ? <Symbol symbol={a.symbol} /> : <span className="font-medium">{a.sector}</span>}
                      <div className="mt-0.5">
                        <LinkKindBadge kind={a.link_kind} />
                      </div>
                    </td>
                    <td className="max-w-[420px]">
                      <Link to={`/alerts/${a.id}`} className="text-ink">
                        {a.headline ?? "Open alert"}
                      </Link>
                      {a.explanation && <p className="mt-0.5 line-clamp-2 text-xs text-muted">{a.explanation}</p>}
                    </td>
                    <td>
                      <EventTypeBadge type={a.event_type} />
                    </td>
                    <td className="text-right">
                      <ScoreCell value={a.confidence} meaning={CONF_MEANING} />
                    </td>
                    <td className="text-right">
                      <ScoreCell value={a.relevance} meaning={REL_MEANING} />
                    </td>
                    <td className="whitespace-nowrap">
                      <Tone tone={a.tone} score={a.tone_score} basis={a.tone_basis} />
                      <div className="mt-1 text-sm">
                        <Direction dir={a.direction} />
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={q.data.total} limit={LIMIT} offset={offset} onChange={(o) => set({ offset: o })} />
        </>
      )}
    </section>
  );
}
