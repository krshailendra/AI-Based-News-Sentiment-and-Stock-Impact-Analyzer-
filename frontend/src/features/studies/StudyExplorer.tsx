import { useCoverageTables, useStudyDetail, useStudyTable } from "../../api/hooks";
import type { AggRow } from "../../api/schemas";
import { PageTitle, SignedPct } from "../../components/Bits";
import { CarChart, SERIES_COLOURS, type CurveSeries } from "../../components/CarChart";
import { EmptyState, QueryView, Skeleton } from "../../components/States";
import { COVERAGE_LABEL, COVERAGES } from "../../lib/enums";
import { fmtCi, humanize } from "../../lib/format";
import { useUrlState } from "../../lib/useUrlState";
import { Term } from "../../components/Term";

const METRIC_LABEL: Record<string, string> = {
  car_0_1: "CAR[0,+1]",
  car_0_5: "CAR[0,+5]",
  car_0_20: "CAR[0,+20]",
  pre_drift: "pre-drift [−5,−1]",
  ar0: "AR day 0",
};
const SPLIT_KEY: Record<string, string> = { sentiment: "sentiment", coverage: "coverage", intraday: "intraday", sue: "sue_bucket" };

function pct(v: unknown) {
  return typeof v === "number" ? <SignedPct value={v} /> : <span className="text-muted">–</span>;
}

function AggTable({ rows, groupKey, metric = "car_0_1", onPick, picked }: { rows: AggRow[]; groupKey: string; metric?: string; onPick?: (g: string) => void; picked?: string }) {
  const r = rows.filter((x) => x.metric === metric).sort((a, b) => b.n - a.n);
  if (r.length === 0) return <p className="text-sm text-muted">No rows.</p>;
  return (
    <table className="table-dense w-full">
      <thead>
        <tr>
          <th>{humanize(groupKey)}</th>
          <th className="!text-right"><Term id="n">n</Term></th>
          <th className="!text-right"><Term id={metric === "pre_drift" ? "pre-drift" : "car-window"}>Mean {METRIC_LABEL[metric] ?? metric}</Term></th>
          <th><Term id="ci">95% CI</Term></th>
          <th className="!text-right"><Term id="mean-median">Median</Term></th>
          <th className="!text-right"><Term id="pct-positive">% positive</Term></th>
        </tr>
      </thead>
      <tbody>
        {r.map((x) => {
          const g = String(x[groupKey]);
          return (
            <tr key={g} className={picked === g ? "bg-accent-soft" : ""}>
              <td>
                {onPick ? (
                  <button type="button" className="text-left text-accent hover:underline" onClick={() => onPick(g)}>{humanize(COVERAGE_LABEL[g] ?? g)}</button>
                ) : (
                  humanize(COVERAGE_LABEL[g] ?? g)
                )}
              </td>
              <td className="num text-right">{x.n.toLocaleString("en-IN")}</td>
              <td className="text-right">{pct(x.mean)}</td>
              <td className="num whitespace-nowrap text-xs">{fmtCi(x.ci_lo, x.ci_hi)}</td>
              <td className="text-right">{pct(x.median)}</td>
              <td className="num text-right">{typeof x.pct_positive === "number" ? `${Math.round(x.pct_positive * 100)}%` : "–"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Detail({ eventType, split, setSplit, onPickResultsSue }: { eventType: string; split: string; setSplit: (s: string) => void; onPickResultsSue: () => void }) {
  const q = useStudyDetail(eventType, split || undefined);
  return (
    <QueryView q={q} skeleton={<Skeleton rows={1} height={300} />}>
      {(d) => {
        const series: CurveSeries[] = [{ name: "Stock CAR", points: d.curve, colour: SERIES_COLOURS[0]! }];
        if (d.sector_curve && d.sector_curve.length) series.push({ name: "Sector index CAR", points: d.sector_curve, colour: SERIES_COLOURS[2]! });
        const key = SPLIT_KEY[split] ?? "";
        return (
          <div>
            {d.curve.length === 0 ? <EmptyState title="No complete, unconfounded windows for this event type" /> : <CarChart series={series} />}
            <p className="mt-1 text-xs text-muted">
              Mean CAR[−5, t]: abnormal return (market model vs Nifty 500) accumulated from 5 sessions before the event. Band: 95% bootstrap
              interval (2,000 resamples). Confounded pairs excluded. The curve uses only pairs with a complete −5…+20 window, so its n is
              smaller than the table's, which counts every pair with CAR[0,+1].
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <span className="label">Split CAR[0,+1] by</span>
              {["", "sentiment", "sue", "coverage", "intraday"].map((s) => (
                <button
                  key={s || "none"}
                  type="button"
                  aria-pressed={split === s}
                  title={s === "sue" && eventType !== "results" ? "Earnings surprise applies to quarterly results: this switches to Results" : undefined}
                  className={`btn !min-h-[28px] ${split === s ? "!border-accent !text-accent" : ""}`}
                  onClick={() => (s === "sue" && eventType !== "results" ? onPickResultsSue() : setSplit(s))}
                >
                  {s === "" ? "None" : s === "sue" ? "Earnings surprise (SUE)" : humanize(s)}
                </button>
              ))}
            </div>
            {split && (
              <div className="panel mt-3 overflow-x-auto">
                {d.split.length === 0 ? (
                  <p className="p-3 text-sm text-muted">
                    {split === "sue"
                      ? eventType === "results"
                        ? "No results stories have an earnings surprise yet: SUE needs at least 6 of the last 8 year-on-year EPS changes (about three years of the company's filed results)."
                        : "The earnings-surprise split applies to quarterly results only."
                      : "No rows for this split yet."}
                  </p>
                ) : (
                  <>
                    <AggTable rows={d.split} groupKey={key} />
                    {split === "sue" && (
                      <p className="px-3 pb-3 text-xs text-muted">
                        SUE = (reported EPS − seasonal random-walk forecast) ÷ σ of past forecast errors, from the company's own filed history only
                        (analyst consensus is not freely available). Miss &lt; −0.5σ, beat &gt; +0.5σ. Directly named companies, unconfounded pairs.
                      </p>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        );
      }}
    </QueryView>
  );
}

function CoverageTab() {
  const q = useCoverageTables();
  return (
    <QueryView q={q}>
      {(c) => {
        if (c.note) return <EmptyState title="Filings vs media needs fused stories">{c.note}</EmptyState>;
        const t = c.tables;
        const rows = (k: string) => (t[k] ?? []) as AggRow[];
        const curves = (t.curves_by_coverage ?? []) as { coverage: string; day: number; n: number; car: number; ci_lo: number; ci_hi: number }[];
        const series: CurveSeries[] = COVERAGES.filter((cv) => curves.some((p) => p.coverage === cv)).map((cv, i) => ({
          name: COVERAGE_LABEL[cv] ?? cv,
          points: curves.filter((p) => p.coverage === cv),
          colour: SERIES_COLOURS[i % SERIES_COLOURS.length]!,
        }));
        return (
          <div className="space-y-6">
            <p className="max-w-3xl text-sm text-muted">
              Coverage is a label given 48 hours after a story starts: whether an exchange filing, media or both covered it, and which came first. It is
              never a model input. Pre-drift [−5,−1] for media-first stories shows how much moved before the filing.
            </p>
            {series.length > 0 && <CarChart series={series} height={320} />}
            <div className="grid gap-6 lg:grid-cols-2">
              <div className="panel overflow-x-auto"><h3 className="label px-3 pt-3">CAR[0,+1] by coverage</h3><AggTable rows={rows("stock_by_coverage")} groupKey="coverage" /></div>
              <div className="panel overflow-x-auto"><h3 className="label px-3 pt-3">Pre-drift [−5,−1] by coverage</h3><AggTable rows={rows("stock_by_coverage")} groupKey="coverage" metric="pre_drift" /></div>
              <div className="panel overflow-x-auto"><h3 className="label px-3 pt-3">Mentioned vs sector exposure</h3><AggTable rows={rows("stock_by_link_kind")} groupKey="link_kind" /></div>
              <div className="panel overflow-x-auto"><h3 className="label px-3 pt-3">Media-only stories by timestamp precision</h3><AggTable rows={rows("media_only_by_precision")} groupKey="time_precision" /></div>
            </div>
          </div>
        );
      }}
    </QueryView>
  );
}

export function StudyExplorer() {
  const [f, set] = useUrlState(["tab", "type", "split", "scope"] as const);
  const tab = f.tab || "types";
  const scope = f.scope || "stock";
  const table = useStudyTable(scope);
  const picked = f.type || "order_win";
  return (
    <section>
      <PageTitle
        title="Event studies"
        sub="How NSE stocks moved after past stories, by event type. Unit: one story–company pair. Every statistic shows n."
        right={
          <div role="tablist" className="flex gap-1">
            {[["types", "By event type"], ["coverage", "Filings vs media"]].map(([k, l]) => (
              <button key={k} role="tab" type="button" aria-selected={tab === k} className={`btn ${tab === k ? "!border-accent !text-accent" : ""}`} onClick={() => set({ tab: k === "types" ? null : k })}>
                {l}
              </button>
            ))}
          </div>
        }
      />
      {tab === "coverage" ? (
        <CoverageTab />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[5fr_7fr]">
          <div>
            <div className="mb-2 flex items-center gap-2">
              <span className="label mr-auto">
                CAR[0,+1] by event type{" "}
                {table.data?.run && <span className="normal-case">({table.data.run === "phase6" ? "fused stories: filings + news" : "filings only"})</span>}
              </span>
              {["stock", "sector"].map((s) => (
                <button key={s} type="button" aria-pressed={scope === s} className={`btn !min-h-[28px] ${scope === s ? "!border-accent !text-accent" : ""}`} onClick={() => set({ scope: s === "stock" ? null : s })}>
                  {humanize(s)}
                </button>
              ))}
            </div>
            <QueryView q={table}>
              {(t) =>
                t.rows.length === 0 ? (
                  <EmptyState title="No event study yet">{t.note}</EmptyState>
                ) : (
                  <div className="panel max-h-[620px] overflow-auto">
                    <AggTable rows={t.rows} groupKey="event_type" onPick={(g) => set({ type: g })} picked={picked} />
                  </div>
                )
              }
            </QueryView>
            <p className="mt-2 text-xs text-muted">
              {scope === "sector" ? "Sector scope: sectoral index (or EW portfolio) minus Nifty 500, each sector-day counted once." : "Directly named companies only. Pick a row to see its curve."}
            </p>
          </div>
          <div>
            <h2 className="mb-2 font-medium">{humanize(picked)}</h2>
            <div className="overflow-x-auto">
              <div className="min-w-[520px]">
                <Detail eventType={picked} split={f.split} setSplit={(s) => set({ split: s || null })} onPickResultsSue={() => set({ type: "results", split: "sue" })} />
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
