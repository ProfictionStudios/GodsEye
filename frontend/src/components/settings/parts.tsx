import type { ReactNode } from "react";

export const Card = ({ title, right, children }: { title?: string; right?: ReactNode; children: ReactNode }) => (
  <section className="card fadeup p-5">{(title || right) && <div className="mb-2 flex items-center justify-between gap-3"><div className="text-[15px] font-medium">{title}</div>{right}</div>}{children}</section>
);

type Tone = "ok" | "warn" | "bad" | "mute" | "gold";
const TONE: Record<Tone, string> = {
  ok: "border-ok/40 bg-ok/10 text-ok", warn: "border-warn/40 bg-warn/10 text-warn", bad: "border-bad/40 bg-bad/10 text-bad",
  mute: "border-line text-faint", gold: "border-gold/40 bg-gold/10 text-gold",
};
export const Pill = ({ tone = "mute", children, title }: { tone?: Tone; children: ReactNode; title?: string }) => (
  <span title={title} className={`whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] ${TONE[tone]}`}>{children}</span>
);

export const Fact = ({ k, v }: { k: string; v: ReactNode }) => (
  <div className="flex gap-3 border-t border-line py-1.5 text-[12px] first:border-t-0"><span className="w-36 shrink-0 text-faint">{k}</span><span className="min-w-0 text-mute">{v}</span></div>
);

export const ago = (t?: number | null) => {
  if (!t) return "";
  const s = Date.now() / 1000 - t;
  return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};
