import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, CheckCircle2, Loader2, MousePointerClick, RefreshCw, Send, ShieldCheck, Square, X } from "lucide-react";
import { noca, type NocaStatus, type NocaTask, type NocaTaskRow } from "../api";

// NVIDIA NOCA (computer-use agent) in God's Eye. It works only on its own Ubuntu VM ("noca-target"), never on this PC's desktop.
// Nothing is pre-approved: each action NOCA wants to take on the VM waits here for Approve / Deny.

const DONE = new Set(["completed", "succeeded", "failed", "stopped", "cancelled"]);

function text(x: any): string {
  if (x == null) return "";
  if (typeof x === "string") return x;
  return x.message ?? x.summary ?? x.text ?? x.content ?? x.question ?? x.description ?? JSON.stringify(x);
}
function seqOf(e: any): number {
  return Number(e?.seq ?? e?.sequence ?? e?.id ?? 0) || 0;
}
function reqId(r: any): string {
  return String(r?.request_id ?? r?.id ?? r?.requestId ?? "");
}

function StatusCard({ st, loading, reload }: { st: NocaStatus | null; loading: boolean; reload: () => void }) {
  const model = st?.routes?.find((r) => r.alias === "noca/general")?.model;
  const vm = st?.linked_vm || (st?.vms?.[0]?.name ?? "");
  const rows: [string, boolean, string][] = st?.installed ? [
    ["Gateway (OpenShell)", st.gateway?.status === "connected", st.gateway?.status ?? "?"],
    ["Model router", !!st.router?.healthy, model ? `${model} (local Ollama)` : st.router?.healthy ? "running" : "stopped"],
    ["Sandbox", st.sandbox?.state === "ready", st.sandbox?.state ?? "missing"],
    ["Target desktop (VM)", !!st.linked_vm, (st.linked_vm ? `linked: ${st.linked_vm}` : vm ? `${vm}, not linked` : "not registered yet")
      + (st.vm?.state ? ` (${st.vm.state.toLowerCase()})` : "")],
  ] : [];
  return (
    <div className="card p-4">
      <div className="flex items-center gap-2">
        <span className="text-[13px] font-medium">Status</span>
        {st && (st.ready ? <span className="rounded-md bg-ok/15 px-2 py-0.5 text-[11px] text-ok">Ready</span>
          : <span className="rounded-md bg-warn/15 px-2 py-0.5 text-[11px] text-warn">Not ready</span>)}
        <button className="btn btn-ghost ml-auto !py-1 text-xs" onClick={reload} disabled={loading}>
          {loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Check</button>
      </div>
      {loading && <div className="mt-2 text-[12px] text-mute">Checking NOCA (after a restart WSL needs up to a minute to wake up)...</div>}
      {st && !st.installed && <div className="mt-2 text-[12px] text-warn">NOCA is not set up on this PC. Setup files: {st.setup_dir}</div>}
      {rows.length > 0 && (
        <div className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[12px]">
          {rows.map(([k, ok, v]) => (
            <div key={k} className="contents">
              <span className="flex items-center gap-1 text-mute">{ok ? <CheckCircle2 size={12} className="text-ok" /> : <AlertTriangle size={12} className="text-warn" />}{k}</span>
              <span className="truncate">{v}</span>
            </div>
          ))}
        </div>
      )}
      {st?.problems?.length ? <ul className="mt-2 list-disc pl-5 text-[11.5px] text-warn">{st.problems.map((p) => <li key={p}>{p}</li>)}</ul> : null}
      {st?.notes?.length ? <ul className="mt-2 list-disc pl-5 text-[11.5px] text-mute">{st.notes.map((p) => <li key={p}>{p}</li>)}</ul> : null}
      {st?.version && <div className="mt-2 text-[11px] text-faint">{st.version}</div>}
    </div>
  );
}

function TaskView({ id, onChanged }: { id: string; onChanged: () => void }) {
  const [t, setT] = useState<NocaTask | null>(null);
  const [events, setEvents] = useState<any[]>([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [answer, setAnswer] = useState("");
  const after = useRef(0);

  const poll = useCallback(async () => {
    try {
      const r = await noca.task(id, after.current);
      setT(r);
      if (r.events?.length) {
        after.current = Math.max(after.current, ...r.events.map(seqOf));
        setEvents((old) => [...old, ...r.events].slice(-300));
      }
      setErr("");
      if (r.state && DONE.has(r.state)) onChanged();
    } catch (e: any) { setErr(String(e.message ?? e)); }
  }, [id, onChanged]);

  useEffect(() => { after.current = 0; setEvents([]); setT(null); }, [id]);
  useEffect(() => {
    poll();
    const h = setInterval(() => { if (!t?.state || !DONE.has(t.state)) poll(); }, 3000);
    return () => clearInterval(h);
  }, [poll, t?.state]);

  const respond = async (rid: string, decision?: "approve" | "deny", message?: string) => {
    setBusy(rid);
    try { await noca.respond(id, rid, decision, message); setAnswer(""); await poll(); }
    catch (e: any) { setErr(String(e.message ?? e)); }
    finally { setBusy(""); }
  };

  const running = !t?.state || !DONE.has(t.state);
  return (
    <div className="card p-4">
      <div className="flex items-center gap-2">
        <span className="text-[13px] font-medium">Task</span>
        <span className="font-mono text-[11px] text-faint">{id}</span>
        <span className="rounded-md bg-white/5 px-2 py-0.5 text-[11px]">{t?.state ?? "..."}</span>
        {running && <button className="btn btn-ghost ml-auto !py-1 text-xs" disabled={busy === "stop"}
          onClick={async () => { setBusy("stop"); try { await noca.stop(id); await poll(); } catch (e: any) { setErr(String(e.message ?? e)); } finally { setBusy(""); } }}>
          <Square size={12} /> Stop</button>}
      </div>
      {t?.query && <div className="mt-1 text-[12.5px]">{t.query}</div>}
      {err && <div className="mt-2 text-[11.5px] text-bad">{err}</div>}

      {t?.pending?.map((r: any) => {
        const rid = reqId(r);
        const isApproval = !!(r.tool || r.tool_name || r.action || r.decision_options) || r.kind === "approval" || r.type === "approval";
        return (
          <div key={rid} className="mt-3 rounded-md border border-gold/40 bg-gold/5 p-3 text-[12px]">
            <div className="flex items-center gap-1 font-medium text-gold"><ShieldCheck size={13} /> NOCA asks {isApproval ? "for your approval" : "a question"}</div>
            <div className="mt-1 whitespace-pre-wrap">{text(r)}</div>
            {(r.tool ?? r.tool_name) && <div className="mt-1 font-mono text-[11px] text-mute">{r.tool ?? r.tool_name} {r.arguments ? JSON.stringify(r.arguments) : ""}</div>}
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button className="btn btn-gold !py-1 text-xs" disabled={busy === rid} onClick={() => respond(rid, "approve")}><Check size={12} /> Approve</button>
              <button className="btn btn-ghost !py-1 text-xs" disabled={busy === rid} onClick={() => respond(rid, "deny")}><X size={12} /> Deny</button>
              <input className="field !w-64 !py-1 text-xs" placeholder="or answer in words" value={answer} onChange={(e) => setAnswer(e.target.value)} />
              <button className="btn btn-ghost !py-1 text-xs" disabled={busy === rid || !answer.trim()} onClick={() => respond(rid, undefined, answer)}><Send size={12} /> Answer</button>
            </div>
          </div>
        );
      })}

      {(t?.answer || t?.result) && <div className="mt-3 rounded-md bg-white/5 p-3 text-[12px]"><div className="mb-1 font-medium">Result</div>
        <div className="whitespace-pre-wrap">{t.answer ?? text(t.result)}</div></div>}

      <div className="mt-3 max-h-[46vh] overflow-auto rounded-md bg-black/20 p-2 font-mono text-[11px] leading-relaxed">
        {events.length === 0 && <div className="text-faint">{running ? "Waiting for NOCA's first step..." : "No events."}</div>}
        {events.map((e, i) => (
          <div key={`${seqOf(e)}-${i}`} className="border-b border-white/5 py-0.5">
            <span className="text-faint">{seqOf(e)} </span>{e?.summary ? e.summary : <><span className="text-gold">{e?.type ?? e?.kind ?? ""} </span>{text(e?.data ?? e).slice(0, 600)}</>}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function NocaPage() {
  const [st, setSt] = useState<NocaStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [tasks, setTasks] = useState<NocaTaskRow[]>([]);
  const [sel, setSel] = useState<string>("");
  const [q, setQ] = useState("");
  const [err, setErr] = useState("");
  const [starting, setStarting] = useState(false);

  const reload = useCallback(async () => {
    setLoading(true);
    try { setSt(await noca.status()); setErr(""); } catch (e: any) { setErr(String(e.message ?? e)); }
    finally { setLoading(false); }
  }, []);
  const loadTasks = useCallback(async () => { try { setTasks((await noca.tasks()).tasks); } catch { /* ignore */ } }, []);
  useEffect(() => { reload(); loadTasks(); }, [reload, loadTasks]);

  const start = async () => {
    setStarting(true);
    try { const r = await noca.start(q); setQ(""); setSel(r.task_id); await loadTasks(); setErr(""); }
    catch (e: any) { setErr(String(e.message ?? e)); }
    finally { setStarting(false); }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-3 p-5">
      <div className="flex items-center gap-2"><MousePointerClick size={18} className="text-gold" />
        <span className="text-[16px] font-medium">Computer agent</span><span className="text-[12px] text-faint">NVIDIA NOCA, local gemma4</span></div>
      <div className="text-[12px] text-mute">NOCA plans a task, then clicks, types and runs commands on its own Ubuntu desktop (the Hyper-V VM "noca-target"),
        never on this PC. It runs isolated in a sandbox, and every action that changes the VM waits for your Approve here.</div>
      <StatusCard st={st} loading={loading} reload={reload} />
      <div className="card p-4">
        <div className="text-[13px] font-medium">New task</div>
        <textarea className="field mt-2 h-20 w-full text-[13px]" placeholder='e.g. "Open the Files app and tell me what is in the home folder"'
          value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="mt-2 flex items-center gap-2">
          <button className="btn btn-gold !py-1.5 text-xs" disabled={!st?.ready || !q.trim() || starting} onClick={start}
            title={st?.ready ? "" : (st?.problems ?? []).join("\n")}>{starting ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Start</button>
          {!st?.ready && st && <span className="text-[11.5px] text-warn">Starts once the status above is Ready.</span>}
          {err && <span className="text-[11.5px] text-bad">{err}</span>}
        </div>
      </div>
      {tasks.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {tasks.slice(0, 12).map((t) => (
            <button key={t.task_id} className={`rounded-md px-2 py-1 text-[11.5px] ${sel === t.task_id ? "bg-gold/20 text-gold" : "bg-white/5 text-mute"}`}
              onClick={() => setSel(t.task_id)} title={t.query}>{(t.query ?? t.task_id).slice(0, 40)}{t.state ? ` (${t.state})` : ""}</button>
          ))}
        </div>
      )}
      {sel && <TaskView id={sel} onChanged={loadTasks} />}
    </div>
  );
}
