import { useEffect, useState } from "react";
import { CheckCircle2, ExternalLink, Loader2, RefreshCw, Trash2, Upload, XCircle } from "lucide-react";
import { api, type Job, type UnityProject } from "../api";

/** Hand-off of a finished model to the user's own tools: Blender (open, edit, re-export) and a Unity project (install, check, remove). */
export function BlenderSection({ name, d, onReexport, onChanged }: { name: string; d: any; onReexport: (start: () => Promise<Job>) => void; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(d.blender_open ?? null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setRes(d.blender_open ?? null); setErr(null); }, [name]);   // eslint-disable-line react-hooks/exhaustive-deps
  const s = d.blender_session;
  const open = async () => {
    setBusy(true); setErr(null);
    try { setRes(await api.blenderOpen(name)); onChanged(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const pic = d.files?.blender_view;
  return (
    <div className="rounded-lg bg-surface p-2.5 text-xs">
      <div className="mb-1.5 flex items-center justify-between"><span className="text-mute">Blender</span><span className="text-[10.5px] text-faint">your window, checked through MCP</span></div>
      <div className="flex flex-wrap gap-2">
        <button className="btn !py-1 text-xs" disabled={busy || !d.files?.blend} onClick={open}>{busy ? <Loader2 size={12} className="animate-spin" /> : <ExternalLink size={12} />} Open in Blender</button>
        {s?.saved_since && <button className="btn btn-gold !py-1 text-xs" onClick={() => onReexport(() => api.blenderReexport(name))}><RefreshCw size={12} /> Re-export from Blender</button>}
      </div>
      {err && <div className="mt-1.5 text-[11px] text-bad">{err}</div>}
      {res && (
        <div className="mt-1.5 text-[11px]">
          {res.verified ? <span className="flex items-center gap-1 text-ok"><CheckCircle2 size={12} /> Blender loaded {res.scene?.parts?.length} parts from model.blend (checked through MCP)</span>
            : res.opened ? <span className="text-warn">Opened, not checked: {res.note}</span> : <span className="text-bad">{res.error ?? "Blender did not open"}</span>}
        </div>
      )}
      {s?.open && <div className="mt-1 text-[10.5px] text-faint">{s.stale ? "model.blend changed in God's Eye after it was opened: reopen it in Blender before editing there." : s.saved_since ? "Saved in Blender: re-export to update every format (LODs, collision, Unity)." : "Open in Blender. Save there (Ctrl+S), then re-export here."}</div>}
      {pic && <img src={`/api/3d/${name}/file/${pic}?t=${res?.time ?? ""}`} alt="Blender viewport" className="mt-2 w-full rounded border border-line" />}
      <div className="mt-1 text-[10.5px] leading-relaxed text-faint">Opens the editable scene (root, parts, material) in Blender. Edits saved there become every export again with Re-export; Undo the last applied edit goes back to the version before Blender.</div>
    </div>
  );
}

export function UnityProjectSection({ name, d, onChanged }: { name: string; d: any; onChanged: () => void }) {
  const [projects, setProjects] = useState<UnityProject[] | null>(null);
  const [proj, setProj] = useState("");
  const [other, setOther] = useState(false);   // a project folder that is not in Unity Hub's list
  const [plan, setPlan] = useState<any>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.unityProjects().then((p) => { setProjects(p); const first = p.find((x) => x.pipeline !== "builtin"); if (first) setProj((cur) => cur || first.path); }).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => { setPlan(null); setRes(null); setErr(null); }, [proj, name]);
  const installs = d.unity_installs ?? {};
  const done = installs[proj];
  const run = async (what: "plan" | "install" | "remove") => {
    setBusy(what); setErr(null);
    try {
      if (what === "plan") setPlan(await api.unityPlan(name, proj));
      if (what === "install") { setRes(await api.unityInstall(name, proj)); setPlan(null); onChanged(); }
      if (what === "remove") { const r = await api.unityUninstall(name, proj); setRes({ removed: r }); onChanged(); }
    } catch (e: any) { setErr(e.message); } finally { setBusy(null); }
  };
  const p = projects?.find((x) => x.path === proj);
  const shown = res && !res.removed ? res : done;
  return (
    <div className="rounded-lg bg-surface p-2.5 text-xs">
      <div className="mb-1.5 flex items-center justify-between"><span className="text-mute">Install into a Unity project</span><span className="text-[10.5px] text-faint">Assets/GodsEye/{name}</span></div>
      {!projects && !err && <div className="text-[11px] text-faint"><Loader2 size={11} className="mr-1 inline animate-spin" /> reading Unity Hub's projects</div>}
      {projects && (
        <>
          <select className="field !py-1 text-xs" value={other ? "__other" : proj} onChange={(e) => { if (e.target.value === "__other") { setOther(true); setProj(""); } else { setOther(false); setProj(e.target.value); } }}>
            {projects.map((x) => <option key={x.path} value={x.path} disabled={x.pipeline === "builtin"}>{x.title} · {x.version} · {x.pipeline.toUpperCase()}{x.open ? " · open in Unity" : ""}</option>)}
            <option value="__other">Another project folder…</option>
          </select>
          {other && <input className="field mt-1.5 !py-1 font-mono text-[11px]" placeholder="E:\Projects\MyGame (the folder with Assets and ProjectSettings)" value={proj} onChange={(e) => setProj(e.target.value.trim())} />}
          {p && <div className="mt-1 truncate text-[10.5px] text-faint" title={p.path}>{p.path}</div>}
          <div className="mt-2 flex flex-wrap gap-2">
            {!plan && <button className="btn !py-1 text-xs" disabled={!proj || !!busy || !d.files?.unity_fbx} onClick={() => run("plan")}>{busy === "plan" ? <Loader2 size={12} className="animate-spin" /> : <Upload size={12} />} Install…</button>}
            {done && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" disabled={!!busy} onClick={() => run("remove")}>{busy === "remove" ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />} Remove from project</button>}
          </div>
          {plan && (
            <div className="mt-2 rounded border border-line p-2 text-[11px]">
              <div>Writes {plan.files.length} files ({plan.pipeline.toUpperCase()}) into {p?.title ?? proj.split(/[\\/]/).filter(Boolean).pop()}.
                {plan.replace.length ? <> Replaces {plan.replace.length} existing file(s), backed up first: {plan.replace.slice(0, 3).join(", ")}{plan.replace.length > 3 ? "…" : ""}</> : " No existing file is replaced."}</div>
              {plan.guid_conflicts?.length > 0 && <div className="mt-1 text-warn">{plan.guid_conflicts.length} file(s) exist with a different Unity GUID; references to them would change.</div>}
              <div className="mt-1 text-faint">{plan.open_in_unity ? "The project is open in Unity: it is asked to import through MCP for Unity when that server answers." : "Unity imports it the next time it opens the project."}</div>
              <div className="mt-2 flex gap-2">
                <button className="btn btn-gold !py-1 text-xs" disabled={!!busy} onClick={() => run("install")}>{busy === "install" ? <Loader2 size={12} className="animate-spin" /> : <Upload size={12} />} Install</button>
                <button className="btn !py-1 text-xs" onClick={() => setPlan(null)}>Cancel</button>
              </div>
            </div>
          )}
        </>
      )}
      {err && <div className="mt-1.5 text-[11px] text-bad">{err}</div>}
      {res?.removed && <div className="mt-1.5 text-[11px] text-mute">Removed {res.removed.removed} files, restored {res.removed.restored}.</div>}
      {shown && !res?.removed && (
        <div className="mt-2 space-y-0.5 text-[11px]">
          <div className={`flex items-center gap-1 ${shown.ok ? "text-ok" : "text-bad"}`}>{shown.ok ? <CheckCircle2 size={12} /> : <XCircle size={12} />} {shown.ok ? "Installed and checked" : "Installed, a check failed"}</div>
          <div className="text-faint">Files: {shown.files_ok ? "all on disk" : `missing ${shown.missing?.length}`} · {shown.written} written · {shown.backups} backed up{shown.backup_dir ? ` (${shown.backup_dir})` : ""}</div>
          <div className="text-faint">C# compile of the import script: {shown.compile?.ok === true ? "passed" : shown.compile?.ok === false ? "FAILED" : `not run (${shown.compile?.skipped})`}</div>
          <div className="text-faint">Unity: {shown.unity?.checked ? `asked through MCP (${shown.unity.server}); model ${shown.unity.imported ? "imported" : "NOT found"}, LOD Group ${shown.unity.lod_group ? "built" : "missing"}, ${shown.unity.errors ?? 0} error(s) about it in the console` : shown.unity?.note}</div>
          {shown.unity?.warnings?.map((w: string) => <div key={w} className="text-warn">Unity warning: {w}</div>)}
        </div>
      )}
    </div>
  );
}
