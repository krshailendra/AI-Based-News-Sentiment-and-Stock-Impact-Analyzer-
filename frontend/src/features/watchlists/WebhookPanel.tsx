import { useState } from "react";
import { ApiError } from "../../api/client";
import { useDeliveries, useWebhookMutations, useWebhooks } from "../../api/hooks";
import { Badge } from "../../components/Bits";
import { QueryView, Skeleton } from "../../components/States";
import { fmtDateTime } from "../../lib/format";

function Deliveries({ id }: { id: number }) {
  const q = useDeliveries(id);
  if (!q.data || q.data.length === 0) return <p className="mt-2 text-xs text-muted">No deliveries yet.</p>;
  return (
    <table className="table-dense mt-2 w-full text-xs">
      <thead>
        <tr><th>Kind</th><th>Status</th><th className="!text-right">Attempts</th><th>HTTP</th><th>Delivered</th></tr>
      </thead>
      <tbody>
        {q.data.map((d) => (
          <tr key={d.id}>
            <td>{d.kind}</td>
            <td><Badge tone={d.status === "delivered" ? "up" : d.status === "failed" ? "down" : "neutral"}>{d.status}</Badge></td>
            <td className="num text-right">{d.attempts}</td>
            <td className="num" title={d.last_error ?? undefined}>{d.last_status_code ?? "–"}</td>
            <td className="num">{fmtDateTime(d.delivered_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function WebhookPanel() {
  const q = useWebhooks();
  const m = useWebhookMutations();
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  return (
    <section className="panel h-fit p-4" aria-labelledby="wh">
      <h2 id="wh" className="font-medium">Webhooks</h2>
      <p className="mt-1 text-sm text-muted">
        Alerts are POSTed as JSON with <code className="num text-xs">X-Signature-256: sha256=HMAC(secret, timestamp + "." + body)</code>. Failed
        deliveries retry after 1 min, 5 min, 30 min and 2 h.
      </p>
      <form
        className="mt-3 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          m.create.mutate(url.trim(), { onSuccess: (h) => { setSecret(h?.secret ?? null); setUrl(""); } });
        }}
      >
        <label className="flex flex-1 flex-col gap-1"><span className="label">Endpoint URL</span>
          <input type="url" required className="input w-full" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hooks/alerts" />
        </label>
        <button type="submit" className="btn btn-primary" disabled={m.create.isPending}>Register</button>
      </form>
      {m.create.error && <p role="alert" className="mt-2 text-sm text-down">{m.create.error instanceof ApiError ? m.create.error.message : "Could not register."}</p>}
      {secret && (
        <div className="mt-3 rounded border border-warn/40 bg-warn-soft p-3 text-sm">
          <p className="font-medium">Signing secret (shown once)</p>
          <p className="num mt-1 break-all text-xs">{secret}</p>
          <p className="mt-1 text-xs">Store it now. Only a hash is kept on the server.</p>
          <button type="button" className="btn mt-2" onClick={() => setSecret(null)}>I have stored it</button>
        </div>
      )}
      <div className="mt-4">
        <QueryView q={q} skeleton={<Skeleton rows={2} />}>
          {(hooks) =>
            hooks.length === 0 ? (
              <p className="text-sm text-muted">No endpoints registered.</p>
            ) : (
              <ul className="space-y-4">
                {hooks.map((h) => (
                  <li key={h.id} className="border-t border-line pt-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="num break-all text-sm">{h.url}</span>
                      <span className="ml-auto flex gap-2">
                        <button type="button" className="btn" disabled={m.test.isPending} onClick={() => m.test.mutate(h.id)}>Send test alert</button>
                        <button type="button" className="btn" onClick={() => m.remove.mutate(h.id)}>Remove</button>
                      </span>
                    </div>
                    {m.test.isSuccess && m.test.variables === h.id && <p className="mt-1 text-xs text-up">Test queued. The worker sends it within 2 minutes.</p>}
                    <Deliveries id={h.id} />
                  </li>
                ))}
              </ul>
            )
          }
        </QueryView>
      </div>
    </section>
  );
}
