import { useState } from "react";
import { del, post, put, useApi } from "../api";
import { Badge, Button, Card, Chips, Empty, ErrorNote, Field, Loading, Modal, PageHead, Toggle } from "../components/ui";
import { list } from "../format";
import type { ModelEndpoint, RoutingRule } from "../types";

interface RoutesResponse {
  rules: RoutingRule[];
  strategies: string[];
  tasks: string[];
}

const STRATEGY_LABEL: Record<string, string> = {
  balanced: "Balanced",
  cheapest: "Cheapest",
  fastest: "Fastest",
  best_quality: "Best quality",
  fixed: "Fixed model",
};

function describeMatch(rule: RoutingRule): string {
  const m = rule.match;
  const parts: string[] = [];
  if (m.tasks?.length) parts.push(`task is ${m.tasks.join(" / ")}`);
  if (m.teams?.length) parts.push(`team is ${m.teams.join(" / ")}`);
  if (m.projects?.length) parts.push(`project is ${m.projects.join(" / ")}`);
  if (m.agents?.length) parts.push(`agent is ${m.agents.join(" / ")}`);
  if (m.min_tokens) parts.push(`≥ ${m.min_tokens} tokens`);
  if (m.max_tokens) parts.push(`≤ ${m.max_tokens} tokens`);
  if (m.keywords?.length) parts.push(`mentions ${m.keywords.join(", ")}`);
  return parts.length ? `When ${parts.join(" and ")}` : "All auto-routed requests";
}

const blank: RoutingRule = { name: "", description: "", priority: 100, enabled: true, match: {}, strategy: "balanced", params: {} };

export default function Routing() {
  const { data, error, loading, reload } = useApi<RoutesResponse>("/api/foundry/routes");
  const { data: models } = useApi<{ models: ModelEndpoint[] }>("/api/foundry/models");
  const [editing, setEditing] = useState<RoutingRule | null>(null);

  const toggle = async (rule: RoutingRule) => {
    await put(`/api/foundry/routes/${rule.id}`, { ...rule, enabled: !rule.enabled });
    reload();
  };

  return (
    <>
      <PageHead
        title="Routing"
        subtitle={`Requests with model "auto" are routed by the first matching rule. Explicit model names are honoured.`}
        actions={<Button variant="primary" onClick={() => setEditing({ ...blank })}>New rule</Button>}
      />
      <ErrorNote error={error} />
      <div className="grid g-main">
        <Card flush title="Rules" sub="Evaluated top to bottom">
          {loading && !data ? (
            <Loading />
          ) : !data?.rules.length ? (
            <Empty title="No routing rules" hint="Everything uses the balanced default." />
          ) : (
            <div className="list" style={{ marginTop: 8 }}>
              {data.rules.map((r) => (
                <div className="list-item click" key={r.id} onClick={() => setEditing(r)} style={{ opacity: r.enabled ? 1 : 0.5 }}>
                  <span className="badge" style={{ minWidth: 36, justifyContent: "center" }}>{r.priority}</span>
                  <div className="grow">
                    <div className="title">{r.name}</div>
                    <div className="meta">{describeMatch(r)}</div>
                  </div>
                  <Badge tone="blue">{STRATEGY_LABEL[r.strategy] ?? r.strategy}{r.params.target ? ` · ${r.params.target}` : ""}</Badge>
                  {r.params.private_only && <Badge tone="ink">private</Badge>}
                  <Toggle checked={r.enabled} onChange={() => toggle(r)} label="Enabled" />
                </div>
              ))}
            </div>
          )}
        </Card>
        <Simulator tasks={data?.tasks ?? []} />
      </div>
      {editing && data && (
        <RuleEditor
          rule={editing}
          tasks={data.tasks}
          strategies={data.strategies}
          models={models?.models ?? []}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      )}
    </>
  );
}

function Simulator({ tasks }: { tasks: string[] }) {
  const [prompt, setPrompt] = useState("Refactor this Python function to use async/await.");
  const [task, setTask] = useState("");
  const [team, setTeam] = useState("");
  const [project, setProject] = useState("");
  const [result, setResult] = useState<Record<string, unknown> | null>(null);

  const run = async () => setResult(await post("/api/foundry/routes/simulate", { prompt, task: task || null, team: team || null, project: project || null }));

  return (
    <Card title="Route simulator" sub="Where would this request go?">
      <div className="form">
        <textarea className="textarea" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        <div className="grid g-3">
          <select className="select" value={task} onChange={(e) => setTask(e.target.value)}>
            <option value="">Auto-detect task</option>
            {tasks.map((t) => <option key={t}>{t}</option>)}
          </select>
          <input className="input" placeholder="Team" value={team} onChange={(e) => setTeam(e.target.value)} />
          <input className="input" placeholder="Project" value={project} onChange={(e) => setProject(e.target.value)} />
        </div>
        <Button variant="primary" onClick={run}>Simulate</Button>
        {result && (
          result.ok ? (
            <div className="notice">
              <div style={{ fontSize: 18, fontWeight: 650 }}>{String(result.model)}</div>
              <div className="small" style={{ marginTop: 4 }}>{String(result.reason)}</div>
              {Array.isArray(result.candidates) && result.candidates.length > 1 && (
                <div className="small muted" style={{ marginTop: 6 }}>Ranking: {(result.candidates as string[]).join(" → ")}</div>
              )}
            </div>
          ) : (
            <div className="notice warn">{String(result.error)}</div>
          )
        )}
      </div>
    </Card>
  );
}

function RuleEditor({
  rule,
  tasks,
  strategies,
  models,
  onClose,
  onSaved,
}: {
  rule: RoutingRule;
  tasks: string[];
  strategies: string[];
  models: ModelEndpoint[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [r, setR] = useState<RoutingRule>(rule);
  const [error, setError] = useState<string | null>(null);
  const setMatch = (patch: Partial<RoutingRule["match"]>) => setR({ ...r, match: { ...r.match, ...patch } });
  const setParams = (patch: Partial<RoutingRule["params"]>) => setR({ ...r, params: { ...r.params, ...patch } });

  const save = async () => {
    try {
      if (r.id) await put(`/api/foundry/routes/${r.id}`, r);
      else await post("/api/foundry/routes", r);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const remove = async () => {
    if (r.id && confirm(`Delete rule "${r.name}"?`)) {
      await del(`/api/foundry/routes/${r.id}`);
      onSaved();
    }
  };

  return (
    <Modal
      open
      title={r.id ? "Edit rule" : "New routing rule"}
      onClose={onClose}
      footer={
        <>
          {r.id && <Button variant="danger" onClick={remove}>Delete</Button>}
          <span className="spacer" />
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={!r.name}>Save</Button>
        </>
      }
    >
      <div className="form">
        <ErrorNote error={error} />
        <div className="grid g-2">
          <Field label="Name"><input className="input" value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} /></Field>
          <Field label="Priority" hint="Lower runs first"><input className="input" type="number" value={r.priority} onChange={(e) => setR({ ...r, priority: Number(e.target.value) })} /></Field>
        </div>
        <Field label="Description"><input className="input" value={r.description ?? ""} onChange={(e) => setR({ ...r, description: e.target.value })} /></Field>

        <div className="section-title" style={{ margin: "6px 0 0" }}>When</div>
        <Field label="Tasks" hint="Empty = any task">
          <Chips options={tasks} value={r.match.tasks ?? []} onChange={(v) => setMatch({ tasks: v })} />
        </Field>
        <div className="grid g-2">
          <Field label="Teams"><input className="input" placeholder="comma separated" value={(r.match.teams ?? []).join(", ")} onChange={(e) => setMatch({ teams: list(e.target.value) })} /></Field>
          <Field label="Projects"><input className="input" placeholder="comma separated" value={(r.match.projects ?? []).join(", ")} onChange={(e) => setMatch({ projects: list(e.target.value) })} /></Field>
        </div>
        <div className="grid g-3">
          <Field label="Min tokens"><input className="input" type="number" value={r.match.min_tokens ?? ""} onChange={(e) => setMatch({ min_tokens: e.target.value ? Number(e.target.value) : undefined })} /></Field>
          <Field label="Max tokens"><input className="input" type="number" value={r.match.max_tokens ?? ""} onChange={(e) => setMatch({ max_tokens: e.target.value ? Number(e.target.value) : undefined })} /></Field>
          <Field label="Keywords"><input className="input" value={(r.match.keywords ?? []).join(", ")} onChange={(e) => setMatch({ keywords: list(e.target.value) })} /></Field>
        </div>

        <div className="section-title" style={{ margin: "6px 0 0" }}>Then</div>
        <Field label="Strategy">
          <Chips options={strategies} value={[r.strategy]} onChange={(v) => setR({ ...r, strategy: v[v.length - 1] ?? r.strategy })} />
        </Field>
        {r.strategy === "fixed" ? (
          <Field label="Target model">
            <select className="select" value={r.params.target ?? ""} onChange={(e) => setParams({ target: e.target.value })}>
              <option value="">Choose…</option>
              {models.map((m) => <option key={m.name} value={m.name}>{m.name}{m.available ? "" : " (unavailable)"}</option>)}
            </select>
          </Field>
        ) : (
          <Field label="Candidate models" hint="Empty = all available models">
            <Chips options={models.map((m) => m.name)} value={r.params.candidates ?? []} onChange={(v) => setParams({ candidates: v })} />
          </Field>
        )}
        <div className="grid g-2">
          <Field label="Minimum quality (0–1)">
            <input className="input" type="number" step="0.05" min={0} max={1} value={r.params.min_quality ?? ""} onChange={(e) => setParams({ min_quality: e.target.value ? Number(e.target.value) : undefined })} />
          </Field>
          <Field label="Private models only">
            <Toggle checked={!!r.params.private_only} onChange={(v) => setParams({ private_only: v })} />
          </Field>
        </div>
      </div>
    </Modal>
  );
}
