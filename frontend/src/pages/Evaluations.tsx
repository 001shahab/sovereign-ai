import { Fragment, useState } from "react";
import { del, post, useApi } from "../api";
import { BarList } from "../components/charts";
import { Badge, Button, Card, Chips, Empty, ErrorNote, Field, Loading, Modal, PageHead, Segmented } from "../components/ui";
import { ago, ms, pct, preciseMoney } from "../format";
import type { Dataset, EvalRun, ModelEndpoint } from "../types";

interface RunDetail extends EvalRun {
  results: { item_id: number; model: string; output: string | null; scores: Record<string, number>; latency_ms: number; cost_usd: number; error: string | null }[];
}

export default function Evaluations() {
  const { data: datasets, reload: reloadDatasets } = useApi<Dataset[]>("/api/foundry/datasets");
  const { data: runs, error, loading, reload: reloadRuns } = useApi<EvalRun[]>("/api/foundry/evals", 4000);
  const [newRun, setNewRun] = useState(false);
  const [newDataset, setNewDataset] = useState(false);
  const [openRun, setOpenRun] = useState<number | null>(null);

  return (
    <>
      <PageHead
        title="Evaluations"
        subtitle="Replay datasets or captured traffic against candidate models, score them, and feed results into routing."
        actions={
          <>
            <Button onClick={() => setNewDataset(true)}>New dataset</Button>
            <Button variant="primary" onClick={() => setNewRun(true)} disabled={!datasets?.length}>Run evaluation</Button>
          </>
        }
      />
      <ErrorNote error={error} />
      <div className="grid g-main">
        <Card flush title="Runs">
          {loading && !runs ? (
            <Loading />
          ) : !runs?.length ? (
            <Empty title="No evaluations yet" hint="Create a dataset, then compare models on it." />
          ) : (
            <div className="list" style={{ marginTop: 8 }}>
              {runs.map((r) => (
                <div className="list-item click" key={r.id} onClick={() => setOpenRun(r.id)}>
                  <Badge tone={r.status === "done" ? "green" : r.status === "failed" ? "red" : "blue"}>{r.status}</Badge>
                  <div className="grow">
                    <div className="title">{r.name}</div>
                    <div className="meta">{r.models.join(", ")} · {ago(r.created_at)}</div>
                    {r.status === "running" && <div className="progress" style={{ marginTop: 6 }}><div style={{ width: `${r.progress * 100}%` }} /></div>}
                  </div>
                  {r.status === "done" && (
                    <div className="num">
                      {bestOf(r)}
                      <div className="meta">top model</div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </Card>
        <Card flush title="Datasets">
          {!datasets?.length ? (
            <Empty title="No datasets" />
          ) : (
            <div className="list" style={{ marginTop: 8 }}>
              {datasets.map((d) => (
                <div className="list-item" key={d.id}>
                  <div className="grow">
                    <div className="title">{d.name}</div>
                    <div className="meta">{d.items} items · {d.description ?? ""}</div>
                  </div>
                  <Button variant="ghost" size="sm" onClick={async () => { if (confirm(`Delete ${d.name}?`)) { await del(`/api/foundry/datasets/${d.id}`); reloadDatasets(); } }}>Delete</Button>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
      {newDataset && <DatasetEditor onClose={() => setNewDataset(false)} onSaved={() => { setNewDataset(false); reloadDatasets(); }} />}
      {newRun && datasets && <RunEditor datasets={datasets} onClose={() => setNewRun(false)} onSaved={() => { setNewRun(false); reloadRuns(); }} />}
      {openRun && <RunView id={openRun} onClose={() => setOpenRun(null)} />}
    </>
  );
}

function bestOf(run: EvalRun): string {
  const entries = Object.entries(run.summary ?? {}).filter(([, s]) => s.overall !== null);
  if (!entries.length) return "—";
  const [model, s] = entries.sort((a, b) => (b[1].overall ?? 0) - (a[1].overall ?? 0))[0];
  return `${model} · ${pct(s.overall)}`;
}

function DatasetEditor({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [mode, setMode] = useState<"manual" | "traces">("manual");
  const [name, setName] = useState("");
  const [jsonl, setJsonl] = useState('{"input": "What is the capital of Estonia?", "expected": "Tallinn"}\n{"input": "2 + 2 = ?", "expected": "4"}');
  const [project, setProject] = useState("");
  const [limit, setLimit] = useState(25);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    try {
      if (mode === "manual") await post("/api/foundry/datasets", { name, jsonl });
      else await post("/api/foundry/datasets/from-traces", { name, project: project || null, limit });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal open title="New dataset" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!name} onClick={save}>Create</Button></>}>
      <div className="form">
        <ErrorNote error={error} />
        <Segmented options={[{ value: "manual", label: "Write / paste JSONL" }, { value: "traces", label: "Sample production traces" }]} value={mode} onChange={setMode} />
        <Field label="Name"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {mode === "manual" ? (
          <Field label="Items (JSONL)" hint='One object per line: {"input": "...", "expected": "..."}'>
            <textarea className="textarea code" style={{ minHeight: 160 }} value={jsonl} onChange={(e) => setJsonl(e.target.value)} />
          </Field>
        ) : (
          <div className="grid g-2">
            <Field label="Project (optional)"><input className="input" value={project} onChange={(e) => setProject(e.target.value)} /></Field>
            <Field label="Max traces"><input className="input" type="number" value={limit} onChange={(e) => setLimit(Number(e.target.value))} /></Field>
          </div>
        )}
        {mode === "traces" && <div className="notice small">Recent successful requests become items; their original response is used as the reference answer.</div>}
      </div>
    </Modal>
  );
}

function RunEditor({ datasets, onClose, onSaved }: { datasets: Dataset[]; onClose: () => void; onSaved: () => void }) {
  const { data: models } = useApi<{ models: ModelEndpoint[] }>("/api/foundry/models");
  const { data: scorers } = useApi<{ name: string; description: string }[]>("/api/foundry/scorers");
  const available = models?.models.filter((m) => m.available).map((m) => m.name) ?? [];
  const [name, setName] = useState(`Eval ${new Date().toLocaleDateString()}`);
  const [datasetId, setDatasetId] = useState(datasets[0]?.id);
  const [chosen, setChosen] = useState<string[]>([]);
  const [chosenScorers, setChosenScorers] = useState<string[]>(["similarity", "contains"]);
  const [judge, setJudge] = useState("");
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    try {
      await post("/api/foundry/evals", { name, dataset_id: datasetId, models: chosen, scorers: chosenScorers, judge_model: judge || null });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal open title="Run evaluation" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!chosen.length} onClick={save}>Start</Button></>}>
      <div className="form">
        <ErrorNote error={error} />
        <div className="grid g-2">
          <Field label="Name"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Dataset">
            <select className="select" value={datasetId} onChange={(e) => setDatasetId(Number(e.target.value))}>
              {datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.items})</option>)}
            </select>
          </Field>
        </div>
        <Field label="Models to compare" hint="Only available models are listed">
          <Chips options={available} value={chosen} onChange={setChosen} />
        </Field>
        <Field label="Scorers" hint={scorers?.filter((s) => chosenScorers.includes(s.name)).map((s) => s.description).join(" · ")}>
          <Chips options={scorers?.map((s) => s.name) ?? []} value={chosenScorers} onChange={setChosenScorers} />
        </Field>
        {chosenScorers.includes("llm_judge") && (
          <Field label="Judge model">
            <select className="select" value={judge} onChange={(e) => setJudge(e.target.value)}>
              <option value="">Choose…</option>
              {available.map((m) => <option key={m}>{m}</option>)}
            </select>
          </Field>
        )}
      </div>
    </Modal>
  );
}

function RunView({ id, onClose }: { id: number; onClose: () => void }) {
  const { data, loading, reload } = useApi<RunDetail>(`/api/foundry/evals/${id}`, 4000);
  const [applied, setApplied] = useState<Record<string, number> | null>(null);
  const summary = Object.entries(data?.summary ?? {});

  const apply = async () => {
    const res = await post<{ applied: Record<string, number> }>(`/api/foundry/evals/${id}/apply`);
    setApplied(res.applied);
    reload();
  };

  return (
    <Modal open side onClose={onClose} title={data?.name ?? "Evaluation"}>
      {loading && !data && <Loading />}
      {data && (
        <div className="stack">
          <div className="row wrap">
            <Badge tone={data.status === "done" ? "green" : data.status === "failed" ? "red" : "blue"}>{data.status}</Badge>
            <span className="muted small">{data.scorers.join(", ")}</span>
            <span className="spacer" />
            {data.status === "done" && <Button variant="primary" size="sm" onClick={apply}>Apply scores to routing</Button>}
          </div>
          {data.status === "running" && <div className="progress"><div style={{ width: `${data.progress * 100}%` }} /></div>}
          {data.error && <div className="notice error">{data.error}</div>}
          {applied && <div className="notice">Model quality updated: {Object.entries(applied).map(([m, q]) => `${m} → ${pct(q)}`).join(", ")}</div>}

          {summary.length > 0 && (
            <Card title="Overall score">
              <BarList items={summary.map(([model, s]) => ({ key: model, label: model, value: s.overall ?? 0, display: pct(s.overall) }))} />
            </Card>
          )}
          <div className="grid g-2">
            {summary.map(([model, s]) => (
              <Card key={model} title={model} sub={`${s.items} items · ${s.errors} errors`}>
                <dl className="kv">
                  {Object.entries(s.scores).map(([k, v]) => (
                    <Fragment key={k}>
                      <dt>{k}</dt>
                      <dd>{pct(v)}</dd>
                    </Fragment>
                  ))}
                  <dt>Avg latency</dt><dd>{s.avg_latency_ms ? ms(s.avg_latency_ms) : "—"}</dd>
                  <dt>Total cost</dt><dd>{preciseMoney(s.total_cost_usd)}</dd>
                </dl>
              </Card>
            ))}
          </div>

          {data.results.length > 0 && (
            <>
              <div className="section-title">Results</div>
              <Card flush>
                <div className="list">
                  {data.results.map((r, i) => (
                    <div className="list-item" key={i} style={{ alignItems: "flex-start" }}>
                      <Badge>{`#${r.item_id}`}</Badge>
                      <div className="grow">
                        <div className="title">{r.model}</div>
                        <div className="meta" style={{ whiteSpace: "normal" }}>{r.error ?? (r.output ?? "").slice(0, 220)}</div>
                      </div>
                      <div className="num">
                        {Object.values(r.scores).length ? pct(Object.values(r.scores).reduce((a, b) => a + b, 0) / Object.values(r.scores).length) : "—"}
                        <div className="meta">{ms(r.latency_ms)}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
