import { Term } from "../../components/Term";
import { useEvaluation, useHealth } from "../../api/hooks";
import { Badge, PageTitle } from "../../components/Bits";
import { CalibrationChart, type ReliabilityBin } from "../../components/CalibrationChart";
import { EmptyState, QueryView, Skeleton } from "../../components/States";
import { fmtDateTime, fmtInt, humanize } from "../../lib/format";

type Metrics = { n?: number; positives?: number; auc?: number; pr_auc?: number; brier?: number; reliability?: ReliabilityBin[]; note?: string };

function MetricRow({ name, m }: { name: string; m: Metrics | undefined }) {
  return (
    <tr>
      <td>{name}</td>
      <td className="num text-right">{m?.n !== undefined ? fmtInt(m.n) : "–"}</td>
      <td className="num text-right">{m?.auc?.toFixed(3) ?? "–"}</td>
      <td className="num text-right">{m?.pr_auc?.toFixed(3) ?? "–"}</td>
      <td className="num text-right">{m?.brier?.toFixed(4) ?? "–"}</td>
    </tr>
  );
}

function ImpactSection({ impact }: { impact: Record<string, unknown> | null }) {
  if (!impact) {
    return (
      <EmptyState title="Impact model not trained yet">
        Run <code className="num">python -m pipeline.cli train-impact</code> after the phase 6 study. Until then alert confidence uses analogs and extraction
        confidence only.
      </EmptyState>
    );
  }
  const lm = (impact.large_move ?? {}) as Record<string, Metrics>;
  const n = (impact.n ?? {}) as Record<string, number>;
  const br = (impact.base_rate ?? {}) as Record<string, number>;
  const split = (impact.split ?? {}) as Record<string, string>;
  const dir = (impact.direction_given_large ?? {}) as Record<string, Metrics | string>;
  const rel = lm.lightgbm_isotonic?.reliability ?? [];
  return (
    <div className="grid gap-6 lg:grid-cols-[7fr_5fr]">
      <div>
        <p className="text-sm text-muted">
          Target: {String(impact.target)}. Unit: {String(impact.unit)}. Time split — train {split.train}, validate {split.validate}, test {split.test}.
          Isotonic calibration fitted on the validation year.
        </p>
        <table className="table-dense mt-3 w-full">
          <thead>
            <tr><th>Test set, large move</th><th className="!text-right"><Term id="n">n</Term></th><th className="!text-right"><Term id="auc">AUC</Term></th><th className="!text-right"><Term id="pr-auc">PR-AUC</Term></th><th className="!text-right"><Term id="brier">Brier</Term></th></tr>
          </thead>
          <tbody>
            <MetricRow name="LightGBM + isotonic" m={lm.lightgbm_isotonic} />
            <MetricRow name="Baseline: event-type base rate" m={lm.baseline_event_type_rate} />
            <MetricRow name="Baseline: logistic (type + sentiment)" m={lm.baseline_logistic_type_sentiment} />
            {typeof dir.model === "object" && <MetricRow name="Direction | large move (model)" m={dir.model as Metrics} />}
            {typeof dir.baseline_sentiment_sign === "object" && <MetricRow name="Direction baseline: sentiment sign" m={dir.baseline_sentiment_sign as Metrics} />}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-muted">
          Rows per split: {Object.entries(n).map(([k, v]) => `${k} ${fmtInt(v)}`).join(", ")}. Large-move base rate:{" "}
          {Object.entries(br).map(([k, v]) => `${k} ${(v * 100).toFixed(1)}%`).join(", ")}.
        </p>
      </div>
      <div>
        <h3 className="label mb-1">Reliability, test set</h3>
        {rel.length ? <CalibrationChart bins={rel} /> : <p className="text-sm text-muted">No reliability bins.</p>}
      </div>
    </div>
  );
}

type Obj = Record<string, unknown>;
const o = (x: unknown): Obj => (x && typeof x === "object" ? (x as Obj) : {});
const nm = (x: unknown): number | undefined => (typeof x === "number" && Number.isFinite(x) ? x : undefined);
const ci = (x: unknown): string => (Array.isArray(x) && x.length === 2 ? `[${Number(x[0]).toFixed(3)}, ${Number(x[1]).toFixed(3)}]` : "–");
const f3 = (x: unknown): string => (nm(x) === undefined ? "–" : (x as number).toFixed(3));

interface GoldRow {
  task: string;
  measures: string;
  n: string;
  result: string;
  ci: string;
  compare: string;
}

/** One headline metric per task, read from the report shapes evaluate.py writes. */
function goldRow(task: string, raw: unknown): GoldRow {
  const r = o(raw);
  switch (task) {
    case "events": {
      const c = o(r.cascade), ru = o(r.rules), m = o(r.model);
      return { task: "Event type", measures: "macro-F1, full cascade (rules → model)", n: String(nm(c.n) ?? "–"), result: f3(c.macro_f1), ci: ci(c.ci95),
        compare: `rules alone ${f3(ru.macro_f1)} where they fire (n=${nm(ru.n) ?? "–"}); model alone ${f3(m.macro_f1)}` };
    }
    case "sentiment": {
      const c = o(r.cascade), b = o(r.majority_baseline);
      return { task: "Company sentiment", measures: "macro-F1, trained model", n: String(nm(c.n) ?? "–"), result: f3(c.macro_f1), ci: ci(c.ci95),
        compare: `majority-label baseline ${f3(b.macro_f1)}; ECE ${f3(c.ece)}` };
    }
    case "entities":
      return { task: "Company linking", measures: "precision / recall (unique company per document)", n: `${nm(r.n_docs) ?? "–"} docs`,
        result: `${f3(r.micro_precision)} / ${f3(r.micro_recall)}`, ci: `P ${ci(r.precision_ci95)}`, compare: `R ${ci(r.recall_ci95)}` };
    case "sector": {
      const se = o(r.sentiment);
      return { task: "Sector tags", measures: "precision of LLM sector tags", n: String(nm(r.n) ?? "–"), result: f3(r.tag_precision), ci: ci(r.tag_precision_ci95),
        compare: `sector sentiment macro-F1 ${f3(se.macro_f1)} (n=${nm(se.n) ?? "–"})` };
    }
    case "relevance":
      return { task: "Relevance score", measures: "Spearman ρ vs graded labels", n: String(nm(r.n) ?? "–"), result: f3(r.spearman_rho), ci: ci(r.spearman_ci95),
        compare: `AUC affected vs not ${f3(r.auc_affected)}` };
    case "search": {
      const h = o(r.hybrid), k = o(r.keyword), se = o(r.semantic);
      return { task: "Search", measures: "precision@5, hybrid", n: `${nm(r.n_queries) ?? "–"} queries`, result: f3(h.p_at_5), ci: ci(h.p_at_5_ci95),
        compare: `MRR ${f3(h.mrr)}; keyword P@5 ${f3(k.p_at_5)}, semantic ${f3(se.p_at_5)}` };
    }
    case "fusion": {
      const t = o(r.test), sy = o(t.system);
      return { task: "Story fusion", measures: "F1 on hard pairs (P / R)", n: `${nm(t.n) ?? "–"} pairs`, result: f3(sy.f1), ci: "–",
        compare: `precision ${f3(sy.precision)}, recall ${f3(sy.recall)}` };
    }
    case "fields":
      return { task: "Deal / management fields", measures: "value accuracy", n: `${nm(r.n_with_system_fields) ?? "–"} of ${nm(r.n_gold_items) ?? "–"}`,
        result: f3(r.overall_accuracy), ci: "–", compare: "items without extracted text are not covered" };
    default:
      return { task: humanize(task), measures: "", n: String(nm(r.n) ?? "–"), result: "–", ci: "–", compare: "" };
  }
}

const GOLD_ORDER = ["events", "sentiment", "entities", "relevance", "search", "sector", "fusion", "fields"];

function GoldSection({ tasks, counts }: { tasks: Record<string, unknown>; counts: Record<string, number> }) {
  const entries = Object.entries(tasks).sort(([a], [b]) => GOLD_ORDER.indexOf(a) - GOLD_ORDER.indexOf(b));
  const note = entries.map(([, r]) => o(r).gold_note).find((x) => typeof x === "string") as string | undefined;
  return (
    <div>
      <p className="mb-2 text-sm text-muted">
        Measured on held-out gold test sets, never on the labels the models were trained on. Gold items:{" "}
        {Object.keys(counts).length ? Object.entries(counts).map(([k, v]) => `${humanize(k)} ${fmtInt(v)}`).join(", ") : "none yet"}.
      </p>
      {note && (
        <p className="mb-3 rounded border border-warn/30 bg-warn-soft px-3 py-2 text-xs text-warn">
          {note}
        </p>
      )}
      {entries.length === 0 ? (
        <p className="text-sm text-muted">No evaluation has been run.</p>
      ) : (
        <div className="panel overflow-x-auto">
          <table className="table-dense w-full">
            <thead>
              <tr><th>Task</th><th>Metric</th><th className="!text-right">n</th><th className="!text-right">Result</th><th>95% CI</th><th>Compare</th></tr>
            </thead>
            <tbody>
              {entries.map(([task, raw]) => {
                const g = goldRow(task, raw);
                return (
                  <tr key={task}>
                    <td className="font-medium">{g.task}</td>
                    <td className="text-sm text-muted">{g.measures}</td>
                    <td className="num text-right">{g.n}</td>
                    <td className="num text-right font-medium">{g.result}</td>
                    <td className="num text-xs">{g.ci}</td>
                    <td className="text-xs text-muted">{g.compare}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

const LIMITS = [
  "BSE announcements arrive live from BSE's official RSS feed (latest ~50 items); there is no BSE filing history before that, because BSE's JSON API refuses scripted clients. BSE-only prices are unadjusted.",
  "News history comes from Google News RSS (mostly 2025 onward; GDELT rate-limited this machine). Older stories are almost all filing-only.",
  "Gold labels are AI-annotated (blind to system outputs), not human-verified; treat the metrics above as agreement with an independent second reader.",
  "Prices are end-of-day (NSE bhavcopy): a 14:00 filing is measured on that day's close-to-close return, and the dashboard shows the last close, not live quotes.",
  "The impact model beats the event-type base rate only modestly (AUC 0.641 vs 0.624, Brier 0.1616 vs 0.1626). The direction model is weak (AUC 0.55), so alerts show a direction only when it, the earnings surprise or a clear news tone supports one, and 'no edge' otherwise.",
  "Study universe is the current Nifty 500 (survivorship bias). Sector tags (precision 0.44) and sector-exposure links are the weakest component.",
  "All 352,833 company mentions are scored by the trained sentiment model (gold macro-F1 0.60); the lexicon is only a fallback when no model is installed and is then labelled 'uncal.'.",
];

export function ModelDataPage() {
  const ev = useEvaluation();
  const h = useHealth();
  return (
    <section className="space-y-8">
      <PageTitle title="Model & data" sub="What the numbers rest on: evaluation on held-out data, model status, data coverage and known limits." />
      <section>
        <h2 className="label mb-2">Impact model</h2>
        <QueryView q={ev} skeleton={<Skeleton rows={6} />}>{(e) => <ImpactSection impact={e.impact} />}</QueryView>
      </section>
      <section>
        <h2 className="label mb-2">Classifiers on gold sets</h2>
        <QueryView q={ev} skeleton={<Skeleton rows={3} />}>{(e) => <GoldSection tasks={e.gold_tasks} counts={e.gold_counts} />}</QueryView>
      </section>
      <section className="grid gap-6 lg:grid-cols-2">
        <div>
          <h2 className="label mb-2">Models</h2>
          <QueryView q={h} skeleton={<Skeleton rows={3} />}>
            {(x) => (
              <ul className="space-y-1 text-sm">
                {Object.entries(x.models).map(([k, m]) => (
                  <li key={k} className="flex items-center gap-2">
                    <span className="w-40">{humanize(k)}</span>
                    {m.installed ? <Badge tone="up">installed</Badge> : <Badge tone="warn">fallback: {m.fallback}</Badge>}
                  </li>
                ))}
                <li className="flex items-center gap-2"><span className="w-40">LLM</span><Badge>{x.llm_mode}</Badge></li>
              </ul>
            )}
          </QueryView>
        </div>
        <div>
          <h2 className="label mb-2">Data coverage</h2>
          <QueryView q={h} skeleton={<Skeleton rows={4} />}>
            {(x) => (
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm">
                {Object.entries(x.counts).map(([k, v]) => (
                  <div key={k} className="contents"><dt className="text-muted">{humanize(k)}</dt><dd className="num text-right">{fmtInt(v)}</dd></div>
                ))}
                <dt className="text-muted">Documents from</dt><dd className="num text-right">{fmtDateTime(String(x.data_range.documents_from ?? ""))}</dd>
                <dt className="text-muted">Documents to</dt><dd className="num text-right">{fmtDateTime(String(x.data_range.documents_to ?? ""))}</dd>
              </dl>
            )}
          </QueryView>
        </div>
      </section>
      <section>
        <h2 className="label mb-2">Worker jobs</h2>
        <QueryView q={h} skeleton={<Skeleton rows={5} />}>
          {(x) => (
            <div className="panel overflow-x-auto">
              <table className="table-dense w-full">
                <thead><tr><th>Job</th><th>Last run</th><th>Last success</th><th>Status</th></tr></thead>
                <tbody>
                  {x.jobs.map((j) => (
                    <tr key={j.job}>
                      <td className="num text-sm">{j.job}</td>
                      <td className="num text-xs">{fmtDateTime(j.last_run)}</td>
                      <td className="num text-xs">{fmtDateTime(j.last_success)}</td>
                      <td title={j.last_error ?? undefined}>{j.last_status === "error" ? <Badge tone="down">error</Badge> : <Badge tone="up">ok</Badge>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </QueryView>
      </section>
      <section>
        <h2 className="label mb-2">Known limitations</h2>
        <ul className="max-w-3xl list-disc space-y-1 pl-5 text-sm">{LIMITS.map((l) => <li key={l}>{l}</li>)}</ul>
        <p className="mt-2 text-xs text-muted">Full list in docs/LIMITATIONS.md.</p>
      </section>
    </section>
  );
}
