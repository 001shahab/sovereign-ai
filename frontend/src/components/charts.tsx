import { useState, type ReactNode } from "react";

/** Smooth area chart (SVG, responsive via viewBox). */
export function AreaChart({
  values,
  labels,
  height = 180,
  color = "#90C4FF",
  format = (v: number) => String(v),
}: {
  values: number[];
  labels?: string[];
  height?: number;
  color?: string;
  format?: (v: number) => string;
}) {
  const width = 800;
  const pad = { top: 12, right: 8, bottom: 22, left: 8 };
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...values);
  const stepX = values.length > 1 ? (width - pad.left - pad.right) / (values.length - 1) : 0;
  const points = values.map((v, i) => [pad.left + i * stepX, pad.top + (1 - v / max) * (height - pad.top - pad.bottom)]);

  let line = points.length ? `M${points[0][0]},${points[0][1]}` : "";
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1];
    const [x1, y1] = points[i];
    const cx = (x0 + x1) / 2;
    line += ` C${cx},${y0} ${cx},${y1} ${x1},${y1}`;
  }

  const baseY = height - pad.bottom;
  const area = points.length ? `${line} L${points[points.length - 1][0]},${baseY} L${points[0][0]},${baseY} Z` : "";
  const gradientId = `g${color.replace("#", "")}`;
  const tickEvery = Math.max(1, Math.ceil(values.length / 6));

  return (
    <svg
      className="chart"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      style={{ height }}
      onMouseLeave={() => setHover(null)}
      onMouseMove={(e) => {
        const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
        const x = ((e.clientX - rect.left) / rect.width) * width;
        setHover(Math.max(0, Math.min(values.length - 1, Math.round((x - pad.left) / (stepX || 1)))));
      }}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.45" />
          <stop offset="100%" stopColor={color} stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {[0.25, 0.5, 0.75].map((f) => (
        <line key={f} className="grid-line" x1={pad.left} x2={width - pad.right} y1={pad.top + f * (baseY - pad.top)} y2={pad.top + f * (baseY - pad.top)} />
      ))}
      <path d={area} fill={`url(#${gradientId})`} />
      <path d={line} fill="none" stroke={color} strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
      {labels?.map((label, i) =>
        i % tickEvery === 0 ? (
          <text key={i} className="axis" x={points[i]?.[0]} y={height - 4} textAnchor="middle">
            {label}
          </text>
        ) : null,
      )}
      {hover !== null && points[hover] && (
        <g>
          <line x1={points[hover][0]} x2={points[hover][0]} y1={pad.top} y2={baseY} stroke="#2D2330" strokeOpacity={0.15} vectorEffect="non-scaling-stroke" />
          <circle cx={points[hover][0]} cy={points[hover][1]} r={4} fill="#fff" stroke={color} strokeWidth={2} vectorEffect="non-scaling-stroke" />
          <text className="axis" x={Math.min(width - 60, Math.max(60, points[hover][0]))} y={pad.top + 2} textAnchor="middle" style={{ fill: "#2D2330", fontWeight: 600 }}>
            {format(values[hover])}
            {labels?.[hover] ? ` · ${labels[hover]}` : ""}
          </text>
        </g>
      )}
    </svg>
  );
}

/** Horizontal bars with labels — the workhorse for "by X" breakdowns. */
export function BarList({
  items,
  tone = "blue",
  empty = "No data yet",
}: {
  items: { label: ReactNode; value: number; display: ReactNode; key?: string }[];
  tone?: "blue" | "gray" | "ink";
  empty?: string;
}) {
  const max = Math.max(0, ...items.map((i) => i.value)) || 1;
  if (!items.length) return <div className="muted small">{empty}</div>;
  return (
    <div className="bars">
      {items.map((item, i) => (
        <div className="bar-row" key={item.key ?? i}>
          <div className="name">{item.label}</div>
          <div className="bar-track">
            <div className={`bar-fill ${tone === "blue" ? "" : tone}`} style={{ width: `${(item.value / max) * 100}%` }} />
          </div>
          <div className="val">{item.display}</div>
        </div>
      ))}
    </div>
  );
}

/** Stacked proportion bar with legend. */
export function Split({ parts }: { parts: { label: string; value: number; color: string }[] }) {
  const total = parts.reduce((s, p) => s + p.value, 0) || 1;
  return (
    <div>
      <div className="split">
        {parts.map((p) => (
          <div key={p.label} style={{ width: `${(p.value / total) * 100}%`, background: p.color }} />
        ))}
      </div>
      <div className="legend">
        {parts.map((p) => (
          <span key={p.label}>
            <i className="dot" style={{ background: p.color }} /> {p.label} · {Math.round((p.value / total) * 100)}%
          </span>
        ))}
      </div>
    </div>
  );
}
