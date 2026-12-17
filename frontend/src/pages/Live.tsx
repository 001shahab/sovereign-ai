import { useState } from "react";
import { useApi, useLiveEvents } from "../api";
import { AreaChart, BarList, Split } from "../components/charts";
import { useOpenTrace } from "../components/TraceDrawer";
import { Badge, Card, ErrorNote, Loading, PageHead, Segmented, Stat, actionTone, statusTone } from "../components/ui";
import { ago, money, ms, num, pct } from "../format";
import type { AgentRow, LiveEvent, Overview, Range } from "../types";

const RANGES: { value: Range; label: string }[] = [
  { value: "1h", label: "1H" },
  { value: "24h", label: "24H" },
  { value: "7d", label: "7D" },
  { value: "30d", label: "30D" },
];

function bucketLabel(iso: string, range: Range) {
  const d = new Date(iso);
  if (range === "7d" || range === "30d") return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

export default function Live() {
  const [range, setRange] = useState<Range>("24h");
  const { data, error, loading, reload } = useApi<Overview>(`/api/atlas/overview?range=${range}`, 15000);
  const { data: agents } = useApi<AgentRow[]>(`/api/atlas/agents?range=${range}`, 15000);
  const [feed, setFeed] = useState<LiveEvent[]>([]);
  const openTrace = useOpenTrace();

  const connected = useLiveEvents<LiveEvent>((event) => {
    if (event.type !== "trace") return;
    setFeed((prev) => [event, ...prev].slice(0, 30));
    reload();
  });

  const t = data?.totals;

  return (
    <>
      <PageHead
        title="Live"
        subtitle="Every AI request across your organisation — as it happens."
        actions={<Segmented options={RANGES} value={range} onChange={setRange} />}
      />
      <ErrorNote error={error} />
      {loading && !data ? (
        <Loading />
      ) : (
        t && (
          <div className="stack">
            <div className="grid g-4">
              <Stat hero label="Requests" value={num(t.requests)} sub={`${num(t.tokens)} tokens`} />
              <Stat hero label="Spend" value={money(t.cost_usd)} sub={t.requests ? `${money(t.cost_usd / t.requests)} avg / request` : "—"} />
              <Stat hero label="Latency" value={ms(t.avg_latency_ms)} sub={`p95 ${ms(t.p95_latency_ms)}`} />
              <Stat hero label="Success" value={pct(t.success_rate, 1)} sub={`${pct(t.error_rate, 1)} errors · ${t.blocked} blocked`} />
            </div>

            <div className="grid g-4">
              <Stat label="Active sessions" value={<span className="row">{t.active_sessions > 0 && <span className="dot green pulse" />}{t.active_sessions}</span>} sub="last 15 minutes" />
              <Stat label="Active agents" value={t.active_agents} sub={`${t.active_users} active users`} />
              <Stat label="Policy interventions" value={num(t.interventions)} sub="enforced, monitored & observed" />
              <Stat label="Satisfaction" value={t.satisfaction === null ? "—" : pct(t.satisfaction)} sub="from user feedback" />
            </div>

            <div className="grid g-main">
              <Card title="Traffic" sub={`Requests per interval · ${money(t.cost_usd)} total spend`}>
                <AreaChart values={data.series.map((p) => p.requests)} labels={data.series.map((p) => bucketLabel(p.t, range))} format={(v) => `${v} req`} />
                <div className="mt" />
                <Split
                  parts={[
                    { label: "Managed (gateway)", value: data.paths.managed ?? 0, color: "#2D2330" },
                    { label: "Observe-only (connectors)", value: data.paths.observe ?? 0, color: "#90C4FF" },
                  ]}
                />
              </Card>

              <Card
                flush
                title={<span className="row">Live feed <span className={`dot ${connected ? "green pulse" : ""}`} /></span>}
                sub={connected ? "streaming" : "connecting…"}
              >
                <div className="list" style={{ maxHeight: 330, overflowY: "auto", marginTop: 8 }}>
                  {feed.length === 0 && <div className="empty small">Waiting for requests… try the Playground.</div>}
                  {feed.map((e) => (
                    <div className="list-item click" key={e.id} onClick={() => openTrace(e.id)}>
                      <span className={`dot ${e.status === "success" ? "green" : e.status === "blocked" ? "amber" : "red"}`} />
                      <div className="grow">
                        <div className="title">{e.model ?? "—"}</div>
                        <div className="meta">
                          {e.user_id ?? "anonymous"}
                          {e.agent ? ` · ${e.agent}` : ""} · {ago(e.created_at)}
                        </div>
                      </div>
                      {e.policy_actions.length > 0 && <Badge tone={actionTone(e.policy_actions[0].action)}>{e.policy_actions[0].action}</Badge>}
                      <div className="num">
                        {ms(e.latency_ms)}
                        <div className="meta">{money(e.cost_usd)}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            </div>

            <div className="grid g-2">
              <Card title="Spend by model">
                <BarList items={data.top_models.map((m) => ({ key: m.key, label: m.key, value: m.cost_usd, display: money(m.cost_usd) }))} />
              </Card>
              <Card flush title="Agents" sub="Autonomous workloads in this period">
                <div className="list" style={{ marginTop: 8 }}>
                  {!agents?.length && <div className="empty small">No agent traffic yet. Send the X-Sovereign-Agent header to attribute requests.</div>}
                  {agents?.slice(0, 6).map((a) => (
                    <div className="list-item" key={a.agent}>
                      <span className={`dot ${a.active ? "green pulse" : ""}`} />
                      <div className="grow">
                        <div className="title">{a.agent}</div>
                        <div className="meta">
                          {a.sessions} sessions · last seen {ago(a.last_seen)}
                        </div>
                      </div>
                      <Badge tone={statusTone(a.success_rate > 0.95 ? "success" : a.success_rate > 0.85 ? "blocked" : "error")}>{pct(a.success_rate)}</Badge>
                      <div className="num">
                        {num(a.requests)} req
                        <div className="meta">{money(a.cost_usd)}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          </div>
        )
      )}
    </>
  );
}
