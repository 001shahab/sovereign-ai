export function money(value: number | null | undefined): string {
  const v = value ?? 0;
  if (v === 0) return "$0";
  if (v < 0.01) return "<$0.01";
  if (v < 1000) return `$${v.toFixed(2)}`;
  return `$${(v / 1000).toFixed(1)}k`;
}

export function preciseMoney(value: number | null | undefined): string {
  const v = value ?? 0;
  if (v === 0) return "$0";
  if (v < 0.0001) return `$${v.toExponential(1)}`;
  return `$${v.toFixed(v < 1 ? 4 : 2)}`;
}

export function num(value: number | null | undefined): string {
  const v = value ?? 0;
  if (Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (Math.abs(v) >= 10_000) return `${(v / 1000).toFixed(0)}k`;
  if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(1)}k`;
  return `${Math.round(v)}`;
}

export function ms(value: number | null | undefined): string {
  const v = value ?? 0;
  if (v >= 10_000) return `${(v / 1000).toFixed(0)}s`;
  if (v >= 1000) return `${(v / 1000).toFixed(1)}s`;
  return `${Math.round(v)}ms`;
}

export function pct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "—";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 45) return "just now";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`;
  return `${Math.round(seconds / 86400)}d ago`;
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export const short = (id: string | null | undefined, n = 8) => (id ? id.slice(0, n) : "—");

export const list = (value: string) =>
  value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
