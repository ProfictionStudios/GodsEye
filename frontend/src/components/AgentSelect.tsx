import { Bot } from "lucide-react";
import type { PAgent } from "../pipelineApi";

// The AI agent of one workspace (redesign Batch 2; every workspace gets one in Batch 9). The agent plans, writes specs and prompts and
// reviews results; it is NOT the generation model. Agents that cannot run are listed but disabled, with the reason; nothing is switched
// for the user.
export default function AgentSelect({ agents, value, onChange, does }: { agents: PAgent[]; value: string; onChange: (id: string) => void;
  does: string }) {
  const cur = agents.find((a) => a.id === value);
  const group = (local: boolean) => agents.filter((a) => a.local === local && a.id !== "model:?");
  const label = (a: PAgent) => `${a.name}${a.status !== "ok" ? ` (${a.status})` : ""}`;
  return (
    <div>
      <div className="mb-1 flex items-center gap-1.5 text-[12px] text-mute"><Bot size={13} className="text-gold" /> AI agent</div>
      <select className="field !py-1.5 text-[12.5px]" value={value} onChange={(e) => onChange(e.target.value)}>
        {!cur && <option value={value}>{value} (not available now)</option>}
        <optgroup label="On this PC">
          {group(true).map((a) => <option key={a.id} value={a.id} disabled={a.status !== "ok"}>{label(a)}</option>)}
        </optgroup>
        <optgroup label="Cloud (your own account with that vendor)">
          {group(false).map((a) => <option key={a.id} value={a.id} disabled={a.status !== "ok"}>{label(a)}</option>)}
        </optgroup>
      </select>
      {cur && (
        <div className="mt-1 text-[11px] leading-snug text-faint">
          <span className={cur.local ? "text-ok" : "text-warn"}>{cur.local ? "Local" : "Cloud"}</span>
          {" · "}{cur.provider}{cur.model && cur.model !== cur.name ? ` · ${cur.model}` : ""}
          {cur.context ? ` · ${Math.round(cur.context / 1024)}k context` : ""}
          {" · "}{cur.vision ? "reads pictures" : "text only (pictures are not sent)"}
          {cur.status !== "ok" && <span className="text-bad"> · {cur.reason}</span>}
        </div>
      )}
      <div className="mt-0.5 text-[11px] text-faint">Here it {does}. It does not make the model itself.</div>
    </div>
  );
}
