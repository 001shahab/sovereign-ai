import { useState } from "react";
import { useApi } from "../api";
import { BarList } from "../components/charts";
import { Card, Empty, ErrorNote, Loading, PageHead, Segmented, Stat } from "../components/ui";
import { money, ms, num, pct } from "../format";
import type { Range, UsageRow } from "../types";

type Group = "team" | "user" | "project" | "model" | "agent" | "provider";

const GROUPS: { value: Group; label: string }[] = [
  { value: "team", label: "Team" },
  { value: "user", label: "User" },
  { value: "project", label: "Project" },
  { value: "model", label: "Model" },
  { value: "agent", label: "Agent" },
  { value: "provider", label: "Provider" },
];

export default function Usage() {
  const [group, setGroup] = useState<Group>("team");
  const [range, setRange] = useState<Range>("7d");
  const { data, error, loading } = useApi<UsageRow[]>(`/api/atlas/usage?range=${range}&group_by=${group}`, 30000);

  const total = data?.reduce((s, r) => s + r.cost_usd, 0) ?? 0;
  const requests = data?.reduce((s, r) => s + r.requests, 0) ?? 0;
  const tokens = data?.reduce((s, r) => s + r.prompt_tokens + r.completion_tokens, 0) ?? 0;
  const top = data?.[0];

  return (
    <>
      <PageHead
        title="Cost & usage"
        subtitle="Who spends what, on which models — attributed by user, team, project and agent."
        actions={
          <>
            <Segmented options={GROUPS} value={group} onChange={setGroup} />
            <Segmented<Range>
              options={[
                { value: "24h", label: "24H" },
                { value: "7d", label: "7D" },
                { value: "30d", label: "30D" },
              ]}
              value={range}
              onChange={setRange}
            />
          </>
        }
      />
      <ErrorNote error={error} />
      {loading && !data ? (
        <Loading />
      ) : (
        <div className="stack">
          <div className="grid g-4">
            <Stat hero label="Total spend" value={money(total)} />
            <Stat hero label="Requests" value={num(requests)} />
            <Stat hero label="Tokens" value={num(tokens)} />
            <Stat hero label={`Top ${group}`} value={<span style={{ fontSize: 22 }}>{top?.key ?? "—"}</span>} sub={top ? `${pct(top.share)} of spend` : undefined} />
          </div>

          <Card title={`Spend by ${group}`}>
            <BarList items={(data ?? []).slice(0, 12).map((r) => ({ key: r.key, label: r.key, value: r.cost_usd, display: money(r.cost_usd) }))} />
          </Card>

          <Card flush>
            {!data?.length ? (
              <Empty title="No usage yet" />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th style={{ textTransform: "capitalize" }}>{group}</th>
                      <th className="r">Requests</th>
                      <th className="r hide-sm">Input tokens</th>
                      <th className="r hide-sm">Output tokens</th>
                      <th className="r">Avg latency</th>
                      <th className="r hide-sm">Errors</th>
                      <th className="r hide-sm">Blocked</th>
                      <th className="r">Share</th>
                      <th className="r">Spend</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.map((r) => (
                      <tr key={r.key}>
                        <td><strong style={{ fontWeight: 550 }}>{r.key}</strong></td>
                        <td className="r">{num(r.requests)}</td>
                        <td className="r hide-sm">{num(r.prompt_tokens)}</td>
                        <td className="r hide-sm">{num(r.completion_tokens)}</td>
                        <td className="r">{ms(r.avg_latency_ms)}</td>
                        <td className="r hide-sm">{r.errors}</td>
                        <td className="r hide-sm">{r.blocked}</td>
                        <td className="r muted">{pct(r.share, 1)}</td>
                        <td className="r"><strong style={{ fontWeight: 600 }}>{money(r.cost_usd)}</strong></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
