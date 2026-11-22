import { useEffect, useState } from "react";

// FAST / HIGH QUALITY / ULTRA PRECISION: real settings of the installed models (see backend/app/quality_modes.py).
type Modes = { current: string; default: string; modes: Record<string, { label: string; use: string; budget: string; tex: number; h3_mp: number }> };

export default function QualityMode({ className = "" }: { className?: string }) {
  const [m, setM] = useState<Modes | null>(null);
  useEffect(() => { fetch("/api/quality-modes").then((r) => r.json()).then(setM).catch(() => {}); }, []);
  if (!m) return null;
  const set = (mode: string) => fetch("/api/quality-modes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }) })
    .then((r) => r.json()).then(setM).catch(() => {});
  const cur = m.modes[m.current];
  return (
    <span className={`flex items-center gap-1 text-[11px] ${className}`} title={cur ? `${cur.use} (pictures ${cur.h3_mp} MP, ${cur.tex}px textures, ${cur.budget} mesh budget)` : ""}>
      <span className="text-faint">Quality</span>
      {Object.entries(m.modes).map(([k, v]) => (
        <button key={k} onClick={() => set(k)} title={v.use}
          className={`rounded px-1.5 py-0.5 ${m.current === k ? "bg-gold/20 font-medium text-gold" : "text-mute hover:text-ink"}`}>{v.label}</button>))}
    </span>
  );
}
