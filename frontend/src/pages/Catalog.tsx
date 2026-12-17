import { useState } from "react";
import { del, post, put, useApi } from "../api";
import { Badge, Button, Card, ErrorNote, Field, Loading, Modal, PageHead, Toggle } from "../components/ui";
import { list, num, pct } from "../format";
import type { ModelEndpoint } from "../types";

const blank: Omit<ModelEndpoint, "id" | "available"> = {
  name: "",
  litellm_model: "",
  provider: "openai",
  api_base: null,
  api_key_env: null,
  is_private: false,
  region: null,
  input_cost_per_mtok: 0,
  output_cost_per_mtok: 0,
  quality: 0.5,
  context_window: 8192,
  tags: [],
  enabled: true,
};

export default function Catalog() {
  const { data, error, loading, reload } = useApi<{ models: ModelEndpoint[]; health: Record<string, boolean> }>("/api/foundry/models", 30000);
  const [editing, setEditing] = useState<Partial<ModelEndpoint> | null>(null);
  const [discovering, setDiscovering] = useState(false);

  const discover = async () => {
    setDiscovering(true);
    try {
      await post("/api/foundry/models/discover");
      reload();
    } finally {
      setDiscovering(false);
    }
  };

  const toggle = async (m: ModelEndpoint) => {
    await put(`/api/foundry/models/${m.id}`, { ...m, enabled: !m.enabled });
    reload();
  };

  const available = data?.models.filter((m) => m.available).length ?? 0;

  return (
    <>
      <PageHead
        title="Model catalog"
        subtitle="Every model the gateway can route to — cloud, on-premise (Ollama, vLLM) or built-in."
        actions={
          <>
            <Button onClick={discover} disabled={discovering}>{discovering ? "Scanning…" : "Discover local models"}</Button>
            <Button variant="primary" onClick={() => setEditing({ ...blank })}>Add model</Button>
          </>
        }
      />
      <ErrorNote error={error} />
      {data && (
        <div className="row wrap" style={{ marginBottom: 16 }}>
          <Badge tone="green">{available} available</Badge>
          {Object.entries(data.health).map(([provider, ok]) => (
            <Badge key={provider} tone={ok ? "green" : "gray"}>{provider} {ok ? "online" : "offline"}</Badge>
          ))}
        </div>
      )}
      <Card flush>
        {loading && !data ? (
          <Loading />
        ) : (
          <div className="list">
            {data?.models.map((m) => (
              <div className="list-item click" key={m.id} onClick={() => setEditing(m)} style={{ opacity: m.enabled ? 1 : 0.5 }}>
                <span className={`dot ${m.available ? "green" : ""}`} title={m.available ? "available" : "unavailable"} />
                <div className="grow">
                  <div className="title">{m.name}</div>
                  <div className="meta">
                    {m.litellm_model}
                    {!m.available && m.enabled && m.api_key_env && ` · set ${m.api_key_env} to enable`}
                  </div>
                </div>
                {m.is_private && <Badge tone="ink">private</Badge>}
                {m.region && <Badge tone={m.region === "eu" ? "blue" : "gray"}>{m.region}</Badge>}
                <div className="num hide-sm">
                  ${m.input_cost_per_mtok} / ${m.output_cost_per_mtok}
                  <div className="meta">per 1M in / out</div>
                </div>
                <div className="num hide-sm">
                  {pct(m.quality)}
                  <div className="meta">quality · {num(m.context_window)} ctx</div>
                </div>
                <Toggle checked={m.enabled} onChange={() => toggle(m)} label="Enabled" />
              </div>
            ))}
          </div>
        )}
      </Card>
      {editing && <ModelEditor model={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
    </>
  );
}

function ModelEditor({ model, onClose, onSaved }: { model: Partial<ModelEndpoint>; onClose: () => void; onSaved: () => void }) {
  const [m, setM] = useState<Partial<ModelEndpoint>>(model);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<ModelEndpoint>) => setM({ ...m, ...patch });

  const save = async () => {
    try {
      const body = { ...m, api_base: m.api_base || null, api_key_env: m.api_key_env || null, region: m.region || null };
      if (m.id) await put(`/api/foundry/models/${m.id}`, body);
      else await post("/api/foundry/models", body);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const remove = async () => {
    if (m.id && confirm(`Remove ${m.name} from the catalog?`)) {
      await del(`/api/foundry/models/${m.id}`);
      onSaved();
    }
  };

  return (
    <Modal
      open
      title={m.id ? m.name : "Add model"}
      onClose={onClose}
      footer={
        <>
          {m.id && <Button variant="danger" onClick={remove}>Remove</Button>}
          <span className="spacer" />
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={!m.name || !m.litellm_model}>Save</Button>
        </>
      }
    >
      <div className="form">
        <ErrorNote error={error} />
        <div className="grid g-2">
          <Field label="Name" hint="What clients send as `model`"><input className="input" value={m.name ?? ""} onChange={(e) => set({ name: e.target.value })} /></Field>
          <Field label="LiteLLM model" hint="e.g. openai/gpt-4o, ollama_chat/llama3.1"><input className="input" value={m.litellm_model ?? ""} onChange={(e) => set({ litellm_model: e.target.value })} /></Field>
        </div>
        <div className="grid g-3">
          <Field label="Provider"><input className="input" value={m.provider ?? ""} onChange={(e) => set({ provider: e.target.value })} /></Field>
          <Field label="API key env var"><input className="input" placeholder="OPENAI_API_KEY" value={m.api_key_env ?? ""} onChange={(e) => set({ api_key_env: e.target.value })} /></Field>
          <Field label="Region"><input className="input" placeholder="eu / us / on-prem" value={m.region ?? ""} onChange={(e) => set({ region: e.target.value })} /></Field>
        </div>
        <Field label="API base URL" hint="For Ollama, vLLM or any OpenAI-compatible server"><input className="input" value={m.api_base ?? ""} onChange={(e) => set({ api_base: e.target.value })} /></Field>
        <div className="grid g-3">
          <Field label="$ / 1M input"><input className="input" type="number" step="0.01" value={m.input_cost_per_mtok ?? 0} onChange={(e) => set({ input_cost_per_mtok: Number(e.target.value) })} /></Field>
          <Field label="$ / 1M output"><input className="input" type="number" step="0.01" value={m.output_cost_per_mtok ?? 0} onChange={(e) => set({ output_cost_per_mtok: Number(e.target.value) })} /></Field>
          <Field label="Context window"><input className="input" type="number" value={m.context_window ?? 8192} onChange={(e) => set({ context_window: Number(e.target.value) })} /></Field>
        </div>
        <Field label={`Quality · ${pct(m.quality ?? 0.5)}`} hint="Used by best-quality and balanced routing. Evaluations can update it.">
          <input type="range" min={0} max={1} step={0.01} value={m.quality ?? 0.5} onChange={(e) => set({ quality: Number(e.target.value) })} />
        </Field>
        <Field label="Tags"><input className="input" placeholder="fast, code, long-context" value={(m.tags ?? []).join(", ")} onChange={(e) => set({ tags: list(e.target.value) })} /></Field>
        <div className="row">
          <Toggle checked={!!m.is_private} onChange={(v) => set({ is_private: v })} />
          <span className="small">Private — data never leaves your infrastructure</span>
        </div>
      </div>
    </Modal>
  );
}
