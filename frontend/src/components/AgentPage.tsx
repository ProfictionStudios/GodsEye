import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUp, Bot, Check, ChevronDown, ChevronRight, Copy, Download, FolderOpen, Loader2, Paperclip, Pause, Play, RotateCcw, Shield, Square, Trash2, Undo2, X,
} from "lucide-react";
import { api } from "../api";
import { AGENT_LABEL, core, STATUS_TONE, taskEvents, type RegModel, type Task, type TaskEvent, type TaskRow } from "../coreApi";
import { useApp } from "../store";
import { EFFORTS } from "../models";
import { Markdown } from "./Chat";
import { Pill, ago } from "./settings/parts";
import { Toggle } from "./ui";

const AGENTS = ["auto", "main", "reasoning", "coding", "research", "vision", "threed"];
const FINAL = ["done", "incomplete", "failed", "cancelled"];

function Collapse({ title, children, open: o0 = false, right }: { title: React.ReactNode; children: React.ReactNode; open?: boolean; right?: React.ReactNode }) {
  const [open, setOpen] = useState(o0);
  return (
    <div className="rounded-lg border border-line">
      <div className="flex cursor-pointer items-center gap-2 px-3 py-2 text-[12.5px]" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={13} className="text-faint" /> : <ChevronRight size={13} className="text-faint" />}
        <div className="min-w-0 flex-1 truncate">{title}</div>{right}
      </div>
      {open && <div className="border-t border-line px-3 py-2">{children}</div>}
    </div>
  );
}

function exportMd(t: Task): string {
  const L = [`# ${t.title}`, "", `Status: ${t.status} · verification: ${t.result?.verification ?? "-"} · ${new Date(t.created * 1000).toLocaleString()}`, "", "## Request", "", t.request, ""];
  if (t.requirements?.length) L.push("## Requirements", "", ...t.requirements.map((r) => `- ${r}`), "");
  L.push("## Steps", "");
  for (const s of t.steps) {
    L.push(`### ${s.idx + 1}. ${s.title} (${AGENT_LABEL[s.agent] ?? s.agent} agent, ${s.model ?? "?"}) - ${s.status}`, "");
    if (s.evidence?.changed?.length) L.push(`Files changed: ${s.evidence.changed.join(", ")}`, "");
    if (s.evidence?.changed?.length) L.push(`Verification: ${s.evidence.verified === true ? "passed" : s.evidence.verified === false ? "FAILED" : "not run"}`, "");
    if (s.verdict) L.push(`QA (${s.verdict.model}): ${s.verdict.verdict}${s.verdict.self_review ? " (same model as the work: weaker check)" : ""}`, "");
    if (s.output) L.push(s.output, "");
  }
  if (t.result?.answer) L.push("## Answer", "", t.result.answer, "");
  return L.join("\n");
}

function Composer({ onCreated, models }: { onCreated: (t: Task) => void; models: RegModel[] }) {
  const { settings } = useApp();
  const [text, setText] = useState("");
  const [agent, setAgent] = useState("auto");
  const [model, setModel] = useState("");
  const [root, setRoot] = useState<string>(() => { try { return localStorage.getItem("ge-agent-root") || ""; } catch { return ""; } });
  const [edit, setEdit] = useState(false);
  const [web, setWeb] = useState<boolean>(!!settings.internet);
  const [cmds, setCmds] = useState(true);
  const [verify, setVerify] = useState(true);
  const [plan, setPlan] = useState("auto");
  const [effort, setEffort] = useState(2);
  const [images, setImages] = useState<{ id: string; name: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const folders: string[] = settings.code_recent ?? [];
  useEffect(() => { try { localStorage.setItem("ge-agent-root", root); } catch { /* ignore */ } }, [root]);
  const go = async () => {
    if (!text.trim() || busy) return;
    setBusy(true); setErr("");
    try {
      const t = await core.submit(text.trim(), { agent, model: model || undefined, root: root || undefined, edit, web, cmds, verify, plan, effort, images: images.map((i) => i.id) });
      setText(""); setImages([]); onCreated(t);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const chat = models.filter((m) => !m.embedding && m.enabled);
  return (
    <div className="card p-3">
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} placeholder="Describe the task. Agents plan it, do it with tools, check it independently and report what really happened."
        className="w-full resize-y bg-transparent text-[14px] outline-none placeholder:text-faint"
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go(); } }} />
      {images.length > 0 && <div className="mb-2 flex flex-wrap gap-1">{images.map((i) => <Pill key={i.id}>{i.name} <button className="ml-1" onClick={() => setImages(images.filter((x) => x.id !== i.id))}><X size={10} /></button></Pill>)}</div>}
      <div className="flex flex-wrap items-center gap-2 text-[12px] text-mute">
        <select className="input !py-1 !text-[12px]" value={agent} onChange={(e) => setAgent(e.target.value)} title="Which agent leads (Auto: the orchestrator decides)">
          {AGENTS.map((a) => <option key={a} value={a}>{a === "auto" ? "Agent: Auto" : `Agent: ${AGENT_LABEL[a]}`}</option>)}
        </select>
        <select className="input !py-1 !text-[12px]" value={model} onChange={(e) => setModel(e.target.value)} title="Model for the working agents (QA always picks a different one when it can)">
          <option value="">Model: Auto routing</option>
          {chat.map((m) => <option key={m.key} value={m.key}>{m.key}</option>)}
        </select>
        <select className="input max-w-[220px] !py-1 !text-[12px]" value={root} onChange={(e) => setRoot(e.target.value)} title="Project folder (opened in the Code tab)">
          <option value="">No project folder</option>
          {folders.map((f) => <option key={f} value={f}>{f}</option>)}
        </select>
        <select className="input !py-1 !text-[12px]" value={plan} onChange={(e) => setPlan(e.target.value)} title="Planning">
          <option value="auto">Plan: when needed</option><option value="always">Plan: always</option><option value="never">Plan: one step</option>
        </select>
        <select className="input !py-1 !text-[12px]" value={effort} onChange={(e) => setEffort(+e.target.value)} title="Thinking level">
          {EFFORTS.slice(0, 6).map((x, i) => <option key={x.name} value={i}>Thinking: {x.name}</option>)}
        </select>
        <label className="flex items-center gap-1.5" title="Let agents change files without asking first (originals are backed up)"><Toggle on={edit} onChange={setEdit} label="Edit files" />Edit</label>
        <label className="flex items-center gap-1.5" title="Web search and page reading"><Toggle on={web} onChange={setWeb} label="Web" />Web</label>
        <label className="flex items-center gap-1.5" title="Commands (each one asks first)"><Toggle on={cmds} onChange={setCmds} label="Commands" />Commands</label>
        <label className="flex items-center gap-1.5" title="Independent quality check by another model"><Toggle on={verify} onChange={setVerify} label="Check" />Check</label>
        <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={async (e) => {
          for (const f of Array.from(e.target.files ?? [])) { try { const u = await api.upload(f); setImages((x) => [...x, { id: u.id, name: f.name }]); } catch (er: any) { setErr(er.message); } }
          e.target.value = "";
        }} />
        <button className="btn-ghost btn !p-1.5" title="Attach images" onClick={() => fileRef.current?.click()}><Paperclip size={14} /></button>
        <div className="flex-1" />
        <button className="btn btn-gold !py-1.5" disabled={!text.trim() || busy} onClick={go}>{busy ? <Loader2 size={14} className="animate-spin" /> : <ArrowUp size={14} />} Run</button>
      </div>
      {!folders.length && <div className="mt-2 text-[11.5px] text-faint">To let agents work on code, open the project folder in the Code tab once; it then appears here.</div>}
      {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
    </div>
  );
}

function EventLine({ e }: { e: TaskEvent }) {
  const d = e.data || {};
  const who = d.agent ? <span className="text-faint">[{AGENT_LABEL[d.agent] ?? d.agent}]</span> : null;
  const t = new Date((e.ts ?? 0) * 1000).toLocaleTimeString();
  let body: React.ReactNode = null;
  switch (e.type) {
    case "model": body = <>{who} model <b>{d.key}</b> <span className="text-faint">· {d.reason}</span>{d.self_review && <Pill tone="warn">same model as the work</Pill>}</>; break;
    case "hardware": body = <>{who} context {Number(d.ctx).toLocaleString()} tokens{d.plan?.mode && d.plan.mode !== "remote" ? ` · ${d.plan.mode === "gpu" ? "all on the GPU" : d.plan.mode === "gpu+ram" ? `${d.plan.ram_gb} GB in system RAM` : d.plan.mode}` : ""}{d.notes?.length ? ` · ${d.notes.join("; ")}` : ""}</>; break;
    case "tool_start": return null;
    case "tool": body = <>{who} <span className={d.ok ? "text-ok" : "text-bad"}>{d.ok ? "✓" : "✗"}</span> <code>{d.name}</code> {d.summary}{d.decision && !["auto", "once", "always"].includes(d.decision) ? <span className="text-warn"> ({d.decision})</span> : null}{d.seconds != null ? <span className="text-faint"> · {d.seconds}s</span> : null}
      {d.diff && <pre className="mt-1 max-h-48 overflow-auto rounded bg-raised p-2 text-[11px]">{d.diff}</pre>}
      {d.output && !d.diff && <pre className="mt-1 max-h-40 overflow-auto rounded bg-raised p-2 text-[11px]">{String(d.output).slice(-2500)}</pre>}</>; break;
    case "tool_live": body = <>{who} <Loader2 size={11} className="inline animate-spin" /> {d.summary}</>; break;
    case "understood": body = <>understood: <b>{d.complexity}</b> task for the {AGENT_LABEL[d.agent] ?? d.agent} agent{d.chosen_by_user ? " (your choice)" : ""} · {d.summary}{d.fallback ? <span className="text-warn"> (read by rules: {d.fallback})</span> : null}</>; break;
    case "context": body = <>memory and retrieval: {d.sources?.length ? d.sources.map((s: any) => `${s.kind}: ${s.source}${s.line ? ":" + s.line : ""}`).join(" · ") : "nothing relevant found"}</>; break;
    case "plan": body = <>plan: {d.steps?.length} step{d.steps?.length === 1 ? "" : "s"}</>; break;
    case "step": body = <>step {d.idx + 1}: <Pill tone={STATUS_TONE[d.status] ?? "mute"}>{d.status}</Pill>{d.attempt > 1 ? ` attempt ${d.attempt}` : ""}{d.verdict ? <> QA <Pill tone={STATUS_TONE[d.verdict] ?? "mute"}>{d.verdict}</Pill></> : null}{d.error ? <span className="text-bad"> {d.error}</span> : null}</>; break;
    case "verdict": body = <>{d.idx == null ? "final check" : `QA of step ${d.idx + 1}`}: <Pill tone={STATUS_TONE[d.verdict] ?? "mute"}>{d.verdict}</Pill> <span className="text-faint">by {d.model}</span>{d.self_review && <Pill tone="warn">self-review</Pill>}{(d.defects?.length || d.missing?.length) ? <div className="mt-1 text-[11.5px] text-mute">{[...(d.defects ?? []).map((x: string) => "defect: " + x), ...(d.missing ?? []).map((x: string) => "missing: " + x)].map((x) => <div key={x}>· {x}</div>)}</div> : null}</>; break;
    case "correct": body = <>correcting step {d.idx + 1} with the check's findings</>; break;
    case "approval": body = <>asked: {d.detail}</>; break;
    case "approval_done": body = <>answer: {d.decision}</>; break;
    case "compressed": body = <>{who} compressed {d.compressed} older messages to stay inside {Number(d.ctx).toLocaleString()} tokens</>; break;
    case "oom": body = <span className="text-warn">{who} {d.text}</span>; break;
    case "retry": body = <span className="text-warn">{who} retry {d.attempt}: {d.error}</span>; break;
    case "nudge": body = <span className="text-warn">{who} {d.text}</span>; break;
    case "auto_verify": body = <>{who} verifying the changes ({d.tool})</>; break;
    case "delegate": body = <>{AGENT_LABEL[d.from]} → {AGENT_LABEL[d.to]}: {d.task}</>; break;
    case "resumed": body = <>{who} resumed from the checkpoint ({d.messages} messages)</>; break;
    case "interrupted": body = <span className="text-warn">interrupted: {d.reason}</span>; break;
    case "warning": body = <span className="text-warn">{d.text}</span>; break;
    case "error": body = <span className="text-bad">error: {d.error}</span>; break;
    case "status": body = <>status <Pill tone={STATUS_TONE[d.status] ?? "mute"}>{d.status}</Pill> <span className="text-faint">{d.phase}</span></>; break;
    case "undo": body = <>step {d.idx + 1}: changes undone</>; break;
    case "result": return null;
    case "usage": return null;
    case "todos": body = <>{who} plan: {(d.items ?? []).map((i: any) => `${i.status === "completed" ? "✓" : i.status === "in_progress" ? "▶" : "·"} ${i.content}`).join("  ")}</>; break;
    default: body = <>{e.type} {JSON.stringify(d).slice(0, 200)}</>;
  }
  return <div className="flex gap-2 border-t border-line/60 py-1 text-[12px] first:border-t-0"><span className="w-16 shrink-0 tabular-nums text-faint">{t}</span><div className="min-w-0 flex-1 break-words">{body}</div></div>;
}

function TaskView({ id, onDeleted }: { id: string; onDeleted: () => void }) {
  const [t, setT] = useState<Task | null>(null);
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [live, setLive] = useState<{ agent: string; text: string; thinking: string } | null>(null);
  const [answer, setAnswer] = useState("");
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState(false);
  const reloadT = useRef<number | null>(null);
  const lastN = useRef(0);
  const [gen, setGen] = useState(0);   // bumped after Resume / Retry: the event stream reconnects from the last event seen
  const reload = useCallback(() => core.task(id).then(setT).catch((e) => setErr(e.message)), [id]);
  const soon = useCallback(() => { if (reloadT.current) return; reloadT.current = window.setTimeout(() => { reloadT.current = null; reload(); }, 400); }, [reload]);
  useEffect(() => {
    if (gen === 0) { setT(null); setEvents([]); setLive(null); setAnswer(""); setErr(""); lastN.current = 0; }
    reload();
    let stop = () => {};
    let alive = true;
    const connect = (after: number) => {
      stop = taskEvents(id, after, (e) => {
        if (e.n) lastN.current = Math.max(lastN.current, e.n);
        if (e.type === "token" || e.type === "thinking") {
          setLive((l) => { const agent = e.data.agent; const base = l && l.agent === agent ? l : { agent, text: "", thinking: "" }; return e.type === "token" ? { ...base, text: base.text + e.data.text } : { ...base, thinking: base.thinking + e.data.text }; });
          return;
        }
        if (e.type === "answer_token") { setAnswer((a) => a + e.data.text); return; }
        if (e.type === "model" || e.type === "tool") setLive(null);
        setEvents((x) => (e.n && x.some((y) => y.n === e.n) ? x : [...x, e]));
        soon();
      }, () => { if (alive) reload(); });
    };
    connect(lastN.current);
    return () => { alive = false; stop(); };
  }, [id, gen, reload, soon]);
  useEffect(() => { if (!t || FINAL.includes(t.status)) return; const i = window.setInterval(reload, 5000); return () => window.clearInterval(i); }, [t?.status, reload]);
  const act = async (a: "pause" | "resume" | "retry" | "cancel") => {
    try { await core.action(id, a); await reload(); if (a === "resume" || a === "retry") { setAnswer(""); setGen((g) => g + 1); } } catch (e: any) { setErr(e.message); }
  };
  if (!t) return <div className="p-6 text-faint">{err || <Loader2 size={16} className="animate-spin" />}</div>;
  const running = t.running || ["running", "waiting", "queued"].includes(t.status);
  const res = t.result;
  return (
    <div className="space-y-3">
      <div className="card p-4">
        <div className="flex flex-wrap items-start gap-2">
          <div className="min-w-0 flex-1"><div className="text-[15px] font-medium">{t.title}</div>
            <div className="mt-0.5 text-[11.5px] text-faint">{new Date(t.created * 1000).toLocaleString()}{t.root ? ` · ${t.root}` : ""}{res?.seconds ? ` · ${Math.round(res.seconds)} s` : ""} · {t.phase}</div></div>
          <Pill tone={STATUS_TONE[t.status] ?? "mute"}>{t.status}</Pill>
          {res?.verification && <Pill tone={STATUS_TONE[res.verification] ?? "mute"} title="Independent check of the whole task">check: {res.verification}</Pill>}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {running && <button className="btn !py-1 text-xs" onClick={() => act("pause")}><Pause size={13} /> Pause</button>}
          {running && <button className="btn !py-1 text-xs" onClick={() => act("cancel")}><Square size={13} /> Cancel</button>}
          {["paused", "interrupted"].includes(t.status) && !t.running && <button className="btn btn-gold !py-1 text-xs" onClick={() => act("resume")}><Play size={13} /> Resume</button>}
          {["failed", "incomplete"].includes(t.status) && !t.running && <button className="btn !py-1 text-xs" onClick={() => act("retry")}><RotateCcw size={13} /> Retry failed steps</button>}
          {res?.answer && <button className="btn !py-1 text-xs" onClick={() => { navigator.clipboard.writeText(res.answer); setCopied(true); window.setTimeout(() => setCopied(false), 1500); }}>{copied ? <Check size={13} /> : <Copy size={13} />} Copy answer</button>}
          <button className="btn !py-1 text-xs" onClick={() => { const b = new Blob([exportMd(t)], { type: "text/markdown" }); const a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = `${t.title.slice(0, 40).replace(/[^\w-]+/g, "_")}.md`; a.click(); }}><Download size={13} /> Export</button>
          {!running && <button className="btn !py-1 text-xs" onClick={async () => { if (confirm("Delete this task and its log? Files it changed are not touched.")) { await core.remove(id); onDeleted(); } }}><Trash2 size={13} /> Delete</button>}
        </div>
        {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
        {t.error && <div className="mt-2 text-[12px] text-bad">{t.error}</div>}
      </div>

      {t.approvals.map((a) => (
        <div key={a.id} className="card border-gold/50 p-4">
          <div className="mb-1 flex items-center gap-2 text-[13px] font-medium"><Shield size={14} className="text-gold" /> Permission needed: {a.kind}</div>
          <div className="whitespace-pre-wrap break-words text-[12.5px] text-mute">{a.detail}</div>
          {a.args && Object.keys(a.args).length > 0 && a.kind !== "command" && <pre className="mt-1 max-h-32 overflow-auto rounded bg-raised p-2 text-[11px]">{JSON.stringify(a.args, null, 1).slice(0, 1500)}</pre>}
          <div className="mt-2 flex gap-2">
            <button className="btn btn-gold !py-1 text-xs" onClick={() => core.decide(a.id, "once").then(reload)}>Allow once</button>
            {a.always_key && <button className="btn !py-1 text-xs" onClick={() => core.decide(a.id, "always").then(reload)} title={`Remember: ${a.always_key}`}>Always allow</button>}
            <button className="btn !py-1 text-xs" onClick={() => core.decide(a.id, "deny").then(reload)}>Deny</button>
          </div>
        </div>
      ))}

      <div className="card p-4">
        <div className="label mb-1">Request</div>
        <div className="whitespace-pre-wrap text-[13px] text-mute">{t.request}</div>
        {t.requirements?.length ? (<><div className="label mb-1 mt-3">Requirements (checked independently)</div><ul className="list-disc space-y-0.5 pl-5 text-[12.5px] text-mute">{t.requirements.map((r) => <li key={r}>{r}</li>)}</ul></>) : null}
      </div>

      {t.steps.length > 0 && (
        <div className="card space-y-2 p-4">
          <div className="label">Steps</div>
          {t.steps.map((s) => {
            const ev = s.evidence || {};
            return (
              <Collapse key={s.id} open={s.status === "running"} title={<span className="flex items-center gap-2"><span className="text-faint">{s.idx + 1}.</span><span className="truncate">{s.title}</span><Pill>{AGENT_LABEL[s.agent] ?? s.agent}</Pill>{s.model && <span className="text-[11px] text-faint">{s.model}</span>}</span>}
                right={<span className="flex items-center gap-1">{s.status === "running" && <Loader2 size={12} className="animate-spin text-gold" />}{s.attempts > 1 && <span className="text-[11px] text-faint">try {s.attempts}</span>}<Pill tone={STATUS_TONE[s.status] ?? "mute"}>{s.status}</Pill>{s.verdict && <Pill tone={STATUS_TONE[s.verdict.verdict] ?? "mute"} title={`QA by ${s.verdict.model}`}>QA {s.verdict.verdict}</Pill>}</span>}>
                <div className="space-y-2 text-[12.5px]">
                  {s.acceptance && <div className="text-faint">Acceptance: {s.acceptance}</div>}
                  {ev.reason && <div className="text-faint">Model: {ev.model} · {ev.reason}</div>}
                  {ev.changed_all?.length > 0 && <div className="flex flex-wrap items-center gap-2">Files changed: {ev.changed_all.map((f: string) => <code key={f}>{f}</code>)}
                    {ev.undo_all?.length > 0 && <button className="btn !py-0.5 text-[11px]" onClick={async () => { if (confirm("Restore these files to how they were before this step?")) { await core.undo(id, s.idx); reload(); } }}><Undo2 size={12} /> Undo</button>}</div>}
                  {ev.changed_all?.length > 0 && <div>Verification: {ev.verified === true ? <span className="text-ok">passed</span> : ev.verified === false ? <span className="text-bad">FAILED</span> : <span className="text-faint">not run (no build/test command)</span>}</div>}
                  {ev.verify_output && <pre className="max-h-40 overflow-auto rounded bg-raised p-2 text-[11px]">{ev.verify_output}</pre>}
                  {s.verdict && <div>QA ({s.verdict.model}{s.verdict.self_review ? ", same model as the work: weaker check" : ""}): <b>{s.verdict.verdict}</b>
                    {(s.verdict.requirements ?? []).map((r: any, i: number) => <div key={i} className="text-mute">{r.met ? "✓" : "✗"} {r.text} <span className="text-faint">{r.evidence}</span></div>)}
                    {(s.verdict.defects ?? []).map((d: string) => <div key={d} className="text-bad">defect: {d}</div>)}</div>}
                  {s.output && <div className="rounded-lg bg-raised/50 p-2"><Markdown text={s.output} /></div>}
                  {ev.diffs?.length > 0 && <Collapse title={`Diffs (${ev.diffs.length})`}><pre className="max-h-72 overflow-auto text-[11px]">{ev.diffs.join("\n\n")}</pre></Collapse>}
                </div>
              </Collapse>
            );
          })}
        </div>
      )}

      {live && running && (
        <div className="card p-4">
          <div className="label mb-1 flex items-center gap-2"><Loader2 size={12} className="animate-spin" /> {AGENT_LABEL[live.agent] ?? live.agent} agent is writing</div>
          {live.thinking && <Collapse title={`Thinking (${live.thinking.length.toLocaleString()} characters)`}><div className="max-h-60 overflow-auto whitespace-pre-wrap text-[12px] text-faint">{live.thinking.slice(-6000)}</div></Collapse>}
          {live.text && <div className="mt-2"><Markdown text={live.text} streaming /></div>}
        </div>
      )}

      {(res?.answer || answer) && (
        <div className="card p-4">
          <div className="label mb-2">Result</div>
          <Markdown text={res?.answer || answer} streaming={!res?.answer} />
          {res?.final_verdict && res.steps?.length > 1 && <div className="mt-3 text-[12px] text-mute">Final check by {res.final_verdict.model}: <b>{res.final_verdict.verdict}</b>{res.final_verdict.self_review ? " (same model as the work)" : ""}
            {(res.final_verdict.missing ?? []).map((m: string) => <div key={m} className="text-warn">missing: {m}</div>)}</div>}
        </div>
      )}

      <Collapse open={running} title={`Activity (${events.length} events, ${t.tool_calls.length} tool calls)`}>
        <div className="max-h-[480px] overflow-auto">{events.map((e, i) => <EventLine key={`${e.n}-${i}`} e={e} />)}</div>
      </Collapse>
    </div>
  );
}

export default function AgentPage() {
  const [rows, setRows] = useState<TaskRow[]>([]);
  const [sel, setSel] = useState<string | null>(() => { try { return localStorage.getItem("ge-agent-task"); } catch { return null; } });
  const [models, setModels] = useState<RegModel[]>([]);
  const [q, setQ] = useState("");
  const load = useCallback(() => core.tasks(80).then((r) => setRows(r.tasks)).catch(() => {}), []);
  useEffect(() => { load(); const i = window.setInterval(load, 3000); return () => window.clearInterval(i); }, [load]);
  useEffect(() => { core.models().then((r) => setModels(r.models)).catch(() => {}); }, []);
  useEffect(() => { try { sel ? localStorage.setItem("ge-agent-task", sel) : localStorage.removeItem("ge-agent-task"); } catch { /* ignore */ } }, [sel]);
  useEffect(() => {   // the right panel opens a task here
    const on = (e: Event) => setSel((e as CustomEvent).detail as string);
    window.addEventListener("ge-open-agent-task", on);
    return () => window.removeEventListener("ge-open-agent-task", on);
  }, []);
  const shown = useMemo(() => rows.filter((r) => !q || r.title.toLowerCase().includes(q.toLowerCase())), [rows, q]);
  return (
    <div className="flex min-w-0 flex-1">
      <aside className="flex w-64 shrink-0 flex-col border-r border-line">
        <div className="flex items-center gap-2 px-3 pb-2 pt-4"><Bot size={16} className="text-gold" /><span className="text-[14px] font-medium">Agents</span><div className="flex-1" />
          <button className="btn-ghost btn !px-2 !py-1 text-[12px]" onClick={() => setSel(null)}>New task</button></div>
        <div className="px-3 pb-2"><input className="input w-full !py-1 !text-[12px]" placeholder="Search tasks" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <div className="min-h-0 flex-1 overflow-auto px-2 pb-3">
          {shown.map((r) => (
            <button key={r.id} onClick={() => setSel(r.id)} className={`mb-0.5 w-full rounded-lg px-2 py-1.5 text-left transition-colors ${sel === r.id ? "bg-raised" : "hover:bg-surface"}`}>
              <div className="flex items-center gap-1.5"><span className="min-w-0 flex-1 truncate text-[12.5px]">{r.title}</span>{r.running && <Loader2 size={11} className="animate-spin text-gold" />}</div>
              <div className="mt-0.5 flex items-center gap-1 text-[10.5px] text-faint"><Pill tone={STATUS_TONE[r.status] ?? "mute"}>{r.status}</Pill>{r.verification && r.verification !== "unverified" && <Pill tone={STATUS_TONE[r.verification] ?? "mute"}>{r.verification}</Pill>}<span className="truncate">{ago(r.updated)}</span></div>
            </button>
          ))}
          {!shown.length && <div className="px-2 text-[12px] text-faint">No tasks yet.</div>}
        </div>
      </aside>
      <div className="min-w-0 flex-1 overflow-auto">
        <div className="mx-auto max-w-4xl space-y-3 p-5">
          {!sel && (
            <>
              <div className="pt-6"><div className="text-[22px] font-medium">What should the agents do?</div>
                <div className="mt-1 text-[13px] text-faint">The orchestrator reads the request, finds what is relevant in memory and the project, plans it, gives each step to a specialist
                  (coding, reasoning, research, vision, 3D), has another model check the work, and reports what was done, with the evidence. <FolderOpen size={12} className="inline" /> Tasks survive restarts and can be paused and resumed.</div></div>
              <Composer models={models} onCreated={(t) => { setSel(t.id); load(); }} />
            </>
          )}
          {sel && <TaskView key={sel} id={sel} onDeleted={() => { setSel(null); load(); }} />}
        </div>
      </div>
    </div>
  );
}
