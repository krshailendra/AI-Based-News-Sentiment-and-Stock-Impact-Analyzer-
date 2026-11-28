import { Term } from "../../components/Term";
import { Link, useParams } from "react-router-dom";
import { useStory } from "../../api/hooks";
import type { Story } from "../../api/schemas";
import { Badge, EventTypeBadge, LinkKindBadge, PageTitle, SentimentLabel, SignedPct, Symbol } from "../../components/Bits";
import { QueryView, Skeleton } from "../../components/States";
import { COVERAGE_LABEL } from "../../lib/enums";
import { fmtDate, fmtDateTime, fmtPublished, fmtScore, fmtSigned, humanize, minutesLabel } from "../../lib/format";

const SOURCE_LABEL: Record<string, string> = {
  nse_announcement: "NSE filing",
  bse_announcement: "BSE filing",
  rss: "News (RSS)",
  google_news: "Google News",
  gdelt: "News (GDELT)",
  rbi: "RBI",
  sebi: "SEBI",
  pib: "PIB",
};

function Timeline({ s }: { s: Story }) {
  return (
    <ol className="relative border-l border-line pl-5">
      {s.timeline.map((d) => (
        <li key={d.id} className="mb-4">
          <span
            aria-hidden="true"
            className={`absolute -left-[5px] mt-1.5 h-2.5 w-2.5 rounded-full ${d.source_group === "filing" ? "bg-accent" : "border border-muted bg-surface"}`}
          />
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="num text-muted">{fmtPublished(d.published_at, d.time_precision)}</span>
            <Badge tone={d.source_group === "filing" ? "accent" : "neutral"}>{SOURCE_LABEL[d.source] ?? d.source}</Badge>
            {d.time_precision !== "exact" && <span className="text-warn">time: {d.time_precision}</span>}
          </div>
          <p className="mt-0.5">
            {d.url ? (
              <a href={d.url} target="_blank" rel="noopener noreferrer nofollow">
                {d.title}
              </a>
            ) : (
              d.title
            )}
          </p>
          {d.snippet && d.source_group !== "filing" && <p className="mt-0.5 text-sm text-muted">{d.snippet}</p>}
        </li>
      ))}
    </ol>
  );
}

export function StoryBody({ s }: { s: Story }) {
  const ret = new Map(s.returns.filter((r) => r.scope === "stock" && r.symbol).map((r) => [r.symbol as string, r]));
  const sectorRet = s.returns.filter((r) => r.scope === "sector");
  const sent = new Map(s.sentiment.map((x) => [x.symbol ?? x.sector ?? "", x]));
  return (
    <div className="grid gap-6 lg:grid-cols-[5fr_7fr]">
      <section>
        <h2 className="label mb-2">Timeline</h2>
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
          <Badge>{COVERAGE_LABEL[s.coverage ?? ""] ?? "Coverage pending"}</Badge>
          {s.media_lead_minutes !== null && <span className="num text-muted">{minutesLabel(s.media_lead_minutes)}</span>}
        </div>
        <p className="mb-4 text-xs text-muted">{s.coverage_note} Coverage is labelled after the fact and is never a model input.</p>
        <Timeline s={s} />
      </section>
      <section>
        <h2 className="label mb-2">
          Affected stocks and sectors <span className="num normal-case tracking-normal">({s.affected_total} total; sector exposure shows the top 20 by turnover)</span>
        </h2>
        <div className="panel overflow-x-auto">
          <table className="table-dense w-full">
            <thead>
              <tr>
                <th>Stock / sector</th>
                <th>Link</th>
                <th className="!text-right"><Term id="relevance">Relevance</Term></th>
                <th>Day-0 sentiment</th>
                <th className="!text-right">CAR[0,+1]</th>
                <th className="!text-right">CAR[0,+5]</th>
              </tr>
            </thead>
            <tbody>
              {s.affected.map((a) => {
                const r = a.symbol ? ret.get(a.symbol) : undefined;
                const se = sent.get(a.symbol ?? a.sector ?? "");
                return (
                  <tr key={`${a.symbol ?? ""}|${a.sector ?? ""}`}>
                    <td>
                      {a.symbol ? <Symbol symbol={a.symbol} /> : <Link to={`/sectors/${encodeURIComponent(a.sector ?? "")}`}>{a.sector}</Link>}
                      {a.name && <div className="max-w-[220px] truncate text-xs text-muted" title={a.name}>{a.name}</div>}
                      {a.via_sector && <div className="text-xs text-faint">via {a.via_sector}</div>}
                    </td>
                    <td>
                      <LinkKindBadge kind={a.link_kind} />
                    </td>
                    <td className="num text-right">{fmtScore(a.relevance)}</td>
                    <td>{se ? <SentimentLabel label={se.day0_label} prob={se.day0_prob} /> : <span className="text-muted">–</span>}</td>
                    <td className="text-right">{r ? <SignedPct value={r.car_0_1} /> : <span className="text-muted">–</span>}</td>
                    <td className="text-right">
                      {r ? <SignedPct value={r.car_0_5} /> : <span className="text-muted">–</span>}
                      {r?.confounded && <div className="text-xs text-warn" title="Another story for this stock within ±2 sessions">confounded</div>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {sectorRet.length > 0 && (
          <div className="mt-4 text-sm">
            <h3 className="label mb-1">Sector reaction (sector index minus Nifty 500)</h3>
            <ul>
              {sectorRet.map((r) => (
                <li key={`${r.sector}-${r.benchmark}`} className="flex flex-wrap gap-3">
                  <span>{r.sector}</span>
                  <span className="text-muted">{r.benchmark}</span>
                  <span>
                    CAR[0,+1] <SignedPct value={r.car_0_1} />
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {s.returns.length > 0 && (
          <p className="mt-3 text-xs text-muted">
            Day 0 = {fmtDate(s.returns[0]?.day0)}. Market model vs Nifty 500, estimated over trading days −250 to −30
            {s.returns[0] ? ` (β ${fmtSigned(s.returns[0].beta)}, ${s.returns[0].est_n} days)` : ""}. Blank cells: the window has not closed or
            prices are missing.
          </p>
        )}
      </section>
    </div>
  );
}

export function StoryPage() {
  const id = Number(useParams().id);
  const q = useStory(id);
  return (
    <QueryView q={q} skeleton={<Skeleton rows={10} />}>
      {(s) => (
        <article>
          <PageTitle
            title={s.timeline[0]?.title ?? `Story ${s.id}`}
            sub={
              <span className="flex flex-wrap items-center gap-2">
                <EventTypeBadge type={s.primary_event_type} />
                <span className="num">first seen {fmtDateTime(s.first_seen_at)}</span>
                <span>from {humanize(s.first_source)}</span>
                <span className="num text-faint">{s.timeline.length} documents</span>
              </span>
            }
          />
          <StoryBody s={s} />
        </article>
      )}
    </QueryView>
  );
}
