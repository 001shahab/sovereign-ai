import { useState } from "react";
import { useApi } from "../api";
import { useOpenTrace } from "../components/TraceDrawer";
import { Badge, Card, Empty, ErrorNote, Loading, Modal, PageHead, Segmented, statusTone } from "../components/ui";
import { ago, money, ms, num, short, time } from "../format";
import type { SessionRow, TraceRow } from "../types";

type Mode = "active" | "24h" | "7d";

export default function Sessions() {
  const [mode, setMode] = useState<Mode>("active");
  const path = mode === "active" ? "/api/atlas/sessions?active_only=true" : `/api/atlas/sessions?range=${mode}`;
  const { data, error, loading } = useApi<SessionRow[]>(path, 10000);
  const [selected, setSelected] = useState<string | null>(null);

  return (
    <>
      <PageHead
        title="Sessions"
        subtitle="Conversations and agent runs, grouped by session."
        actions={
          <Segmented<Mode>
            options={[
              { value: "active", label: "Active now" },
              { value: "24h", label: "24H" },
              { value: "7d", label: "7D" },
            ]}
            value={mode}
            onChange={setMode}
          />
        }
      />
      <ErrorNote error={error} />
      <Card flush>
        {loading && !data ? (
          <Loading />
        ) : !data?.length ? (
          <Empty title={mode === "active" ? "No active sessions" : "No sessions"} hint="Send X-Sovereign-Session with your requests to group them." />
        ) : (
          <div className="list">
            {data.map((s) => (
              <div className="list-item click" key={s.session_id} onClick={() => setSelected(s.session_id)}>
                <span className={`dot ${s.active ? "green pulse" : ""}`} />
                <div className="grow">
                  <div className="title">
                    {s.user_id ?? "anonymous"}
                    {s.agent && <span className="muted"> · {s.agent}</span>}
                  </div>
                  <div className="meta">
                    {s.team ?? "—"} / {s.project ?? "—"} · <span className="mono">{short(s.session_id, 16)}</span> · {ago(s.last_seen)}
                  </div>
                </div>
                {s.blocked > 0 && <Badge tone="amber">{s.blocked} blocked</Badge>}
                {s.errors > 0 && <Badge tone="red">{s.errors} errors</Badge>}
                <div className="num">
                  {s.requests} req
                  <div className="meta">{money(s.cost_usd)}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
      {selected && <SessionDetail id={selected} onClose={() => setSelected(null)} />}
    </>
  );
}

function SessionDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const { data, loading } = useApi<{ requests: number; cost_usd: number; tokens: number; traces: TraceRow[] }>(
    `/api/atlas/sessions/${encodeURIComponent(id)}`,
    10000,
  );
  const openTrace = useOpenTrace();
  return (
    <Modal open side onClose={onClose} title={<span>Session <span className="mono muted">{short(id, 16)}</span></span>}>
      {loading && !data && <Loading />}
      {data && (
        <div className="stack">
          <div className="grid g-3">
            <div className="card stat"><div className="label">Requests</div><div className="value">{data.requests}</div></div>
            <div className="card stat"><div className="label">Cost</div><div className="value">{money(data.cost_usd)}</div></div>
            <div className="card stat"><div className="label">Tokens</div><div className="value">{num(data.tokens)}</div></div>
          </div>
          <Card flush title="Timeline">
            <div className="list" style={{ marginTop: 8 }}>
              {data.traces.map((t) => (
                <div className="list-item click" key={t.id} onClick={() => openTrace(t.id)}>
                  <Badge tone={statusTone(t.status)}>{t.status}</Badge>
                  <div className="grow">
                    <div className="title">{t.model ?? "—"}</div>
                    <div className="meta">
                      {time(t.created_at)} · {t.task ?? "—"}
                      {t.tool_count > 0 && ` · ${t.tool_count} tool calls`}
                    </div>
                  </div>
                  <div className="num">
                    {ms(t.latency_ms)}
                    <div className="meta">{money(t.cost_usd)}</div>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}
    </Modal>
  );
}
