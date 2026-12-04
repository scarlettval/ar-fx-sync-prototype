import { useAuth } from "./auth.jsx";
import { APP_NAME, COMPANY_NAME, LOGO_SRC } from "./brand.js";
import { useHashRoute } from "./hooks.js";
import { humanize } from "./format.js";
import { Loading } from "./ui.jsx";
import Login from "./pages/Login.jsx";
import Dashboard from "./pages/Dashboard.jsx";
import Invoices from "./pages/Invoices.jsx";
import Workbench from "./pages/Workbench.jsx";
import Activity from "./pages/Activity.jsx";
import DemoControls from "./pages/DemoControls.jsx";

const ROLE_LABELS = { account_manager: "Account Manager", cfo: "CFO / Controller" };

const NAV = [
  { path: "/dashboard", label: "Dashboard" },
  { path: "/invoices", label: "Invoices" },
  { path: "/workbench", label: "Review Workbench" },
  { path: "/activity", label: "Outbox & Audit" },
  { path: "/demo", label: "Demo Controls" },
];

function Page({ route }) {
  if (route.startsWith("/invoices/monthly-owed")) return <Invoices monthlyOwed />;
  if (route.startsWith("/invoices")) return <Invoices />;
  if (route.startsWith("/workbench")) return <Workbench />;
  if (route.startsWith("/activity")) return <Activity />;
  if (route.startsWith("/demo")) return <DemoControls />;
  return <Dashboard />;
}

export default function App() {
  const { user, checking, signOut } = useAuth();
  const route = useHashRoute();

  if (checking) return <Loading />;
  if (!user) return <Login />;

  return (
    <div className="min-h-screen">
      {/* Sticky: the header and its tabs stay at the top while the page scrolls. */}
      <header className="sticky top-0 z-40 border-b border-slate-200 bg-white/95 shadow-sm backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <a href="#/dashboard" className="flex items-center gap-2.5" aria-label={`${APP_NAME} for ${COMPANY_NAME}: go to dashboard`}>
            <img src={LOGO_SRC} alt="" className="h-18 w-18" />
            <span>
              <span className="block text-2xl font-semibold leading-none">{APP_NAME}</span>
              <span className="block text-xs leading-tight text-slate-500">{COMPANY_NAME}</span>
            </span>
          </a>
          <div className="flex items-center gap-3">
            <div className="text-right">
              <p className="text-sm font-medium leading-tight">{user.display_name}</p>
              <p className="text-xs leading-tight text-slate-500">{ROLE_LABELS[user.role] || humanize(user.role)}</p>
            </div>
            <button
              type="button"
              onClick={signOut}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
            >
              Sign out
            </button>
          </div>
        </div>
        <nav aria-label="Main" className="mx-auto max-w-7xl overflow-x-auto px-4 sm:px-6">
          <ul className="flex gap-1">
            {NAV.map((item) => {
              const active = route === item.path || (route.startsWith(item.path) && item.path !== "/dashboard");
              return (
                <li key={item.path}>
                  <a
                    href={`#${item.path}`}
                    aria-current={active ? "page" : undefined}
                    className={`block whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium ${
                      active ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {item.label}
                  </a>
                </li>
              );
            })}
          </ul>
        </nav>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        <Page route={route} />
      </main>
    </div>
  );
}
