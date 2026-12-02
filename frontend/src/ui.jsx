// Small shared UI building blocks.
import { humanize, rate } from "./format.js";

const cx = (...classes) => classes.filter(Boolean).join(" ");

export function Card({ title, subtitle, actions, children, className = "" }) {
  return (
    <section className={cx("rounded-xl border border-slate-200 bg-white shadow-sm", className)}>
      {(title || actions) && (
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div>
            {title && <h2 className="text-base font-semibold text-slate-900">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

const BUTTON = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-700 disabled:bg-indigo-300",
  secondary: "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:text-slate-400",
  danger: "bg-rose-600 text-white hover:bg-rose-700 disabled:bg-rose-300",
  success: "bg-emerald-600 text-white hover:bg-emerald-700 disabled:bg-emerald-300",
  ghost: "text-slate-600 hover:bg-slate-100 disabled:text-slate-300",
};

export function Button({ variant = "primary", size = "md", className = "", busy = false, children, ...props }) {
  const sizes = { sm: "px-2.5 py-1 text-xs", md: "px-3.5 py-2 text-sm" };
  return (
    <button
      type="button"
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors disabled:cursor-not-allowed",
        BUTTON[variant],
        sizes[size],
        className,
      )}
      disabled={busy || props.disabled}
      {...props}
    >
      {busy && <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" aria-hidden />}
      {children}
    </button>
  );
}

export function Field({ label, hint, error, children, htmlFor }) {
  return (
    <div>
      <label htmlFor={htmlFor} className="mb-1 block text-sm font-medium text-slate-700">
        {label}
      </label>
      {children}
      {hint && !error && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
      {error && <p className="mt-1 text-xs text-rose-600">{error}</p>}
    </div>
  );
}

export const inputClass =
  "block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-sm placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 disabled:bg-slate-100 disabled:text-slate-500";

const TONES = {
  slate: "bg-slate-100 text-slate-700 ring-slate-200",
  blue: "bg-blue-50 text-blue-700 ring-blue-200",
  emerald: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-300",
  rose: "bg-rose-50 text-rose-700 ring-rose-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
  indigo: "bg-indigo-50 text-indigo-700 ring-indigo-200",
};

export function Badge({ tone = "slate", children, title }) {
  return (
    <span
      title={title}
      className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", TONES[tone])}
    >
      {children}
    </span>
  );
}

const STATUS_TONE = {
  draft: "slate",
  issued: "blue",
  partially_paid: "violet",
  paid: "emerald",
  archived: "slate",
  pending_review: "amber",
  approved: "emerald",
  rejected: "rose",
  queued: "indigo",
};

export function StatusBadge({ status }) {
  return <Badge tone={STATUS_TONE[status] || "slate"}>{humanize(status)}</Badge>;
}

const STAGE_TONE = { "-7d": "blue", due: "indigo", "+1d": "amber", "+7d": "amber", "+14d": "rose", "+30d": "rose" };

export function StageBadge({ stage }) {
  if (!stage || stage === "current") return <span className="text-xs text-slate-400">—</span>;
  return <Badge tone={STAGE_TONE[stage] || "slate"}>{stage}</Badge>;
}

// FR-02 / NFR-05: show whether the invoice rate is locked, and whether it came from a stale quote.
export function FxBadge({ invoice }) {
  if (invoice.exchange_rate_locked === null || invoice.exchange_rate_locked === undefined) {
    return <Badge tone="slate" title="Rate is locked when the invoice is issued">Not locked</Badge>;
  }
  if (invoice.fx_locked_from_stale) {
    return (
      <Badge tone="amber" title="Locked from the last cached rate while the FX provider was unavailable">
        ⚠ Stale FX {rate(invoice.exchange_rate_locked)}
      </Badge>
    );
  }
  return (
    <Badge tone="emerald" title="Rate frozen at issue; never changes">
      🔒 Locked {rate(invoice.exchange_rate_locked)}
    </Badge>
  );
}

export function Alert({ tone = "rose", title, children, onClose }) {
  const tones = {
    rose: "border-rose-200 bg-rose-50 text-rose-800",
    amber: "border-amber-300 bg-amber-50 text-amber-900",
    emerald: "border-emerald-200 bg-emerald-50 text-emerald-800",
    indigo: "border-indigo-200 bg-indigo-50 text-indigo-800",
  };
  return (
    <div role={tone === "rose" ? "alert" : "status"} className={cx("flex items-start gap-3 rounded-lg border px-4 py-3 text-sm", tones[tone])}>
      <div className="flex-1">
        {title && <p className="font-semibold">{title}</p>}
        <div className={title ? "mt-0.5" : ""}>{children}</div>
      </div>
      {onClose && (
        <button type="button" onClick={onClose} className="text-current opacity-60 hover:opacity-100" aria-label="Dismiss">
          ✕
        </button>
      )}
    </div>
  );
}

export function Empty({ children }) {
  return <p className="py-8 text-center text-sm text-slate-500">{children}</p>;
}

export function Loading() {
  return (
    <div className="flex items-center justify-center py-10 text-sm text-slate-500" role="status">
      <span className="mr-2 h-4 w-4 animate-spin rounded-full border-2 border-slate-400 border-t-transparent" aria-hidden />
      Loading…
    </div>
  );
}

export function ErrorState({ error, onRetry }) {
  return (
    <Alert title="Couldn't load this data">
      {error?.message}
      {onRetry && (
        <button type="button" onClick={onRetry} className="ml-2 font-medium underline">
          Try again
        </button>
      )}
    </Alert>
  );
}

export function Table({ columns, rows, rowKey = "id", onRowClick, selectedKey, empty = "Nothing here yet." }) {
  if (!rows?.length) return <Empty>{empty}</Empty>;
  return (
    <div className="-mx-5 overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
            {columns.map((c) => (
              <th key={c.key} scope="col" className={cx("px-5 py-2", c.align === "right" && "text-right")}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((row) => {
            const key = row[rowKey];
            return (
              <tr
                key={key}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={onRowClick ? (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onRowClick(row)) : undefined}
                tabIndex={onRowClick ? 0 : undefined}
                aria-selected={onRowClick ? selectedKey === key : undefined}
                className={cx(onRowClick && "cursor-pointer hover:bg-slate-50", selectedKey === key && "bg-indigo-50/60 hover:bg-indigo-50")}
              >
                {columns.map((c) => (
                  <td key={c.key} className={cx("whitespace-nowrap px-5 py-2.5 align-middle", c.align === "right" && "text-right tabular-nums", c.wrap && "whitespace-normal")}>
                    {c.render ? c.render(row) : row[c.key]}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function Stat({ label, value, detail, tone = "slate", onClick, ariaLabel }) {
  const colors = { slate: "text-slate-900", emerald: "text-emerald-700", rose: "text-rose-700", amber: "text-amber-700" };
  const Tag = onClick ? "button" : "div";
  return (
    <Tag
      type={onClick ? "button" : undefined}
      onClick={onClick}
      aria-label={ariaLabel}
      className={cx(
        "rounded-xl border border-slate-200 bg-white p-5 text-left shadow-sm",
        onClick && "transition hover:border-indigo-300 hover:shadow-md",
      )}
    >
      <p className="text-sm font-medium text-slate-500">{label}</p>
      <p className={cx("mt-2 text-2xl font-semibold tabular-nums", colors[tone])}>{value}</p>
      {detail && <p className="mt-1 text-xs text-slate-500">{detail}</p>}
    </Tag>
  );
}
