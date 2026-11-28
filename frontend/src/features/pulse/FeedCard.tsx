import { useState } from "react";
import { Link } from "react-router-dom";
import type { FeedChip, FeedItem } from "../../api/schemas";
import { Avatar, Change, ImpactMeter, SentimentMeter, Sparkline, ago } from "../../components/Market";
import { COVERAGE_LABEL, EVENT_GROUP, type MarkerGroup } from "../../lib/enums";
import { fmtDate, fmtDateTime, fmtScore, humanize } from "../../lib/format";

export const GROUP_COLOR: Record<MarkerGroup, string> = {
  earnings: "#F29926",
  corporate: "#2E9A45",
  governance: "#2F6FB2",
  risk: "#D0342C",
  capital: "#8E44AD",
  other: "#8C8C8C",
};

const SOURCE_LABEL: Record<string, string> = {
  nse_announcement: "NSE filing",
  bse_announcement: "BSE filing",
  google_news: "News",
  rss: "News",
  gdelt: "News",
  rbi: "RBI",
  sebi: "SEBI",
  pib: "PIB",
};

const NEW_HOURS = 3;

export function EventTag({ type }: { type: string | null }) {
  if (!type) return <span className="text-xs text-faint">Untyped news</span>;
  const color = GROUP_COLOR[EVENT_GROUP[type] ?? "other"];
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium" style={{ color }}>
      <span className="h-2 w-2 rounded-sm" style={{ background: color }} aria-hidden="true" />
      {humanize(type)}
    </span>
  );
}

function CompanyChip({ c }: { c: FeedChip }) {
  return (
    <Link
      to={`/stocks/${encodeURIComponent(c.symbol)}`}
      className="chip text-ink"
      title={`${c.name ?? c.symbol}${c.industry ? ` · ${c.industry}` : ""}\nSentiment: ${c.sentiment ?? "–"} (${fmtScore(c.sentiment_score)})\nP(large move): ${c.p_large === null ? "not scored" : `${Math.round(c.p_large * 100)}%`}`}
    >
      <Avatar symbol={c.symbol} size={22} />
      <span className="num text-xs font-semibold">{c.symbol}</span>
      <span className="text-[11px] text-faint">{Math.round(c.relevance * 100)}% rel.</span>
      {c.last_close !== null && <span className="num text-[11px] text-muted">₹{c.last_close.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span>}
      <Change value={c.change_1d} className="text-[11px]" />
      {c.spark.length > 1 && <Sparkline values={c.spark} width={40} height={16} />}
    </Link>
  );
}

function Detail({ item }: { item: FeedItem }) {
  return (
    <div className="mt-3 overflow-x-auto rounded border border-line bg-paper/60">
      <table className="table-dense w-full text-sm">
        <thead>
          <tr>
            <th>Company</th>
            <th>Sentiment</th>
            <th className="!text-right" title="Calibrated probability of a large move over sessions 0 to +1">P(large move)</th>
            <th className="!text-right" title="Probability the large move is up (direction model; weak, AUC 0.55)">P(up)</th>
            <th className="!text-right">Last close</th>
            <th className="!text-right">1-day</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {item.chips.map((c) => (
            <tr key={c.symbol}>
              <td>
                <Link to={`/stocks/${encodeURIComponent(c.symbol)}`} className="font-medium">
                  {c.symbol}
                </Link>
                <span className="ml-2 text-xs text-muted">{c.name}</span>
              </td>
              <td>
                <SentimentMeter score={c.sentiment_score} compact />
              </td>
              <td className="num text-right">{c.p_large === null ? "–" : `${Math.round(c.p_large * 100)}%`}</td>
              <td className="num text-right">{c.p_up === null ? "–" : `${Math.round(c.p_up * 100)}%`}</td>
              <td className="num text-right">{c.last_close === null ? "–" : c.last_close.toLocaleString("en-IN")}</td>
              <td className="text-right">
                <Change value={c.change_1d} />
              </td>
              <td className="text-right">
                {c.alert_id !== null ? (
                  <Link to={`/alerts/${c.alert_id}`} className="text-xs font-medium">
                    Alert →
                  </Link>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-3 py-2 text-[11px] text-muted">
        {item.coverage ? `${COVERAGE_LABEL[item.coverage] ?? item.coverage}${item.coverage_final ? "" : " (provisional, 48 h window open)"}. ` : ""}
        {item.sector_exposed > 0 && `${item.sector_exposed} more stocks are exposed through their sector. `}
        Prices are end-of-day closes. Impact probabilities come from the calibrated impact model; see Model &amp; data.
      </p>
    </div>
  );
}

export function FeedCard({ item, now }: { item: FeedItem; now: number }) {
  const [open, setOpen] = useState(false);
  const fresh = item.time_precision === "exact" && now - new Date(item.first_seen_at.endsWith("Z") ? item.first_seen_at : `${item.first_seen_at}Z`).getTime() < NEW_HOURS * 3600_000;
  const accent = item.sentiment === "positive" ? "bg-up" : item.sentiment === "negative" ? "bg-down" : "bg-line";
  const src = item.url ?? item.attachment_url;
  const hot = (item.impact ?? 0) >= 0.35;
  return (
    <article className={`card-in group relative border-b border-line py-4 pl-4 pr-1 transition-colors hover:bg-surface ${hot ? "bg-brand-soft/40" : ""}`}>
      <span className={`absolute inset-y-3 left-0 w-[3px] rounded-full ${accent} ${hot ? "!w-1" : ""}`} aria-hidden="true" />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        {item.time_precision === "approximate" ? (
          <span className="num" title="The source gave a publication date only; the time of day is unknown">
            {fmtDate(item.first_seen_at)} · date only
          </span>
        ) : (
          <>
            <span className="num">{fmtDateTime(item.first_seen_at)}</span>
            <span>{ago(item.first_seen_at, now)}</span>
          </>
        )}
        <span className="font-medium text-ink">{SOURCE_LABEL[item.source ?? ""] ?? humanize(item.source)}</span>
        {fresh && <span className="rounded bg-down px-1.5 py-px text-[10px] font-bold uppercase tracking-wide text-white">New</span>}
        {hot && <span className="rounded bg-brand px-1.5 py-px text-[10px] font-bold uppercase tracking-wide text-white">High impact</span>}
        <EventTag type={item.event_type} />
      </div>
      <h3 className="mt-1.5 text-lg font-semibold leading-snug tracking-tight">
        <Link to={`/stories/${item.story_id}`} className="text-ink hover:text-accent-strong">
          {item.headline}
        </Link>
      </h3>
      {item.snippet && item.snippet !== item.headline && <p className="mt-1 line-clamp-2 max-w-3xl text-sm text-muted">{item.snippet}</p>}
      {item.chips.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-2">
          {item.chips.map((c) => (
            <CompanyChip key={c.symbol} c={c} />
          ))}
          {item.more_companies > 0 && <span className="self-center text-xs text-muted">+{item.more_companies} more</span>}
        </div>
      )}
      {item.sectors.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {item.sectors.map((s) => (
            <Link key={s} to={`/sectors/${encodeURIComponent(s)}`} className="rounded-full border border-line px-2 py-px text-[11px] text-muted hover:border-accent hover:text-accent hover:no-underline">
              {s}
            </Link>
          ))}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <SentimentMeter score={item.sentiment_score} n={item.sentiment_n} />
        <ImpactMeter p={item.impact} note={item.impact_note} />
        <span className="text-xs text-muted">
          {[item.n_filings && `${item.n_filings} filing${item.n_filings > 1 ? "s" : ""}`, item.n_media && `${item.n_media} news`, item.n_regulator && `${item.n_regulator} regulator`]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {src && (
          <a href={src} target="_blank" rel="noreferrer noopener" className="text-xs font-medium">
            Open source ↗
          </a>
        )}
        {item.chips.length > 0 && (
          <button type="button" className="ml-auto text-xs font-medium text-accent hover:underline" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
            {open ? "Hide details ▴" : "Why it matters ▾"}
          </button>
        )}
      </div>
      {open && <Detail item={item} />}
    </article>
  );
}
