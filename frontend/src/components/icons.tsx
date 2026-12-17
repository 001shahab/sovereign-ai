// Minimal line icons (24×24, 1.8 stroke) — no icon library needed.
const base = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;

const paths: Record<string, string[]> = {
  live: ["M3 12h4l3-8 4 16 3-8h4"],
  sessions: ["M17 20h5v-2a3 3 0 0 0-5.36-1.86", "M9 20H2v-2a4 4 0 0 1 7.64-1.64", "M12 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0", "M19 9a2 2 0 1 1-4 0 2 2 0 0 1 4 0"],
  traces: ["M4 6h16", "M4 12h10", "M4 18h7"],
  usage: ["M12 2v20", "M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"],
  models: ["M3 3v18h18", "M7 15l4-4 3 3 5-6"],
  routing: ["M6 3v12", "M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6", "M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6", "M18 9a9 9 0 0 1-9 9"],
  evals: ["M9 11l3 3L22 4", "M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"],
  catalog: ["M12 2 2 7l10 5 10-5-10-5", "M2 17l10 5 10-5", "M2 12l10 5 10-5"],
  policies: ["M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"],
  audit: ["M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z", "M14 2v6h6", "M8 13h8", "M8 17h5"],
  playground: ["M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"],
  settings: ["M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6", "M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"],
  plus: ["M12 5v14", "M5 12h14"],
  refresh: ["M23 4v6h-6", "M20.49 15a9 9 0 1 1-2.12-9.36L23 10"],
  thumbsUp: ["M7 22V11", "M2 13v7a2 2 0 0 0 2 2h12.4a2 2 0 0 0 2-1.6l1.4-7A2 2 0 0 0 17.8 11H14V6a3 3 0 0 0-3-3l-4 8"],
  thumbsDown: ["M17 2v11", "M22 11V4a2 2 0 0 0-2-2H7.6a2 2 0 0 0-2 1.6l-1.4 7A2 2 0 0 0 6.2 13H10v5a3 3 0 0 0 3 3l4-8"],
  send: ["M22 2 11 13", "M22 2l-7 20-4-9-9-4z"],
};

export function Icon({ name, size = 18 }: { name: keyof typeof paths | string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} {...base} aria-hidden="true">
      {(paths[name] ?? []).map((d, i) => (
        <path key={i} d={d} />
      ))}
    </svg>
  );
}
