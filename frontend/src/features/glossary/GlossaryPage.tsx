import { useEffect, useMemo, useState } from "react";
import { useLocation } from "react-router-dom";
import { PageTitle } from "../../components/Bits";
import { GLOSSARY } from "../../lib/glossary";

export function GlossaryPage() {
  const [q, setQ] = useState("");
  const { hash } = useLocation();
  const target = hash.slice(1);

  useEffect(() => {
    if (!target) return;
    const el = document.getElementById(target);
    if (el) el.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [target]);

  const sections = useMemo(() => {
    const t = q.trim().toLowerCase();
    if (!t) return GLOSSARY;
    return GLOSSARY.map((s) => ({
      ...s,
      entries: s.entries.filter((e) => `${e.term} ${e.short} ${e.long ?? ""}`.toLowerCase().includes(t)),
    })).filter((s) => s.entries.length > 0);
  }, [q]);

  return (
    <section className="max-w-4xl">
      <PageTitle
        title="Help & glossary"
        sub="Every term used on the platform, in plain language. Dotted-underlined words elsewhere link here."
      />
      <div className="panel mb-6 p-4 text-sm leading-relaxed">
        <p className="font-medium">How to read the platform in one minute</p>
        <ol className="mt-2 list-decimal space-y-1 pl-5 text-muted">
          <li>The system reads every exchange filing, many news articles and RBI/SEBI releases, and groups them into <b>stories</b>.</li>
          <li>For each story it finds the companies involved, what kind of <b>event</b> it is, and whether the news is good or bad for each company (<b>tone</b>).</li>
          <li>It checks how stocks moved after similar stories in the past (<b>event studies</b>) and estimates how likely a big price move is now (<b>impact</b>).</li>
          <li>Put stocks or sectors on a <b>watchlist</b> to receive <b>alerts</b>. Each alert says how relevant the story is, how strong the evidence is (<b>confidence</b>), and whether there is a reason to expect up or down.</li>
          <li>Every statistic shows <b>n</b>, the number of cases behind it. Small n means treat it with caution. Nothing here is investment advice.</li>
        </ol>
      </div>
      <label className="sr-only" htmlFor="gq">Find a term</label>
      <input id="gq" className="input mb-6 w-full max-w-md" placeholder="Find a term, e.g. CAR, SUE, relevance" value={q} onChange={(e) => setQ(e.target.value)} />
      {sections.length === 0 && <p className="text-sm text-muted">No term matches “{q}”.</p>}
      {sections.map((s) => (
        <section key={s.title} className="mb-8">
          <h2 className="rail-title">{s.title}</h2>
          {s.intro && <p className="mb-2 text-sm text-muted">{s.intro}</p>}
          <dl className="divide-y divide-wash">
            {s.entries.map((e) => (
              <div
                key={e.id}
                id={e.id}
                className={`scroll-mt-24 py-3 transition-colors ${target === e.id ? "rounded bg-brand-soft px-3" : ""}`}
              >
                <dt className="font-semibold text-ink">{e.term}</dt>
                <dd className="mt-0.5 text-sm">{e.short}</dd>
                {e.long && <dd className="mt-1 text-sm text-muted">{e.long}</dd>}
                {e.example && <dd className="mt-1 text-sm text-muted"><span className="font-medium text-ink">Example: </span>{e.example}</dd>}
              </div>
            ))}
          </dl>
        </section>
      ))}
    </section>
  );
}
