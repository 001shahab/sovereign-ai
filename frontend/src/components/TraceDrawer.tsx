import { createContext, useContext, useState, type ReactNode } from "react";
import { post, useApi } from "../api";
import { ms, preciseMoney, num, time } from "../format";
import type { ChatMessage, TraceDetail } from "../types";
import { Badge, Button, Json, Loading, Modal, actionTone, statusTone } from "./ui";
import { Icon } from "./icons";

const TraceContext = createContext<(id: string) => void>(() => {});
export const useOpenTrace = () => useContext(TraceContext);

export function TraceProvider({ children }: { children: ReactNode }) {
  const [id, setId] = useState<string | null>(null);
  return (
    <TraceContext.Provider value={setId}>
      {children}
      {id && <TraceDrawer id={id} onClose={() => setId(null)} />}
    </TraceContext.Provider>
  );
}

const KIND_COLOR: Record<string, string> = {
  llm: "#90C4FF",
  tool: "#2D2330",
  policy: "#E8930C",
  route: "#878787",
  agent: "#2FB36B",
  retrieval: "#9B8AFB",
};

function text(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content))
    return content.map((p) => (typeof p === "object" && p && "text" in p ? String((p as { text: unknown }).text) : "")).join("\n");
  return content == null ? "" : JSON.stringify(content);
}

function TraceDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { data: t, loading, error, reload } = useApi<TraceDetail>(`/api/atlas/traces/${id}`);

  const rate = async (outcome: "positive" | "negative") => {
    await post(`/api/atlas/traces/${id}/feedback`, { outcome });
    reload();
  };

  const start = t?.spans.length ? Math.min(...t.spans.map((s) => new Date(s.start_time).getTime())) : 0;
  const end = t?.spans.length ? Math.max(...t.spans.map((s) => new Date(s.start_time).getTime() + s.duration_ms)) : 1;
  const total = Math.max(1, end - start, t?.latency_ms ?? 0);

  return (
    <Modal open side onClose={onClose} title={<span className="row">Trace <span className="mono muted">{id.slice(0, 12)}</span></span>}>
      {loading && <Loading />}
      {error && <div className="notice error">{error}</div>}
      {t && (
        <div className="stack">
          <div className="row wrap">
            <Badge tone={statusTone(t.status)}>{t.status}</Badge>
            <Badge tone={t.path === "managed" ? "ink" : "gray"}>{t.path === "managed" ? "managed" : "observe-only"}</Badge>
            {t.task && <Badge tone="blue">{t.task}</Badge>}
            <span className="muted small">{time(t.created_at)}</span>
          </div>

          <div className="grid g-4">
            <div className="card stat"><div className="label">Model</div><div className="value" style={{ fontSize: 17 }}>{t.model ?? "—"}</div></div>
            <div className="card stat"><div className="label">Latency</div><div className="value" style={{ fontSize: 22 }}>{ms(t.latency_ms)}</div>{t.ttft_ms ? <div className="sub">first token {ms(t.ttft_ms)}</div> : null}</div>
            <div className="card stat"><div className="label">Cost</div><div className="value" style={{ fontSize: 22 }}>{preciseMoney(t.cost_usd)}</div></div>
            <div className="card stat"><div className="label">Tokens</div><div className="value" style={{ fontSize: 22 }}>{num(t.total_tokens)}</div><div className="sub">{num(t.prompt_tokens)} in · {num(t.completion_tokens)} out</div></div>
          </div>

          <div className="card">
            <dl className="kv">
              <dt>User</dt><dd>{t.user_id ?? "—"}</dd>
              <dt>Team / project</dt><dd>{t.team ?? "—"} / {t.project ?? "—"}</dd>
              <dt>Agent</dt><dd>{t.agent ?? "—"}</dd>
              <dt>Session</dt><dd className="mono">{t.session_id ?? "—"}</dd>
              <dt>Requested</dt><dd>{t.requested_model ?? "—"}</dd>
              <dt>Route</dt><dd>{t.route_reason ?? "—"}</dd>
              <dt>Source</dt><dd>{t.source}</dd>
              {t.error && (<><dt>Error</dt><dd style={{ color: "var(--red)" }}>{t.error}</dd></>)}
            </dl>
          </div>

          {t.policy_actions?.length > 0 && (
            <>
              <div className="section-title">Policy decisions</div>
              <div className="card flush">
                <div className="list">
                  {t.policy_actions.map((a, i) => (
                    <div className="list-item" key={i}>
                      <Badge tone={actionTone(a.action)}>{a.action}</Badge>
                      <div className="grow">
                        <div className="title">{a.policy}</div>
                        <div className="meta">{a.reason}</div>
                      </div>
                      <Badge tone={a.mode === "enforce" ? "ink" : "gray"}>{a.mode}</Badge>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}

          {t.spans.length > 0 && (
            <>
              <div className="section-title">Timeline</div>
              <div className="card waterfall">
                {t.spans.map((s) => {
                  const offset = new Date(s.start_time).getTime() - start;
                  return (
                    <div className="wf-row" key={s.id}>
                      <div className="ellipsis" title={s.name}>
                        <span className="dot" style={{ background: KIND_COLOR[s.kind] ?? "#878787", marginRight: 6 }} />
                        {s.name}
                      </div>
                      <div className="wf-track">
                        <div className="wf-bar" style={{ left: `${(offset / total) * 100}%`, width: `${(s.duration_ms / total) * 100}%`, background: s.status === "error" ? "var(--red)" : KIND_COLOR[s.kind] ?? "#878787" }} />
                      </div>
                      <div className="muted" style={{ textAlign: "right" }}>{ms(s.duration_ms)}</div>
                    </div>
                  );
                })}
              </div>
            </>
          )}

          {(t.input?.length > 0 || t.output) && <div className="section-title">Conversation</div>}
          <div className="stack" style={{ gap: 10 }}>
            {(t.input ?? []).map((m: ChatMessage, i) => (
              <div className="msg" key={i}>
                <div className="role">{m.role}</div>
                {text(m.content)}
              </div>
            ))}
            {t.output && (
              <div className="msg assistant">
                <div className="role">assistant · {t.model}</div>
                {t.output}
              </div>
            )}
          </div>

          {t.tool_calls?.length > 0 && (
            <>
              <div className="section-title">Tool calls</div>
              <Json value={t.tool_calls} />
            </>
          )}

          <div className="section-title">Outcome</div>
          <div className="row">
            <Button variant={t.outcome === "positive" ? "primary" : "secondary"} size="sm" onClick={() => rate("positive")}>
              <Icon name="thumbsUp" size={15} /> Good
            </Button>
            <Button variant={t.outcome === "negative" ? "primary" : "secondary"} size="sm" onClick={() => rate("negative")}>
              <Icon name="thumbsDown" size={15} /> Bad
            </Button>
            <span className="muted small">Feedback feeds model satisfaction scores.</span>
          </div>
        </div>
      )}
    </Modal>
  );
}
