import { Fragment, useEffect, useState } from "react";
import { api } from "../api.js";
import { useResource } from "../hooks.js";
import { dateTime, humanize } from "../format.js";
import { Badge, Button, Card, Empty, ErrorState, Loading } from "../ui.jsx";

const MIN_SPIN_MS = 600;

const ACTION_TONE = {
  USER_LOGIN: "slate",
  INVOICE_CREATED: "blue",
  INVOICE_FX_LOCKED: "emerald",
  INVOICE_PAYMENT_RECORDED: "violet",
  INVOICE_SOFT_DELETED: "slate",
  CANDIDATE_DRAFT_CREATED: "amber",
  CANDIDATE_DRAFT_FAILED: "rose",
  DRAFT_APPROVED: "emerald",
  DRAFT_REJECTED: "rose",
};

export default function Activity() {
  const outbox = useResource(() => api("/outbox"));
  const audit = useResource(() => api("/audit-logs", { query: { limit: 200 } }));
  const [open, setOpen] = useState(null);
  const [openMessage, setOpenMessage] = useState(null);
  // Refresh feedback: the spinner shows for at least MIN_SPIN_MS so a fast local
  // reload is still visible, then a timestamp confirms when it finished.
  const [refreshStartedAt, setRefreshStartedAt] = useState(null);
  const [lastRefreshed, setLastRefreshed] = useState(null);
  const refreshing = refreshStartedAt !== null;

  function refresh() {
    setRefreshStartedAt(Date.now());
    outbox.reload();
    audit.reload();
  }

  useEffect(() => {
    if (!refreshing || outbox.loading || audit.loading) return undefined;
    const wait = Math.max(0, MIN_SPIN_MS - (Date.now() - refreshStartedAt));
    const timer = setTimeout(() => {
      setRefreshStartedAt(null);
      setLastRefreshed(new Date());
    }, wait);
    return () => clearTimeout(timer);
  }, [refreshing, refreshStartedAt, outbox.loading, audit.loading]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Outbox & Audit</h1>
          <p className="text-sm text-slate-500">Invoice notifications approved for sending, and a permanent log of every change that can't be edited or deleted (NFR-02).</p>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-xs text-slate-500" aria-live="polite">
            {refreshing ? "Refreshing…" : lastRefreshed ? `✓ Updated at ${lastRefreshed.toLocaleTimeString()}` : ""}
          </span>
          <Button variant="secondary" busy={refreshing} onClick={refresh}>
            {refreshing ? "Refreshing" : "Refresh"}
          </Button>
        </div>
      </div>

      <Card title="Outbox" subtitle="Approved notices wait here, ready to send. This prototype does not email customers; a connected email service would send from this queue.">
        {outbox.loading && !outbox.data ? (
          <Loading />
        ) : outbox.error ? (
          <ErrorState error={outbox.error} onRetry={outbox.reload} />
        ) : !outbox.data.length ? (
          <Empty>No approved notices yet.</Empty>
        ) : (
          <ul className="-mx-5 -my-5 divide-y divide-slate-100">
            {outbox.data.map((m) => (
              <li key={m.id} className="px-5 py-3">
                <button type="button" className="flex w-full items-center justify-between gap-3 text-left" onClick={() => setOpenMessage(openMessage === m.id ? null : m.id)} aria-expanded={openMessage === m.id}>
                  <span>
                    <span className="text-xs text-slate-400">#{m.id} · draft #{m.candidate_draft_id} · {dateTime(m.queued_at)}</span>
                    <span className="block text-sm font-medium">{m.email_subject}</span>
                  </span>
                  <Badge tone="indigo">{m.status}</Badge>
                </button>
                {openMessage === m.id && (
                  <pre className="mt-3 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-mono text-xs text-slate-700">{m.email_body}</pre>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Audit log" subtitle="Newest first. Each row is hashed (SHA-256) over actor, action, target, and old and new values.">
        {audit.loading && !audit.data ? (
          <Loading />
        ) : audit.error ? (
          <ErrorState error={audit.error} onRetry={audit.reload} />
        ) : !audit.data.length ? (
          <Empty>No events yet.</Empty>
        ) : (
          <div className="-mx-5 overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                  <th scope="col" className="px-5 py-2">When</th>
                  <th scope="col" className="px-5 py-2">Actor</th>
                  <th scope="col" className="px-5 py-2">Action</th>
                  <th scope="col" className="px-5 py-2">Target</th>
                  <th scope="col" className="px-5 py-2">Hash</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {audit.data.map((log) => (
                  <Fragment key={log.id}>
                    <tr
                      className="cursor-pointer hover:bg-slate-50"
                      onClick={() => setOpen(open === log.id ? null : log.id)}
                      onKeyDown={(e) => e.key === "Enter" && setOpen(open === log.id ? null : log.id)}
                      tabIndex={0}
                      aria-expanded={open === log.id}
                    >
                      <td className="whitespace-nowrap px-5 py-2 text-slate-500">{dateTime(log.event_timestamp)}</td>
                      <td className="px-5 py-2 font-mono text-xs">{log.actor_id}</td>
                      <td className="px-5 py-2">
                        <Badge tone={ACTION_TONE[log.action_type] || "slate"}>{humanize(log.action_type.toLowerCase())}</Badge>
                      </td>
                      <td className="px-5 py-2 text-slate-600">
                        {humanize(log.target_entity)} #{log.target_id}
                      </td>
                      <td className="px-5 py-2 font-mono text-xs text-slate-400" title={log.source_hash}>
                        {log.source_hash.slice(0, 10)}…
                      </td>
                    </tr>
                    {open === log.id && (
                      <tr className="bg-slate-50">
                        <td colSpan={5} className="px-5 py-3">
                          <div className="grid gap-3 md:grid-cols-2">
                            <JsonBlock label="Old value" value={log.old_value} />
                            <JsonBlock label="New value" value={log.new_value} />
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function JsonBlock({ label, value }) {
  return (
    <div>
      <p className="mb-1 text-xs font-medium text-slate-500">{label}</p>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-white p-2 font-mono text-xs text-slate-700 ring-1 ring-slate-200">
        {value === null || value === undefined ? "—" : JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}
