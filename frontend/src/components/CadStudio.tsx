import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, FolderOpen, ImagePlus, Loader2, PenTool, Play, RotateCcw, Sparkles, Trash2, Wand2, X } from "lucide-react";
import { core } from "../coreApi";
import { aim } from "../aimApi";
import CadViewer, { type Pick, type ViewComp } from "./CadViewer";
import { Pill, ago } from "./settings/parts";

// ---------------------------------------------------------------- API (backend: app/cad, /api/cad/*)
async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const t = await r.text();
  let b: any = null;
  try { b = t ? JSON.parse(t) : null; } catch { b = t; }
  if (!r.ok) throw new Error((b && (b.detail || b.error)) || `${r.status} ${r.statusText}`);
  return b as T;
}
const send = <T = any>(m: string, u: string, d?: any) => call<T>(u, { method: m, headers: { "Content-Type": "application/json" }, body: d === undefined ? undefined : JSON.stringify(d) });
const cad = {
  status: () => call<any>("/api/cad/status"),
  list: () => call<{ projects: any[] }>("/api/cad/projects"),
  get: (id: string) => call<any>(`/api/cad/projects/${id}`),
  view: (id: string, n: number) => call<{ components: ViewComp[] }>(`/api/cad/projects/${id}/versions/${n}/view`),
  version: (id: string, n: number) => call<any>(`/api/cad/projects/${id}/versions/${n}`),
  create: (fd: FormData) => call<any>("/api/cad/projects", { method: "POST", body: fd }),
  compile: (id: string, prompt: string, agent: string) => send("POST", `/api/cad/projects/${id}/compile`, { prompt, agent }),
  draft: (id: string, spec: any) => send("PUT", `/api/cad/projects/${id}/draft`, { spec }),
  generate: (id: string, spec?: any, note?: string) => send("POST", `/api/cad/projects/${id}/generate`, { spec, note: note || "generated from the specification" }),
  params: (id: string, values: Record<string, number>, units: string) => send("POST", `/api/cad/projects/${id}/params`, { values, units }),
  edit: (id: string, instruction: string, agent: string, version?: number | null) => send("POST", `/api/cad/projects/${id}/edit`, { instruction, agent, version: version ?? undefined }),
  restore: (id: string, n: number) => send("POST", `/api/cad/projects/${id}/restore`, { n }),
  export: (id: string, settings: any) => send("POST", `/api/cad/projects/${id}/export`, settings),
  reveal: (id: string) => send("POST", `/api/cad/projects/${id}/reveal`),
  remove: (id: string) => send("DELETE", `/api/cad/projects/${id}`),
};
const UNITS: Record<string, number> = { mm: 1, cm: 10, m: 1000, in: 25.4 };
const num = (v: any) => (v && typeof v === "object" ? v.value : v);
const tone = (s?: string) => (s === "valid solids" ? "ok" : s === "valid solids with notes" ? "warn" : s ? "bad" : "mute") as any;

// ---------------------------------------------------------------- agent picker (AI Agent Manager + Model Registry)
function useAgents() {
  const [opts, setOpts] = useState<{ id: string; label: string }[]>([{ id: "auto", label: "Auto (best local model)" }]);
  useEffect(() => {
    (async () => {
      const o = [{ id: "auto", label: "Auto (best local model)" }];
      try { (await core.models()).models.filter((m) => !m.embedding && m.enabled).forEach((m) => o.push({ id: m.key, label: `Local · ${m.id}` })); } catch { /* ignore */ }
      try { (await aim.agents()).providers.filter((p) => p.type === "cli" && p.installed && p.enabled).forEach((p) => o.push({ id: p.id, label: `${p.name} (cloud, reads image descriptions)` })); } catch { /* ignore */ }
      setOpts(o);
    })();
  }, []);
  return opts;
}

function NewDesign({ onCreated }: { onCreated: (p: any) => void }) {
  const [prompt, setPrompt] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [units, setUnits] = useState("mm");
  const [agent, setAgent] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const agents = useAgents();
  const fin = useRef<HTMLInputElement>(null);
  const go = async () => {
    setBusy(true); setErr("");
    const fd = new FormData();
    fd.append("prompt", prompt); fd.append("units", units); fd.append("agent", agent);
    files.forEach((f) => fd.append("files", f));
    try { onCreated(await cad.create(fd)); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="mx-auto max-w-3xl space-y-4 p-6 pt-10">
      <div><div className="font-serif-head text-[30px]">CAD Studio</div>
        <p className="mt-1 text-[13px] text-mute">Describe a part or an assembly, add reference pictures (photos, drawings, sketches, blueprints), or both. The AI writes a
          design specification you can check and edit; FreeCAD then builds real solid CAD geometry with a feature history, validates it and exports STEP, STL and FBX.</p></div>
      <div className="composer p-3"
        onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); setFiles([...files, ...Array.from(e.dataTransfer.files).filter((f) => f.type.startsWith("image/"))]); }}>
        <textarea rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} className="w-full resize-y bg-transparent text-[14px] outline-none placeholder:text-faint"
          placeholder={'e.g. "A mounting bracket with a 100 mm base, 60 mm width, 8 mm thickness, two 6 mm holes and a 90-degree vertical plate."\nOr add a picture: "Recreate this bracket with 5 mm walls and a 10 mm hole; keep the proportions."'} />
        {files.length > 0 && <div className="mb-2 flex flex-wrap gap-2">{files.map((f, i) => (
          <div key={i} className="group relative"><img src={URL.createObjectURL(f)} className="h-20 w-20 rounded-lg border border-line object-cover" />
            <button className="absolute -right-1.5 -top-1.5 hidden rounded-full bg-black p-0.5 group-hover:block" onClick={() => setFiles(files.filter((_, j) => j !== i))}><X size={12} /></button></div>))}</div>}
        <div className="flex flex-wrap items-center gap-2">
          <input ref={fin} type="file" accept="image/*" multiple hidden onChange={(e) => { setFiles([...files, ...Array.from(e.target.files ?? [])]); e.target.value = ""; }} />
          <button className="btn !py-1 text-xs" onClick={() => fin.current?.click()}><ImagePlus size={14} /> Reference images</button>
          <select className="input !py-1 !text-[12px]" value={units} onChange={(e) => setUnits(e.target.value)} title="Display units">{["mm", "cm", "m", "in"].map((u) => <option key={u}>{u}</option>)}</select>
          <select className="input !py-1 !text-[12px]" value={agent} onChange={(e) => setAgent(e.target.value)} title="Which AI interprets the request (the geometry is always made by FreeCAD)">
            {agents.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}</select>
          <div className="flex-1" />
          <button className="btn btn-gold !py-1.5" disabled={busy || (!prompt.trim() && !files.length)} onClick={go}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} Interpret</button>
        </div>
      </div>
      {busy && <div className="text-[12px] text-faint">Reading the request{files.length ? " and the pictures" : ""} and writing the specification (about 30-90 s)…</div>}
      {err && <div className="text-[12px] text-bad">{err}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- specification panel
function SpecPanel({ proj, spec, isDraft, units, busy, run, onSpecChange }: {
  proj: any; spec: any; isDraft: boolean; units: string; busy: string; run: (k: string, fn: () => Promise<any>) => Promise<any>; onSpecChange: (s: any) => void;
}) {
  const f = UNITS[units] || 1;
  const [vals, setVals] = useState<Record<string, string>>({});
  const [place, setPlace] = useState<Record<string, Record<string, string>>>({});
  const [json, setJson] = useState<string | null>(null);
  useEffect(() => { setVals({}); setPlace({}); setJson(null); }, [spec]);
  const params = Object.entries<any>(spec?.parameters || {});
  const changed = Object.keys(vals).length > 0;
  const apply = async () => {
    const v: Record<string, number> = {};
    for (const [k, s] of Object.entries(vals)) if (s.trim() !== "" && !isNaN(+s)) v[k] = +s;
    if (isDraft) {   // no built version yet: change the draft itself (values back to mm)
      const sp = JSON.parse(JSON.stringify(spec));
      for (const [k, x] of Object.entries(v)) { sp.parameters[k].value = sp.parameters[k].unit === "mm" ? x * f : x; sp.parameters[k].source = "user"; }
      await run("draft", () => cad.draft(proj.id, sp));
    } else await run("params", () => cad.params(proj.id, v, units));
  };
  const applyPlace = async () => {
    const sp = JSON.parse(JSON.stringify(spec));
    for (const [cname, p] of Object.entries(place)) {
      const c = sp.components.find((x: any) => x.name === cname);
      for (const [k, s] of Object.entries(p)) if (s.trim() !== "" && !isNaN(+s)) c.placement[k] = ["rx", "ry", "rz"].includes(k) ? +s : +s * f;
    }
    if (isDraft) await run("draft", () => cad.draft(proj.id, sp)); else await run("gen", () => cad.generate(proj.id, sp, "moved / rotated: " + Object.keys(place).join(", ")));
  };
  const d = proj.draft || {};
  return (
    <div className="space-y-3 text-[12.5px]">
      {proj.images?.length > 0 && <div className="flex flex-wrap gap-2">{proj.images.map((n: string) => <a key={n} href={`/api/cad/projects/${proj.id}/refs/${n}`} target="_blank" rel="noreferrer"><img src={`/api/cad/projects/${proj.id}/refs/${n}`} className="h-16 w-16 rounded-lg border border-line object-cover" /></a>)}</div>}
      <div className="text-mute"><b className="text-ink">{spec?.name}</b> · {spec?.material || "material not set"}{isDraft && d.agent ? ` · interpreted by ${d.agent}` : ""}</div>
      {isDraft && d.image_reading && <details><summary className="cursor-pointer text-faint">How the local vision model read the pictures</summary><div className="mt-1 whitespace-pre-wrap text-faint">{d.image_reading}</div></details>}
      {isDraft && (d.questions?.length > 0) && <div className="rounded-lg border border-warn/40 bg-warn/10 p-2"><div className="mb-1 font-medium text-warn">Questions</div>{d.questions.map((q: string) => <div key={q}>· {q}</div>)}</div>}
      {isDraft && (d.estimated?.length > 0) && <div className="rounded-lg border border-line p-2"><div className="mb-1 font-medium">Estimated (not given by you)</div>{d.estimated.map((q: string) => <div key={q} className="text-mute">· {q}</div>)}</div>}
      <div>
        <div className="label mb-1">Parameters ({units}, angles in degrees)</div>
        <table className="w-full"><tbody>{params.map(([k, p]) => {
          const shown = p.unit === "mm" ? +(p.value / f).toFixed(4) : p.value;
          return (
            <tr key={k} className="border-t border-line">
              <td className="py-1 pr-2"><div className="text-ink">{k}</div>{p.desc && <div className="text-[10.5px] text-faint">{p.desc}</div>}</td>
              <td className="pr-1"><input className="input w-24 !py-0.5 !text-[12px]" value={vals[k] ?? String(shown)} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} /></td>
              <td className="pr-1 text-faint">{p.unit === "mm" ? units : p.unit || ""}</td>
              <td><Pill tone={p.source === "estimated" ? "warn" : p.source === "image" ? "gold" : "mute"}>{p.source}</Pill></td>
            </tr>);
        })}</tbody></table>
        {changed && <button className="btn btn-gold mt-2 !py-1 text-xs" disabled={!!busy} onClick={apply}>{busy === "params" || busy === "draft" ? <Loader2 size={13} className="animate-spin" /> : <RotateCcw size={13} />} {isDraft ? "Update the draft" : "Regenerate with these values"}</button>}
      </div>
      <div>
        <div className="label mb-1">Components and placement ({units} / degrees)</div>
        {(spec?.components || []).map((c: any) => (
          <div key={c.name} className="mb-2 rounded-lg border border-line p-2">
            <div className="mb-1 flex items-center gap-2"><span className="inline-block h-3 w-3 rounded-sm" style={{ background: c.color ? `rgb(${c.color.map((x: number) => x * 255).join(",")})` : "#999" }} /><b>{c.name}</b><span className="text-faint">{c.material}</span></div>
            <div className="text-faint">{(c.features || []).map((x: any) => `${x.id} (${x.op})`).join(" → ")}</div>
            <div className="mt-1 flex flex-wrap gap-1">{["x", "y", "z", "rx", "ry", "rz"].map((k) => {
              const v = c.placement?.[k]; const isExpr = v && typeof v === "object" && v.expr;
              const shown = ["rx", "ry", "rz"].includes(k) ? num(v) ?? 0 : +((num(v) ?? 0) / f).toFixed(3);
              return <label key={k} className="flex items-center gap-0.5 text-faint">{k}<input disabled={!!isExpr} title={isExpr ? `driven by ${v.expr} (edit the parameter)` : ""} className="input w-14 !px-1 !py-0 !text-[11px]"
                value={place[c.name]?.[k] ?? String(shown)} onChange={(e) => setPlace({ ...place, [c.name]: { ...(place[c.name] || {}), [k]: e.target.value } })} /></label>;
            })}</div>
          </div>))}
        {Object.keys(place).length > 0 && <button className="btn btn-gold !py-1 text-xs" disabled={!!busy} onClick={applyPlace}>Move / rotate and regenerate</button>}
      </div>
      <details onToggle={(e) => setJson((e.target as HTMLDetailsElement).open ? JSON.stringify(spec, null, 1) : null)}>
        <summary className="cursor-pointer text-faint">Specification JSON (advanced)</summary>
        {json != null && <><textarea className="input mt-1 h-64 w-full font-mono !text-[11px]" value={json} onChange={(e) => setJson(e.target.value)} />
          <button className="btn mt-1 !py-1 text-xs" onClick={async () => { try { const sp = JSON.parse(json); isDraft ? await run("draft", () => cad.draft(proj.id, sp)) : await run("gen", () => cad.generate(proj.id, sp, "specification edited by hand")); onSpecChange(sp); } catch (e: any) { alert(e.message); } }}>Use this specification</button></>}
      </details>
    </div>
  );
}

// ---------------------------------------------------------------- export panel
function ExportPanel({ proj, comps, busy, run }: { proj: any; comps: string[]; busy: string; run: (k: string, fn: () => Promise<any>) => Promise<any> }) {
  const [fmts, setFmts] = useState<Record<string, boolean>>({ step: true, stl: true, fbx: true, stl_ascii: false, obj: false, glb: false, "3mf": false, brep: false, fcstd: true });
  const [s, setS] = useState({ name: proj.name, step_schema: "AP214", units: "mm", scale: 1, linear_deflection: 0.05, angular_deflection: 0.3, per_component: false });
  const [sel, setSel] = useState<Record<string, boolean>>(Object.fromEntries(comps.map((c) => [c, true])));
  const [res, setRes] = useState<any>(null);
  const go = async (mode: "all" | "selected" | "assembly" | "project") => {
    const formats = mode === "project" ? ["fcstd", "step"] : Object.entries(fmts).filter(([, v]) => v).map(([k]) => k);
    const components = mode === "selected" ? comps.filter((c) => sel[c]) : comps;
    const r = await run("export", () => cad.export(proj.id, { ...s, formats, components, per_component: mode === "all" ? true : mode === "assembly" ? false : s.per_component }));
    if (r) setRes(r);
  };
  const F = ({ k, label }: { k: string; label: string }) => <label className="flex items-center gap-1"><input type="checkbox" className="accent-gold" checked={!!fmts[k]} onChange={(e) => setFmts({ ...fmts, [k]: e.target.checked })} />{label}</label>;
  return (
    <div className="space-y-3 text-[12.5px]">
      <div className="grid grid-cols-2 gap-1">
        <F k="step" label="STEP (solid BREP)" /><F k="stl" label="STL binary" /><F k="stl_ascii" label="STL ASCII" /><F k="fbx" label="FBX (Unity / Unreal)" />
        <F k="obj" label="OBJ" /><F k="glb" label="GLB" /><F k="3mf" label="3MF" /><F k="brep" label="BREP" /><F k="fcstd" label="FCStd (FreeCAD project)" />
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-faint">File name<input className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.name} onChange={(e) => setS({ ...s, name: e.target.value })} /></label>
        <label className="text-faint">STEP schema<select className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.step_schema} onChange={(e) => setS({ ...s, step_schema: e.target.value })}><option>AP203</option><option>AP214</option><option>AP242</option></select></label>
        <label className="text-faint">Mesh units (STL / OBJ / 3MF)<select className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.units} onChange={(e) => setS({ ...s, units: e.target.value })}>{["mm", "cm", "m", "in"].map((u) => <option key={u}>{u}</option>)}</select></label>
        <label className="text-faint">Scale<input className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.scale} onChange={(e) => setS({ ...s, scale: +e.target.value || 1 })} /></label>
        <label className="text-faint">Mesh tolerance (mm)<input className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.linear_deflection} onChange={(e) => setS({ ...s, linear_deflection: +e.target.value || 0.05 })} /></label>
        <label className="text-faint">Angular tolerance (rad)<input className="input mt-0.5 w-full !py-0.5 !text-[12px]" value={s.angular_deflection} onChange={(e) => setS({ ...s, angular_deflection: +e.target.value || 0.3 })} /></label>
      </div>
      <div className="text-faint">Components: {comps.map((c) => <label key={c} className="mr-2 inline-flex items-center gap-1"><input type="checkbox" className="accent-gold" checked={!!sel[c]} onChange={(e) => setSel({ ...sel, [c]: e.target.checked })} />{c}</label>)}</div>
      <div className="text-[11.5px] text-faint">Destination: E:\GodsEye\cad\{proj.id}\exports\&lt;time&gt;. STEP stays in millimetres (it carries its units); FBX and GLB are real size in metres.</div>
      <div className="flex flex-wrap gap-2">
        <button className="btn btn-gold !py-1 text-xs" disabled={!!busy} onClick={() => go("assembly")}>{busy === "export" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Export assembly</button>
        <button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => go("all")}>Export all components</button>
        <button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => go("selected")}>Export selected</button>
        <button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => go("project")}>Save CAD project (FCStd + STEP)</button>
      </div>
      {res && (
        <div className="space-y-1 rounded-lg border border-line p-2">
          {res.note && <div className="text-warn"><AlertTriangle size={12} className="inline" /> {res.note}</div>}
          {res.files.map((f: any) => {
            const c = f.check || {};
            const good = f.exists && (c.volume_match ?? c.watertight ?? c.size_match_m ?? c.valid ?? c.copied ?? true) !== false && c.names_match !== false;
            return <div key={f.path} className="flex items-start gap-2">
              {good ? <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-ok" /> : <AlertTriangle size={13} className="mt-0.5 shrink-0 text-warn" />}
              <div className="min-w-0 flex-1"><a className="text-ink underline" href={`/api/cad/projects/${proj.id}/exports/${res.stamp}/${encodeURIComponent(f.name)}`}>{f.name}</a> <span className="text-faint">{(f.bytes / 1024).toFixed(0)} KB</span>
                <div className="text-[11px] text-faint">{f.format === "step" ? `read back: ${c.solids}/${c.expected_solids} solids, volume ${c.volume_match ? "matches" : "DIFFERS"}, schema ${String(c.header_schema).split(" ")[0]}` :
                  f.format.startsWith("stl") || ["obj", "3mf"].includes(f.format) ? `read back: ${c.facets} triangles, ${c.watertight ? "watertight" : "NOT watertight"}${c.self_intersections ? ", touching / intersecting parts" : ""}` :
                  ["fbx", "glb", "gltf"].includes(f.format) ? `re-imported in Blender: ${c.objects} objects, names ${c.names_match ? "match" : "DIFFER"}, size ${c.size_match_m ? "matches (metres)" : "DIFFERS"}` : JSON.stringify(c)}</div></div></div>;
          })}
          {res.errors?.map((e: string) => <div key={e} className="text-bad">{e}</div>)}
        </div>)}
    </div>
  );
}

// ---------------------------------------------------------------- the page
export default function CadStudio() {
  const [list, setList] = useState<any[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [proj, setProj] = useState<any>(null);
  const [view, setView] = useState<ViewComp[]>([]);
  const [shownV, setShownV] = useState<number | null>(null);
  const [verData, setVerData] = useState<any>(null);
  const [tab, setTab] = useState<"design" | "tree" | "validation" | "export">("design");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [pick, setPick] = useState<Pick | null>(null);
  const [instr, setInstr] = useState("");
  const [st, setSt] = useState<any>(null);
  const agents = useAgents();
  const [agent, setAgent] = useState("auto");
  const loadList = useCallback(() => cad.list().then((r) => setList(r.projects)).catch(() => {}), []);
  useEffect(() => { loadList(); cad.status().then(setSt).catch(() => {}); }, [loadList]);
  const load = useCallback(async (id: string, n?: number | null) => {
    const p = await cad.get(id);
    setProj(p); setAgent(p.agent || "auto");
    const v = n ?? p.current;
    setShownV(v ?? null);
    if (v) { const [vw, vd] = await Promise.all([cad.view(id, v).catch(() => ({ components: [] })), cad.version(id, v)]); setView(vw.components); setVerData(vd); }
    else { setView([]); setVerData(null); }
  }, []);
  useEffect(() => { if (sel) load(sel); else { setProj(null); setView([]); } }, [sel, load]);
  const run = async (k: string, fn: () => Promise<any>) => {
    setBusy(k); setMsg(null);
    try {
      const r = await fn();
      if (r?.version) setMsg({ ok: !!r.version.became_current, text: `${r.first_attempt ? `v${r.first_attempt.n}: ${r.first_attempt.status}, repaired by the AI -> ` : ""}v${r.version.n}: ${r.version.status}${r.version.errors?.length ? " - " + r.version.errors.join("; ") : ""}${!r.version.became_current ? ` - ${r.version.issues?.slice(0, 3).join("; ") || ""} (the previous valid version stays current; this one can still be viewed)` : ""}` });
      if (proj) await load(proj.id, r?.version && !r.version.errors?.length ? r.version.n : undefined);
      loadList();
      return r;
    } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  const isDraft = proj && !proj.current;
  const spec = isDraft ? proj?.draft?.spec : verData?.spec;
  const result = verData?.result;
  const val = result?.validation;
  const comps = useMemo(() => (spec?.components || []).map((c: any) => c.name), [spec]);
  const units = proj?.units || "mm";

  return (
    <div className="flex min-w-0 flex-1">
      <aside className="flex w-48 shrink-0 flex-col border-r border-line 2xl:w-60">
        <div className="flex items-center gap-2 px-3 pb-2 pt-4"><PenTool size={16} className="text-gold" /><span className="text-[14px] font-medium">CAD</span><div className="flex-1" />
          <button className="btn-ghost btn !px-2 !py-1 text-[12px]" onClick={() => setSel(null)}>New design</button></div>
        <div className="min-h-0 flex-1 overflow-auto px-2 pb-3">
          {list.map((p) => (
            <button key={p.id} onClick={() => setSel(p.id)} className={`mb-0.5 w-full rounded-lg px-2 py-1.5 text-left ${sel === p.id ? "bg-raised" : "hover:bg-surface"}`}>
              <div className="truncate text-[12.5px]">{p.name}</div>
              <div className="mt-0.5 flex items-center gap-1 text-[10.5px] text-faint">{p.status ? <Pill tone={tone(p.status)}>{p.status}</Pill> : <Pill>draft</Pill>}<span>{p.versions} v · {ago(p.updated)}</span></div>
            </button>))}
          {!list.length && <div className="px-2 text-[12px] text-faint">No CAD projects yet.</div>}
        </div>
        {st && <div className="border-t border-line px-3 py-2 text-[10.5px] text-faint">{st.freecad_ok ? "CAD kernel: FreeCAD (OCCT)" : "FreeCAD not found"} · {st.blender ? "Blender for FBX" : "no Blender"}</div>}
      </aside>
      <div className="min-w-0 flex-1 overflow-auto">
        {!sel && <NewDesign onCreated={(p) => { loadList(); setSel(p.id); }} />}
        {sel && proj && (
          <div className="flex h-full min-h-0 flex-col p-4">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <div className="mr-2 min-w-0"><div className="truncate text-[16px] font-medium">{proj.name}</div><div className="truncate text-[11.5px] text-faint">{proj.prompt}</div></div>
              {val && <Pill tone={tone(val.status)}>{val.status}</Pill>}
              <select className="input !py-1 !text-[12px]" value={shownV ?? ""} onChange={(e) => load(proj.id, +e.target.value)}>
                {!proj.versions.length && <option value="">draft (not built)</option>}
                {proj.versions.map((v: any) => <option key={v.n} value={v.n} disabled={!!v.errors?.length}>v{v.n} · {v.status}{v.n === proj.current ? " · current" : ""} · {v.note.slice(0, 40)}</option>)}
              </select>
              {val && val.issues?.length > 0 && <button className="btn !py-1 text-xs" disabled={!!busy} title="Send the validation problems to the AI and rebuild"
                onClick={() => run("edit", () => cad.edit(proj.id, "Fix these problems found by the CAD validation, keeping the design and every dimension the user gave:\n- " + val.issues.join("\n- "), agent, shownV))}>
                {busy === "edit" ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />} Fix with AI</button>}
              {shownV && shownV !== proj.current && proj.versions.find((v: any) => v.n === shownV)?.closed_solids && <button className="btn !py-1 text-xs" onClick={() => run("restore", () => cad.restore(proj.id, shownV))}><RotateCcw size={13} /> Make current</button>}
              <div className="flex-1" />
              {isDraft && proj.draft?.spec && <button className="btn btn-gold !py-1.5 text-xs" disabled={!!busy} onClick={() => run("gen", () => cad.generate(proj.id))}>{busy === "gen" ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Generate CAD</button>}
              <button className="btn-ghost btn !p-1.5" title="Open the project folder" onClick={() => cad.reveal(proj.id)}><FolderOpen size={14} /></button>
              <button className="btn-ghost btn !p-1.5" title="Delete project" onClick={async () => { if (confirm("Delete this CAD project and all its versions and exports?")) { await cad.remove(proj.id); setSel(null); loadList(); } }}><Trash2 size={14} /></button>
            </div>
            {msg && <div className={`mb-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
            {proj.draft?.error && !spec && <div className="mb-2 rounded-lg border border-bad/40 bg-bad/10 p-2 text-[12.5px] text-bad">The AI could not write a valid specification: {proj.draft.error}
              <button className="btn ml-2 !py-0.5 text-xs" onClick={() => run("compile", () => cad.compile(proj.id, proj.prompt, agent))}>Try again</button></div>}
            <div className="flex min-h-0 flex-1 flex-col gap-3 xl:flex-row">
              <div className="flex max-h-[55vh] w-full shrink-0 flex-col xl:max-h-none xl:w-[400px]">
                <div className="mb-2 flex gap-1">{(["design", "tree", "validation", "export"] as const).map((t) => (
                  <button key={t} disabled={t !== "design" && !result} onClick={() => setTab(t)} className={`rounded-md px-2.5 py-1 text-[12px] capitalize ${tab === t ? "bg-raised text-ink" : "text-mute hover:text-ink disabled:opacity-40"}`}>{t === "tree" ? "Feature tree" : t}</button>))}</div>
                <div className="min-h-0 flex-1 overflow-auto pr-1">
                  {tab === "design" && spec && <SpecPanel proj={proj} spec={spec} isDraft={!!isDraft} units={units} busy={busy} run={run} onSpecChange={() => {}} />}
                  {tab === "design" && !spec && busy === "compile" && <Loader2 size={16} className="animate-spin text-faint" />}
                  {tab === "tree" && result?.tree?.map((t: any) => (
                    <div key={t.component} className="mb-3 text-[12.5px]"><div className="mb-1 font-medium">{t.component} <span className="text-faint">(PartDesign Body {t.body})</span></div>
                      {t.features.map((f: any, i: number) => <div key={i} className="flex items-start gap-2 border-l-2 border-line py-0.5 pl-2">
                        {f.valid ? <CheckCircle2 size={12} className="mt-0.5 text-ok" /> : <AlertTriangle size={12} className="mt-0.5 text-bad" />}
                        <div><span className="text-ink">{f.sketch ? `${f.sketch} → ` : ""}{f.name || f.id}</span> <span className="text-faint">{(f.type || f.op || "").replace("PartDesign::", "")}</span>
                          {f.expressions?.length > 0 && <div className="text-[10.5px] text-faint">{f.expressions.map((e: string[]) => `${e[0]} = ${e[1]}`).join(" · ")}</div>}
                          {f.error && <div className="text-bad">{f.error}</div>}</div></div>)}</div>))}
                  {tab === "validation" && val && (
                    <div className="space-y-2 text-[12.5px]">
                      <div><Pill tone={tone(val.status)}>{val.status}</Pill> <span className="text-faint">{val.closed_solids ? "every component is a valid closed solid" : "not every component is a valid closed solid: not manufacturing-ready"}</span></div>
                      {val.issues?.map((x: string) => <div key={x} className="text-warn">· {x}</div>)}
                      {Object.entries<any>(val.components || {}).map(([n, c]) => (
                        <div key={n} className="rounded-lg border border-line p-2"><b>{n}</b>
                          <div className="grid grid-cols-2 gap-x-3 text-[11.5px] text-mute">
                            <span>BREP valid: {String(c.valid)}</span><span>Solids: {c.solids}</span><span>Closed shells: {String(c.closed_shells)}</span><span>Open edges: {c.open_edges}</span>
                            <span>Non-manifold edges: {c.non_manifold_edges}</span><span>Self-intersection check: {c.bop_check === "ok" ? "ok" : "FAILED"}</span>
                            <span>Size: {c.bbox_mm.map((x: number) => (x / (UNITS[units] || 1)).toFixed(2)).join(" × ")} {units}</span><span>Volume: {(c.volume_mm3 / 1000).toFixed(2)} cm³</span>
                            <span>Area: {(c.area_mm2 / 100).toFixed(1)} cm²</span><span>Mass: {c.mass_g != null ? `${c.mass_g} g` : "material unknown"}</span></div></div>))}
                      {val.assembly?.overlaps?.length > 0 && <div className="text-faint">Overlaps: {val.assembly.overlaps.map((o: any) => `${o.a} / ${o.b} ${o.volume_mm3} mm³`).join(", ")}</div>}
                    </div>)}
                  {tab === "export" && result && <ExportPanel key={proj.id + shownV} proj={proj} comps={comps} busy={busy} run={run} />}
                </div>
                {spec && (
                  <div className="mt-2 border-t border-line pt-2">
                    <div className="flex gap-2">
                      <input className="input flex-1 !py-1 !text-[12px]" placeholder="Ask for a change: make the holes 8 mm and add 2 mm fillets…" value={instr} onChange={(e) => setInstr(e.target.value)}
                        onKeyDown={(e) => { if (e.key === "Enter" && instr.trim()) run("edit", () => cad.edit(proj.id, instr, agent)).then(() => setInstr("")); }} />
                      <button className="btn !py-1 text-xs" disabled={!instr.trim() || !!busy} onClick={() => run("edit", () => cad.edit(proj.id, instr, agent)).then(() => setInstr(""))}>{busy === "edit" ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />} Change</button>
                    </div>
                    <select className="input mt-1 w-full !py-0.5 !text-[11.5px]" value={agent} onChange={(e) => setAgent(e.target.value)}>{agents.map((a) => <option key={a.id} value={a.id}>AI: {a.label}</option>)}</select>
                  </div>)}
              </div>
              <div className="flex min-h-[480px] min-w-[320px] flex-1 flex-col">
                {view.length > 0 ? <CadViewer comps={view} onPick={setPick} /> :
                  <div className="flex flex-1 items-center justify-center rounded-xl border border-dashed border-line text-[13px] text-faint">{isDraft ? "Check the specification, then Generate CAD." : "No geometry for this version."}</div>}
                {pick && <div className="mt-2 rounded-lg border border-line px-3 py-1.5 text-[12px] text-mute">
                  <b className="text-ink">{pick.comp}</b> · {pick.kind} {pick.info?.id}: {pick.info?.type}
                  {pick.info?.area != null && ` · area ${pick.info.area} mm²`}{pick.info?.length != null && ` · length ${pick.info.length} mm`}{pick.info?.radius != null && ` · radius ${pick.info.radius} mm`}
                  {pick.info?.normal && ` · normal (${pick.info.normal.join(", ")})`}{pick.point && ` · at (${pick.point.join(", ")}) mm`}</div>}
              </div>
            </div>
          </div>)}
      </div>
    </div>
  );
}
