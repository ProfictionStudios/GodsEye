import { useEffect, useState } from "react";
import { Bot, Box, Cpu, FolderOpen, Gauge, Image as ImageIcon, Layers, ListChecks, Loader2, MemoryStick, PanelRightClose, PanelRightOpen, Plug, Shield, Thermometer, Zap } from "lucide-react";
import { api, type LiveSystem } from "../api";
import { core, type TaskRow } from "../coreApi";
import { useApp } from "../store";
import { modelLabel } from "../models";
import ClusterPanel from "./ClusterPanel";

/** Right-hand context panel: what is loaded and how busy the machine is, measured live (nothing here is estimated except chat context). */

const level = (pct: number) => (pct >= 95 ? "full" : pct >= 80 ? "high" : "ok");

function Meter({ label, value, pct, icon: Icon, title }: { label: string; value: string; pct: number | null; icon: any; title?: string }) {
  return (
    <div title={title}>
      <div className="mb-1 flex items-center justify-between text-[12px]">
        <span className="flex items-center gap-1.5 text-mute"><Icon size={12} className="text-faint" />{label}</span>
        <span className="tabular-nums text-ink">{value}</span>
      </div>
      <div className="meter" data-level={pct == null ? "ok" : level(pct)}><i style={{ width: `${pct == null ? 0 : Math.max(1, Math.min(100, pct))}%` }} /></div>
    </div>
  );
}

function Section({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="border-b border-line px-4 py-3.5 last:border-b-0">
      <div className="mb-2.5 flex items-center justify-between"><h3 className="label">{title}</h3>{action}</div>
      {children}
    </section>
  );
}

const Dot = ({ on, warn }: { on: boolean; warn?: boolean }) => <span className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${on ? "bg-ok" : warn ? "bg-warn" : "bg-faint"}`} />;

export default function RightPanel() {
  const { rightOpen, setRightOpen, page, setPage, model: chatModel, status, folders, folderId, activeId, conversations, ctx, tasks, codeRoot } = useApp();
  const model = ctx?.model || chatModel;   // the Code tab may run its own model
  const [live, setLive] = useState<LiveSystem | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [outputs, setOutputs] = useState<any[]>([]);
  // on narrow windows the panel slides over the page instead of squeezing it
  const [narrow, setNarrow] = useState(() => window.innerWidth < 1280);
  useEffect(() => {
    const on = () => setNarrow(window.innerWidth < 1280);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  useEffect(() => {
    if (!rightOpen || !narrow) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setRightOpen(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [rightOpen, narrow, setRightOpen]);

  // live readings: every 2 s while the panel is open and the window is visible, every 10 s for the collapsed rail
  useEffect(() => {
    let alive = true;
    const tick = () => {
      if (document.hidden) return;
      api.systemLive().then((x) => { if (alive) { setLive(x); setErr(null); } }).catch((e) => alive && setErr(e.message));
    };
    tick();
    const t = setInterval(tick, rightOpen ? 2000 : 10000);
    return () => { alive = false; clearInterval(t); };
  }, [rightOpen]);

  // agent tasks (AI core): running ones, the model each uses now, and permission requests waiting for you
  const [agentTasks, setAgentTasks] = useState<TaskRow[]>([]);
  const [approvals, setApprovals] = useState(0);
  const [agentModel, setAgentModel] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!rightOpen) return;
    let alive = true;
    const tick = async () => {
      if (document.hidden) return;
      try {
        const [t, a] = await Promise.all([core.tasks(15), core.approvals()]);
        if (!alive) return;
        const run = t.tasks.filter((x) => x.running || ["running", "waiting", "queued"].includes(x.status));
        setAgentTasks(run.slice(0, 3)); setApprovals(a.approvals.length);
        const m: Record<string, string> = {};
        for (const x of run.slice(0, 3)) { try { const d = await core.task(x.id); const s = d.steps.find((y) => y.status === "running"); if (s?.model) m[x.id] = `${s.agent} · ${s.model}`; } catch { /* ignore */ } }
        if (alive) setAgentModel(m);
      } catch { /* backend busy or down */ }
    };
    tick();
    const t = setInterval(tick, 3000);
    return () => { alive = false; clearInterval(t); };
  }, [rightOpen]);

  // latest outputs, refreshed when a job finishes
  const doneCount = tasks.recent.length;
  useEffect(() => {
    if (!rightOpen) return;
    api.assets("image").then((a) => setOutputs(a.slice(0, 6))).catch(() => {});
  }, [rightOpen, doneCount]);

  const gpu = live?.gpu;
  const vramPct = gpu?.available && gpu.total_mb ? (100 * (gpu.used_mb ?? 0)) / gpu.total_mb : null;

  const rail = (
      <aside className="hidden w-11 shrink-0 flex-col items-center gap-3 border-l border-line bg-panel py-3 md:flex">
        <button className="btn-ghost btn !p-2" title="Show the context panel" onClick={() => setRightOpen(true)}><PanelRightOpen size={17} /></button>
        {vramPct != null && (
          <div className="flex flex-col items-center gap-1 text-[10px] tabular-nums text-faint" title={`GPU ${gpu?.util ?? 0}% · VRAM ${((gpu?.used_mb ?? 0) / 1024).toFixed(1)} GB`}>
            <Gauge size={14} />{gpu?.util ?? 0}%
            <div className="h-16 w-1.5 overflow-hidden rounded bg-raised"><div className="w-full rounded bg-gold" style={{ height: `${vramPct}%`, marginTop: `${100 - vramPct}%` }} /></div>
          </div>
        )}
        {(live?.jobs.running ?? 0) > 0 && <button title="A job is running" onClick={() => setPage("tasks")}><Loader2 size={14} className="animate-spin text-gold" /></button>}
      </aside>
  );
  if (!rightOpen) return rail;

  // project: the Code tab's folder, or the chat's project folder
  const chatFolder = (() => {
    const fid = activeId ? conversations.find((c) => c.id === activeId)?.folder_id : folderId;
    return fid ? folders.find((f) => f.id === fid) : null;
  })();
  const project = page === "code" ? (codeRoot ? { name: codeRoot.split(/[\\/]/).filter(Boolean).pop() ?? codeRoot, path: codeRoot } : null)
    : chatFolder ? { name: chatFolder.name, path: "Chat project" } : null;

  const info = (status?.ollama.models as any[] | undefined)?.find((m) => m.name === model);
  const loaded = live?.ollama.loaded.find((m) => m.name === model);
  const others = (live?.ollama.loaded ?? []).filter((m) => m.name !== model);
  const running = [...tasks.running, ...tasks.queued];

  const panel = (
    <aside className={`flex w-[296px] shrink-0 flex-col border-l border-line bg-panel ${narrow ? "pop fixed inset-y-0 right-0 z-40 shadow-[0_0_40px_var(--shadow)]" : ""}`}>
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-line px-4">
        <span className="text-[13px] font-medium">Context</span>
        <button className="btn-ghost btn !p-1.5" title="Hide the context panel" onClick={() => setRightOpen(false)}><PanelRightClose size={16} /></button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <Section title="Project">
          {project ? (
            <div className="flex items-start gap-2 text-[13px]"><FolderOpen size={14} className="mt-0.5 shrink-0 text-gold" />
              <div className="min-w-0"><div className="truncate">{project.name}</div><div className="truncate text-[11px] text-faint" title={project.path}>{project.path}</div></div></div>
          ) : <div className="text-[12px] text-faint">No project. Chats in a project folder, or a Code folder, show here.</div>}
        </Section>

        <Section title="Model">
          {model ? (
            <div className="space-y-1.5 text-[13px]">
              <div className="flex items-center gap-2"><Dot on={!!loaded} warn={!loaded} /><span className="truncate font-medium">{modelLabel(model)}</span></div>
              <div className="text-[11px] text-faint">
                {[model, info?.params, info?.quant, info?.size_gb ? `${info.size_gb} GB` : null].filter(Boolean).join(" · ")}
              </div>
              <div className="text-[12px] text-mute">
                {loaded ? `Loaded · ${loaded.vram_gb} of ${loaded.size_gb} GB on the GPU${loaded.vram_gb < loaded.size_gb - 0.2 ? " (rest in RAM)" : ""}` : live?.ollama.connected ? "Not loaded · loads on the next message" : "Demon AI is not reachable"}
              </div>
              {others.map((m) => <div key={m.name} className="flex items-center gap-2 text-[12px] text-mute"><Dot on /> {modelLabel(m.name)} also loaded · {m.vram_gb} GB</div>)}
              {(live?.comfy.torch_vram_gb ?? 0) > 0.1 && <div className="flex items-center gap-2 text-[12px] text-mute"><Layers size={12} className="text-faint" /> Davency holds {live!.comfy.torch_vram_gb} GB</div>}
            </div>
          ) : <div className="text-[12px] text-faint">No model selected.</div>}
        </Section>

        <Section title="Machine" action={err ? <span className="text-[11px] text-warn" title={err}>offline</span> : null}>
          <div className="space-y-3">
            <Meter label="GPU" icon={Gauge} value={gpu?.available ? `${gpu.util}%` : "n/a"} pct={gpu?.available ? gpu.util ?? 0 : null} title={gpu?.name} />
            <Meter label="VRAM" icon={Zap} value={gpu?.available ? `${((gpu.used_mb ?? 0) / 1024).toFixed(1)} / ${((gpu.total_mb ?? 0) / 1024).toFixed(0)} GB` : "n/a"} pct={vramPct} />
            <Meter label="RAM" icon={MemoryStick} value={live ? `${live.ram.used_gb} / ${live.ram.total_gb} GB` : "…"} pct={live?.ram.percent ?? null} />
            <Meter label="CPU" icon={Cpu} value={live?.cpu.percent != null ? `${live.cpu.percent}%` : "…"} pct={live?.cpu.percent ?? null} title={`${live?.cpu.threads ?? ""} threads`} />
            {gpu?.available && <div className="flex items-center justify-between text-[12px]"><span className="flex items-center gap-1.5 text-mute"><Thermometer size={12} className="text-faint" />GPU temperature</span><span className={`tabular-nums ${(gpu.temp ?? 0) >= 83 ? "text-warn" : "text-ink"}`}>{gpu.temp} °C</span></div>}
            {(live?.gpu_processes?.processes?.length ?? 0) > 0 && (
              <div className="pt-1 text-[11px]" title={`Windows GPU performance counters, read ${live?.gpu_processes?.time ? new Date(live.gpu_processes.time * 1000).toLocaleTimeString() : ""}`}>
                <div className="mb-0.5 text-faint">Using the GPU now</div>
                {live!.gpu_processes!.processes.slice(0, 5).map((g) => (
                  <div key={g.pid} className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate text-mute">{g.role || g.name} <span className="text-faint">· {g.name} {g.pid}</span></span>
                    <span className="shrink-0 tabular-nums text-faint">{g.util}% · {(g.mem_mb / 1024).toFixed(1)} GB</span></div>))}
                {(live?.jobs.running ?? 0) === 0 && <div className="text-faint">No God's Eye task is running: this is other programs or models kept loaded.</div>}
              </div>)}
          </div>
        </Section>

        <Section title="GPU pool">
          <ClusterPanel />
        </Section>

        {ctx && ctx.max > 0 && (
          <Section title="Context window">
            <Meter label={ctx.label} icon={Layers} value={`${(ctx.used / 1000).toFixed(1)}k / ${(ctx.max / 1000).toFixed(0)}k`} pct={(100 * ctx.used) / ctx.max}
              title="Estimated from the text of this conversation (about 3.6 characters per token)" />
          </Section>
        )}

        <Section title="Connections">
          <div className="space-y-1.5 text-[12px]">
            {([["Demon AI", status?.ollama], ["Davency", status?.comfyui], ["3D Engine", status?.blender]] as const).map(([n, s]) => (
              <div key={n} className="flex items-center justify-between"><span className="flex items-center gap-2 text-mute"><Dot on={s?.state === "connected"} warn={s?.state === "error"} />{n}</span>
                <span className="text-faint">{s?.state === "connected" ? (s.version ? `v${s.version}` : "connected") : s?.state ?? "…"}</span></div>
            ))}
            {(live?.mcp ?? []).length > 0 && <div className="pt-1.5 text-[11px] text-faint">MCP servers (start when a tool needs them)</div>}
            {(live?.mcp ?? []).map((m) => (
              <div key={m.id} className="flex items-center justify-between"><span className="flex items-center gap-2 text-mute"><Plug size={11} className="text-faint" />{m.name}</span>
                <span className={m.running ? "text-ok" : "text-faint"}>{m.running ? "running" : m.transport}</span></div>
            ))}
          </div>
        </Section>

        <Section title="Agents" action={<button className="text-[11px] text-faint hover:text-ink" onClick={() => setPage("agents")}>Open</button>}>
          {agentTasks.length === 0 && !approvals ? <div className="text-[12px] text-faint">No agent task running.</div> : (
            <div className="space-y-2">
              {approvals > 0 && <button className="flex w-full items-center gap-2 text-left text-[12px] text-gold" onClick={() => setPage("agents")}><Shield size={12} />{approvals} permission request{approvals > 1 ? "s" : ""} waiting</button>}
              {agentTasks.map((t) => (
                <button key={t.id} className="block w-full text-left" onClick={() => { window.dispatchEvent(new CustomEvent("ge-open-agent-task", { detail: t.id })); setPage("agents"); }}>
                  <div className="flex items-center gap-2 text-[12px]"><Bot size={12} className="text-gold" /><span className="min-w-0 flex-1 truncate">{t.title}</span><span className="text-faint">{t.status}</span></div>
                  <div className="mt-0.5 truncate text-[10.5px] text-faint">{t.phase}{agentModel[t.id] ? ` · ${agentModel[t.id]}` : ""}</div>
                </button>
              ))}
            </div>
          )}
        </Section>

        <Section title="Tasks" action={<button className="text-[11px] text-faint hover:text-ink" onClick={() => setPage("tasks")}>Open</button>}>
          {running.length === 0 ? <div className="text-[12px] text-faint">Nothing running.</div> : (
            <div className="space-y-2.5">
              {running.slice(0, 4).map((t: any) => (
                <button key={t.id} className="block w-full text-left" onClick={() => setPage("tasks")}>
                  <div className="flex items-center gap-2 text-[12px]"><ListChecks size={12} className={t.status === "running" ? "text-gold" : "text-faint"} />
                    <span className="min-w-0 flex-1 truncate">{t.message || t.kind}</span><span className="tabular-nums text-faint">{t.status === "running" ? `${Math.round((t.progress ?? 0) * 100)}%` : "queued"}</span></div>
                  {t.status === "running" && <div className="meter mt-1"><i style={{ width: `${Math.max(2, Math.round((t.progress ?? 0) * 100))}%` }} /></div>}
                  {t.status === "running" && (() => { const a = live?.jobs.active?.find((x) => x.id === t.id); const age = a?.heartbeat ? Math.round(Date.now() / 1000 - a.heartbeat) : null;
                    return a ? <div className={`mt-0.5 text-[10.5px] ${age != null && age > 120 ? "text-warn" : "text-faint"}`}>{a.stage || ""}{age != null ? ` · last update ${age}s ago` : ""}</div> : null; })()}
                </button>
              ))}
            </div>
          )}
        </Section>

        <Section title="Latest outputs" action={<span className="flex gap-2"><button className="text-faint hover:text-ink" title="Images" onClick={() => setPage("image")}><ImageIcon size={12} /></button><button className="text-faint hover:text-ink" title="3D models" onClick={() => setPage("3d")}><Box size={12} /></button></span>}>
          {outputs.length === 0 ? <div className="text-[12px] text-faint">No images yet.</div> : (
            <div className="grid grid-cols-3 gap-1.5">
              {outputs.map((a) => <button key={a.id} onClick={() => setPage("image")} title={a.meta?.prompt}><img src={`/api/assets/${a.id}/file?thumb=192`} loading="lazy" className="aspect-square w-full rounded-md border border-line object-cover" /></button>)}
            </div>
          )}
        </Section>
      </div>
    </aside>
  );
  if (!narrow) return panel;
  return (   // narrow window: keep the rail in place and slide the panel over the page, with a backdrop that closes it
    <>
      {rail}
      <div className="fixed inset-0 z-30 bg-black/30" onClick={() => setRightOpen(false)} />
      {panel}
    </>
  );
}
