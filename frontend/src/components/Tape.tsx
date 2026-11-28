/** Shell widgets: scrolling latest-headline ticker and the index tape (end-of-day closes). */
import { Link } from "react-router-dom";
import { useHealth, useOverview } from "../api/hooks";
import { fmtDate, fmtDateTime, fmtTime, humanize } from "../lib/format";
import { Change, LiveDot, Sparkline } from "./Market";

const dotColor = (s: string | null) => (s === "positive" ? "bg-up" : s === "negative" ? "bg-down" : "bg-faint");

export function HeadlineTicker() {
  const ov = useOverview(7);
  const items = ov.data?.ticker ?? [];
  return (
    <div className="flex h-8 items-stretch overflow-hidden bg-[#1B5E2B] text-xs text-white">
      <span className="z-10 flex shrink-0 items-center gap-2 bg-brand px-3 font-semibold uppercase tracking-wider">
        <LiveDot />
        Latest
      </span>
      <div className="marquee group relative flex-1 overflow-hidden" aria-label="Latest stories">
        {items.length > 0 && (
          <div className="marquee-track flex w-max items-center group-hover:[animation-play-state:paused]">
            {[0, 1].map((copy) => (
              <ul key={copy} className="flex items-center" aria-hidden={copy === 1}>
                {items.map((t) => (
                  <li key={`${copy}-${t.story_id}`} className="flex items-center gap-2 whitespace-nowrap px-5">
                    <span className={`h-1.5 w-1.5 rounded-full ${dotColor(t.sentiment)}`} aria-hidden="true" />
                    <span className="num text-white/60">{fmtTime(t.first_seen_at)}</span>
                    {t.symbol && <span className="num font-semibold text-brand-soft">{t.symbol}</span>}
                    <Link to={`/stories/${t.story_id}`} tabIndex={copy ? -1 : 0} className="text-white hover:text-white hover:underline">
                      {t.headline.length > 110 ? `${t.headline.slice(0, 110)}…` : t.headline}
                    </Link>
                    {t.event_type && <span className="rounded bg-white/10 px-1.5 text-[10px] uppercase tracking-wide text-white/80">{humanize(t.event_type)}</span>}
                  </li>
                ))}
              </ul>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function IndexTape() {
  const ov = useOverview(7);
  const health = useHealth();
  const lite = health.data?.lite_mode ?? false;      // online snapshot: no live worker by design
  const stalled = !lite && health.data?.status === "degraded";
  const idx = ov.data?.indices ?? [];
  if (!idx.length) return <div className="h-11 border-b border-line bg-surface" />;
  return (
    <div className="border-b border-line bg-surface">
      <div className="marquee group overflow-hidden">
        <div className="marquee-track marquee-slow flex w-max group-hover:[animation-play-state:paused]">
          {[0, 1].map((copy) => (
            <ul key={copy} className="flex" aria-hidden={copy === 1}>
              {idx.map((i) => (
                <li key={`${copy}-${i.name}`} className="flex items-center gap-2 border-r border-wash px-4 py-1.5">
                  <span className="text-xs font-semibold uppercase tracking-wide text-ink">{i.name}</span>
                  <span className="num text-xs">{i.close.toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span>
                  <Change value={i.change_1d} className="text-xs" />
                  <Sparkline values={i.spark} width={56} height={20} />
                </li>
              ))}
            </ul>
          ))}
        </div>
      </div>
      <div className="mx-auto flex max-w-app flex-wrap items-center justify-between gap-2 border-t border-wash px-4 py-1 text-[11px] text-muted">
        <span>
          <span className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full align-middle ${stalled || lite ? "bg-warn" : "bg-up"}`} aria-hidden="true" />
          {lite ? (
            <span className="font-medium text-ink">Online snapshot: filings, news and prices as of the dates shown</span>
          ) : stalled ? (
            <span className="font-medium text-warn" title="No successful live cycle in the last 26 hours: start the worker (python -m worker, or the worker container)">
              Live updates paused: the worker has not run recently
            </span>
          ) : (
            <>
              <span className="font-medium text-ink">Filings &amp; news: live</span> (NSE every 5 min, BSE every minute, news every 30 min)
            </>
          )}
          {ov.data?.latest_filing_at && (
            <>
              {" "}· latest filing <span className="num text-ink">{fmtDateTime(ov.data.latest_filing_at)}</span>
            </>
          )}
          {" "}· <span className="font-medium text-ink">Prices: end-of-day</span>, last session{" "}
          <span className="num text-ink">{fmtDate(ov.data?.as_of)}</span>
          {lite ? " (NSE bhavcopy)" : ", updated daily after 19:30 IST (NSE bhavcopy)"}
        </span>
        <span>Sources: NSE · BSE · RBI · news RSS</span>
      </div>
    </div>
  );
}
