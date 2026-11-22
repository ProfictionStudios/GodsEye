import { useEffect, useState } from "react";
import { Cpu, Loader2, Pause, Play, X } from "lucide-react";
import { api, type LiveSystem } from "../api";
import { useApp } from "../store";

// One progress bar for the running generation, on every page. Everything shown is the backend's own report: the job's stage list,
// its stage index and progress value, its last message and when it last reported (heartbeat). No estimated time is shown, because
// the stages' durations vary too much to predict honestly.

const method = (stage: string | null) => {
  const s = (stage || "").toLowerCase();
  if (s.includes("davency") || s.includes("demon") || s.includes("birefnet")) return "GPU";
  if (s.includes("3d engine") || s.includes("blender")) return "CPU + GPU (Blender: geometry on CPU, baking on GPU)";
  return null;
};
const dur = (s: number) => (s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`);

export default function JobBar() {
  const { setPage } = useApp();
  const [live, setLive] = useState<LiveSystem | null>(null);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    let stop = false;
    const tick = () => api.systemLive().then((l) => { if (!stop) setLive(l); }).catch(() => {});
    tick();
    const t = window.setInterval(tick, 2000);
    const q = window.setInterval(() => fetch("/api/queue").then((r) => r.json()).then((d) => setPaused(!!d.paused)).catch(() => {}), 5000);
    return () => { stop = true; window.clearInterval(t); window.clearInterval(q); };
  }, []);
  const active = live?.jobs.active ?? [];
  const queued = live?.jobs.queued ?? 0;
  const orph = live?.orphans;
  const orphans = (orph?.davency_prompts?.length ?? 0) + (orph?.blender_workers?.length ?? 0);
  if (!active.length && !queued && !orphans) return null;
  if (!active.length && !queued) {
    // GPU work that no God's Eye task owns (a Davency prompt or a 3D Engine process left by an ended task): shown, never hidden
    return (
      <div className="border-b border-line bg-warn/10 px-4 py-1.5 text-[11.5px] text-warn">
        GPU work without a running task: {orph?.davency_prompts?.map((p) => `Davency prompt ${p.prompt_id.slice(0, 8)} (${p.state}, its task ${p.job} is ${p.job_status})`).join(", ")}
        {orph?.blender_workers?.map((b) => ` 3D Engine process ${b.pid}${b.mode ? ` (${b.mode})` : ""}`).join(",")}. It is stopped automatically when God's Eye starts.
      </div>);
  }
  const now = Date.now() / 1000;
  const gpu: any = live?.gpu;
  return (
    <div className="border-b border-line bg-panel px-4 py-1.5 text-[11.5px]">
      {active.slice(0, 2).map((a: any) => {
        const stages: string[] = a.stages || [];
        const si = typeof a.stage_index === "number" ? a.stage_index : stages.indexOf(a.stage || "");
        const hb = a.heartbeat ? Math.round(now - a.heartbeat) : null;
        const m = method(a.stage);
        return (
          <div key={a.id} className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <Loader2 size={12} className="animate-spin text-gold" />
            <button className="font-medium hover:underline" onClick={() => setPage("tasks")}>{a.label || a.kind}</button>
            {a.phase && <span className="rounded bg-gold/15 px-1.5 py-0.5 text-[10px] font-medium text-gold" title="current state of the task (from its real stage)">{a.phase}</span>}
            <span className="text-mute">{stages.length ? `stage ${si + 1}/${stages.length}: ${a.stage}` : a.stage || "running"}</span>
            <span className="flex min-w-[140px] flex-1 items-center gap-2">
              <span className="h-1.5 flex-1 overflow-hidden rounded bg-raised"><span className="block h-full bg-gold" style={{ width: `${Math.round((a.progress ?? 0) * 100)}%` }} /></span>
              <span className="tabular-nums">{Math.round((a.progress ?? 0) * 100)}%</span>
            </span>
            <span className="max-w-[34ch] truncate text-faint" title={a.message}>{a.message}</span>
            {a.started && <span className="text-faint">elapsed {dur(now - a.started)}</span>}
            {hb != null && <span className={hb > 120 ? "text-warn" : "text-faint"} title="time since the job last reported">last update {dur(hb)} ago</span>}
            {m && <span className="flex items-center gap-1 text-faint"><Cpu size={11} /> {m}</span>}
            {gpu?.available && <span className="text-faint">VRAM {((gpu.used_mb ?? 0) / 1024).toFixed(1)}/{((gpu.total_mb ?? 0) / 1024).toFixed(0)} GB</span>}
            {live && <span className="text-faint">RAM {live.ram.used_gb}/{live.ram.total_gb} GB</span>}
            <button className="text-faint hover:text-bad" title="Cancel this task" onClick={() => api.cancelJob(a.id)}><X size={12} /></button>
          </div>);
      })}
      <div className="mt-0.5 flex items-center gap-3 text-faint">
        {active.length > 2 && <span>+{active.length - 2} more running</span>}
        {queued > 0 && <span>{queued} queued{paused ? " (queue paused)" : ""}</span>}
        {active.length > 0 && (active[0].stages?.length ?? 0) > 0 && <span>completed stages: {(active[0].stages ?? []).slice(0, Math.max(0, active[0].stage_index ?? 0)).join(", ") || "none yet"}</span>}
        <button className="ml-auto flex items-center gap-1 hover:text-ink" onClick={() => fetch(`/api/queue/${paused ? "resume" : "pause"}`, { method: "POST" }).then(() => setPaused(!paused))}>
          {paused ? <><Play size={11} /> Resume queue</> : <><Pause size={11} /> Pause queue</>}</button>
      </div>
    </div>
  );
}
