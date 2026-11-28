import { useState } from "react";
import { ApiError, USER_ID } from "../../api/client";
import { useSectors, useWatchlistMutations, useWatchlists } from "../../api/hooks";
import type { Watchlist } from "../../api/schemas";
import { PageTitle, Symbol } from "../../components/Bits";
import { EmptyState, QueryView, Skeleton } from "../../components/States";
import { WebhookPanel } from "./WebhookPanel";

function errText(e: unknown): string | null {
  return e ? (e instanceof ApiError ? e.message : "Request failed.") : null;
}

function WatchlistCard({ w }: { w: Watchlist }) {
  const m = useWatchlistMutations();
  const sectors = useSectors();
  const [sym, setSym] = useState("");
  const [sec, setSec] = useState("");
  const [confirm, setConfirm] = useState(false);
  const err = errText(m.addItem.error);
  return (
    <section className="panel p-4" aria-labelledby={`wl-${w.id}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={`wl-${w.id}`} className="font-medium">{w.name}</h2>
        <p className="text-xs text-muted">
          min relevance <span className="num">{w.min_relevance.toFixed(2)}</span> · min confidence <span className="num">{w.min_confidence.toFixed(2)}</span> ·{" "}
          {w.include_sector_exposure ? "includes sector-exposure alerts" : "mentions only"}
        </p>
      </div>
      {w.items.length === 0 ? (
        <p className="mt-3 text-sm text-muted">Empty. Add a stock by NSE symbol, or a whole sector.</p>
      ) : (
        <ul className="mt-3 flex flex-wrap gap-2">
          {w.items.map((i) => (
            <li key={i.id} className="flex items-center gap-1 rounded border border-line bg-paper py-0.5 pl-2 pr-1 text-sm">
              {i.symbol ? <Symbol symbol={i.symbol} /> : <span>{i.sector}</span>}
              <button type="button" className="px-1 text-muted hover:text-down" aria-label={`Remove ${i.symbol ?? i.sector}`} onClick={() => m.removeItem.mutate({ id: w.id, itemId: i.id })}>
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (sym.trim()) m.addItem.mutate({ id: w.id, symbol: sym.trim().toUpperCase() }, { onSuccess: () => setSym("") }); }}>
          <label className="flex flex-col gap-1"><span className="label">Add stock</span><input className="input num w-32 uppercase" value={sym} onChange={(e) => setSym(e.target.value)} placeholder="RELIANCE" /></label>
          <button type="submit" className="btn" disabled={m.addItem.isPending || !sym.trim()}>Add</button>
        </form>
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (sec) m.addItem.mutate({ id: w.id, sector: sec }, { onSuccess: () => setSec("") }); }}>
          <label className="flex flex-col gap-1"><span className="label">Add sector</span>
            <select className="input w-52" value={sec} onChange={(e) => setSec(e.target.value)}>
              <option value="">Choose a sector</option>
              {sectors.data?.map((s) => <option key={s.sector} value={s.sector}>{s.sector}</option>)}
            </select>
          </label>
          <button type="submit" className="btn" disabled={m.addItem.isPending || !sec}>Add</button>
        </form>
        <span className="ml-auto">
          {confirm ? (
            <span className="flex items-center gap-2 text-sm">
              Delete “{w.name}”?
              <button type="button" className="btn !border-down !text-down" onClick={() => m.remove.mutate(w.id)}>Delete</button>
              <button type="button" className="btn" onClick={() => setConfirm(false)}>Keep</button>
            </span>
          ) : (
            <button type="button" className="btn" onClick={() => setConfirm(true)}>Delete watchlist</button>
          )}
        </span>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-down">{err}</p>}
    </section>
  );
}

function CreateForm() {
  const m = useWatchlistMutations();
  const [name, setName] = useState("");
  const [exp, setExp] = useState(false);   // opt-in: in gold, 1 of 13 sector-exposure links was affected
  const [rel, setRel] = useState("0.5");
  const [conf, setConf] = useState("0.3");
  return (
    <form
      className="panel flex flex-wrap items-end gap-3 p-4"
      onSubmit={(e) => {
        e.preventDefault();
        m.create.mutate({ name: name.trim(), include_sector_exposure: exp, min_relevance: Number(rel), min_confidence: Number(conf) }, { onSuccess: () => setName("") });
      }}
    >
      <label className="flex flex-col gap-1"><span className="label">New watchlist</span><input className="input w-56" value={name} required maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="Banks I hold" /></label>
      <label className="flex flex-col gap-1"><span className="label">Min relevance</span>
        <select className="input" value={rel} onChange={(e) => setRel(e.target.value)}>{["0.2", "0.3", "0.5", "0.8", "1.0"].map((v) => <option key={v}>{v}</option>)}</select>
      </label>
      <label className="flex flex-col gap-1"><span className="label">Min confidence</span>
        <select className="input" value={conf} onChange={(e) => setConf(e.target.value)}>{["0.2", "0.3", "0.4", "0.5", "0.6"].map((v) => <option key={v}>{v}</option>)}</select>
      </label>
      <label className="flex min-h-[36px] items-center gap-2 text-sm"><input type="checkbox" checked={exp} onChange={(e) => setExp(e.target.checked)} />
        <span title="Also alert when a stock is not named but its sector is hit by a policy, regulatory or disruption story. Low precision: most such links did not move the stock.">Sector-exposure alerts (low precision)</span></label>
      <button type="submit" className="btn btn-primary" disabled={m.create.isPending || !name.trim()}>Create watchlist</button>
      {m.create.error && <p role="alert" className="w-full text-sm text-down">{errText(m.create.error)}</p>}
    </form>
  );
}

export function WatchlistsPage() {
  const q = useWatchlists();
  return (
    <section>
      <PageTitle title="Watchlists" sub={<>Signed in as integration user <span className="num">{USER_ID}</span>. Your watchlists decide which alerts you get.</>} />
      <div className="panel mb-5 grid gap-4 p-4 text-sm md:grid-cols-3">
        <div>
          <p className="label mb-1">1 · Choose what to follow</p>
          <p className="text-muted">Add stocks (e.g. HDFCBANK) or whole sectors (e.g. Power). A sector covers every filing or news story that names one of its companies.</p>
        </div>
        <div>
          <p className="label mb-1">2 · Set how picky</p>
          <p className="text-muted">Min relevance: how central the company must be to the story. Min confidence: how strong the evidence must be. Sector exposure: also alert when a stock is only hit through its sector (low precision, off by default).</p>
        </div>
        <div>
          <p className="label mb-1">3 · Get alerts</p>
          <p className="text-muted">New stories appear on the <a href="/alerts">Alerts</a> page within one 5-minute cycle; adding a stock also brings in its alerts from the last 30 days. Register a webhook (right) to have them pushed to your own system, signed.</p>
        </div>
      </div>
      <div className="grid gap-6 lg:grid-cols-[7fr_5fr]">
        <div className="space-y-4">
          <CreateForm />
          <QueryView q={q} skeleton={<Skeleton rows={3} height={120} />}>
            {(lists) =>
              lists.length === 0 ? (
                <EmptyState title="No watchlists yet">Create one above, then add stocks such as HDFCBANK or a sector such as Information Technology.</EmptyState>
              ) : (
                <>{lists.map((w) => <WatchlistCard key={w.id} w={w} />)}</>
              )
            }
          </QueryView>
        </div>
        <WebhookPanel />
      </div>
    </section>
  );
}
