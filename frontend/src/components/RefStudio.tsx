import { useCallback, useEffect, useRef, useState } from "react";
import {
  Box, Check, ChevronRight, CircleAlert, Clock, Eye, ImagePlus, Layers, Loader2, Pause, Play, Plus, RefreshCw, Scissors, Sparkles, Trash2, Upload, X,
} from "lucide-react";
import { api, rs, type RsPart, type RsProject, type RsSlot, type RsSummary, type RsVersion, type RsView } from "../api";
import { useApp } from "../store";
import ModelViewer from "./ModelViewer";
import ExportStudio from "./ExportStudio";

// 3D Reference Studio: prompt / pictures -> one reference picture -> six views -> parts -> 3D model (the existing 3D pipeline).
// Every step is a real task in the shared queue (Tasks page shows the same tasks); this page reads the project file the tasks write.

const VIEWS: RsView[] = ["front", "back", "left", "right", "top", "bottom"];
const ORBIT: RsView[] = ["front", "left", "back", "right"];
type Stage = "reference" | "views" | "parts" | "model" | "export";
const STAGES: { id: Stage; label: string }[] = [
  { id: "reference", label: "Reference" }, { id: "views", label: "All sides" }, { id: "parts", label: "Split parts" }, { id: "model", label: "3D model" },
  { id: "export", label: "Export Studio" },
];
const img = (aid: string, thumb = 0) => `/api/assets/${aid}/file${thumb ? `?thumb=${thumb}` : ""}`;
const cur = (s?: RsSlot | null): RsVersion | null => (s && s.current != null ? s.versions[s.current] ?? null : null);
const active = (s?: { job?: any; status?: string } | null) => !!s?.job && (s.job.status === "queued" || s.job.status === "running");
const time = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function Status({ s }: { s: RsSlot | RsPart }) {
  const j = s.job;
  if (j && j.status === "queued") return <span className="flex items-center gap-1 text-[11px] text-mute"><Clock size={11} /> queued{j.position ? ` #${j.position}` : ""}</span>;
  if (j && j.status === "running") return <span className="flex items-center gap-1 text-[11px] text-gold"><Loader2 size={11} className="animate-spin" /> {Math.round((j.progress || 0) * 100)}%</span>;
  if (s.status === "error" || s.status === "cancelled") return <span className="flex items-center gap-1 text-[11px] text-bad" title={s.error || ""}><CircleAlert size={11} /> {s.status === "error" ? "failed" : "cancelled"}</span>;
  if (s.approved || s.accepted) return <span className="flex items-center gap-1 text-[11px] text-ok"><Check size={11} /> approved</span>;
  if (cur(s)) return <span className="text-[11px] text-mute">to review</span>;
  return <span className="text-[11px] text-faint">not drawn</span>;
}

function CheckNote({ v }: { v: RsVersion | null }) {
  const c = v?.check;
  if (!c) return null;
  if (c.skipped) return <div className="text-[11px] text-faint">Check skipped: {c.skipped}</div>;
  const bad: string[] = [...(c.problems || []), ...(c.differences || []), ...(c.issues || [])];
  const flags: string[] = [];
  if (c.score != null) flags.push(`same object ${c.score}/10`);
  if (c.right_view === false) flags.push(c.camera ? `looks like a ${c.camera} view` : "wrong view angle");
  const camNote = c.right_view == null && c.camera ? ` · Demon reads the camera as "${c.camera}" (not reliable for top and bottom views: judge by eye)` : "";
  if (c.only_that_part === false) flags.push("shows more than this part");
  if (c.complete === false) flags.push("part not complete");
  if (c.is_that_part === false) flags.push("not this part");
  return (
    <div className="text-[11px] leading-relaxed">
      <span className={flags.some((f) => !f.startsWith("same")) || bad.length ? "text-warn" : "text-ok"}>
        Demon's check{c.model ? ` (${c.model})` : ""}: {flags.length || bad.length ? [...flags].join(", ") || "watch out for" : "looks right"}</span>
      {bad.length > 0 && <span className="text-mute"> · {bad.slice(0, 4).join("; ")}</span>}
      {camNote && <span className="text-faint">{camNote}</span>}
    </div>
  );
}

export default function RefStudio() {
  const { openIn3D } = useApp();
  const [list, setList] = useState<RsSummary[]>([]);
  const [p, setP] = useState<RsProject | null>(null);
  const [stage, setStage] = useState<Stage>("reference");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState<{ kind: "main" | "view" | "part"; key?: string } | null>(null);
  const [queue, setQueue] = useState<{ paused: boolean; queued: number }>({ paused: false, queued: 0 });
  const [form, setForm] = useState({ prompt: "", category: "", style: "", materials: "", details: "", angle: "three-quarter" });
  const [newPart, setNewPart] = useState("");
  const [pickedModel, setPickedModel] = useState<string | null>(null);
  const [asm, setAsm] = useState({ atlas: 2048, stretch: true });
  const [modelOpts, setModelOpts] = useState({ budget: "medium", tex: 2048 });
  const fileIn = useRef<HTMLInputElement>(null);

  const loadList = useCallback(() => rs.list().then(setList).catch(() => {}), []);
  useEffect(() => { loadList(); rs.queue().then(setQueue).catch(() => {}); }, [loadList]);
  const open = async (id: string) => { setErr(""); const d = await rs.get(id); setP(d); setForm({ prompt: d.prompt || "", category: d.category || "", style: d.style || "", materials: d.materials || "", details: d.details || "", angle: d.angle || "three-quarter" }); setPreview(null); };
  // another page (All Sides "Build from parts") asks to open a project here
  useEffect(() => {
    const go = (id: string) => { open(id).then(() => setStage("parts")).catch((e) => setErr(e.message)); loadList(); };
    try { const id = localStorage.getItem("refstudio.open"); if (id) { localStorage.removeItem("refstudio.open"); go(id); } } catch { /* private window */ }
    const h = (e: Event) => { try { localStorage.removeItem("refstudio.open"); } catch { /* ignore */ } go((e as CustomEvent).detail); };
    window.addEventListener("ge-open-refstudio", h);
    return () => window.removeEventListener("ge-open-refstudio", h);
  }, []);

  // poll while any step of this project is queued or running
  const busyProject = !!p && (active(p.main) || VIEWS.some((v) => active(p.views[v])) || active(p.parts) || p.parts.items.some(active) || p.models.some((m) => active(m)));
  useEffect(() => {
    if (!p) return;
    const t = window.setInterval(() => {
      rs.get(p.id).then(setP).catch(() => {});
      rs.queue().then(setQueue).catch(() => {});
    }, busyProject ? 1500 : 6000);
    return () => window.clearInterval(t);
  }, [p?.id, busyProject]);

  const act = async (label: string, fn: () => Promise<any>) => {
    setBusy(label); setErr("");
    try { const r = await fn(); if (r && r.project) setP(r.project); else if (r && r.id && r.main) setP(r); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(""); }
  };
  const saveFields = async (): Promise<RsProject> => {
    if (!p) { const d = await rs.create({ ...form, name: form.prompt.slice(0, 60) || "New object" }); setP(d); loadList(); return d; }
    const named = p.name === "New object" && form.prompt.trim() ? { name: form.prompt.trim().split(/[,.]/)[0].slice(0, 60) } : {};
    const d = await rs.update(p.id, { ...form, ...named }); setP(d); if (named.name) loadList(); return d;
  };
  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    await act("upload", async () => {
      const d = p ?? await saveFields();
      const ids = [...(d.refs || [])];
      for (const f of Array.from(files)) ids.push((await api.upload(f)).id);
      return rs.update(d.id, { refs: ids.slice(0, 6) });
    });
  };

  // ---------------------------------------------------------------- no project open: the project list
  if (!p) {
    return (
      <div className="flex h-full min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[13px]"><Layers size={16} className="text-gold" /><span className="font-medium">3D Reference Studio</span>
          <span className="text-faint">· a reference picture, all six sides and every part, then a 3D model</span></header>
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          <div className="mx-auto max-w-4xl">
            <button className="btn btn-gold mb-5" onClick={() => { setP(null); act("new", async () => { const d = await rs.create({ name: "New object" }); loadList(); await open(d.id); }); }}>
              <Plus size={14} /> New object</button>
            {list.length === 0 ? <div className="text-sm text-faint">No objects yet.</div> : (
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
                {list.map((x) => (
                  <button key={x.id} className="card overflow-hidden text-left transition-colors hover:border-gold" onClick={() => open(x.id)}>
                    <div className="aspect-square bg-surface">{x.thumb ? <img src={img(x.thumb, 384)} className="h-full w-full object-contain" /> : <div className="flex h-full items-center justify-center text-faint"><ImagePlus size={22} /></div>}</div>
                    <div className="p-2.5"><div className="truncate text-[13px]">{x.name}</div><div className="text-[11px] text-faint">{x.views}/6 sides · {x.parts} parts</div></div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  const main = cur(p.main);
  const accepted = !!p.main.accepted;
  const stageDone: Record<Stage, boolean> = {
    reference: accepted, views: p.ready_for_3d.orbit_approved.length === 4, parts: p.parts.items.length > 0 && p.parts.items.every((i) => i.approved),
    model: p.models.some((m) => m.status === "done"),
    export: false,
  };
  const lastModel = [...p.models].reverse().find((m) => m.status === "done" && m.name);
  const builtModels = p.models.filter((m) => m.status === "done" && m.name);
  // a failed or cancelled 3D run is hidden once a later run from the same source has been started (its retry replaced it)
  const visibleModels = p.models.filter((m, i) => !((m.status === "error" || m.status === "cancelled") && p.models.slice(i + 1).some((x) => x.source === m.source)));
  const exportModel = builtModels.find((m) => m.name === pickedModel) || lastModel;

  // ---------------------------------------------------------------- left panel per stage
  const left = (
    <div className="space-y-4">
      {stage === "reference" && (
        <>
          <div>
            <div className="label mb-1.5">What to make</div>
            <textarea className="field min-h-24" placeholder="e.g. an abandoned military helicopter, rusty olive paint, broken windows" value={form.prompt} onChange={(e) => setForm({ ...form, prompt: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-2">
            {(["category", "style", "materials"] as const).map((k) => (
              <div key={k} className={k === "materials" ? "col-span-2" : ""}><div className="label mb-1 capitalize">{k}</div>
                <input className="field" value={form[k]} placeholder={{ category: "vehicle, prop, weapon…", style: "realistic, stylised…", materials: "painted metal, glass, rubber…" }[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></div>
            ))}
            <div className="col-span-2"><div className="label mb-1">Design details</div>
              <input className="field" value={form.details} placeholder="anything that must be there" onChange={(e) => setForm({ ...form, details: e.target.value })} /></div>
            <div className="col-span-2"><div className="label mb-1">Camera angle</div>
              <select className="field" value={form.angle} onChange={(e) => setForm({ ...form, angle: e.target.value })}>
                <option value="three-quarter">Three-quarter (best for 3D from one picture)</option><option value="front">Front</option><option value="side">Side</option></select></div>
          </div>
          <div>
            <div className="label mb-1.5">Reference pictures ({p.refs?.length || 0}/6)</div>
            <div className="flex flex-wrap gap-2">
              {(p.refs || []).map((a, i) => (
                <div key={a} className="group relative h-16 w-16 overflow-hidden rounded border border-line bg-surface">
                  <img src={img(a, 128)} className="h-full w-full object-cover" title={i === 0 ? "Main reference: it is redrawn" : "Its details are read by Demon"} />
                  <button className="absolute right-0.5 top-0.5 hidden rounded bg-bg/80 p-0.5 group-hover:block" onClick={() => act("refs", () => rs.update(p.id, { refs: (p.refs || []).filter((x) => x !== a) }))}><X size={11} /></button>
                </div>
              ))}
              <button className="flex h-16 w-16 items-center justify-center rounded border border-dashed border-line text-faint hover:border-gold hover:text-gold" onClick={() => fileIn.current?.click()} title="Add pictures">
                {busy === "upload" ? <Loader2 size={16} className="animate-spin" /> : <Upload size={16} />}</button>
              <input ref={fileIn} type="file" accept="image/*" multiple className="hidden" onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
            </div>
            {(p.refs?.length || 0) > 0 && <p className="mt-1.5 text-[11px] text-faint">The first picture is redrawn as a clean reference; Demon reads the details of the others.</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            <button className="btn btn-gold" disabled={!!busy || active(p.main)} onClick={() => act("gen", async () => { await saveFields(); return rs.run(p.id, { op: "main" }); })}>
              {active(p.main) ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} {main ? "Regenerate" : "Generate"}</button>
            {(p.refs?.length || 0) > 0 && <button className="btn" disabled={!!busy || active(p.main)} title="Use your first picture as it is"
              onClick={() => act("use", async () => { await saveFields(); return rs.run(p.id, { op: "main", use_upload: true }); })}>Use my picture</button>}
          </div>
        </>
      )}
      {stage === "views" && (
        <>
          <p className="text-[12px] leading-relaxed text-mute">Six views are drawn from your accepted reference picture with one seed, so they start from the same object. The image model can still drift: Demon compares every view with the reference and scores it. Approve each view you want to keep.</p>
          <button className="btn btn-gold w-full justify-center" disabled={!accepted || !!busy || VIEWS.some((v) => active(p.views[v]))}
            onClick={() => act("views", () => rs.run(p.id, { op: "views", only_missing: true }))}><Sparkles size={14} /> Generate All Sides</button>
          <button className="btn w-full justify-center" disabled={!accepted || !!busy || VIEWS.some((v) => active(p.views[v]))}
            onClick={() => act("views", () => rs.run(p.id, { op: "views", views: VIEWS }))}><RefreshCw size={13} /> Redraw all six</button>
          {!accepted && <p className="text-[12px] text-warn">Accept a reference picture first.</p>}
          <p className="text-[11px] text-faint">The 3D step uses front, left, back and right (Pixal3D multi-view). Top and bottom are for checking and comparison.</p>
        </>
      )}
      {stage === "parts" && (
        <>
          <p className="text-[12px] leading-relaxed text-mute">Demon finds the separate physical parts in the reference picture. Each part is then drawn on its own as a queued task, and Demon checks that the picture shows only that part, complete.</p>
          <button className="btn btn-gold w-full justify-center" disabled={!accepted || !!busy || active(p.parts)} onClick={() => act("parts", () => rs.run(p.id, { op: "parts" }))}>
            {active(p.parts) ? <Loader2 size={14} className="animate-spin" /> : <Scissors size={14} />} Generate Split Parts</button>
          {p.parts.items.length > 0 && <button className="btn w-full justify-center" disabled={!!busy || active(p.parts)} onClick={() => act("parts", () => rs.run(p.id, { op: "parts", draw: false }))}>Find the parts again (no drawing)</button>}
          <div className="flex gap-2"><input className="field" placeholder="Add a missing part…" value={newPart} onChange={(e) => setNewPart(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && newPart.trim()) { act("add", () => rs.addPart(p.id, newPart)); setNewPart(""); } }} />
            <button className="btn" disabled={!newPart.trim()} onClick={() => { act("add", () => rs.addPart(p.id, newPart)); setNewPart(""); }}><Plus size={13} /></button></div>
          {!accepted && <p className="text-[12px] text-warn">Accept a reference picture first.</p>}
          {p.parts.error && <p className="text-[12px] text-bad">{p.parts.error}</p>}
        </>
      )}
      {stage === "model" && (
        <>
          <div className="grid grid-cols-2 gap-2">
            <div><div className="label mb-1">Polygon budget</div><select className="field" value={modelOpts.budget} onChange={(e) => setModelOpts({ ...modelOpts, budget: e.target.value })}>
              <option value="low">Low (~2,000 faces)</option><option value="medium">Medium (~6,000)</option><option value="high">High (~15,000)</option></select></div>
            <div><div className="label mb-1">Textures</div><select className="field" value={modelOpts.tex} onChange={(e) => setModelOpts({ ...modelOpts, tex: +e.target.value })}>
              {[512, 1024, 2048, 4096].map((t) => <option key={t} value={t}>{t} px</option>)}</select></div>
          </div>
          <button className="btn btn-gold w-full justify-center" disabled={!!busy || p.ready_for_3d.orbit_approved.length < 4} onClick={() => act("m", () => rs.model(p.id, { source: "views", ...modelOpts }))}>
            <Box size={14} /> Generate 3D Model from the 4 views</button>
          {p.ready_for_3d.orbit_approved.length < 4 && <p className="text-[11px] text-warn">Needs approved front, left, back and right views ({p.ready_for_3d.orbit_approved.length}/4 approved).</p>}
          <button className="btn w-full justify-center" disabled={!!busy || !accepted} onClick={() => act("m", () => rs.model(p.id, { source: "reference", ...modelOpts }))}>
            <Box size={14} /> Generate from the reference picture only</button>
          <p className="text-[11px] leading-relaxed text-faint">In earlier tests the single-picture route (TRELLIS.2) kept shapes better than multi-view; try both and compare. Each run is a full game-ready build: clean quads, baked textures, named parts, LODs and collision.</p>
          <div className="border-t border-line pt-3">
            <div className="label mb-1.5">Built from the parts</div>
            {p.parts.items.filter((i) => i.approved).length === 0 && <p className="text-[11px] text-faint">Approve part pictures on the Split parts step first.</p>}
            {p.parts.items.filter((i) => i.approved).map((i) => {
              const runs = p.models.filter((m) => m.source === `part:${i.id}`);
              const last = runs[runs.length - 1];
              return (
                <div key={i.id} className="flex items-center justify-between gap-2 py-0.5 text-[12px]"><span className="truncate">{i.name}</span>
                  {last && active(last) ? <span className="flex items-center gap-1 text-[11px] text-gold"><Loader2 size={11} className="animate-spin" />{last.job?.status === "queued" ? `queued${last.job.position ? ` #${last.job.position}` : ""}` : `${Math.round((last.job?.progress || 0) * 100)}%`}</span>
                    : last?.status === "done" ? <span className="text-[11px] text-ok">mesh ready</span>
                    : last?.status === "deleted" && (last as any).recoverable && last.job?.id ? <span className="flex items-center gap-1.5"><span className="text-[11px] text-warn" title={(last as any).error}>mesh deleted</span>
                      <button className="btn !py-0.5 text-[11px]" disabled={!!busy} title="Rebuild it from the mesh Davency already generated (nothing is generated again)" onClick={() => act("m", () => api.recoverJob(last.job!.id))}>Recover</button></span>
                    : <button className="btn !py-0.5 text-[11px]" disabled={!!busy} onClick={() => act("m", () => rs.model(p.id, { source: `part:${i.id}`, ...modelOpts, parts: "off" }))}>{last?.status === "error" ? "Retry mesh" : "Build mesh"}</button>}</div>);
            })}
            {p.parts.items.some((i) => i.approved) && <>
              <button className="btn mt-2 w-full justify-center" disabled={!!busy} onClick={() => act("pm", () => rs.partMeshes(p.id, modelOpts))}>Build all missing part meshes</button>
              <p className="mt-1 text-[11px] text-faint">Each part gets the polygon budget above, so the assembled model has about {p.parts.items.filter((i) => i.approved).length} × that ({p.parts.items.filter((i) => i.approved).length * ({ low: 2000, medium: 6000, high: 15000 } as Record<string, number>)[modelOpts.budget] * 2 / 1000}k triangles). Low suits small parts.</p></>}
            <div className="mt-3 flex items-center gap-2 text-[12px]">
              <select className="field !w-auto !py-1" value={asm.atlas} onChange={(e) => setAsm({ ...asm, atlas: +e.target.value })} title="One texture for all parts">
                {[1024, 2048, 4096].map((t) => <option key={t} value={t}>atlas {t}px</option>)}</select>
              <label className="flex items-center gap-1" title="Let a part stretch up to 25% per axis to fill its box"><input type="checkbox" checked={asm.stretch} onChange={(e) => setAsm({ ...asm, stretch: e.target.checked })} /> fit boxes</label>
            </div>
            <button className="btn btn-gold mt-2 w-full justify-center" disabled={!!busy || p.models.filter((m) => m.source.startsWith("part:") && m.status === "done").length < 2}
              onClick={() => act("asm", () => rs.assemble(p.id, asm))}><Layers size={14} /> Assemble the parts</button>
            <p className="mt-1 text-[11px] leading-relaxed text-faint">Each part is placed by where Demon finds it in the approved front and right views, scaled to that box, small gaps closed, then all parts share one texture atlas and one material. Then it is compared with the views. Fine-tune positions on the 3D page.</p>
          </div>
        </>
      )}
      {stage === "export" && (
        <>
          <div className="label mb-1">Model to export</div>
          {builtModels.length === 0 ? <p className="text-[12px] text-faint">No 3D model built yet.</p> : builtModels.map((m) => (
            <button key={m.name} className={`block w-full rounded-lg border px-3 py-2 text-left text-[12px] ${exportModel?.name === m.name ? "border-gold" : "border-line hover:border-mute"}`} onClick={() => setPickedModel(m.name!)}>
              <div className="truncate">{m.name}</div><div className="text-[11px] text-faint">{m.label} · {(m.triangles || 0).toLocaleString()} tris{m.name && p.comparisons?.[m.name]?.score != null ? ` · match ${p.comparisons[m.name].score}%` : ""}</div></button>))}
          <p className="text-[11px] leading-relaxed text-faint">Retopology, UV checks, part edits and pivots are on the 3D page ("Edit on the 3D page" at the top). The Export Studio writes the engine files from the model as it is there.</p>
        </>
      )}
      {err && <div className="rounded border border-bad/40 bg-bad/10 px-3 py-2 text-[12px] text-bad">{err}</div>}
    </div>
  );

  // ---------------------------------------------------------------- centre
  const versionBar = (slot: RsSlot, kind: "main" | "view" | "part", key?: string) => slot.versions.length > 1 && (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-faint">Versions</span>
      {slot.versions.map((v, i) => (
        <button key={v.asset_id} className={`h-10 w-10 overflow-hidden rounded border ${i === slot.current ? "border-gold" : "border-line hover:border-mute"}`}
          onClick={() => act("v", () => rs.choose(p.id, { slot: kind, key, version: i }))}><img src={img(v.asset_id, 96)} className="h-full w-full object-cover" /></button>
      ))}
    </div>
  );

  const bigPicture = (slot: RsSlot | RsPart | undefined, kind: "main" | "view" | "part", key: string | undefined, title: string) => {
    const v = cur(slot as RsSlot);
    const ok = kind === "main" ? slot?.accepted : slot?.approved;
    return (
      <div className="flex h-full flex-col gap-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[13px]"><span className="font-medium">{title}</span>{slot && <Status s={slot as RsSlot} />}</div>
          <div className="flex gap-2">
            {v && <button className={`btn !py-1 text-xs ${ok ? "!border-ok !text-ok" : "btn-gold"}`} disabled={!!busy}
              onClick={() => act("ok", () => rs.choose(p.id, { slot: kind, key, approved: !ok }))}><Check size={13} /> {ok ? (kind === "main" ? "Accepted" : "Approved") : kind === "main" ? "Accept" : "Approve"}</button>}
            {kind !== "main" && <button className="btn !py-1 text-xs" disabled={!!busy || !accepted || active(slot as RsSlot)}
              onClick={() => act("re", () => kind === "view" ? rs.run(p.id, { op: "views", views: [key as RsView] }) : rs.run(p.id, { op: "part", part: key }))}><RefreshCw size={12} /> Regenerate</button>}
          </div>
        </div>
        <div className="relative min-h-0 flex-1 overflow-hidden rounded-lg border border-line bg-surface">
          {v ? <img src={img(v.asset_id)} className="h-full w-full object-contain" />
            : <div className="flex h-full flex-col items-center justify-center gap-2 text-sm text-faint">{active(slot as RsSlot) ? <><Loader2 className="animate-spin text-gold" />{(slot as RsSlot).job?.message}</> : "Nothing drawn yet"}</div>}
          {v && active(slot as RsSlot) && <div className="absolute inset-x-0 bottom-0 bg-bg/85 px-3 py-1.5 text-[12px] text-gold"><Loader2 size={12} className="mr-1 inline animate-spin" />{(slot as RsSlot).job?.message}</div>}
        </div>
        {slot && slot.error && (slot.status === "error" || slot.status === "cancelled") && <div className="text-[12px] text-bad">{slot.error}</div>}
        <CheckNote v={v} />
        {v && <div className="text-[11px] text-faint">{v.engine}{v.seconds ? ` · ${v.seconds}s` : ""}{v.width ? ` · ${v.width}×${v.height}` : ""}{v.design_by ? ` · prompt by ${v.design_by}` : ""}</div>}
        {slot && versionBar(slot as RsSlot, kind, key)}
      </div>
    );
  };

  let centre: React.ReactNode;
  if (stage === "export") {
    centre = exportModel ? <ExportStudio model={exportModel.name!} /> : <div className="flex h-full items-center justify-center text-sm text-faint">Build a 3D model first.</div>;
  } else if (stage === "reference" || (preview && stage !== "model")) {
    centre = preview?.kind === "view" ? bigPicture(p.views[preview.key as RsView], "view", preview.key, `${preview.key} view`)
      : preview?.kind === "part" ? bigPicture(p.parts.items.find((i) => i.id === preview.key), "part", preview.key, p.parts.items.find((i) => i.id === preview.key)?.name || "part")
      : bigPicture(p.main, "main", undefined, "Reference picture");
  } else if (stage === "views") {
    centre = (
      <div className="grid h-full grid-cols-3 grid-rows-2 gap-3">
        {VIEWS.map((v) => {
          const s = p.views[v]; const ver = cur(s);
          return (
            <div key={v} className={`flex min-h-0 flex-col overflow-hidden rounded-lg border ${s.approved ? "border-ok/60" : "border-line"} bg-surface`}>
              <div className="flex items-center justify-between px-2 py-1 text-[12px]"><span className="capitalize">{v}{ORBIT.includes(v) && <span className="text-faint"> · 3D</span>}</span><Status s={s} /></div>
              <button className="min-h-0 flex-1" onClick={() => setPreview({ kind: "view", key: v })}>
                {ver ? <img src={img(ver.asset_id, 512)} className="h-full w-full object-contain" /> : <div className="flex h-full items-center justify-center text-[11px] text-faint">{active(s) ? <Loader2 size={16} className="animate-spin text-gold" /> : "—"}</div>}</button>
              <div className="flex items-center justify-between gap-1 border-t border-line px-2 py-1">
                <span className="truncate text-[11px] text-mute">{ver?.check?.score != null ? `match ${ver.check.score}/10` : ver?.check?.skipped ? "not checked" : ""}</span>
                <span className="flex gap-1">
                  {ver && <button className={`rounded p-1 ${s.approved ? "text-ok" : "text-faint hover:text-ok"}`} title={s.approved ? "Approved" : "Approve"} onClick={() => act("ok", () => rs.choose(p.id, { slot: "view", key: v, approved: !s.approved }))}><Check size={13} /></button>}
                  <button className="rounded p-1 text-faint hover:text-ink" title="Regenerate this view" disabled={!accepted || active(s)} onClick={() => act("re", () => rs.run(p.id, { op: "views", views: [v] }))}><RefreshCw size={12} /></button>
                  {ver && <button className="rounded p-1 text-faint hover:text-ink" title="Look closer" onClick={() => setPreview({ kind: "view", key: v })}><Eye size={13} /></button>}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    );
  } else if (stage === "parts") {
    centre = p.parts.items.length === 0 ? (
      <div className="flex h-full items-center justify-center text-sm text-faint">{active(p.parts) ? <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin text-gold" />{p.parts.job?.message}</span> : "No parts yet: press Generate Split Parts."}</div>
    ) : (
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
        {p.parts.items.map((i) => {
          const ver = cur(i); const thumb = ver?.asset_id || i.crop;
          return (
            <div key={i.id} className={`flex flex-col overflow-hidden rounded-lg border ${i.approved ? "border-ok/60" : "border-line"} bg-surface`}>
              <button className="relative aspect-square" onClick={() => setPreview({ kind: "part", key: i.id })}>
                {thumb ? <img src={img(thumb, 384)} className={`h-full w-full object-contain ${ver ? "" : "opacity-50"}`} /> : <div className="flex h-full items-center justify-center text-faint"><ImagePlus size={18} /></div>}
                {!ver && i.crop && <span className="absolute left-1 top-1 rounded bg-bg/80 px-1 text-[10px] text-faint">area in the reference</span>}
              </button>
              <div className="space-y-1 border-t border-line px-2 py-1.5">
                <div className="flex items-center justify-between gap-1"><span className="flex min-w-0 items-center text-[12px]"><input key={i.name} defaultValue={i.name} title="Rename (the next redraw uses the new name)"
                  className="min-w-0 flex-1 truncate border-0 bg-transparent p-0 outline-none focus:text-gold"
                  onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== i.name) act("rn", () => rs.renamePart(p.id, i.id, v)); }}
                  onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />{i.moving && <span className="shrink-0 text-faint" title="Moves or is animated separately"> · moving</span>}</span><Status s={i} /></div>
                {active(i) && i.job?.status === "running" && <div className="h-1 overflow-hidden rounded bg-raised"><div className="h-full bg-gold transition-all" style={{ width: `${Math.max(4, (i.job.progress || 0) * 100)}%` }} /></div>}
                <div className="flex justify-end gap-1">
                  {ver && <button className={`rounded p-1 ${i.approved ? "text-ok" : "text-faint hover:text-ok"}`} title={i.approved ? "Approved" : "Approve"} onClick={() => act("ok", () => rs.choose(p.id, { slot: "part", key: i.id, approved: !i.approved }))}><Check size={13} /></button>}
                  <button className="rounded p-1 text-faint hover:text-ink" title={ver ? "Regenerate" : (i.status === "error" ? "Retry" : "Draw")} disabled={!accepted || active(i)} onClick={() => act("re", () => rs.run(p.id, { op: "part", part: i.id }))}><RefreshCw size={12} /></button>
                  <button className="rounded p-1 text-faint hover:text-bad" title="Remove from the list" disabled={active(i)} onClick={() => act("rm", () => rs.removePart(p.id, i.id))}><Trash2 size={12} /></button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    );
  } else {
    const built = p.models.filter((m) => m.status === "done" && m.name);
    const shownModel = built.find((m) => m.name === pickedModel) || lastModel;
    const cmp = shownModel?.name ? p.comparisons?.[shownModel.name] : undefined;
    centre = shownModel ? (
      <div className="flex h-full flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[13px]">
          <span className="flex items-center gap-2">
            {built.length > 1 ? <select className="field !w-auto !py-1 text-[12px]" value={shownModel.name} onChange={(e) => setPickedModel(e.target.value)}>
              {built.map((m) => <option key={m.name} value={m.name}>{m.name} ({m.label})</option>)}</select> : <span className="font-medium">{shownModel.name}</span>}
            <span className="text-faint">{built.length > 1 ? "" : `${shownModel.label} · `}{(shownModel.triangles || 0).toLocaleString()} triangles</span></span>
          <span className="flex gap-2">
            <button className="btn !py-1 text-xs" disabled={!!busy || active(cmp)} onClick={() => act("cmp", () => rs.compare(p.id, shownModel.name!))}>
              {active(cmp) ? <Loader2 size={13} className="animate-spin" /> : <Eye size={13} />} Compare with the views</button>
            <button className="btn btn-gold !py-1 text-xs" onClick={() => openIn3D(shownModel.name!)}>Topology, UV, LODs & export <ChevronRight size={13} /></button></span></div>
        <div className="min-h-[280px] flex-1 overflow-hidden rounded-lg border border-line"><ModelViewer key={shownModel.name} url={`/api/3d/${shownModel.name}/glb`} className="h-full w-full" /></div>
        {shownModel.similarity?.shape != null && <div className="text-[12px] text-mute">Demon's opinion against the reference picture: shape {shownModel.similarity.shape}/10, colours {shownModel.similarity.colours ?? "?"}/10</div>}
        {cmp && (active(cmp) ? <div className="text-[12px] text-gold"><Loader2 size={12} className="mr-1 inline animate-spin" />{cmp.job?.message}</div>
          : cmp.status === "error" || cmp.status === "cancelled" ? <div className="text-[12px] text-bad">Comparison {cmp.status}: {cmp.error}</div>
          : cmp.views && (
            <div className="rounded-lg border border-line p-3">
              <div className="mb-2 flex items-baseline justify-between text-[13px]"><span><span className="font-medium">Outline match with the views: {cmp.score ?? "—"}%</span>
                {cmp.yaw ? <span className="text-[12px] text-mute"> · measured with the model turned {Math.round(cmp.yaw)}° (the way it best matches the side views)</span> : null}</span>
                <span className="text-[11px] text-faint">overlap of the model's outline and each picture's outline (both scaled to the same height) · white both · <span className="text-bad">red picture only</span> · <span className="text-gold">blue model only</span></span></div>
              <div className="grid grid-cols-3 gap-2 lg:grid-cols-6">
                {VIEWS.map((v) => { const r = cmp.views?.[v]; const ver = cur(p.views[v]); return (
                  <div key={v} className="text-[11px]">
                    <div className="mb-1 flex justify-between"><span className="capitalize">{v}</span><span className={r?.iou == null ? "text-faint" : r.iou >= 0.8 ? "text-ok" : r.iou >= 0.6 ? "text-warn" : "text-bad"}>{r?.iou != null ? `${Math.round(r.iou * 100)}%` : r?.error ? "error" : "—"}</span></div>
                    <div className="grid grid-cols-2 gap-0.5 rounded bg-black/40">
                      {ver ? <img src={img(ver.asset_id, 192)} className="aspect-square w-full object-contain" title="the view picture" /> : <div />}
                      {r?.diff ? <img src={img(r.diff, 192)} className="aspect-square w-full object-contain" title="difference" /> : <div className="aspect-square" />}</div>
                    {r && r.approved_view === false && <div className="mt-0.5 text-faint">view not approved</div>}
                  </div>); })}
              </div>
            </div>))}
      </div>
    ) : <div className="flex h-full items-center justify-center text-sm text-faint">{p.models.some((m) => active(m)) ? <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin text-gold" />Building… (progress on the right)</span> : "No 3D model built yet."}</div>;
  }

  // ---------------------------------------------------------------- right panel: queue and runs
  const tasks = [
    ...(p.main.job ? [{ key: "main", label: "Reference picture", s: p.main as RsSlot }] : []),
    ...VIEWS.filter((v) => p.views[v].job).map((v) => ({ key: v, label: `${v} view`, s: p.views[v] as RsSlot })),
    ...(p.parts.job ? [{ key: "parts", label: "Find parts", s: p.parts as any as RsSlot }] : []),
    ...p.parts.items.filter((i) => i.job).map((i) => ({ key: i.id, label: `Part: ${i.name}`, s: i as RsSlot })),
    ...visibleModels.map((m, n) => ({ key: `m${n}`, label: `3D: ${m.label}`, s: { versions: [], current: null, job: m.job, status: m.status, error: m.error } as RsSlot })),
  ];
  // one row per task: the six views share one task, so their rows are merged ("front, back, … views")
  const byJob = new Map<string, { key: string; label: string; s: RsSlot }>();
  for (const t of tasks) {
    const id = t.s.job?.id || t.key;
    const had = byJob.get(id);
    if (had && VIEWS.includes(t.key as RsView)) had.label = had.label.replace(/ views?$/, "") + `, ${t.key} views`;
    else if (!had) byJob.set(id, { ...t });
  }
  const rows = [...byJob.values()];
  const live = rows.filter((t) => active(t.s));
  const right = (
    <div className="space-y-4">
      <div>
        <div className="mb-1.5 flex items-center justify-between"><span className="label">Queue</span>
          <button className="btn !px-2 !py-0.5 text-[11px]" onClick={() => rs.pause(!queue.paused).then(setQueue)} title={queue.paused ? "Start queued tasks again" : "Let the running task finish, hold the rest"}>
            {queue.paused ? <><Play size={11} /> Resume</> : <><Pause size={11} /> Pause</>}</button></div>
        {queue.paused && <div className="mb-1.5 text-[11px] text-warn">Paused: queued tasks wait.</div>}
        {live.length === 0 ? <div className="text-[12px] text-faint">Nothing running for this object.</div> : live.map((t) => (
          <div key={t.key} className="mb-1.5 rounded border border-line bg-surface px-2 py-1.5">
            <div className="flex items-center justify-between gap-2 text-[12px]"><span className="truncate capitalize">{t.label}</span>
              <button className="text-faint hover:text-bad" title="Cancel" onClick={() => t.s.job && api.cancelJob(t.s.job.id).then(() => rs.get(p.id).then(setP))}><X size={12} /></button></div>
            <div className="truncate text-[11px] text-mute">{t.s.job?.status === "queued" ? `queued${t.s.job.position ? ` (#${t.s.job.position})` : ""}` : t.s.job?.message}</div>
            {t.s.job?.status === "running" && <div className="mt-1 h-1 overflow-hidden rounded bg-raised"><div className="h-full bg-gold transition-all" style={{ width: `${Math.max(3, (t.s.job.progress || 0) * 100)}%` }} /></div>}
          </div>
        ))}
        {rows.filter((t) => t.s.job && (t.s.job.status === "error" || t.s.job.status === "cancelled")).map((t) => (
          <div key={t.key} className="mb-1.5 flex items-center justify-between gap-2 rounded border border-bad/30 px-2 py-1.5 text-[12px]">
            <span className="min-w-0 truncate capitalize" title={t.s.job?.error || ""}>{t.label}: <span className="text-bad">{t.s.job?.status === "error" ? "failed" : "cancelled"}</span></span>
            <button className="btn !px-1.5 !py-0.5 text-[11px]" onClick={() => act("retry", () => api.retryJob(t.s.job!.id).then(() => rs.get(p.id)))}>Retry</button></div>
        ))}
      </div>
      {p.parts.items.length > 0 && (
        <div><div className="label mb-1.5">Parts{p.parts.object ? ` of the ${p.parts.object}` : ""}</div>
          {p.parts.items.map((i) => <button key={i.id} className="flex w-full items-center justify-between gap-2 py-0.5 text-left text-[12px] hover:text-gold" onClick={() => { setStage("parts"); setPreview({ kind: "part", key: i.id }); }}>
            <span className="truncate">{i.name}</span><Status s={i} /></button>)}
          {p.parts.found_by && <div className="mt-1 text-[11px] text-faint">found by {p.parts.found_by}</div>}
        </div>
      )}
      {visibleModels.length > 0 && (
        <div><div className="label mb-1.5">3D models</div>
          {visibleModels.map((m, n) => (
            <div key={n} className="py-0.5 text-[12px]">
              {m.status === "done" && m.name ? <button className="truncate text-left hover:text-gold" onClick={() => { setStage("model"); setPickedModel(m.name!); }}>{m.name}</button> : <span className="text-mute">{m.status === "deleted" ? m.name : m.label}</span>}
              <span className="text-faint"> · {m.status === "done" ? `${(m.triangles || 0).toLocaleString()} tris${m.name && p.comparisons?.[m.name]?.score != null ? ` · match ${p.comparisons[m.name].score}%` : ""}`
                : m.status === "deleted" ? <span className="text-warn" title={(m as any).error}>deleted from the 3D library</span>
                : active(m) ? `${(m as any).phase || m.status}${m.job?.status === "running" ? ` ${Math.round((m.job?.progress || 0) * 100)}%` : ""}` : m.status}</span>
              {m.status === "deleted" && (m as any).recoverable && m.job?.id && (
                <button className="btn ml-1 !py-0 text-[10.5px]" disabled={!!busy} title="Rebuild it from the mesh Davency already generated (nothing is generated again)"
                  onClick={() => act("m", () => api.recoverJob(m.job!.id))}>Recover</button>)}</div>
          ))}
        </div>
      )}
    </div>
  );

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-[13px]">
        <button className="text-faint hover:text-ink" onClick={() => { setP(null); loadList(); }} title="All objects"><Layers size={16} className="text-gold" /></button>
        <input className="w-56 truncate border-0 bg-transparent font-medium outline-none focus:ring-0" value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })}
          onBlur={(e) => rs.update(p.id, { name: e.target.value }).then(setP).catch(() => {})} />
        <nav className="ml-2 flex items-center gap-1 overflow-x-auto">
          {STAGES.map((s, n) => (
            <div key={s.id} className="flex items-center">
              {n > 0 && <ChevronRight size={13} className="mx-0.5 text-faint" />}
              <button className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12px] ${stage === s.id ? "bg-raised text-ink" : "text-mute hover:text-ink"}`} onClick={() => { setStage(s.id); setPreview(null); }}>
                <span className={`flex h-4 w-4 items-center justify-center rounded-full text-[10px] ${stageDone[s.id] ? "bg-ok text-bg" : "border border-line"}`}>{stageDone[s.id] ? <Check size={10} /> : n + 1}</span>{s.label}</button>
            </div>
          ))}
          <button className="ml-3 rounded-md border border-line px-2.5 py-1 text-[12px] text-mute hover:text-ink disabled:opacity-40" disabled={!lastModel}
            onClick={() => { const m = builtModels.find((x) => x.name === pickedModel) || lastModel; if (m) openIn3D(m.name!); }}
            title="Retopology, UV and texture checks, part edits and pivots">Edit on the 3D page</button>
        </nav>
      </header>
      <div className="flex min-h-0 flex-1">
        <aside className="w-[300px] shrink-0 overflow-y-auto border-r border-line p-4">{left}</aside>
        <section className="flex min-w-0 flex-1 flex-col p-4">
          {preview && stage !== "reference" && <button className="mb-2 self-start text-[12px] text-mute hover:text-ink" onClick={() => setPreview(null)}>← Back to the board</button>}
          <div className="min-h-0 flex-1 overflow-y-auto">{centre}</div>
        </section>
        <aside className="w-[260px] shrink-0 overflow-y-auto border-l border-line p-4">{right}</aside>
      </div>
      <footer className="h-28 shrink-0 overflow-y-auto border-t border-line px-4 py-2 font-mono text-[11px] text-mute">
        {[...(p.history || [])].reverse().slice(0, 40).map((h, i) => <div key={i}><span className="text-faint">{time(h.time)}</span> {h.text}</div>)}
        {(!p.history || p.history.length === 0) && <span className="text-faint">History of this object appears here.</span>}
      </footer>
    </div>
  );
}
