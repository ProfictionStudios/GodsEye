import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { aim, type AgentsState } from "../../aimApi";
import { SwitchRow } from "../ui";
import { Card, Pill } from "./parts";

export default function RoutingPanel() {
  const [st, setSt] = useState<AgentsState | null>(null);
  const [text, setText] = useState("");
  const [prev, setPrev] = useState<any>(null);
  const [err, setErr] = useState("");
  const load = () => aim.agents().then(setSt).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  if (!st) return <Card title="Automatic AI routing">{err ? <div className="text-sm text-bad">{err}</div> : <Loader2 size={16} className="animate-spin text-faint" />}</Card>;
  const r = st.routing;
  const set = async (task: string, pid: string) => { try { await aim.routing({ [task]: pid || null }); await load(); } catch (e: any) { setErr(e.message); } };
  return (
    <>
      <Card title="Automatic AI routing">
        <p className="mb-3 text-[12px] leading-relaxed text-faint">Off: every chat request goes to the active agent. On: each request is sorted into a task by the keyword rules below and sent to the first available provider in that task's list.
          A task you set by hand always wins. Every reply says which provider answered and why. A weaker model is never chosen silently: if the provider you set is unavailable, you get the error.</p>
        <SwitchRow title="Automatic routing" hint="Pick the provider per task" on={r.auto_routing} onChange={async (v) => setSt(await aim.settings({ auto_routing: v }))} />
        <SwitchRow title="Automatic fallback" hint="When a provider fails, try the next available one (the reply says so). Off: you see the error and decide." on={r.fallback} onChange={async (v) => setSt(await aim.settings({ fallback: v }))} />
        {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
      </Card>
      <Card title="Agent tasks">
        <div className="space-y-2">
          {r.agent_tasks.map((t) => (
            <div key={t.task} className="row">
              <div className="min-w-0"><div className="text-[13px] text-ink">{t.name}</div><div className="text-[11px] text-faint">Automatic: {t.rule}</div></div>
              <select className="field !w-56" value={t.override ?? ""} onChange={(e) => set(t.task, e.target.value)}>
                <option value="">Automatic / active agent</option>
                {st.providers.map((p) => <option key={p.id} value={p.id}>{p.name}{p.blocked ? " (local-only)" : ""}</option>)}
              </select>
            </div>))}
        </div>
        <div className="mt-4 flex gap-2">
          <input className="field" placeholder="Try a request, e.g. 'write a MonoBehaviour that opens a door'" value={text} onChange={(e) => setText(e.target.value)} />
          <button className="btn text-xs" disabled={!text.trim()} onClick={async () => setPrev(await aim.preview(text))}>Which provider?</button>
        </div>
        {prev && <div className="mt-2 text-[12px] text-mute">Task <b className="text-ink">{prev.task_name}</b> → <b className="text-ink">{st.providers.find((p) => p.id === prev.provider)?.name ?? prev.provider}</b> <Pill>{prev.how}</Pill> <span className="text-faint">{prev.reason}</span>{!prev.available && <span className="text-bad"> · not available</span>}</div>}
      </Card>
      <Card title="Always local (not agent tasks)">
        <div className="space-y-1.5">{r.fixed_tasks.map((t) => <div key={t.task} className="flex gap-3 border-t border-line py-1.5 text-[12px] first:border-t-0"><span className="w-44 shrink-0 text-ink">{t.name}</span><span className="text-mute">{t.backend}</span></div>)}</div>
      </Card>
    </>
  );
}
