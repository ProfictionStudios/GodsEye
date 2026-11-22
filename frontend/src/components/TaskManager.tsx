import { useEffect, useState } from "react";
import { Box, Check, ChevronDown, ChevronRight, Cpu, Download, ListChecks, Loader2, MessageSquare, RotateCcw, X } from "lucide-react";
import { api, type Task, type TaskDetail } from "../api";
import { useApp } from "../store";
import { modelLabel } from "../models";

const KIND: Record<string, string> = { image: "Image", video: "Video", model3d: "3D model", prompt3d: "Prompt → 3D model", retopo3d: "Game mesh rebuild", edit3d: "3D edit", chat: "Chat answer" };
const dur = (s: number) => (s < 60 ? `${Math.max(0, Math.round(s))}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`);
// the task's end state in words (until 19 Nov 2026 a finished studio task only said "started from a studio page", which read like a status)
const statusWord = (t: Task) => t.status === "done" ? "Completed" : t.status === "cancelled" ? "Cancelled"
  : t.status === "error" ? ((t.error || "").startsWith("Interrupted") ? "Interrupted" : "Failed") : (t.phase || t.status);
const statusClass = (t: Task) => t.status === "done" ? "bg-ok/15 text-ok" : t.status === "error" ? "bg-bad/20 text-bad" : "bg-raised text-faint";

function Models({ t }: { t: Task }) {
  if (!t.models?.length) return null;
  return <span className="text-[11px] text-faint">· {t.models.slice(0, 4).map((m) => modelLabel(m)).join(", ")}</span>;
}

function Outputs({ t }: { t: Task }) {
  const { openIn3D } = useApp();
  if (!t.outputs?.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {t.outputs.map((o, i) => o.type === "model3d"
        ? <button key={i} className="btn !py-0.5 text-[11px]" onClick={() => openIn3D(o.name)}><Box size={12} /> {o.name}</button>
        : <a key={i} className="btn !py-0.5 text-[11px]" href={o.url ?? "#"} target="_blank" rel="noreferrer"><Download size={12} /> {o.type === "unity" ? o.name : o.type}</a>)}
    </div>
  );
}

/** Stages, full log, error and outputs of one task, loaded when you open it. */
function Detail({ id }: { id: string }) {
  const [d, setD] = useState<TaskDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.task(id).then(setD).catch((e) => setErr(e.message)); }, [id]);
  if (err) return <div className="mt-2 text-[11px] text-bad">{err}</div>;
  if (!d) return <div className="mt-2 text-[11px] text-faint"><Loader2 size={11} className="mr-1 inline animate-spin" /> loading</div>;
  return (
    <div className="mt-2 space-y-2 border-t border-line pt-2">
      {d.stages.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {d.stages.map((s, i) => {
            const done = d.status === "done" || i < d.stage;
            const failed = d.status === "error" && i === d.stage;
            return <span key={i} className={`rounded px-1.5 py-0.5 text-[10px] ${failed ? "bg-bad/20 text-bad" : done ? "bg-ok/15 text-ok" : "bg-raised text-faint"}`}>{s}</span>;
          })}
        </div>
      )}
      {d.error && <div className="text-[11px] text-bad">{d.error}</div>}
      <Outputs t={d} />
      {d.log.length > 0 && (
        <div className="max-h-56 overflow-y-auto rounded bg-raised p-2 font-mono text-[10.5px] leading-relaxed">
          {d.log.map((l, i) => <div key={i}><span className="text-faint">{l.time}</span> {l.message}</div>)}
        </div>
      )}
      {d.log.length === 0 && <div className="text-[11px] text-faint">No log was kept for this task (it ran before logs were recorded).</div>}
    </div>
  );
}

export default function TaskManager() {
  const { tasks, setActiveId, setPage, taskCount } = useApp();
  const [now, setNow] = useState(Date.now() / 1000);
  const [open, setOpen] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), 1000); return () => clearInterval(t); }, []);
  const openChat = (cid: string | null) => { if (cid) { setActiveId(cid); setPage("chat"); } };
  const cancel = (id: string) => api.cancelJob(id).catch(() => {});
  const retry = async (id: string) => {
    setRetrying(id); setErr(null);
    try { await api.retryJob(id); } catch (e: any) { setErr(e.message); } finally { setRetrying(null); }
  };

  const ChatLink = ({ t }: { t: { conversation_id: string | null; chat: string | null } }) =>
    t.conversation_id ? <button className="flex items-center gap-1 text-[11px] text-gold hover:underline" onClick={() => openChat(t.conversation_id)}><MessageSquare size={11} /> {t.chat ?? "Open chat"}</button>
      : <span className="text-[11px] text-faint">studio page / Code agent</span>;

  // a plain function, not a component: the page re-renders every second and a component defined in here would remount each time
  const row = (t: Task, n?: number) => {
    const running = t.status === "running";
    return (
      <div key={t.id} className="card p-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[13px] font-bold">
              {n ? <span className="flex h-5 w-5 items-center justify-center rounded-full bg-gold text-[11px] font-semibold text-[color:var(--on-accent)]">{n}</span> : <Loader2 size={14} className="animate-spin text-gold" />}
              {KIND[t.kind] ?? t.kind}
              <span className="text-[11px] font-normal text-faint">{running ? `running ${dur(now - (t.started ?? t.created))}` : `waiting ${dur(now - t.created)}`}</span>
              {t.phase && <span className="rounded bg-gold/15 px-1.5 py-0.5 text-[10px] font-medium text-gold">{t.phase}</span>}
              <Models t={t} />
            </div>
            {t.prompt && <div className="mt-1 truncate text-xs text-mute" title={t.prompt}>“{t.prompt}”</div>}
            <div className="mt-1"><ChatLink t={t} /></div>
          </div>
          <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" onClick={() => cancel(t.id)}><X size={13} /> Cancel</button>
        </div>
        {running && (
          <div className="mt-2">
            <div className="h-1.5 overflow-hidden bg-raised"><div className="h-full bg-gold transition-all" style={{ width: `${Math.max(3, Math.round(t.progress * 100))}%` }} /></div>
            <div className="mt-1 flex justify-between gap-3 text-[11px] text-faint"><span className="truncate">Stage {t.stage + 1}/{t.stages.length}: {t.stages[t.stage] ?? ""} · {t.message}</span><span>{Math.round(t.progress * 100)}%</span></div>
            {t.gpu?.available && <div className="mt-1 flex items-center gap-1 text-[11px] text-faint"><Cpu size={11} /> GPU {t.gpu.util}% · VRAM {(t.gpu.used_mb / 1024).toFixed(1)} / {(t.gpu.total_mb / 1024).toFixed(0)} GB · {t.gpu.temp}°C</div>}
            {t.log_tail && t.log_tail.length > 1 && (
              <div className="mt-1 space-y-0.5 font-mono text-[10.5px] text-faint">{t.log_tail.slice(0, -1).map((l, i) => <div key={i} className="truncate">{l.time} {l.message}</div>)}</div>
            )}
          </div>
        )}
        {!running && <div className="mt-1 text-[11px] text-faint">Starts when the {n === 1 ? "current task" : "tasks above"} finish{n === 1 ? "es" : ""}.</div>}
        <button className="mt-2 flex items-center gap-1 text-[11px] text-mute hover:text-ink" onClick={() => setOpen(open === t.id ? null : t.id)}>
          {open === t.id ? <ChevronDown size={12} /> : <ChevronRight size={12} />} Log and details</button>
        {open === t.id && <Detail id={t.id} />}
      </div>
    );
  };

  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[13px]"><ListChecks size={16} className="text-gold" /><span className="font-medium">Task Manager</span><span className="text-faint">· {taskCount} active</span></header>
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        <div className="mx-auto max-w-3xl space-y-6">
          <p className="text-xs leading-relaxed text-mute">Everything running in any chat, the studio pages and the Code agent, in one place. Image, video and 3D tasks share one GPU, so they run <b className="text-ink">one at a time, oldest first</b>: the task created first always runs first. Chat answers stream alongside. Logs are kept on disk, so finished tasks keep theirs after a restart.</p>
          {err && <div className="card border-bad p-3 text-xs text-bad">{err}</div>}

          <section>
            <div className="label mb-2">Running now ({tasks.running.length + tasks.chats.length})</div>
            <div className="space-y-2">
              {tasks.running.length + tasks.chats.length === 0 && <div className="card p-4 text-xs text-faint">Nothing is running.</div>}
              {tasks.running.map((t) => row(t))}
              {tasks.chats.map((c) => (
                <div key={c.id} className="card p-3">
                  <div className="flex items-center gap-2 text-[13px] font-bold"><Loader2 size={14} className="animate-spin text-gold" /> Chat answer <span className="text-[11px] font-normal text-faint">{dur(now - c.started)} · {modelLabel(c.model)}{c.tool ? ` · using ${c.tool.replace("_", " ")}` : ""}</span></div>
                  <div className="mt-1 truncate text-xs text-mute">“{c.prompt}”</div>
                  <div className="mt-1"><ChatLink t={c} /></div>
                </div>
              ))}
            </div>
          </section>

          <section>
            <div className="label mb-2">Waiting in line ({tasks.queued.length})</div>
            <div className="space-y-2">
              {tasks.queued.length === 0 && <div className="card p-4 text-xs text-faint">Queue is empty.</div>}
              {tasks.queued.map((t) => row(t, t.position ?? undefined))}
            </div>
          </section>

          <section>
            <div className="label mb-2">Recently finished</div>
            <div className="space-y-1">
              {tasks.recent.length === 0 && <div className="text-xs text-faint">Nothing has finished yet.</div>}
              {tasks.recent.map((t) => (
                <div key={t.id} className="bg-surface px-3 py-2 text-xs">
                  <div className="flex items-center justify-between gap-3">
                    <button className="flex min-w-0 items-center gap-2 text-left" onClick={() => setOpen(open === t.id ? null : t.id)}>
                      {open === t.id ? <ChevronDown size={12} className="shrink-0 text-faint" /> : <ChevronRight size={12} className="shrink-0 text-faint" />}
                      {t.status === "done" ? <Check size={13} className="shrink-0 text-ok" /> : <X size={13} className={`shrink-0 ${t.status === "error" ? "text-bad" : "text-faint"}`} />}
                      <span className="font-bold">{KIND[t.kind] ?? t.kind}</span>
                      <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${statusClass(t)}`}>{statusWord(t)}</span>
                      <span className="truncate text-mute">{t.prompt || t.error || t.status}</span>
                    </button>
                    <span className="flex shrink-0 items-center gap-3 text-faint">
                      {t.finished && t.started ? dur(t.finished - t.started) : ""}
                      {t.can_recover && (
                        <button className="btn !py-0.5 text-[11px]" disabled={retrying === t.id} title="Rebuild the model from the mesh Davency already generated (nothing is generated again)"
                          onClick={async () => { setRetrying(t.id); setErr(null); try { await api.recoverJob(t.id); } catch (e: any) { setErr(e.message); } finally { setRetrying(null); } }}>
                          {retrying === t.id ? <Loader2 size={12} className="animate-spin" /> : <RotateCcw size={12} />} Recover</button>
                      )}
                      {(t.status === "error" || t.status === "cancelled") && (
                        <button className="btn !py-0.5 text-[11px]" disabled={retrying === t.id} onClick={() => retry(t.id)} title="Run it again with the same request">
                          {retrying === t.id ? <Loader2 size={12} className="animate-spin" /> : <RotateCcw size={12} />} Retry</button>
                      )}
                      <ChatLink t={t} />
                    </span>
                  </div>
                  {t.status === "error" && t.error && open !== t.id && <div className="mt-1 truncate pl-9 text-[11px] text-bad" title={t.error}>{t.error}</div>}
                  {t.model_name && (
                    <div className={`mt-1 pl-9 text-[11px] ${t.model_deleted ? "text-warn" : "text-faint"}`}>
                      {t.model_deleted ? `model ${t.model_name}: its files were since deleted from the 3D library${t.can_recover ? " (Recover rebuilds it from the generated mesh)" : ""}`
                        : `model ${t.model_name} is in the 3D library`}
                    </div>
                  )}
                  {open === t.id && <div className="pl-5"><Detail id={t.id} /></div>}
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
