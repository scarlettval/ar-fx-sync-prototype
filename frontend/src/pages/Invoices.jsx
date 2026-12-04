import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { useResource } from "../hooks.js";
import { date, money, monthLabel, rate, signedMoney, todayIso } from "../format.js";
import {
  Alert,
  Badge,
  Button,
  Card,
  ErrorState,
  Field,
  FxBadge,
  inputClass,
  Loading,
  StageBadge,
  StatusBadge,
  Table,
} from "../ui.jsx";

const CURRENCIES = ["USD", "CAD", "EUR"];

export default function Invoices({ monthlyOwed = false }) {
  const { isAccountManager } = useAuth();
  const [showArchived, setShowArchived] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [flash, setFlash] = useState(null);

  const invoices = useResource(
    () =>
      monthlyOwed
        ? api("/metrics/monthly-owed/invoices")
        : api("/invoices", { query: { include_archived: showArchived } }),
    [monthlyOwed, showArchived],
  );
  const metric = useResource(() => (monthlyOwed ? api("/metrics/monthly-owed") : Promise.resolve(null)), [monthlyOwed]);

  const selected = invoices.data?.find((i) => i.id === selectedId) || null;

  function onChanged(message, invoiceId) {
    setFlash(message);
    if (invoiceId) setSelectedId(invoiceId);
    invoices.reload();
    metric.reload();
  }

  const columns = [
    {
      key: "invoice_number",
      label: "Invoice",
      render: (i) => (
        <div>
          <p className="font-medium text-slate-900">{i.invoice_number}</p>
          <p className="text-xs text-slate-500">Customer #{i.customer_id}</p>
        </div>
      ),
    },
    { key: "po_number", label: "PO", render: (i) => <span className="font-mono text-xs">{i.po_number}</span> },
    { key: "due_date", label: "Due", render: (i) => date(i.due_date) },
    {
      key: "amount",
      label: "Amount",
      align: "right",
      render: (i) => (
        <div>
          <p>{money(i.subtotal_base, i.base_currency)}</p>
          {i.total_foreign !== null && i.foreign_currency && i.foreign_currency !== i.base_currency && (
            <p className="text-xs text-slate-500">{money(i.total_foreign, i.foreign_currency)}</p>
          )}
        </div>
      ),
    },
    { key: "balance_due", label: "Balance", align: "right", render: (i) => money(i.balance_due, i.base_currency) },
    { key: "status", label: "Status", render: (i) => <StatusBadge status={i.status} /> },
    { key: "fx", label: "FX", render: (i) => <FxBadge invoice={i} /> },
    { key: "aging_stage", label: "Stage", render: (i) => <StageBadge stage={i.aging_stage} /> },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          {monthlyOwed ? (
            <>
              <a href="#/dashboard" className="text-sm text-indigo-700 hover:underline">
                ← Dashboard
              </a>
              <h1 className="mt-1 text-xl font-semibold">
                Invoices owed — {metric.data ? monthLabel(metric.data.month) : "this month"}
              </h1>
              <p className="text-sm text-slate-500">
                Open, issued invoices due this calendar month (FR-04).
                {metric.data && (
                  <>
                    {" "}
                    Total <strong className="text-slate-800">{money(metric.data.total_balance_due_base)}</strong> across{" "}
                    {metric.data.open_invoice_count} invoice{metric.data.open_invoice_count === 1 ? "" : "s"}.
                  </>
                )}
              </p>
            </>
          ) : (
            <>
              <h1 className="text-xl font-semibold">Invoices</h1>
              <p className="text-sm text-slate-500">Create, issue and track invoices. Rates lock permanently on issue.</p>
            </>
          )}
        </div>
        {!monthlyOwed && (
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-2 text-sm text-slate-600">
              <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
              Show archived
            </label>
            {isAccountManager && (
              <Button onClick={() => setShowForm((s) => !s)} variant={showForm ? "secondary" : "primary"}>
                {showForm ? "Close form" : "+ New invoice"}
              </Button>
            )}
          </div>
        )}
      </div>

      {flash && (
        <Alert tone="emerald" onClose={() => setFlash(null)}>
          {flash}
        </Alert>
      )}

      {showForm && !monthlyOwed && (
        <NewInvoiceForm
          onCreated={(inv) => {
            setShowForm(false);
            onChanged(`Invoice ${inv.invoice_number} created as a draft. Issue it to lock the exchange rate.`, inv.id);
          }}
        />
      )}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <Card>
          {invoices.loading && !invoices.data ? (
            <Loading />
          ) : invoices.error ? (
            <ErrorState error={invoices.error} onRetry={invoices.reload} />
          ) : (
            <Table
              columns={columns}
              rows={invoices.data}
              onRowClick={(i) => setSelectedId(i.id)}
              selectedKey={selectedId}
              empty={monthlyOwed ? "Nothing owed this month." : "No invoices yet. Load demo data with seed_demo.py or create one."}
            />
          )}
        </Card>
        <InvoiceDetail invoice={selected} onChanged={onChanged} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

const EMPTY_FORM = {
  invoice_number: "",
  customer_id: "",
  po_number: "",
  base_currency: "USD",
  foreign_currency: "CAD",
  subtotal_base: "",
  issue_date: todayIso(),
  due_date: "",
};

function NewInvoiceForm({ onCreated }) {
  const [form, setForm] = useState(EMPTY_FORM);
  const [poSourceHash, setPoSourceHash] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(null);

  const set = (field) => (e) => setForm((f) => ({ ...f, [field]: e.target.value }));

  // Live FX preview (FR-02): shows the current cached rate. It is only locked on issue.
  useEffect(() => {
    if (form.foreign_currency === form.base_currency) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    api("/fx/rate", { query: { base: form.base_currency, quote: form.foreign_currency } })
      .then((r) => !cancelled && setPreview(r))
      .catch((err) => !cancelled && setPreview({ error: err.message }));
    return () => {
      cancelled = true;
    };
  }, [form.base_currency, form.foreign_currency]);

  function applyExtraction(result) {
    setPoSourceHash(result.source_hash);
    setForm((f) => ({
      ...f,
      po_number: result.po_number ?? f.po_number,
      customer_id: result.customer_id ?? f.customer_id,
      subtotal_base: result.subtotal_base ?? f.subtotal_base,
      base_currency: result.base_currency && CURRENCIES.includes(result.base_currency) ? result.base_currency : f.base_currency,
      foreign_currency:
        result.foreign_currency && CURRENCIES.includes(result.foreign_currency) ? result.foreign_currency : f.foreign_currency,
      due_date: result.due_date ?? f.due_date,
    }));
  }

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const created = await api("/invoices", {
        method: "POST",
        body: {
          ...form,
          customer_id: Number(form.customer_id),
          subtotal_base: Number(form.subtotal_base),
          foreign_currency: form.foreign_currency === form.base_currency ? null : form.foreign_currency,
          po_source_hash: poSourceHash,
        },
      });
      setForm(EMPTY_FORM);
      setPoSourceHash(null);
      onCreated(created);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const subtotal = Number(form.subtotal_base);
  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
      <Card title="New invoice" subtitle="A PO number is required (FR-03). The invoice starts as a draft.">
        <form onSubmit={submit} className="space-y-4">
          {error && <Alert>{error}</Alert>}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Invoice number" htmlFor="inv-number">
              <input id="inv-number" className={inputClass} value={form.invoice_number} onChange={set("invoice_number")} required placeholder="INV-2001" />
            </Field>
            <Field label="PO number" htmlFor="inv-po" hint={poSourceHash ? "Filled from the extracted PO. Check it." : "Required by contractor AP portals"}>
              <input id="inv-po" className={inputClass} value={form.po_number} onChange={set("po_number")} required placeholder="PO-2026-0001" />
            </Field>
            <Field label="Customer ID" htmlFor="inv-customer">
              <input id="inv-customer" type="number" min="1" className={inputClass} value={form.customer_id} onChange={set("customer_id")} required />
            </Field>
            <Field label="Subtotal (base currency)" htmlFor="inv-subtotal">
              <input id="inv-subtotal" type="number" min="0.01" step="0.01" className={inputClass} value={form.subtotal_base} onChange={set("subtotal_base")} required />
            </Field>
            <Field label="Base currency" htmlFor="inv-base">
              <select id="inv-base" className={inputClass} value={form.base_currency} onChange={set("base_currency")}>
                {CURRENCIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </Field>
            <Field label="Billing currency" htmlFor="inv-foreign">
              <select id="inv-foreign" className={inputClass} value={form.foreign_currency} onChange={set("foreign_currency")}>
                {CURRENCIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </Field>
            <Field label="Issue date" htmlFor="inv-issue">
              <input id="inv-issue" type="date" className={inputClass} value={form.issue_date} onChange={set("issue_date")} required />
            </Field>
            <Field label="Due date" htmlFor="inv-due">
              <input id="inv-due" type="date" min={form.issue_date} className={inputClass} value={form.due_date} onChange={set("due_date")} required />
            </Field>
          </div>

          {preview && (
            <div className="rounded-lg bg-slate-50 px-4 py-3 text-sm" aria-live="polite">
              {preview.error ? (
                <span className="text-rose-700">FX preview unavailable: {preview.error}</span>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-600">
                    Current rate {form.base_currency}→{form.foreign_currency}: <strong>{rate(preview.rate)}</strong>
                  </span>
                  {preview.is_stale && <Badge tone="amber">⚠ Stale (provider unavailable)</Badge>}
                  {subtotal > 0 && (
                    <span className="text-slate-600">
                      ≈ <strong>{money(subtotal * preview.rate, form.foreign_currency)}</strong>
                    </span>
                  )}
                  <span className="text-xs text-slate-500">Preview only: the rate locks when you issue.</span>
                </div>
              )}
            </div>
          )}

          <div className="flex justify-end">
            <Button type="submit" busy={busy}>
              Create draft invoice
            </Button>
          </div>
        </form>
      </Card>
      <PoExtractor onExtracted={applyExtraction} />
    </div>
  );
}

// ---------------------------------------------------------------------------

const SAMPLE_PO = `PURCHASE ORDER
PO Number: PO-2026-0420
Customer ID: 314
Base Currency: USD
Billing Currency: EUR
Subtotal: $12,500.00
Due Date: 2027-01-15`;

function PoExtractor({ onExtracted }) {
  const [text, setText] = useState("");
  const [filename, setFilename] = useState("pasted-po.txt");
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function onFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    setFilename(file.name);
    setText(await file.text());
  }

  async function extract() {
    setBusy(true);
    setError("");
    try {
      const r = await api("/documents/extract-po", { method: "POST", body: { filename, content_text: text } });
      setResult(r);
      onExtracted(r);
    } catch (err) {
      setError(err.message);
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  const pct = result ? Math.round(result.confidence * 100) : 0;
  return (
    <Card title="Fill from a PO document" subtitle="Suggestions only: you review every field before creating (FR-06).">
      <div className="space-y-3">
        <label className="block text-sm">
          <span className="sr-only">Upload PO text file</span>
          <input type="file" accept=".txt,.csv,text/plain" onChange={onFile} className="block w-full text-xs text-slate-600 file:mr-3 file:rounded-md file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-sm" />
        </label>
        <textarea
          aria-label="PO text"
          className={`${inputClass} h-36 font-mono text-xs`}
          placeholder="…or paste the PO text here"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <div className="flex gap-2">
          <Button onClick={extract} busy={busy} disabled={!text.trim()}>
            Extract fields
          </Button>
          <Button variant="ghost" onClick={() => { setText(SAMPLE_PO); setFilename("sample-po.txt"); }}>
            Use sample
          </Button>
        </div>
        {error && <Alert>{error}</Alert>}
        {result && (
          <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-sm" aria-live="polite">
            <div className="flex items-center justify-between">
              <span className="font-medium">Confidence</span>
              {result.needs_review ? <Badge tone="amber">Needs review</Badge> : <Badge tone="emerald">Looks complete</Badge>}
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
              <div className={`h-full ${result.needs_review ? "bg-amber-500" : "bg-emerald-500"}`} style={{ width: `${pct}%` }} />
            </div>
            <p className="text-xs text-slate-500">{pct}% of weighted fields found. Empty fields were left as they were.</p>
            {result.warnings.map((w) => (
              <p key={w} className="text-xs text-amber-800">⚠ {w}</p>
            ))}
            <p className="truncate font-mono text-[11px] text-slate-400" title={result.source_hash}>
              source sha256 {result.source_hash.slice(0, 16)}…
            </p>
          </div>
        )}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------

function InvoiceDetail({ invoice, onChanged }) {
  const { isAccountManager, isCfo } = useAuth();
  const [payment, setPayment] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [variance, setVariance] = useState(null);

  useEffect(() => {
    setError("");
    setPayment("");
    setVariance(null);
    if (!invoice || invoice.exchange_rate_locked === null) return;
    let cancelled = false;
    api(`/invoices/${invoice.id}/fx-variance`)
      .then((v) => !cancelled && setVariance(v))
      .catch(() => !cancelled && setVariance(null));
    return () => {
      cancelled = true;
    };
  }, [invoice?.id, invoice?.balance_due, invoice?.exchange_rate_locked]);

  if (!invoice) {
    return (
      <Card title="Invoice details">
        <p className="text-sm text-slate-500">Select an invoice to see its FX position and actions.</p>
      </Card>
    );
  }

  async function run(label, fn, message) {
    setBusy(label);
    setError("");
    try {
      const updated = await fn();
      onChanged(message(updated), invoice.id);
      setPayment("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }

  const archived = Boolean(invoice.archived_at);
  const owed = invoice.balance_due > 0;
  const balance = Number(invoice.balance_due);

  return (
    <Card title={invoice.invoice_number} subtitle={`PO ${invoice.po_number} · Customer #${invoice.customer_id}`}>
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2">
          <StatusBadge status={invoice.status} />
          <FxBadge invoice={invoice} />
          <StageBadge stage={invoice.aging_stage} />
        </div>

        <dl className="grid grid-cols-2 gap-x-3 gap-y-2">
          <dt className="text-slate-500">Issued</dt>
          <dd>{date(invoice.issue_date)}</dd>
          <dt className="text-slate-500">Due</dt>
          <dd>{date(invoice.due_date)}</dd>
          <dt className="text-slate-500">Subtotal</dt>
          <dd>{money(invoice.subtotal_base, invoice.base_currency)}</dd>
          {invoice.total_foreign !== null && (
            <>
              <dt className="text-slate-500">Billed</dt>
              <dd>{money(invoice.total_foreign, invoice.foreign_currency || invoice.base_currency)}</dd>
            </>
          )}
          <dt className="text-slate-500">Balance due</dt>
          <dd className="font-semibold">{money(invoice.balance_due, invoice.base_currency)}</dd>
        </dl>

        {variance && (
          <div className="rounded-lg bg-slate-50 p-3">
            <p className="font-medium">Unrealized FX</p>
            <p className="mt-1 text-xs text-slate-500">
              Locked {rate(variance.locked_rate)} · today {rate(variance.current_rate)}
              {variance.current_rate_is_stale && " (stale)"}
            </p>
            <p
              className={`mt-1 text-lg font-semibold tabular-nums ${
                variance.unrealized_gain_loss_base > 0 ? "text-emerald-700" : variance.unrealized_gain_loss_base < 0 ? "text-rose-700" : ""
              }`}
            >
              {signedMoney(variance.unrealized_gain_loss_base, variance.base_currency)}
            </p>
            <p className="text-xs text-slate-500">Internal reporting only. The customer still owes the locked amount.</p>
          </div>
        )}

        {error && <Alert>{error}</Alert>}

        {isAccountManager && invoice.status === "draft" && (
          <Button
            className="w-full"
            busy={busy === "issue"}
            onClick={() =>
              run("issue", () => api(`/invoices/${invoice.id}/issue`, { method: "POST" }),
                (u) => `${u.invoice_number} issued. Rate locked at ${rate(u.exchange_rate_locked)}${u.fx_locked_from_stale ? " from a STALE quote" : ""}.`)
            }
          >
            Issue & lock FX rate
          </Button>
        )}

        {isAccountManager && !archived && owed && invoice.status !== "draft" && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              run("pay", () => api(`/invoices/${invoice.id}/pay`, { method: "POST", body: { amount: Number(payment) } }),
                (u) => `Payment recorded. Balance now ${money(u.balance_due, u.base_currency)}.`);
            }}
          >
            <label htmlFor="payment" className="mb-1 block text-sm font-medium text-slate-700">
              Add new payment amount:
            </label>
            <div className="flex gap-2">
              <input id="payment" type="number" min="0.01" step="0.01" max={balance} placeholder="0.00" aria-describedby="payment-hint" className={inputClass} value={payment} onChange={(e) => setPayment(e.target.value)} required />
              <Button type="submit" variant="success" busy={busy === "pay"}>
                Record
              </Button>
            </div>
            <p id="payment-hint" className="mt-1 text-xs text-slate-500">
              In {invoice.base_currency}, with two decimals (e.g. 125.50). Up to {money(balance, invoice.base_currency)}.
            </p>
          </form>
        )}

        {!archived && (
          <div>
            {isCfo ? (
              <Button
                variant="secondary"
                className="w-full"
                disabled={owed}
                busy={busy === "archive"}
                onClick={() =>
                  run("archive", () => api(`/invoices/${invoice.id}`, { method: "DELETE" }), (u) => `${u.invoice_number} archived. Record retained for audit.`)
                }
              >
                Archive invoice
              </Button>
            ) : null}
            <p className="mt-1 text-xs text-slate-500">
              {owed
                ? "Only fully paid invoices can be archived (FR-05)."
                : isCfo
                  ? "Paid: can be archived. The record is kept, only hidden."
                  : "Paid. The CFO can archive it."}
            </p>
          </div>
        )}
        {archived && <p className="text-xs text-slate-500">Archived {date(invoice.archived_at)}. Kept for retention and audit.</p>}
      </div>
    </Card>
  );
}
