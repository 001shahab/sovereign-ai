import { useState } from "react";
import { useApi } from "../api";
import { useOpenTrace } from "../components/TraceDrawer";
import { Badge, Button, Card, Empty, ErrorNote, Loading, PageHead, Segmented, statusTone } from "../components/ui";
import { ago, money, ms, num } from "../format";
import type { TraceRow } from "../types";

const PAGE = 50;

export default function Traces() {
  const [status, setStatus] = useState("");
  const [path, setPath] = useState("");
  const [model, setModel] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const openTrace = useOpenTrace();

  const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
  if (status) params.set("status", status);
  if (path) params.set("path", path);
  if (model) params.set("model", model);
  if (q) params.set("q", q);
  const { data, error, loading } = useApi<{ total: number; items: TraceRow[] }>(`/api/atlas/traces?${params}`, 15000);
  const { data: filters } = useApi<{ models: string[] }>("/api/atlas/filters");

  const reset = (fn: () => void) => {
    fn();
    setOffset(0);
  };

  return (
    <>
      <PageHead title="Traces" subtitle="Prompts, responses, tool calls, cost and latency for every request." />
      <div className="row wrap" style={{ marginBottom: 16 }}>
        <Segmented
          options={[
            { value: "", label: "All" },
            { value: "success", label: "Success" },
            { value: "blocked", label: "Blocked" },
            { value: "error", label: "Errors" },
          ]}
          value={status}
          onChange={(v) => reset(() => setStatus(v))}
        />
        <Segmented
          options={[
            { value: "", label: "Both paths" },
            { value: "managed", label: "Managed" },
            { value: "observe", label: "Observe" },
          ]}
          value={path}
          onChange={(v) => reset(() => setPath(v))}
        />
        <select className="select" style={{ width: 200 }} value={model} onChange={(e) => reset(() => setModel(e.target.value))}>
          <option value="">All models</option>
          {filters?.models.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
        <input className="input" style={{ maxWidth: 260 }} placeholder="Search id, user, session, output…" value={q} onChange={(e) => reset(() => setQ(e.target.value))} />
      </div>
      <ErrorNote error={error} />
      <Card flush>
        {loading && !data ? (
          <Loading />
        ) : !data?.items.length ? (
          <Empty title="No traces match" hint="Requests through the gateway or connectors appear here." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Model</th>
                  <th className="hide-sm">User</th>
                  <th className="hide-sm">Team / project</th>
                  <th className="hide-sm">Task</th>
                  <th className="r">Tokens</th>
                  <th className="r">Latency</th>
                  <th className="r">Cost</th>
                  <th className="r">When</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((t) => (
                  <tr key={t.id} className="click" onClick={() => openTrace(t.id)}>
                    <td>
                      <span className="row">
                        <Badge tone={statusTone(t.status)}>{t.status}</Badge>
                        {t.path === "observe" && <Badge>observe</Badge>}
                        {t.policy_count > 0 && <Badge tone="blue">{t.policy_count} policy</Badge>}
                      </span>
                    </td>
                    <td>{t.model ?? "—"}</td>
                    <td className="hide-sm">{t.user_id ?? "—"}</td>
                    <td className="hide-sm muted">
                      {t.team ?? "—"} / {t.project ?? "—"}
                    </td>
                    <td className="hide-sm muted">{t.task ?? "—"}</td>
                    <td className="r">{num(t.total_tokens)}</td>
                    <td className="r">{ms(t.latency_ms)}</td>
                    <td className="r">{money(t.cost_usd)}</td>
                    <td className="r muted">{ago(t.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {data && data.total > PAGE && (
        <div className="row mt">
          <span className="muted small">
            {offset + 1}–{Math.min(offset + PAGE, data.total)} of {num(data.total)}
          </span>
          <span className="spacer" />
          <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
            Previous
          </Button>
          <Button size="sm" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>
            Next
          </Button>
        </div>
      )}
    </>
  );
}
