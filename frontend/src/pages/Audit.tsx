import { useState } from "react";
import { useApi } from "../api";
import { useOpenTrace } from "../components/TraceDrawer";
import { Badge, Button, Card, Empty, ErrorNote, Loading, PageHead, Segmented, actionTone } from "../components/ui";
import { num, time } from "../format";
import type { AuditEntry } from "../types";

const PAGE = 100;

export default function Audit() {
  const [eventType, setEventType] = useState("");
  const [mode, setMode] = useState("");
  const [offset, setOffset] = useState(0);
  const openTrace = useOpenTrace();

  const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
  if (eventType) params.set("event_type", eventType);
  if (mode) params.set("mode", mode);
  const { data, error, loading } = useApi<{ total: number; items: AuditEntry[] }>(`/api/control/audit?${params}`, 15000);

  const describe = (a: AuditEntry) => {
    if (a.event_type === "config") {
      const d = a.details as { entity?: string; id?: unknown };
      return `${a.actor ?? "admin"} ${a.action} ${d.entity ?? ""}${d.id !== undefined && d.id !== null ? ` #${d.id}` : ""}`;
    }
    return `${a.policy_name ?? "Policy engine"} — ${(a.details?.reason as string) ?? a.action}`;
  };

  return (
    <>
      <PageHead title="Audit log" subtitle="Append-only record of every policy intervention and every configuration change." />
      <div className="row wrap" style={{ marginBottom: 16 }}>
        <Segmented
          options={[{ value: "", label: "All events" }, { value: "intervention", label: "Interventions" }, { value: "config", label: "Configuration" }]}
          value={eventType}
          onChange={(v) => { setEventType(v); setOffset(0); }}
        />
        <Segmented
          options={[{ value: "", label: "Any mode" }, { value: "enforce", label: "Enforced" }, { value: "monitor", label: "Monitored" }, { value: "observe", label: "Observed" }]}
          value={mode}
          onChange={(v) => { setMode(v); setOffset(0); }}
        />
      </div>
      <ErrorNote error={error} />
      <Card flush>
        {loading && !data ? (
          <Loading />
        ) : !data?.items.length ? (
          <Empty title="Nothing recorded yet" />
        ) : (
          <div className="list">
            {data.items.map((a) => (
              <div className={`list-item ${a.trace_id ? "click" : ""}`} key={a.id} onClick={() => a.trace_id && openTrace(a.trace_id)}>
                <Badge tone={a.event_type === "config" ? "gray" : actionTone(a.action)}>{a.action}</Badge>
                <div className="grow">
                  <div className="title">{describe(a)}</div>
                  <div className="meta">
                    {time(a.created_at)}
                    {a.subject?.user && ` · ${a.subject.user}`}
                    {a.subject?.team && ` · ${a.subject.team}`}
                    {a.subject?.project && ` / ${a.subject.project}`}
                    {typeof a.details?.model === "string" && ` · ${a.details.model}`}
                  </div>
                </div>
                {a.mode && <Badge tone={a.mode === "enforce" ? "ink" : a.mode === "observe" ? "blue" : "gray"}>{a.mode}</Badge>}
              </div>
            ))}
          </div>
        )}
      </Card>
      {data && data.total > PAGE && (
        <div className="row mt">
          <span className="muted small">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {num(data.total)}</span>
          <span className="spacer" />
          <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
          <Button size="sm" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      )}
    </>
  );
}
