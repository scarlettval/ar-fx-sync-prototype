import { useState } from "react";
import { APP_NAME, COMPANY_NAME, LOGO_SRC } from "../brand.js";
import { useAuth } from "../auth.jsx";
import { Alert, Button, Field, inputClass } from "../ui.jsx";

const DEMO_ACCOUNTS = [
  { username: "account.manager", label: "Account Manager", can: "Creates and issues invoices, runs aging, approves or rejects reminders." },
  { username: "cfo", label: "CFO / Controller", can: "Reads every dashboard; the only role that can archive paid invoices." },
];

export default function Login() {
  const { signIn, notice } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await signIn(username, password);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-md">
        <div className="mb-6 text-center">
          <img src={LOGO_SRC} alt="" className="mx-auto mb-3 h-16 w-16" />
          <h1 className="text-xl font-semibold">{APP_NAME}</h1>
          <p className="text-sm font-medium text-slate-600">{COMPANY_NAME}</p>
          <p className="mt-1 text-sm text-slate-500">Sign in to review receivables and reminders</p>
        </div>

        <form onSubmit={submit} className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          {notice && <Alert tone="amber">{notice}</Alert>}
          {error && <Alert>{error}</Alert>}
          <Field label="Username" htmlFor="username">
            <input
              id="username"
              className={inputClass}
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
            />
          </Field>
          <Field label="Password" htmlFor="password">
            <input
              id="password"
              type="password"
              className={inputClass}
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </Field>
          <Button type="submit" className="w-full" busy={busy}>
            Sign in
          </Button>
        </form>

        <div className="mt-4 rounded-xl border border-dashed border-slate-300 bg-white/60 p-4 text-sm">
          <p className="font-medium text-slate-700">Demo accounts</p>
          <p className="mt-0.5 text-xs text-slate-500">
            The password is the <code className="rounded bg-slate-100 px-1">DEMO_USER_PASSWORD</code> setting (see .env.example).
          </p>
          <ul className="mt-3 space-y-2">
            {DEMO_ACCOUNTS.map((a) => (
              <li key={a.username}>
                <button
                  type="button"
                  onClick={() => setUsername(a.username)}
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-left hover:border-indigo-300 hover:bg-indigo-50/40"
                >
                  <span className="font-mono text-xs text-indigo-700">{a.username}</span>
                  <span className="ml-2 text-xs font-medium text-slate-700">{a.label}</span>
                  <span className="mt-0.5 block text-xs text-slate-500">{a.can}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
