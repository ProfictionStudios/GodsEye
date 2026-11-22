import { useCallback, useEffect, useState } from "react";
import { Download, Eye, Loader2 } from "lucide-react";
import { core } from "../../coreApi";
import { Card, Pill, ago } from "./parts";
import { Toggle } from "../ui";

export default function AgentSkills() {
  const [data, setData] = useState<{ skills: any[]; folder: string } | null>(null);
  const [view, setView] = useState<{ id: string; text: string } | null>(null);
  const [src, setSrc] = useState({ repo: "", name: "" });
  const [plan, setPlan] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const load = useCallback(() => core.skills().then(setData).catch((e) => setMsg({ ok: false, text: e.message })), []);
  useEffect(() => { load(); }, [load]);
  const run = async (k: string, fn: () => Promise<any>, ok: (r: any) => string) => {
    setBusy(k); setMsg(null);
    try { const r = await fn(); setMsg({ ok: true, text: ok(r) }); await load(); return r; } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  return (
    <>
      <Card title="Agent skills">
        <p className="mb-3 text-[12px] text-faint">Skills are folders with a SKILL.md (the Agent Skills format used by skills.sh). An agent sees the enabled skills that match its task
          by name and description, and reads one when it needs it. Scripts in a skill never run on their own: running anything still asks you. Folder: <code>{data?.folder}</code></p>
        {(data?.skills ?? []).map((s) => (
          <div key={s.id} className="flex items-start gap-3 border-t border-line py-2 text-[12.5px]">
            <div className="min-w-0 flex-1"><div className="flex items-center gap-2 text-ink">{s.name}{s.source ? <Pill tone="gold">third-party</Pill> : <Pill>local</Pill>}</div>
              <div className="text-mute">{s.description}</div>
              <div className="text-[10.5px] text-faint">{s.files.length} files{s.source ? ` · from ${s.source}` : ""}{s.installed ? ` · installed ${ago(s.installed)}` : ""}</div></div>
            <button className="btn !px-2 !py-0.5 text-[11px]" onClick={() => core.skill(s.id).then(setView)}><Eye size={12} /> Read</button>
            <Toggle on={s.enabled} onChange={(v) => run("en" + s.id, () => core.skillEnable(s.id, v), () => `${s.name} ${v ? "enabled" : "disabled"}`)} label="Enabled" />
          </div>
        ))}
        {!data?.skills?.length && <div className="text-[12px] text-faint">No skills yet. Put a skill folder in the folder above, or install one from skills.sh below.</div>}
        {view && <div className="mt-3 rounded-lg border border-line p-3"><div className="mb-1 flex items-center justify-between"><b className="text-[12.5px]">{view.id}/SKILL.md</b><button className="text-[11px] text-faint" onClick={() => setView(null)}>close</button></div>
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap text-[11.5px] text-mute">{view.text}</pre></div>}
        {msg && <div className={`mt-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
      </Card>
      <Card title="Install from skills.sh">
        <p className="mb-2 text-[12px] text-faint">On skills.sh a skill is shown with its GitHub repository (owner/repo) and its name. God's Eye first lists the files it would download;
          nothing is downloaded until you confirm. A downloaded skill stays off until you have read it and turned it on.</p>
        <div className="flex flex-wrap gap-2">
          <input className="input !py-1 !text-[12px]" placeholder="owner/repo (e.g. anthropics/skills)" value={src.repo} onChange={(e) => { setSrc({ ...src, repo: e.target.value }); setPlan(null); }} />
          <input className="input !py-1 !text-[12px]" placeholder="skill name (e.g. frontend-design)" value={src.name} onChange={(e) => { setSrc({ ...src, name: e.target.value }); setPlan(null); }} />
          <button className="btn !py-1 text-xs" disabled={!src.repo || !src.name || !!busy} onClick={async () => setPlan(await run("plan", () => core.skillPlan(src.repo, src.name), (r) => `${r.files.length} files, ${(r.bytes / 1024).toFixed(0)} KB`) ?? null)}>
            {busy === "plan" ? <Loader2 size={13} className="animate-spin" /> : <Eye size={13} />} Show files</button>
        </div>
        {plan && (
          <div className="mt-3 rounded-lg border border-line p-3 text-[12px]">
            <div className="mb-1 text-mute">github.com/{plan.repo}/{plan.folder} → {plan.target}{plan.exists ? " (replaces the installed copy; the old one is kept)" : ""}</div>
            <ul className="max-h-40 overflow-auto text-faint">{plan.files.map((f: any) => <li key={f.path}>{f.path} · {(f.size / 1024).toFixed(1)} KB</li>)}</ul>
            <button className="btn btn-gold mt-2 !py-1 text-xs" disabled={plan.too_big || !!busy} onClick={() => run("inst", () => core.skillInstall(src.repo, src.name), (r) => r.note).then(() => setPlan(null))}>
              {busy === "inst" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Download {plan.files.length} files ({(plan.bytes / 1024).toFixed(0)} KB)</button>
          </div>
        )}
      </Card>
    </>
  );
}
