import { Term } from "../../components/Term";
import { Link, useParams } from "react-router-dom";
import { useEvent } from "../../api/hooks";
import { Badge, EventTypeBadge, PageTitle, SentimentLabel, SignedPct, Symbol } from "../../components/Bits";
import { QueryView, Skeleton } from "../../components/States";
import { fmtDate, fmtDateTime, fmtInrCompact, fmtScore, fmtSigned, humanize } from "../../lib/format";
import { AnalogBox } from "../alerts/AlertDetailPage";

function FieldValue({ v }: { v: unknown }) {
  if (v === null || v === undefined) return <span className="text-muted">–</span>;
  if (typeof v === "object" && v !== null && "unit" in v) {
    const o = v as { value?: number; unit?: string; quote?: string };
    const mult: Record<string, number> = { rupees: 1, thousand: 1e3, lakh: 1e5, million: 1e6, crore: 1e7, billion: 1e9 };
    const inr = o.value !== undefined && o.unit ? o.value * (mult[o.unit] ?? 1) : null;
    return (
      <span>
        <span className="num">{fmtInrCompact(inr)}</span>
        {o.quote && <span className="ml-2 text-xs text-muted">“{o.quote}”</span>}
      </span>
    );
  }
  if (typeof v === "object" && v !== null && "value" in v) {
    const o = v as { value?: unknown; quote?: string };
    return (
      <span>
        {String(o.value)}
        {o.quote && <span className="ml-2 text-xs text-muted">“{o.quote}”</span>}
      </span>
    );
  }
  if (typeof v === "object") return <span className="num text-xs">{JSON.stringify(v)}</span>;
  if (typeof v === "boolean") return <span>{v ? "Yes" : "No"}</span>;
  return <span>{typeof v === "string" && v.length > 3 ? humanize(v) : String(v)}</span>;
}

export function EventPage() {
  const id = Number(useParams().id);
  const q = useEvent(id);
  return (
    <QueryView q={q} skeleton={<Skeleton rows={10} />}>
      {(e) => {
        const fields = Object.entries(e.fields ?? {}).filter(([k]) => !k.startsWith("_"));
        const meta = ((e.fields ?? {}) as Record<string, unknown>)._meta as { method?: string } | undefined;
        return (
          <article>
            <PageTitle
              title={e.document.title}
              sub={
                <span className="flex flex-wrap items-center gap-2">
                  <Symbol symbol={e.symbol} />
                  <EventTypeBadge type={e.event_type} />
                  <span className="num">{fmtDateTime(e.event_time)}</span>
                  {e.intraday !== null && <span>{e.intraday ? "during market hours" : "outside market hours"}</span>}
                  {e.story_id && <Link to={`/stories/${e.story_id}`}>Open story</Link>}
                  {e.document.url && (
                    <a href={e.document.url} target="_blank" rel="noopener noreferrer nofollow">
                      Source
                    </a>
                  )}
                </span>
              }
            />
            <div className="grid gap-6 lg:grid-cols-2">
              <section className="panel p-4">
                <h2 className="label mb-2">Extraction</h2>
                <p className="text-sm">
                  {humanize(e.extraction_method)} · confidence <span className="num">{fmtScore(e.extraction_confidence)}</span>
                  {e.needs_review && <Badge tone="warn">needs review</Badge>}
                </p>
                {fields.length > 0 ? (
                  <dl className="mt-3 space-y-2 text-sm">
                    {fields.map(([k, v]) => (
                      <div key={k} className="grid grid-cols-[160px_1fr] gap-2">
                        <dt className="text-muted">{humanize(k)}</dt>
                        <dd>
                          <FieldValue v={v} />
                        </dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
                {fields.length > 0 && (
                  <p className="mt-2 text-xs text-faint">
                    Fields by {meta?.method === "rule" ? "pattern rules on the filing subject and text" : "the LLM"}; every value shows the
                    text it came from. Counterparty listed = found in the NSE/BSE security master.
                  </p>
                )}
                {fields.length === 0 && (
                  <p className="mt-2 text-sm text-muted">No structured fields extracted for this event.</p>
                )}
                {e.sue && (
                  <div className="mt-4 text-sm">
                    <h3 className="label mb-1">Earnings surprise (SUE)</h3>
                    {typeof e.sue.sue === "number" ? (
                      <p>
                        SUE <span className="num">{fmtSigned(e.sue.sue as number)}</span> on {String(e.sue.metric ?? "eps").toUpperCase()}, quarter
                        ending {fmtDate(String(e.sue.period_end))} ({String(e.sue.basis)})
                      </p>
                    ) : (
                      <p className="text-muted">No SUE: {humanize(String(e.sue.reason ?? "unavailable"))}</p>
                    )}
                  </div>
                )}
              </section>
              <section className="panel p-4">
                <h2 className="label mb-2">Companies found</h2>
                <table className="table-dense w-full">
                  <thead>
                    <tr>
                      <th>Entity</th>
                      <th>Mention</th>
                      <th className="!text-right">Salience</th>
                      <th className="!text-right">Link conf.</th>
                    </tr>
                  </thead>
                  <tbody>
                    {e.entities.map((x) => (
                      <tr key={`${x.org_name}-${x.symbol ?? ""}`}>
                        <td>{x.symbol ? <Symbol symbol={x.symbol} /> : <span>{x.org_name}</span>}{!x.is_listed && <span className="ml-1 text-xs text-faint">unlisted</span>}</td>
                        <td>{humanize(x.mention_type)}</td>
                        <td className="num text-right">{fmtScore(x.salience)}</td>
                        <td className="num text-right">{fmtScore(x.link_confidence)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <h2 className="label mb-2 mt-4">Sentiment</h2>
                <ul className="space-y-1 text-sm">
                  {e.sentiment.length === 0 && <li className="text-muted">Not analysed yet.</li>}
                  {e.sentiment.map((x) => (
                    <li key={`${x.symbol ?? ""}${x.sector ?? ""}`} className="flex gap-3">
                      <span className="num w-28">{x.symbol ?? x.sector}</span>
                      <SentimentLabel label={x.label} prob={x.prob} calibrated={x.calibrated} />
                      <span className="text-xs text-faint">{x.method}</span>
                    </li>
                  ))}
                </ul>
              </section>
            </div>
            <section className="mt-6">
              <h2 className="label mb-2">Market reaction</h2>
              {e.returns.length === 0 ? (
                <p className="text-sm text-muted">No study row: the return window may not have closed yet, or the stock is outside the Nifty 500 universe.</p>
              ) : (
                <div className="panel overflow-x-auto">
                  <table className="table-dense w-full">
                    <thead>
                      <tr>
                        <th>Target</th>
                        <th>Day 0</th>
                        <th className="!text-right">AR day 0</th>
                        <th className="!text-right">CAR[0,+1]</th>
                        <th className="!text-right">CAR[0,+5]</th>
                        <th className="!text-right">CAR[0,+20]</th>
                        <th className="!text-right"><Term id="pre-drift">Pre-drift [−5,−1]</Term></th>
                        <th className="!text-right">Abn. volume</th>
                      </tr>
                    </thead>
                    <tbody>
                      {e.returns.map((r) => (
                        <tr key={`${r.symbol ?? ""}|${r.sector ?? ""}|${r.scope}`}>
                          <td>
                            {r.symbol ?? r.sector} <span className="text-xs text-muted">{r.scope === "sector" ? r.benchmark : humanize(r.link_kind)}</span>
                            {r.confounded && <div className="text-xs text-warn">confounded</div>}
                          </td>
                          <td className="num">{fmtDate(r.day0)}</td>
                          <td className="text-right"><SignedPct value={r.ar0} /></td>
                          <td className="text-right"><SignedPct value={r.car_0_1} /></td>
                          <td className="text-right"><SignedPct value={r.car_0_5} /></td>
                          <td className="text-right"><SignedPct value={r.car_0_20} /></td>
                          <td className="text-right"><SignedPct value={r.pre_drift} /></td>
                          <td className="num text-right">{fmtSigned(r.abn_volume)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {e.analogs && (
                <div className="mt-4">
                  <h2 className="label mb-2">Similar past stories</h2>
                  <AnalogBox a={e.analogs} />
                </div>
              )}
            </section>
          </article>
        );
      }}
    </QueryView>
  );
}
