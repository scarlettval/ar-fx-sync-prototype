import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useResource } from "../hooks.js";
import { date, dateTime, humanize, money } from "../format.js";
import { Alert, Badge, Button, Card, Empty, ErrorState, Field, FxBadge, inputClass, Loading, StageBadge, StatusBadge } from "../ui.jsx";

const TABS = [
  { status: "pending_review", label: "Pending review" },
  { status: "approved", label: "Approved" },
  { status: "rejected", label: "Rejected" },
];

export default function Workbench() {
  const [tab, setTab] = useState("pending_review");
  const [selectedId, setSelectedId] = useState(null);
  const [flash, setFlash] = useState(null);
  const drafts = useResource(() => api("/workbench/drafts", { query: { draft_status: tab } }), [tab]);

  useEffect(() => {
    if (drafts.data && !drafts.data.some((d) => d.id === selectedId)) setSelectedId(drafts.data[0]?.id ?? null);
  }, [drafts.data, selectedId]);

  const selected = drafts.data?.find((d) => d.id === selectedId) || null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Review Workbench</h1>
        <p className="text-sm text-slate-500">
          Reminder drafts stay on hold until an Account Manager approves them. Nothing reaches a customer without a click here (NFR-01).
        </p>
      </div>

      {flash && (
        <Alert tone={flash.tone} onClose={() => setFlash(null)}>
          {flash.text}
        </Alert>
      )}

      <div className="flex gap-1 rounded-lg bg-slate-200/60 p-1 sm:w-fit" role="tablist" aria-label="Draft status">
        {TABS.map((t) => (
          <button
            key={t.status}
            type="button"
            role="tab"
            aria-selected={tab === t.status}
            onClick={() => setTab(t.status)}
            className={`flex-1 rounded-md px-3 py-1.5 text-sm font-medium sm:flex-none ${
              tab === t.status ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="grid gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <Card className="self-start">
          {drafts.loading && !drafts.data ? (
            <Loading />
          ) : drafts.error ? (
            <ErrorState error={drafts.error} onRetry={drafts.reload} />
          ) : !drafts.data.length ? (
            <Empty>
              {tab === "pending_review" ? "No drafts waiting. Run aging from Demo Controls to generate some." : "No drafts available."}
            </Empty>
          ) : (
            <ul className="-mx-5 -my-5 divide-y divide-slate-100">
              {drafts.data.map((d) => (
                <li key={d.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedId(d.id)}
                    aria-current={d.id === selectedId ? "true" : undefined}
                    className={`w-full px-5 py-3 text-left hover:bg-slate-50 ${d.id === selectedId ? "bg-indigo-50/70" : ""}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <StageBadge stage={d.aging_stage} />
                      <span className="text-xs text-slate-400">#{d.id}</span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-sm font-medium text-slate-800">{d.email_subject}</p>
                    <p className="mt-0.5 text-xs capitalize text-slate-500">{humanize(d.suggested_tone)}</p>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {selected ? (
          <DraftInspector
            key={selected.id}
            draft={selected}
            onDone={(text, tone = "emerald") => {
              setFlash({ text, tone });
              drafts.reload();
            }}
          />
        ) : (
          <Card>
            <Empty>Select a draft to review it.</Empty>
          </Card>
        )}
      </div>
    </div>
  );
}

function DraftInspector({ draft, onDone }) {
  const { isAccountManager } = useAuth();
  const invoice = useResource(() => api(`/invoices/${draft.invoice_id}`), [draft.invoice_id]);
  const [subject, setSubject] = useState(draft.email_subject);
  const [body, setBody] = useState(draft.email_body);
  const [conflict, setConflict] = useState(null); // { kind: "stale" | "blocked", message }
  const [overrideReason, setOverrideReason] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const editable = isAccountManager && draft.status === "pending_review";
  const edited = subject !== draft.email_subject || body !== draft.email_body;

  async function approve() {
    setBusy("approve");
    setError("");
    try {
      const payload = { draft_id: draft.id };
      if (edited) Object.assign(payload, { edited_subject: subject, edited_body: body });
      if (conflict?.kind === "stale") payload.override_reason = overrideReason;
      const result = await api("/workbench/approve-draft", { method: "POST", body: payload });
      onDone(
        `Approved${result.was_edited ? " with your edits" : ""} and queued as outbox message #${result.outbox_message_id}. Nothing was emailed: this prototype uses a mock outbox.`,
      );
    } catch (err) {
      if (err.status === 409 && err.message.includes("changed after draft")) {
        setConflict({ kind: "stale", message: err.message });
      } else if (err.status === 409) {
        setConflict({ kind: "blocked", message: err.message });
      } else {
        setError(err.message);
      }
    } finally {
      setBusy("");
    }
  }

  async function reject() {
    setBusy("reject");
    setError("");
    try {
      await api("/workbench/reject-draft", { method: "POST", body: { draft_id: draft.id, reason: rejectReason } });
      onDone(`Draft #${draft.id} rejected. This stage won't be drafted again for this invoice.`, "indigo");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }

  const inv = invoice.data;
  return (
    <Card
      title={`Draft #${draft.id}`}
      subtitle={`Created ${dateTime(draft.created_at)} by the aging engine`}
      actions={
        <>
          <StageBadge stage={draft.aging_stage} />
          <StatusBadge status={draft.status} />
        </>
      }
    >
      <div className="space-y-5">
        {inv && (
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg bg-slate-50 px-4 py-3 text-sm">
            <span>
              <span className="text-slate-500">Invoice</span> <strong>{inv.invoice_number}</strong>
            </span>
            <span>
              <span className="text-slate-500">PO</span> <span className="font-mono text-xs">{draft.po_number}</span>
            </span>
            <span>
              <span className="text-slate-500">Due</span> {date(inv.due_date)}
            </span>
            <span>
              <span className="text-slate-500">Balance</span> <strong>{money(inv.balance_due, inv.base_currency)}</strong>
            </span>
            <StatusBadge status={inv.status} />
            <FxBadge invoice={inv} />
          </div>
        )}

        {!isAccountManager && draft.status === "pending_review" && (
          <Alert tone="indigo">You can read drafts, but only an Account Manager can approve or reject them.</Alert>
        )}

        <Field label="Subject" htmlFor="draft-subject">
          <input id="draft-subject" className={inputClass} value={subject} onChange={(e) => setSubject(e.target.value)} disabled={!editable} />
        </Field>
        <Field label="Message" htmlFor="draft-body" hint={editable ? "Edit freely. Your changes are what gets queued, and both versions are kept in the audit log." : undefined}>
          <textarea
            id="draft-body"
            className={`${inputClass} h-56 font-mono text-[13px] leading-relaxed`}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            disabled={!editable}
          />
        </Field>
        {edited && (
          <div className="flex items-center gap-2 text-xs">
            <Badge tone="violet">Edited</Badge>
            <button type="button" className="text-slate-500 underline" onClick={() => { setSubject(draft.email_subject); setBody(draft.email_body); }}>
              Revert to copilot draft
            </button>
          </div>
        )}

        {error && <Alert>{error}</Alert>}

        {conflict?.kind === "blocked" && <Alert title="Approval blocked">{conflict.message}</Alert>}

        {conflict?.kind === "stale" && (
          <Alert tone="amber" title="This invoice changed after the draft was written">
            <p>Check the balance above before sending. To approve anyway, explain why. The reason is stored in the audit log.</p>
            <label htmlFor="override" className="sr-only">Override reason</label>
            <textarea
              id="override"
              className={`${inputClass} mt-2 h-20`}
              placeholder="e.g. Customer confirmed the remaining balance by phone today."
              value={overrideReason}
              onChange={(e) => setOverrideReason(e.target.value)}
            />
            <p className="mt-1 text-xs">At least 10 characters. Placeholders like "string" or "ok" are refused.</p>
          </Alert>
        )}

        {editable && !rejecting && (
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="secondary" onClick={() => setRejecting(true)}>
              Reject
            </Button>
            <Button
              variant="success"
              busy={busy === "approve"}
              disabled={conflict?.kind === "blocked" || (conflict?.kind === "stale" && overrideReason.trim().length < 10)}
              onClick={approve}
            >
              {conflict?.kind === "stale" ? "Approve with override" : "Approve & queue"}
            </Button>
          </div>
        )}

        {editable && rejecting && (
          <div className="space-y-2 rounded-lg border border-slate-200 p-4">
            <Field label="Why are you rejecting this reminder?" htmlFor="reject-reason" hint="Required. At least 10 characters.">
              <textarea id="reject-reason" className={`${inputClass} h-20`} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setRejecting(false)}>
                Cancel
              </Button>
              <Button variant="danger" busy={busy === "reject"} disabled={rejectReason.trim().length < 10} onClick={reject}>
                Confirm rejection
              </Button>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}
