import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useSectorEvents, useSectorIndex, useSectors } from "../../api/hooks";
import { EventTypeBadge, PageTitle, Pager, Symbol } from "../../components/Bits";
import { EmptyState, ErrorState, QueryView, Skeleton } from "../../components/States";
import { EVENT_TYPES } from "../../lib/enums";
import { fmtDate, fmtDateTime, humanize } from "../../lib/format";

export function SectorsIndex() {
  const q = useSectors();
  return (
    <section>
      <PageTitle title="Sectors" sub="NSE industry classification of Nifty 500 members. Sector studies use the matching NSE sectoral index, or an equal-weighted portfolio (EW) where none exists." />
      <QueryView q={q}>
        {(rows) => (
          <div className="panel overflow-x-auto">
            <table className="table-dense w-full">
              <thead>
                <tr>
                  <th>Sector</th>
                  <th className="!text-right">Nifty 500 companies</th>
                  <th>Benchmark</th>
                  <th className="!text-right">Stories, last 30 days</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.sector}>
                    <td><Link to={`/sectors/${encodeURIComponent(s.sector)}`}>{s.sector}</Link></td>
                    <td className="num text-right">{s.companies}</td>
                    <td className="text-sm text-muted">{s.benchmark}</td>
                    <td className="num text-right">{s.stories_30d}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </QueryView>
    </section>
  );
}

function IndexChart({ sector }: { sector: string }) {
  const from = new Date(Date.now() - 2 * 365 * 86_400_000).toISOString().slice(0, 10);
  const q = useSectorIndex(sector, from);
  if (q.isPending) return <Skeleton rows={1} height={240} />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data.index) return <p className="text-sm text-muted">{q.data.note}</p>;
  const data = q.data.series.map((p) => ({ d: p.date.slice(0, 10), close: p.close }));
  return (
    <div>
      <p className="mb-1 text-sm">{q.data.index}, daily close (2 years)</p>
      <div className="h-60" role="img" aria-label={`${q.data.index} daily close`}>
        <ResponsiveContainer>
          <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="#EEEEEE" vertical={false} />
            <XAxis dataKey="d" tick={{ fontSize: 10, fontFamily: "IBM Plex Mono" }} minTickGap={40} tickFormatter={(d: string) => fmtDate(d)} />
            <YAxis domain={["auto", "auto"]} tick={{ fontSize: 10, fontFamily: "IBM Plex Mono" }} width={60} tickFormatter={(v: number) => v.toLocaleString("en-IN")} />
            <Tooltip formatter={(v) => [Number(v).toLocaleString("en-IN"), "close"]} labelFormatter={(l) => fmtDate(String(l))} contentStyle={{ fontSize: 12, borderRadius: 4 }} />
            <Line dataKey="close" stroke="#2E9A45" dot={false} strokeWidth={1.5} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function SectorPage() {
  const sector = decodeURIComponent(useParams().sector ?? "");
  const [offset, setOffset] = useState(0);
  const [type, setType] = useState("");
  const q = useSectorEvents(sector, { event_type: type || undefined, limit: 25, offset });
  return (
    <section>
      <PageTitle title={sector} sub="Events filed by companies in this sector, and macro or regulatory stories tagged to it." />
      <div className="panel mb-6 p-3">
        <IndexChart sector={sector} />
      </div>
      <div className="mb-2 flex flex-wrap items-center gap-3">
        <h2 className="label mr-auto">Sector events</h2>
        <select className="input" aria-label="Event type" value={type} onChange={(e) => { setType(e.target.value); setOffset(0); }}>
          <option value="">All event types</option>
          {EVENT_TYPES.filter((t) => t !== "routine").map((t) => <option key={t} value={t}>{humanize(t)}</option>)}
        </select>
      </div>
      {q.isPending ? (
        <Skeleton rows={10} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => void q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <EmptyState title={`No events for ${sector} with this filter`} />
      ) : (
        <>
          <div className="panel overflow-x-auto">
            <table className="table-dense w-full">
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Stock</th>
                  <th>Event</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((e) => (
                  <tr key={e.id}>
                    <td className="num whitespace-nowrap text-xs">{fmtDateTime(e.event_time)}</td>
                    <td>{e.symbol ? <Symbol symbol={e.symbol} /> : <span className="text-muted">{e.sector ?? "macro"}</span>}</td>
                    <td><EventTypeBadge type={e.event_type} /></td>
                    <td className="text-right"><Link to={`/events/${e.id}`}>Open</Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={q.data.total} limit={25} offset={offset} onChange={setOffset} />
        </>
      )}
    </section>
  );
}
