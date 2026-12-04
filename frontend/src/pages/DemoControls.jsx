import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { navigate } from "../hooks.js";
import { date, todayIso } from "../format.js";
import { Alert, Button, Card, Field, inputClass } from "../ui.jsx";

export default function DemoControls() {
  const { isAccountManager } = useAuth();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Demo Controls</h1>
        <p className="text-sm text-slate-500">
          Simulate time passing and failures so each requirement can be shown live. Disable with <code>ENABLE_DEMO_ENDPOINTS=false</code>.
        </p>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <AgingRunner canRun={isAccountManager} />
        <FxRateMover />
        <OutageToggle
          title="FX provider outage"
          subtitle="NFR-05: lookups fall back to the last cached rate and are flagged stale. With no cached rate, issuing returns 503."
          path="/demo/fx-outage"
        />
        <OutageToggle
          title="Copilot outage"
          subtitle="NFR-05: the aging run skips drafts it can't generate, logs the failure, and retries next run."
          path="/demo/copilot-outage"
        />
      </div>
    </div>
  );
}

function AgingRunner({ canRun }) {
  const [asOf, setAsOf] = useState(todayIso());
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true);
    setError("");
    try {
      setResult(await api("/aging/run", { method: "POST", body: { as_of_date: asOf } }));
    } catch (err) {
      setError(err.message);
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Run aging engine" subtitle="FR-01: drafts reminders at -7d, due, +1d, +7d, +14d and +30d. Rerunning the same day never duplicates them.">
      <div className="space-y-3">
        {!canRun && <Alert tone="indigo">Only the Account Manager can run aging.</Alert>}
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Evaluate as of" htmlFor="as-of">
            <input id="as-of" type="date" className={inputClass} value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </Field>
          <Button onClick={run} busy={busy} disabled={!canRun}>
            Run aging
          </Button>
        </div>
        {error && <Alert>{error}</Alert>}
        {result && (
          <div className="rounded-lg bg-slate-50 p-3 text-sm" aria-live="polite">
            <p className="font-medium">Run for {date(result.as_of_date)}</p>
            <ul className="mt-1 space-y-0.5 text-slate-600">
              <li>{result.invoices_evaluated} open invoices evaluated</li>
              <li><strong className="text-slate-900">{result.drafts_created}</strong> new drafts created</li>
              <li>{result.duplicates_skipped} skipped as already drafted for that stage</li>
              {result.generation_failures > 0 && (
                <li className="text-rose-700">{result.generation_failures} failed (copilot unavailable). Will retry next run.</li>
              )}
            </ul>
            {result.drafts_created > 0 && (
              <Button className="mt-3" size="sm" variant="secondary" onClick={() => navigate("/workbench")}>
                Review drafts →
              </Button>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

function FxRateMover() {
  const [pair, setPair] = useState("CAD");
  const [value, setValue] = useState("1.50");
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  async function apply() {
    setBusy(true);
    setMessage(null);
    try {
      await api("/demo/fx-rate", { method: "POST", body: { base_currency: "USD", quote_currency: pair, rate: Number(value) } });
      setMessage({ tone: "emerald", text: `Market moved: USD→${pair} is now ${value}. Issued invoices keep their locked rate. Check FX Exposure on the Dashboard.` });
    } catch (err) {
      setMessage({ tone: "rose", text: err.message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Move the market rate" subtitle="FR-02: shows that locked invoices don't drift, while the variance report does.">
      <div className="space-y-3">
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Pair" htmlFor="pair">
            <select id="pair" className={inputClass} value={pair} onChange={(e) => setPair(e.target.value)}>
              <option value="CAD">USD → CAD (default 1.36)</option>
              <option value="EUR">USD → EUR (default 0.92)</option>
            </select>
          </Field>
          <Field label="New rate" htmlFor="new-rate">
            <input id="new-rate" type="number" step="0.0001" min="0.0001" className={`${inputClass} w-28`} value={value} onChange={(e) => setValue(e.target.value)} />
          </Field>
          <Button onClick={apply} busy={busy}>
            Apply
          </Button>
        </div>
        {message && <Alert tone={message.tone}>{message.text}</Alert>}
      </div>
    </Card>
  );
}

function OutageToggle({ title, subtitle, path }) {
  // The API has no "get" for these switches, so this tracks what this page last set.
  const [enabled, setEnabled] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function set(next) {
    setBusy(true);
    setError("");
    try {
      await api(path, { method: "POST", body: { enabled: next } });
      setEnabled(next);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={title} subtitle={subtitle}>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="danger" busy={busy && enabled !== true} disabled={enabled === true} onClick={() => set(true)}>
          Simulate outage
        </Button>
        <Button variant="secondary" disabled={enabled === false} onClick={() => set(false)}>
          Restore
        </Button>
        <span className="text-sm text-slate-600" aria-live="polite">
          {enabled === null ? "Status unknown (restarting the server restores everything)." : enabled ? "🔴 Outage active" : "🟢 Working normally"}
        </span>
      </div>
      {error && <div className="mt-3"><Alert>{error}</Alert></div>}
    </Card>
  );
}
