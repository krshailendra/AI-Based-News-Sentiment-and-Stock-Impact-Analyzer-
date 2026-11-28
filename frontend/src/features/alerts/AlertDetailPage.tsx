import { Link, useParams } from "react-router-dom";
import { useAlert } from "../../api/hooks";
import type { Analogs } from "../../api/schemas";
import { Direction, EventTypeBadge, LinkKindBadge, N, PageTitle, ScoreCell, SignedPct, Tone } from "../../components/Bits";
import { QueryView, Skeleton } from "../../components/States";
import { fmtDateTime, fmtScore } from "../../lib/format";
import { StoryBody } from "../stories/StoryPage";
import { Term } from "../../components/Term";
import { CONF_MEANING, REL_MEANING } from "./AlertsPage";

export function AnalogBox({ a }: { a: Analogs | undefined }) {
  if (!a) return <p className="text-sm text-muted">Analog history is not built yet.</p>;
  if (!a.enough) {
    return (
      <p className="text-sm text-muted">
        Too few similar past stories to say anything (<N n={a.n} />; at least 10 needed).
      </p>
    );
  }
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
      <div>
        <dt className="label"><Term id="similar-stories">Similar past stories</Term></dt>
        <dd className="num">{a.n}</dd>
      </div>
      <div>
        <dt className="label"><Term id="car-window">Median CAR[0,+5]</Term></dt>
        <dd>
          <SignedPct value={a.median_car_5} />
        </dd>
      </div>
      <div>
        <dt className="label"><Term id="pct-positive">% positive</Term></dt>
        <dd className="num">{a.pct_positive !== null && a.pct_positive !== undefined ? `${Math.round(a.pct_positive * 100)}%` : "–"}</dd>
      </div>
      <div>
        <dt className="label"><Term id="iqr">Interquartile range</Term></dt>
        <dd>
          {a.iqr ? (
            <span className="whitespace-nowrap">
              <SignedPct value={a.iqr[0]} /> to <SignedPct value={a.iqr[1]} />
            </span>
          ) : (
            "–"
          )}
        </dd>
      </div>
      <p className="col-span-full text-xs text-muted">
        Past story–company pairs with the same event type, link kind and sector group, nearest on day-0 sentiment, SUE and size. Only
        stories whose [0,+5] window had closed before this one was first seen.
      </p>
    </dl>
  );
}

/** Plain-language source of the direction call (numbers come from the API, not the LLM). */
function directionBasis(p: Record<string, unknown>): string {
  const pu = typeof p.p_up === "number" ? p.p_up : null;
  const pct = pu === null ? "" : ` P(up | large move) = ${(pu * 100).toFixed(0)}%.`;
  if (p.direction_basis === "model") return `From the direction model.${pct}`;
  if (p.direction_basis === "earnings_surprise") {
    const sue = typeof p.sue === "number" ? ` SUE ${p.sue >= 0 ? "+" : "−"}${Math.abs(p.sue).toFixed(2)}σ.` : "";
    return `From the earnings surprise (results beat or miss vs the company's own trend).${sue} In the 2025+ test period the surprise's sign matched the CAR[0,+1] direction 56.8% of the time (n=511; misses 61% down).`;
  }
  if (p.direction_basis === "sentiment") return `From the day-0 news tone; the direction model was not decisive.${pct}`;
  if (p.direction_basis === "unclear")
    return `No directional edge: the direction model is not decisive (it calls up only at P ≥ 58%, down at ≤ 45%) and the news tone is neutral.${pct}`;
  return "";
}

function Part({ label, value, weight }: { label: string; value: unknown; weight: unknown }) {
  const v = typeof value === "number" ? value : null;
  const w = typeof weight === "number" ? weight : null;
  return (
    <tr>
      <td>{label}</td>
      <td className="num text-right">{v === null ? "–" : fmtScore(v)}</td>
      <td className="num text-right text-muted">{w === null ? "–" : `× ${w.toFixed(1)}`}</td>
    </tr>
  );
}

export function AlertDetailPage() {
  const id = Number(useParams().id);
  const q = useAlert(id);
  return (
    <QueryView q={q} skeleton={<Skeleton rows={12} />}>
      {(a) => {
        const p = a.confidence_parts;
        const w = (p.weights ?? {}) as Record<string, unknown>;
        return (
          <article>
            <PageTitle
              title={a.headline ?? `Alert ${a.id}`}
              sub={
                <span className="flex flex-wrap items-center gap-2">
                  {a.symbol ? (
                    <Link to={`/stocks/${a.symbol}`} className="num font-medium">
                      {a.symbol}
                    </Link>
                  ) : (
                    <span>{a.sector}</span>
                  )}
                  {a.name && <span>{a.name}</span>}
                  <LinkKindBadge kind={a.link_kind} />
                  <EventTypeBadge type={a.event_type} />
                  <span className="num">alerted {fmtDateTime(a.first_alerted_at)}</span>
                  {a.latency_seconds !== null ? (
                    <span className="num text-faint">({Math.round(a.latency_seconds)} s after first seen)</span>
                  ) : (
                    <span className="text-faint" title="Scored from history for the demo; not delivered live">replayed from history</span>
                  )}
                </span>
              }
            />
            <div className="grid gap-6 lg:grid-cols-[7fr_5fr]">
              <section className="panel p-4">
                <h2 className="label mb-2">Why</h2>
                <p className="text-base leading-relaxed">{a.explanation ?? "No explanation text."}</p>
                <p className="mt-2 text-xs text-faint">
                  {a.explanation_method === "llm"
                    ? "Wording by the LLM from structured fields; every number is inserted by code."
                    : "Template text; numbers inserted by code."}
                </p>
                <h2 className="label mb-2 mt-5">Similar past stories</h2>
                <AnalogBox a={a.analogs ?? undefined} />
              </section>
              <section className="panel p-4">
                <dl className="grid grid-cols-2 gap-4">
                  <div>
                    <dt className="label"><Term id="confidence">Confidence</Term></dt>
                    <dd className="mt-1">
                      <ScoreCell value={a.confidence} meaning={CONF_MEANING} />
                    </dd>
                  </div>
                  <div>
                    <dt className="label"><Term id="relevance">Relevance</Term></dt>
                    <dd className="mt-1">
                      <ScoreCell value={a.relevance} meaning={REL_MEANING} />
                    </dd>
                  </div>
                  <div>
                    <dt className="label"><Term id="tone">News tone</Term> (<Term id="day-0">day 0</Term>)</dt>
                    <dd className="mt-1">
                      <Tone tone={a.tone} score={a.tone_score} basis={a.tone_basis} />
                    </dd>
                  </div>
                  <div>
                    <dt className="label"><Term id="direction">Direction signal</Term></dt>
                    <dd className="mt-1">
                      <Direction dir={a.direction} />
                      <p className="mt-1 text-xs text-muted">{directionBasis(p)}</p>
                    </dd>
                  </div>
                </dl>
                <table className="table-dense mt-4 w-full">
                  <caption className="label mb-1 text-left">Confidence parts</caption>
                  <thead>
                    <tr>
                      <th>Part</th>
                      <th className="!text-right">Value</th>
                      <th className="!text-right">Weight</th>
                    </tr>
                  </thead>
                  <tbody>
                    <Part label="Calibrated P(large move)" value={p.impact_prob} weight={w.impact} />
                    <Part label="Analog agreement" value={p.analog_agreement} weight={w.analogs} />
                    <Part label="Extraction confidence" value={p.extraction_confidence} weight={w.extraction} />
                  </tbody>
                </table>
                <p className="mt-2 text-xs text-muted">{CONF_MEANING}</p>
                {!p.impact_model && <p className="mt-1 text-xs text-warn">Impact model not loaded: confidence uses analogs and extraction only.</p>}
              </section>
            </div>
            <div className="mt-8">
              <StoryBody s={a.story} />
            </div>
          </article>
        );
      }}
    </QueryView>
  );
}
