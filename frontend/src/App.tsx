import { useEffect, useState, type ReactElement } from "react";
import { setToken, useApi } from "./api";
import { Icon } from "./components/icons";
import { TraceProvider } from "./components/TraceDrawer";
import { Button, Field, Modal } from "./components/ui";
import Audit from "./pages/Audit";
import Catalog from "./pages/Catalog";
import Evaluations from "./pages/Evaluations";
import Live from "./pages/Live";
import ModelsPerf from "./pages/ModelsPerf";
import Playground from "./pages/Playground";
import Policies from "./pages/Policies";
import Routing from "./pages/Routing";
import Sessions from "./pages/Sessions";
import Settings from "./pages/Settings";
import Traces from "./pages/Traces";
import Usage from "./pages/Usage";

interface PageDef {
  id: string;
  label: string;
  icon: string;
  component: () => ReactElement;
}

const NAV: { group: string; pages: PageDef[] }[] = [
  {
    group: "Atlas",
    pages: [
      { id: "live", label: "Live", icon: "live", component: Live },
      { id: "sessions", label: "Sessions", icon: "sessions", component: Sessions },
      { id: "traces", label: "Traces", icon: "traces", component: Traces },
      { id: "usage", label: "Cost & usage", icon: "usage", component: Usage },
      { id: "performance", label: "Model performance", icon: "models", component: ModelsPerf },
    ],
  },
  {
    group: "Foundry",
    pages: [
      { id: "routing", label: "Routing", icon: "routing", component: Routing },
      { id: "evaluations", label: "Evaluations", icon: "evals", component: Evaluations },
      { id: "catalog", label: "Model catalog", icon: "catalog", component: Catalog },
    ],
  },
  {
    group: "Control",
    pages: [
      { id: "policies", label: "Policies", icon: "policies", component: Policies },
      { id: "audit", label: "Audit log", icon: "audit", component: Audit },
    ],
  },
  {
    group: "Workspace",
    pages: [
      { id: "playground", label: "Playground", icon: "playground", component: Playground },
      { id: "settings", label: "Settings", icon: "settings", component: Settings },
    ],
  },
];

const PAGES = NAV.flatMap((g) => g.pages);
const MOBILE_TABS = ["live", "usage", "routing", "policies", "playground", "sessions", "traces", "performance", "evaluations", "catalog", "audit", "settings"];

function usePage(): [string, (id: string) => void] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("?")[0] || "live";
  const [page, setPage] = useState(read);
  useEffect(() => {
    const onHash = () => {
      setPage(read());
      window.scrollTo({ top: 0 });
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return [page, (id: string) => (window.location.hash = `/${id}`)];
}

function TokenPrompt() {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener("sovereign:unauthorized", show);
    return () => window.removeEventListener("sovereign:unauthorized", show);
  }, []);
  return (
    <Modal
      open={open}
      title="Admin token required"
      onClose={() => setOpen(false)}
      footer={
        <Button
          variant="primary"
          onClick={() => {
            setToken(value.trim());
            window.location.reload();
          }}
        >
          Continue
        </Button>
      }
    >
      <Field label="SOVEREIGN_ADMIN_TOKEN" hint="This server is protected. The token is stored only in this browser.">
        <input className="input" type="password" autoFocus value={value} onChange={(e) => setValue(e.target.value)} />
      </Field>
    </Modal>
  );
}

export default function App() {
  const [page, go] = usePage();
  const current = PAGES.find((p) => p.id === page) ?? PAGES[0];
  const Page = current.component;
  const { data: health } = useApi<{ version: string; database: string; providers: Record<string, boolean> }>("/api/health", 30000);

  return (
    <TraceProvider>
      <div className="shell">
        <aside className="sidebar">
          <div className="brand">
            <img src="/static/img/logo-3s.png" alt="3S Holding" />
            <div>
              <strong>Sovereign AI</strong>
              <span>Prof. Shahab Anbarjafari · MIT</span>
            </div>
          </div>
          {NAV.map((group) => (
            <div className="nav-group" key={group.group}>
              <div className="nav-label">{group.group}</div>
              {group.pages.map((p) => (
                <button key={p.id} className={`nav-item ${p.id === current.id ? "active" : ""}`} onClick={() => go(p.id)}>
                  <Icon name={p.icon} />
                  {p.label}
                </button>
              ))}
            </div>
          ))}
          <div className="sidebar-foot">
            {health ? (
              <>
                <div className="row"><span className="dot green" /> v{health.version} · {health.database}</div>
                <div className="row" style={{ marginTop: 4 }}>
                  <span className={`dot ${health.providers.ollama ? "green" : ""}`} /> Ollama {health.providers.ollama ? "connected" : "offline"}
                </div>
              </>
            ) : (
              <div className="row"><span className="dot" /> connecting…</div>
            )}
          </div>
        </aside>

        <div className="main">
          <div className="topbar">
            <img src="/static/img/logo-3s.png" alt="3S Holding" />
            <strong>Sovereign AI</strong>
            <span className="spacer" />
            <span className="muted small">{current.label}</span>
          </div>
          <main className="page" key={current.id}>
            <Page />
          </main>
        </div>

        <nav className="tabbar">
          {MOBILE_TABS.map((id) => {
            const p = PAGES.find((x) => x.id === id)!;
            return (
              <button key={id} className={id === current.id ? "active" : ""} onClick={() => go(id)}>
                <Icon name={p.icon} />
                {p.label.split(" ")[0]}
              </button>
            );
          })}
        </nav>
      </div>
      <TokenPrompt />
    </TraceProvider>
  );
}
