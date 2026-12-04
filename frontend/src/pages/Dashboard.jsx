import { api } from "../api.js";
import { navigate, useResource } from "../hooks.js";
import { money, monthLabel, rate, signedMoney } from "../format.js";
import { Badge, Card, ErrorState, Loading, Stat, Table } from "../ui.jsx";

export default function Dashboard() {
  const data = useResource(() =>
    Promise.all([
      api("/metrics/monthly-owed"),
      api("/metrics/fx-exposure"),
      api("/workbench/drafts", { query: { draft_status: "pending_review" } }),
      api("/outbox", { query: { limit: 5 } }),
    ]).then(([owed, exposure, pending, outbox]) => ({ owed, exposure, pending, outbox })),
  );

  if (data.loading && !data.data) return <Loading />;
  if (data.error) return <ErrorState error={data.error} onRetry={data.reload} />;
  const { owed, exposure, pending, outbox } = data.data;
  const fx = exposure.total_unrealized_gain_loss_base;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Dashboard</h1>
        <p className="text-sm text-slate-500">Liquidity and Foreign Exchange (FX) status for open receivables.</p>
        <p className="mt-1 text-sm text-indigo-700">Click a card marked with → for more details.</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label={`Total Invoices Owed · ${monthLabel(owed.month)}`}
          value={money(owed.total_balance_due_base)}
          detail={`${owed.open_invoice_count} invoice${owed.open_invoice_count === 1 ? "" : "s"} due this month · View list →`}
          onClick={() => navigate("/invoices/monthly-owed")}
          ariaLabel={`Total invoices owed this month: ${money(owed.total_balance_due_base)}. Open the list.`}
        />
        <Stat
          label="Unrealized FX gain / loss"
          value={signedMoney(fx)}
          tone={fx > 0 ? "emerald" : fx < 0 ? "rose" : "slate"}
          detail={`Across ${exposure.invoice_count} open foreign-currency invoices`}
        />
        <Stat
          label="Drafts awaiting review"
          value={pending.length}
          tone={pending.length ? "amber" : "slate"}
          detail="Open the Review Workbench →"
          onClick={() => navigate("/workbench")}
        />
        <Stat
          label="Rates locked from stale quotes"
          value={exposure.locked_from_stale_count}
          tone={exposure.locked_from_stale_count ? "amber" : "slate"}
          detail="Issued while the FX provider was down"
        />
      </div>

      <Card title="FX Exposure" subtitle="Locked rate vs. today's rate on outstanding balances. Customers still owe the locked amount.">
        <Table
          rowKey="invoice_id"
          rows={exposure.invoices}
          empty="No open, issued foreign-currency invoices."
          columns={[
            { key: "invoice_number", label: "Invoice", render: (r) => <span className="font-medium">{r.invoice_number}</span> },
            { key: "pair", label: "Pair", render: (r) => `${r.base_currency}→${r.foreign_currency}` },
            {
              key: "locked_rate",
              label: "Locked",
              align: "right",
              render: (r) => (
                <span className="inline-flex items-center gap-1.5">
                  {r.fx_locked_from_stale && <Badge tone="amber">stale</Badge>}
                  {rate(r.locked_rate)}
                </span>
              ),
            },
            {
              key: "current_rate",
              label: "Today",
              align: "right",
              render: (r) => (
                <span className="inline-flex items-center gap-1.5">
                  {r.current_rate_is_stale && <Badge tone="amber" title="FX provider unavailable; showing last cached rate">⚠ stale</Badge>}
                  {rate(r.current_rate)}
                </span>
              ),
            },
            { key: "outstanding_foreign", label: "Owed (foreign)", align: "right", render: (r) => money(r.outstanding_foreign, r.foreign_currency) },
            { key: "outstanding_base_at_lock", label: "Owed (base)", align: "right", render: (r) => money(r.outstanding_base_at_lock, r.base_currency) },
            {
              key: "unrealized_gain_loss_base",
              label: "Gain / loss",
              align: "right",
              render: (r) => (
                <span className={r.unrealized_gain_loss_base > 0 ? "text-emerald-700" : r.unrealized_gain_loss_base < 0 ? "text-rose-700" : ""}>
                  {signedMoney(r.unrealized_gain_loss_base, r.base_currency)}
                </span>
              ),
            },
          ]}
        />
      </Card>

      <Card title="Recently queued notices" subtitle="Only ever created by a human approval." actions={<a href="#/activity" className="text-sm text-indigo-700 hover:underline">All activity →</a>}>
        <Table
          rows={outbox}
          empty="Nothing queued yet."
          columns={[
            { key: "id", label: "#" },
            { key: "email_subject", label: "Subject", wrap: true },
            { key: "customer_id", label: "Customer", render: (m) => `#${m.customer_id}` },
            { key: "status", label: "Status", render: (m) => <Badge tone="indigo">{m.status}</Badge> },
          ]}
        />
      </Card>
    </div>
  );
}
