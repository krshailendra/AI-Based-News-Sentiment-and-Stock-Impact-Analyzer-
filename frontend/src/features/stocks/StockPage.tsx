import { Term } from "../../components/Term";
import { useCallback, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useStock, useStockEvents, useStockMarkers, useStockPrices } from "../../api/hooks";
import { Badge, EventTypeBadge, N, PageTitle, Pager, SignedPct } from "../../components/Bits";
import { PriceChart } from "../../components/PriceChart";
import { ApiError } from "../../api/client";
import { EmptyState, ErrorState, QueryView, Skeleton } from "../../components/States";
import { EVENT_TYPES } from "../../lib/enums";
import { fmtDate, fmtDateTime, fmtInr, fmtScore, humanize } from "../../lib/format";

const RANGES = [
  { label: "6M", days: 182 },
  { label: "1Y", days: 365 },
  { label: "3Y", days: 1095 },
  { label: "All", days: 0 },
];

function since(days: number): string | undefined {
  if (!days) return undefined;
  const d = new Date(Date.now() - days * 86_400_000);
  return d.toISOString().slice(0, 10);
}

function SentimentTrend({ rows }: { rows: { date: string; mean_score: number; n: number }[] }) {
  if (rows.length === 0) return <p className="text-sm text-muted">No sentiment scored for this stock in the last 180 days.</p>;
  const data = rows.map((r) => ({ ...r, d: r.date.slice(0, 10) }));
  return (
    <div className="h-40" role="img" aria-label="Mean daily sentiment score">
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="#EEEEEE" vertical={false} />
          <XAxis dataKey="d" tick={{ fontSize: 10, fontFamily: "IBM Plex Mono" }} minTickGap={24} />
          <YAxis domain={[-1, 1]} ticks={[-1, 0, 1]} tick={{ fontSize: 10, fontFamily: "IBM Plex Mono" }} width={28} />
          <ReferenceLine y={0} stroke="#B3B3B3" />
          <Tooltip
            formatter={(v) => [Number(v).toFixed(2), "mean score (P(pos) − P(neg))"]}
            labelFormatter={(l, p) => `${fmtDate(String(l))} · n=${(p?.[0]?.payload as { n?: number } | undefined)?.n ?? 0}`}
            contentStyle={{ fontSize: 12, borderRadius: 4 }}
          />
          <Bar dataKey="mean_score" fill="#2E9A45" isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function EventTable({ symbol, bseOnly = false }: { symbol: string; bseOnly?: boolean }) {
  const [offset, setOffset] = useState(0);
  const [type, setType] = useState("");
  const [routine, setRoutine] = useState(false);
  const q = useStockEvents(symbol, { event_type: type || undefined, include_routine: routine, limit: 20, offset });
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-end gap-3">
        <h2 className="label mr-auto">Events</h2>
        <label className="flex items-center gap-2 text-sm">
          <span className="sr-only">Event type</span>
          <select className="input" value={type} onChange={(e) => { setType(e.target.value); setOffset(0); }}>
            <option value="">All event types</option>
            {EVENT_TYPES.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={routine} onChange={(e) => { setRoutine(e.target.checked); setOffset(0); }} />
          include routine filings
        </label>
      </div>
      {q.isPending ? (
        <Skeleton rows={8} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <EmptyState title={`No filings for ${symbol} with these filters`}>
          {bseOnly
            ? "BSE-only company: its filings are collected live from BSE's official feed (from 28 Nov 2026); there is no BSE filing history before that."
            : undefined}
        </EmptyState>
      ) : (
        <>
          <div className="panel overflow-x-auto">
            <table className="table-dense w-full">
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Event</th>
                  <th>Method</th>
                  <th className="!text-right">Extraction conf.</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((e) => (
                  <tr key={e.id}>
                    <td className="num whitespace-nowrap text-xs">{fmtDateTime(e.event_time)}</td>
                    <td><EventTypeBadge type={e.event_type} />{e.needs_review && <span className="ml-1 text-xs text-warn">review</span>}</td>
                    <td className="text-xs text-muted">{e.extraction_method}</td>
                    <td className="num text-right">{fmtScore(e.extraction_confidence)}</td>
                    <td className="whitespace-nowrap text-right">
                      <Link to={`/events/${e.id}`}>Event</Link>
                      {e.story_id && <> · <Link to={`/stories/${e.story_id}`}>Story</Link></>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={q.data.total} limit={20} offset={offset} onChange={setOffset} />
        </>
      )}
    </section>
  );
}

export function StockPage() {
  const symbol = (useParams().symbol ?? "").toUpperCase();
  const [range, setRange] = useState(365);
  const nav = useNavigate();
  const stock = useStock(symbol);
  const prices = useStockPrices(symbol, since(range));
  const markers = useStockMarkers(symbol);
  const sentByDay = useMemo(
    () => new Map((stock.data?.sentiment_trend ?? []).map((r) => [r.date.slice(0, 10), r.mean_score])),
    [stock.data],
  );
  const onPick = useCallback((id: number) => nav(`/events/${id}`), [nav]);

  if (stock.isError && stock.error instanceof ApiError && stock.error.status === 404) {
    return (
      <EmptyState title={`No listed company with the symbol ${symbol}`}>
        Use the NSE symbol (e.g. TCS, RELIANCE) or, for BSE-only companies, the symbol shown in search results. The
        security master covers every NSE and BSE equity.
      </EmptyState>
    );
  }
  return (
    <QueryView q={stock} skeleton={<Skeleton rows={12} />}>
      {(s) => (
        <article>
          <PageTitle
            title={`${s.symbol} · ${s.name}`}
            sub={
              <span className="flex flex-wrap items-center gap-2">
                {s.industry && <Link to={`/sectors/${encodeURIComponent(s.industry)}`}>{s.industry}</Link>}
                <span className="num text-faint">{s.isin}</span>
                {s.bse_code && <span className="num text-faint">BSE {s.bse_code}</span>}
                <Badge>{s.exchanges.replace(",", " + ")}</Badge>
                {s.in_nifty500 && <Badge tone="accent">Nifty 500</Badge>}
              </span>
            }
            right={
              s.last_close !== null && (
                <div className="text-right">
                  <div className="num text-xl">{fmtInr(s.last_close)}</div>
                  <div className="num text-xs text-muted">{s.exchanges === "BSE" ? "BSE close" : "adjusted close"}, {fmtDate(s.last_date)}</div>
                </div>
              )
            }
          />
          <section className="panel mb-6 p-3">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="label">{s.exchanges === "BSE" ? "BSE closing price with events" : "Adjusted price with events"}</h2>
              <div role="group" aria-label="Range" className="flex gap-1">
                {RANGES.map((r) => (
                  <button key={r.label} type="button" aria-pressed={range === r.days} className={`btn !min-h-[28px] !px-2 ${range === r.days ? "!border-accent !text-accent" : ""}`} onClick={() => setRange(r.days)}>
                    {r.label}
                  </button>
                ))}
              </div>
            </div>
            {prices.isPending || markers.isPending ? (
              <Skeleton rows={1} height={340} />
            ) : prices.isError ? (
              <ErrorState error={prices.error} onRetry={() => void prices.refetch()} />
            ) : prices.data.length === 0 ? (
              <EmptyState title={`No price history for ${s.symbol}`}>Prices cover NSE equities (EQ/BE/BZ series) from the bhavcopy archive.</EmptyState>
            ) : (
              <PriceChart bars={prices.data} events={markers.data ?? []} sentimentByDay={sentByDay} onPick={onPick} />
            )}
            <p className="mt-1 text-xs text-faint">
              {s.exchanges === "BSE"
                ? "BSE-only company: unadjusted BSE closing prices (no split/bonus adjustment). Click a marker to open the event."
                : "Prices adjusted for splits, bonuses and rights (TERP). Click a marker to open the event."}
            </p>
          </section>
          <div className="grid gap-6 lg:grid-cols-[7fr_5fr]">
            <EventTable symbol={s.symbol} bseOnly={s.exchanges === "BSE"} />
            <div className="space-y-6">
              <section>
                <h2 className="label mb-2">Sentiment trend (180 days)</h2>
                <SentimentTrend rows={s.sentiment_trend} />
              </section>
              <section>
                <h2 className="label mb-2">This stock's past reaction by event type</h2>
                {s.reaction_by_type.length === 0 ? (
                  <p className="text-sm text-muted">No unconfounded study rows for this stock yet.</p>
                ) : (
                  <table className="table-dense w-full">
                    <thead>
                      <tr>
                        <th>Event type</th>
                        <th className="!text-right"><Term id="n">n</Term></th>
                        <th className="!text-right"><Term id="car-window">Mean CAR[0,+1]</Term></th>
                        <th className="!text-right"><Term id="car-window">Mean CAR[0,+5]</Term></th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...s.reaction_by_type].sort((a, b) => b.n - a.n).map((r) => (
                        <tr key={r.event_type}>
                          <td>{humanize(r.event_type)}</td>
                          <td className="num text-right">{r.n}</td>
                          <td className="text-right"><SignedPct value={r.mean_car_0_1} /></td>
                          <td className="text-right"><SignedPct value={r.mean_car_0_5} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <p className="mt-1 text-xs text-muted">
                  Single-stock means are noisy: small n. Pooled results are in <Link to="/studies">Event studies</Link>. <N n={s.reaction_by_type.reduce((a, r) => a + r.n, 0)} /> stories.
                </p>
              </section>
            </div>
          </div>
        </article>
      )}
    </QueryView>
  );
}
