import { useState } from "react";
import { useApi } from "../api";
import { BarList } from "../components/charts";
import { Card, Empty, ErrorNote, Loading, PageHead, Segmented } from "../components/ui";
import { money, ms, num, pct, preciseMoney } from "../format";
import type { ModelPerf, Range } from "../types";

export default function ModelsPerf() {
  const [range, setRange] = useState<Range>("7d");
  const { data, error, loading } = useApi<ModelPerf[]>(`/api/atlas/models?range=${range}`, 30000);
  const rows = data ?? [];

  return (
    <>
      <PageHead
        title="Model performance"
        subtitle="Compare latency, reliability, cost and quality across every model you use."
        actions={
          <Segmented<Range>
            options={[
              { value: "24h", label: "24H" },
              { value: "7d", label: "7D" },
              { value: "30d", label: "30D" },
            ]}
            value={range}
            onChange={setRange}
          />
        }
      />
      <ErrorNote error={error} />
      {loading && !data ? (
        <Loading />
      ) : !rows.length ? (
        <Card><Empty title="No model traffic yet" /></Card>
      ) : (
        <div className="stack">
          <div className="grid g-3">
            <Card title="Median latency" sub="lower is better">
              <BarList tone="gray" items={[...rows].sort((a, b) => a.p50_latency_ms - b.p50_latency_ms).map((r) => ({ key: r.model, label: r.model, value: r.p50_latency_ms, display: ms(r.p50_latency_ms) }))} />
            </Card>
            <Card title="Cost per 1K tokens" sub="lower is better">
              <BarList tone="ink" items={[...rows].sort((a, b) => a.cost_per_1k_tokens - b.cost_per_1k_tokens).map((r) => ({ key: r.model, label: r.model, value: r.cost_per_1k_tokens, display: preciseMoney(r.cost_per_1k_tokens) }))} />
            </Card>
            <Card title="Quality" sub="evaluation score, else user satisfaction">
              <BarList
                items={[...rows]
                  .map((r) => ({ r, q: r.eval_score ?? r.satisfaction ?? 0 }))
                  .sort((a, b) => b.q - a.q)
                  .map(({ r, q }) => ({ key: r.model, label: r.model, value: q, display: q ? pct(q) : "—" }))}
              />
            </Card>
          </div>

          <Card flush>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th className="r">Requests</th>
                    <th className="r">p50</th>
                    <th className="r">p95</th>
                    <th className="r hide-sm">TTFT</th>
                    <th className="r">Error rate</th>
                    <th className="r hide-sm">$/1K tok</th>
                    <th className="r hide-sm">$/request</th>
                    <th className="r">Satisfaction</th>
                    <th className="r">Eval</th>
                    <th className="r">Spend</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.model}>
                      <td><strong style={{ fontWeight: 550 }}>{r.model}</strong></td>
                      <td className="r">{num(r.requests)}</td>
                      <td className="r">{ms(r.p50_latency_ms)}</td>
                      <td className="r">{ms(r.p95_latency_ms)}</td>
                      <td className="r hide-sm">{r.avg_ttft_ms ? ms(r.avg_ttft_ms) : "—"}</td>
                      <td className="r" style={{ color: r.error_rate > 0.05 ? "var(--red)" : undefined }}>{pct(r.error_rate, 1)}</td>
                      <td className="r hide-sm">{preciseMoney(r.cost_per_1k_tokens)}</td>
                      <td className="r hide-sm">{preciseMoney(r.avg_cost_per_request)}</td>
                      <td className="r">{pct(r.satisfaction)}</td>
                      <td className="r">{pct(r.eval_score)}</td>
                      <td className="r"><strong style={{ fontWeight: 600 }}>{money(r.cost_usd)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}
