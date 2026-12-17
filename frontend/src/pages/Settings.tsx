import { useState } from "react";
import { del, post, useApi } from "../api";
import { Badge, Button, Card, ErrorNote, Field, Json, Modal, PageHead } from "../components/ui";
import { ago } from "../format";

interface Config {
  data_region: string;
  capture_content: boolean;
  redact_pii_in_traces: boolean;
  retention_days: number;
  require_api_key: boolean;
  admin_auth: boolean;
  otlp_export: boolean;
  litellm_callbacks: string[];
  bind_host: string;
  database: string;
  ollama_base_url: string;
  vllm_base_url: string | null;
}

interface Key {
  id: number;
  name: string;
  prefix: string;
  user_id: string | null;
  team: string | null;
  project: string | null;
  enabled: boolean;
  created_at: string;
  last_used_at: string | null;
}

interface Connector {
  name: string;
  description: string;
  endpoint: string;
  example: Record<string, unknown>;
}

const yes = (v: boolean, good = true) => <Badge tone={v === good ? "green" : "amber"}>{v ? "on" : "off"}</Badge>;

export default function Settings() {
  const { data: config } = useApi<Config>("/api/config");
  const { data: keys, reload: reloadKeys } = useApi<Key[]>("/api/control/keys");
  const { data: connectors } = useApi<Connector[]>("/v1/observe/connectors");
  const [newKey, setNewKey] = useState(false);
  const [demoMessage, setDemoMessage] = useState<string | null>(null);
  const origin = window.location.origin;

  return (
    <>
      <PageHead title="Settings" subtitle="Privacy, access, connectors and data." />
      <div className="stack">
        <div className="grid g-2">
          <Card title="Privacy & data residency" sub="Configured with environment variables (.env)">
            {config && (
              <dl className="kv">
                <dt>Data region</dt><dd><Badge tone="blue">{config.data_region}</Badge></dd>
                <dt>Database</dt><dd>{config.database}</dd>
                <dt>Capture prompts & responses</dt><dd>{yes(config.capture_content)}</dd>
                <dt>Redact PII in stored traces</dt><dd>{yes(config.redact_pii_in_traces)}</dd>
                <dt>Trace retention</dt><dd>{config.retention_days > 0 ? `${config.retention_days} days` : "forever"}</dd>
                <dt>Bind address</dt><dd className="mono">{config.bind_host}</dd>
                <dt>Admin authentication</dt><dd>{yes(config.admin_auth)}</dd>
                <dt>Gateway requires API key</dt><dd>{yes(config.require_api_key)}</dd>
                <dt>OTLP export</dt><dd>{yes(config.otlp_export, config.otlp_export)}</dd>
                <dt>Ollama</dt><dd className="mono">{config.ollama_base_url}</dd>
              </dl>
            )}
          </Card>

          <Card title="Use the gateway" sub="Any OpenAI-compatible SDK works — just change the base URL">
            <Json
              value={`from openai import OpenAI

client = OpenAI(base_url="${origin}/v1", api_key="sk-sov-...")
reply = client.chat.completions.create(
    model="auto",  # or any catalog model
    messages=[{"role": "user", "content": "Hello"}],
    extra_headers={"X-Sovereign-Team": "research",
                   "X-Sovereign-Project": "analytics"},
)`}
            />
          </Card>
        </div>

        <Card
          flush
          title="API keys"
          sub="Virtual keys bind gateway traffic to a user, team and project"
          action={<Button variant="primary" size="sm" onClick={() => setNewKey(true)}>Create key</Button>}
        >
          <div className="list" style={{ marginTop: 8 }}>
            {!keys?.length && <div className="empty small">No keys yet.</div>}
            {keys?.map((k) => (
              <div className="list-item" key={k.id} style={{ opacity: k.enabled ? 1 : 0.5 }}>
                <span className={`dot ${k.enabled ? "green" : ""}`} />
                <div className="grow">
                  <div className="title">{k.name} <span className="mono muted">{k.prefix}…</span></div>
                  <div className="meta">{[k.user_id, k.team, k.project].filter(Boolean).join(" · ") || "no identity bound"} · last used {ago(k.last_used_at)}</div>
                </div>
                {k.enabled ? (
                  <Button variant="danger" size="sm" onClick={async () => { if (confirm(`Revoke ${k.name}?`)) { await del(`/api/control/keys/${k.id}`); reloadKeys(); } }}>Revoke</Button>
                ) : (
                  <Badge>revoked</Badge>
                )}
              </div>
            ))}
          </div>
        </Card>

        <Card title="Connectors · observe-only path" sub="Report AI activity that does not go through the gateway. Nothing is blocked; policies run in shadow mode.">
          <div className="stack">
            {connectors?.map((c) => (
              <div key={c.name}>
                <div className="row" style={{ marginBottom: 8 }}>
                  <Badge tone="ink">{c.name}</Badge>
                  <span className="small muted">{c.description}</span>
                </div>
                <Json value={`curl -X POST ${origin}${c.endpoint} \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(c.example)}'`} />
              </div>
            ))}
          </div>
        </Card>

        <Card title="Demo data" sub="Sample traffic seeded on first run so dashboards are not empty">
          <div className="row wrap">
            <Button variant="danger" onClick={async () => { const r = await del<Record<string, number>>("/api/admin/demo-data"); setDemoMessage(`Removed ${r.traces} demo traces.`); }}>Remove demo data</Button>
            <Button onClick={async () => { const r = await post<{ traces: number }>("/api/admin/demo-data"); setDemoMessage(`Added ${r.traces} demo traces.`); }}>Re-seed demo data</Button>
            {demoMessage && <span className="small muted">{demoMessage}</span>}
          </div>
        </Card>
      </div>
      {newKey && <KeyModal onClose={() => { setNewKey(false); reloadKeys(); }} />}
    </>
  );
}

function KeyModal({ onClose }: { onClose: () => void }) {
  const [form, setForm] = useState({ name: "", user_id: "", team: "", project: "" });
  const [created, setCreated] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const create = async () => {
    try {
      const res = await post<{ key: string }>("/api/control/keys", {
        name: form.name,
        user_id: form.user_id || null,
        team: form.team || null,
        project: form.project || null,
      });
      setCreated(res.key);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal
      open
      title={created ? "Key created" : "Create API key"}
      onClose={onClose}
      footer={created ? <Button variant="primary" onClick={onClose}>Done</Button> : <><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!form.name} onClick={create}>Create</Button></>}
    >
      {created ? (
        <div className="stack">
          <div className="notice warn">Copy this key now — it will not be shown again.</div>
          <Json value={created} />
          <Button onClick={() => navigator.clipboard.writeText(created)}>Copy</Button>
        </div>
      ) : (
        <div className="form">
          <ErrorNote error={error} />
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <div className="grid g-3">
            <Field label="User"><input className="input" value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value })} /></Field>
            <Field label="Team"><input className="input" value={form.team} onChange={(e) => setForm({ ...form, team: e.target.value })} /></Field>
            <Field label="Project"><input className="input" value={form.project} onChange={(e) => setForm({ ...form, project: e.target.value })} /></Field>
          </div>
        </div>
      )}
    </Modal>
  );
}
