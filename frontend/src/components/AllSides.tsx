import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import QualityMode from "./QualityMode";
import { ArrowLeft, Box, Check, CircleAlert, Layers, Loader2, Pause, Play, RefreshCw, RotateCcw, Sparkles, Upload, Wand2, X } from "lucide-react";
import { api } from "../api";
import { allsides, VIEWS, type AsImage, type AsSetting, type AsSlot, type AsState, type AsView } from "../memoryApi";
import InspectViewer from "./InspectViewer";
import { Toggle } from "./ui";

// ALL SIDES (3D Generate menu): one picture -> six consistent views -> fix single views -> approve -> 3D model from the approved views.
// Everything shown comes from the project database (projects.db): statuses, versions, checks, pictures sent, comparisons.

const STATUS_STYLE: Record<string, string> = {
  empty: "text-faint", generating: "text-gold", checking: "text-gold", generated: "text-ink", needs_correction: "text-warn", approved: "text-ok", error: "text-bad",
};
const ORIGINAL_VIEWS = ["auto", "front", "back", "left", "right", "top", "bottom", "three-quarter", "other"];
const ago = (t: number) => { const s = Date.now() / 1000 - t; return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t * 1000).toLocaleDateString(); };

function Settings({ spec, value, onChange }: { spec: Record<string, AsSetting>; value: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void }) {
  const on = Object.entries(spec).filter(([, s]) => s.supported);
  const off = Object.entries(spec).filter(([, s]) => !s.supported);
  return (
    <div className="space-y-2 text-[12px]">
      {on.map(([k, s]) => (
        <label key={k} className="block" title={`${s.help || ""}${s.maps_to ? ` (${s.maps_to})` : ""}`}>
          <div className="mb-0.5 flex justify-between text-mute"><span>{k.replace(/_/g, " ")}</span><span className="text-faint">{String(value[k] ?? s.default ?? "auto")}</span></div>
          {s.kind === "bool" ? <Toggle on={Boolean(value[k] ?? s.default)} onChange={(v) => onChange({ ...value, [k]: v })} label={k} />
            : s.kind === "choice" ? <select className="field !py-1" value={String(value[k] ?? s.default)} onChange={(e) => onChange({ ...value, [k]: +e.target.value })}>
                {s.choices!.map((c) => <option key={c} value={c}>{c} MP{c === 1 ? " (1024 px)" : c === 4 ? " (native, slower)" : ""}</option>)}</select>
            : k === "seed" ? <input className="field !py-1" placeholder="project seed" value={String(value[k] ?? "")} onChange={(e) => onChange({ ...value, [k]: e.target.value.replace(/\D/g, "") || null })} />
            : <input type="range" className="w-full accent-[var(--color-gold)]" min={s.min} max={s.max} step={s.step || 1} value={Number(value[k] ?? s.default)}
                onChange={(e) => onChange({ ...value, [k]: +e.target.value })} />}
          <div className="text-[10.5px] text-faint">{s.help}</div>
        </label>))}
      {off.length > 0 && <details className="text-[11px] text-faint"><summary className="cursor-pointer">Not available in this model ({off.map(([k]) => k.replace(/_/g, " ")).join(", ")})</summary>
        {off.map(([k, s]) => <div key={k} className="mt-1"><span className="text-mute">{k.replace(/_/g, " ")}:</span> {s.why}</div>)}</details>}
    </div>
  );
}

function Checks({ img }: { img: AsImage }) {
  const c = img.checks || {};
  return (
    <div className="space-y-1.5 text-[11.5px]">
      {c.original && <div className="text-ok">This is your original upload, used as this view.</div>}
      {c.pictures && <div><span className="text-faint">Pictures sent to {img.model}:</span> {c.pictures.map((p) => <span key={p.n} className={p.connected ? "" : "text-bad"} title={p.file}> {p.n}. {p.label}{p.connected ? "" : " (NOT connected)"};</span>)}</div>}
      {(c.problems?.length ?? 0) > 0 && <div className="text-warn">Problems: {c.problems!.join("; ")}</div>}
      {(c.warnings?.length ?? 0) > 0 && <div className="text-mute">Warnings: {c.warnings!.join("; ")}</div>}
      {c.demon && !c.demon.skipped && <div className="text-mute">Demon ({c.demon.model}): {c.demon.components?.map((x) => { const st = x.status || (x.visible === false ? "missing" : "visible");
          return <span key={x.name} className={st === "missing" ? "text-warn" : st === "occluded" ? "text-faint" : "text-ok"} title={x.note}> {st === "missing" ? "✗" : st === "occluded" ? "◌" : "✓"} {x.name}</span>; })}
        {c.demon.camera ? ` · sees a ${c.demon.camera} view` : ""}{c.demon.differences?.length ? ` · ${c.demon.differences.join("; ")}` : ""}</div>}
      {c.demon?.skipped && <div className="text-faint">Demon check skipped: {c.demon.skipped}</div>}
      {c.measured && <div className="text-faint">Measured: {c.measured.width}×{c.measured.height} px
        {c.measured.sharpness_vs_original != null ? ` · sharpness ${Math.round(c.measured.sharpness_vs_original * 100)}% of the original` : ""}
        {c.measured.colour_similarity != null ? ` · colour similarity ${c.measured.colour_similarity}` : ""}</div>}
      {c.impact?.structural_change && <div className="text-warn">Structural change: {c.impact.explanation} (flagged for review: {(c.impact.affects_views || []).join(", ") || "none"})</div>}
    </div>
  );
}

function Editor({ st, view, onClose, reload }: { st: AsState; view: AsView; onClose: () => void; reload: () => void }) {
  const slot = st.views[view];
  const [sel, setSel] = useState<AsImage | null>(slot.current);
  const [req, setReq] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => { setSel((s) => slot.versions.find((v) => v.id === s?.id) ? { ...(slot.current?.id === s?.id ? slot.current : s)! } : slot.current); }, [slot]);
  const shown = sel && slot.current && sel.id === slot.current.id ? slot.current : sel;
  const act = async (fn: () => Promise<unknown>) => { setBusy(true); setErr(""); try { await fn(); reload(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const running = ["generating", "checking"].includes(slot.status);
  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div className="card flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-line px-4 py-2.5 text-[13px]">
          <span className="font-medium capitalize">{view} view</span>
          <span className={STATUS_STYLE[slot.status]}>{slot.status_label}</span>
          {slot.approved_id && <span className="text-ok">· approved: v{slot.versions.find((v) => v.id === slot.approved_id)?.version}</span>}
          <button className="btn-ghost btn ml-auto !px-2 !py-1" onClick={onClose}><X size={15} /></button>
        </div>
        <div className="grid min-h-0 flex-1 gap-4 overflow-y-auto p-4 md:grid-cols-[1fr_320px]">
          <div className="min-w-0">
            {shown?.url ? <img src={shown.url} className="mx-auto max-h-[52vh] rounded-lg border border-line bg-surface object-contain" /> : <div className="py-20 text-center text-faint">No picture yet</div>}
            <div className="mt-2 flex gap-1.5 overflow-x-auto pb-1">
              {slot.versions.map((v) => (
                <button key={v.id} onClick={() => setSel(v)} title={v.request || v.model}
                  className={`relative shrink-0 overflow-hidden rounded border ${sel?.id === v.id ? "border-gold" : "border-line"}`}>
                  {v.url && <img src={v.url} className="h-14 w-14 object-cover" />}
                  <span className="absolute bottom-0 left-0 bg-black/70 px-1 text-[10px]">v{v.version}{v.id === slot.approved_id ? " ✓" : ""}{v.id === slot.current?.id ? " •" : ""}</span>
                </button>))}
            </div>
            {shown && <div className="mt-2 text-[11.5px] text-faint">v{shown.version} · {shown.model} · {shown.role}{shown.seed != null ? ` · seed ${shown.seed}` : ""} · {ago(shown.created)}
              {shown.request ? <div className="text-mute">Request: {shown.request}</div> : null}</div>}
            {shown && <div className="mt-2"><Checks img={shown} /></div>}
          </div>
          <div className="space-y-3">
            {slot.note && <div className="rounded bg-surface px-2 py-1.5 text-[11.5px] text-warn">{slot.note}</div>}
            {sel && slot.current && sel.id !== slot.current.id && (
              <button className="btn w-full justify-center text-xs" disabled={busy || running} onClick={() => act(() => allsides.action(st.project.id, view, "restore", { image_id: sel.id }))}>
                <RotateCcw size={13} /> Restore v{sel.version} as the current picture</button>)}
            <div>
              <div className="label mb-1">Correction (only this view is redrawn)</div>
              <textarea className="field min-h-24 resize-y text-[12.5px]" value={req} onChange={(e) => setReq(e.target.value)}
                placeholder={`e.g. The ${view} view is missing the blades behind the grille. Keep everything else the same.`} />
              <div className="mt-1 text-[10.5px] text-faint">Sent with: this picture, your original, and the approved neighbouring views (up to {st.engine.max_pictures} pictures), earlier corrections of this view and the pinned rules.</div>
              <div className="mt-2 grid grid-cols-2 gap-1.5">
                <button className="btn btn-gold justify-center text-xs" disabled={busy || running || req.trim().length < 3 || !slot.current} title="Edits this picture: keeps its layout, changes what you describe"
                  onClick={() => act(async () => { await allsides.correct(st.project.id, view, req.trim(), "fix"); setReq(""); })}><Wand2 size={13} /> Fix this picture</button>
                <button className="btn justify-center text-xs" disabled={busy || running || req.trim().length < 3 || !slot.current} title="Draws this view again from your original and the approved views, with your instruction: for parts that are drawn wrongly"
                  onClick={() => act(async () => { await allsides.correct(st.project.id, view, req.trim(), "redraw"); setReq(""); })}><RefreshCw size={13} /> Redraw this view</button>
              </div>
              <div className="mt-1 text-[10.5px] text-faint">Fix keeps the picture's layout. Redraw starts again from your original: use it when a part is drawn wrongly.</div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <button className="btn text-xs" disabled={busy || running} onClick={() => file.current?.click()}><Upload size={13} /> Replace image</button>
              <input ref={file} type="file" accept="image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = "";
                if (f) act(async () => { const a = await api.upload(f); await allsides.action(st.project.id, view, "replace", { asset_id: a.id, note: `replaced with ${f.name}` }); }); }} />
              {slot.current && slot.approved_id !== slot.current.id &&
                <button className="btn text-xs !text-ok" disabled={busy || running} onClick={() => act(() => allsides.action(st.project.id, view, "approve"))}><Check size={13} /> Approve v{slot.current.version}</button>}
              {slot.approved_id && <button className="btn text-xs" disabled={busy} onClick={() => act(() => allsides.action(st.project.id, view, "unapprove"))}>Withdraw approval</button>}
              {slot.current && slot.status !== "needs_correction" &&
                <button className="btn text-xs !text-warn" disabled={busy || running} onClick={() => act(() => allsides.action(st.project.id, view, "needs-correction", { note: req.trim() }))}>Needs correction</button>}
              <button className="btn-ghost btn text-xs" onClick={onClose}>Cancel</button>
            </div>
            {err && <div className="text-[12px] text-bad">{err}</div>}
          </div>
        </div>
      </div>
    </div>
  );
}

function Tile({ v, slot, onOpen, onApprove }: { v: AsView; slot: AsSlot; onOpen: () => void; onApprove: () => void }) {
  const run = ["generating", "checking"].includes(slot.status);
  return (
    <div className={`card group relative cursor-pointer overflow-hidden ${slot.status === "approved" ? "!border-ok/60" : slot.status === "needs_correction" ? "!border-warn/60" : ""}`} onClick={onOpen}>
      <div className="flex aspect-square items-center justify-center bg-surface">
        {slot.current?.url ? <img src={slot.current.url} className={`h-full w-full object-contain ${run ? "opacity-40" : ""}`} /> : <Box size={28} className="text-faint" />}
        {run && <Loader2 size={26} className="absolute animate-spin text-gold" />}
      </div>
      <div className="flex items-center gap-1.5 px-2.5 py-1.5 text-[12px]">
        <span className="font-medium capitalize">{v}</span>
        {slot.current && <span className="text-faint">v{slot.current.version}</span>}
        <span className={`ml-auto ${STATUS_STYLE[slot.status] || ""}`}>{slot.status_label}</span>
        {slot.current && slot.approved_id !== slot.current.id && !run &&
          <button className="rounded p-0.5 text-faint hover:text-ok" title="Approve" onClick={(e) => { e.stopPropagation(); onApprove(); }}><Check size={14} /></button>}
      </div>
      {slot.note && <div className="line-clamp-2 px-2.5 pb-1.5 text-[10.5px] text-warn" title={slot.note}>{slot.note}</div>}
    </div>
  );
}

function Start({ onCreated, settingsSpec }: { onCreated: (id: string) => void; settingsSpec: AsState["engine"] | null }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState("");
  const [prompt, setPrompt] = useState("");
  const [ov, setOv] = useState("auto");
  const [useOrig, setUseOrig] = useState(true);
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const go = async () => {
    if (!file) return;
    setBusy(true); setErr("");
    try {
      const a = await api.upload(file);
      const st = await allsides.create({ asset_id: a.id, prompt, original_view: ov, use_original: useOrig, settings });
      await allsides.generate(st.project.id, {});
      onCreated(st.project.id);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="mx-auto grid max-w-4xl gap-5 p-6 md:grid-cols-2">
      <div className="card p-5">
        <div className="mb-2 text-[13px] font-medium">Reference image</div>
        <label className="flex aspect-square cursor-pointer items-center justify-center overflow-hidden rounded-lg border border-dashed border-line bg-surface">
          {preview ? <img src={preview} className="h-full w-full object-contain" /> : <span className="flex flex-col items-center gap-2 text-[12.5px] text-faint"><Upload size={22} /> One picture of the object (any side)</span>}
          <input type="file" accept="image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) { setFile(f); setPreview(URL.createObjectURL(f)); } }} />
        </label>
        <div className="mt-2 text-[11px] text-faint">Stored as a read-only copy in the project and never modified.</div>
      </div>
      <div className="card space-y-3 p-5">
        <div><div className="label mb-1">Prompt (optional)</div>
          <textarea className="field min-h-24 resize-y" value={prompt} onChange={(e) => setPrompt(e.target.value)}
            placeholder="e.g. Preserve the original helicopter design, proportions, cockpit, rotor, tail assembly and mechanical details." /></div>
        <div className="grid grid-cols-2 gap-2 text-[12px]">
          <label><div className="label mb-1">The picture shows</div>
            <select className="field !py-1" value={ov} onChange={(e) => setOv(e.target.value)}>{ORIGINAL_VIEWS.map((v) => <option key={v} value={v}>{v === "auto" ? "detect (Demon)" : v}</option>)}</select></label>
          <label className="flex items-end gap-2 pb-1.5 text-mute"><Toggle on={useOrig} onChange={setUseOrig} label="use original" /> Use it as that view</label>
        </div>
        {settingsSpec && <details><summary className="cursor-pointer text-[12px] text-mute">Generation settings · {settingsSpec.name}</summary>
          <div className="mt-2"><Settings spec={settingsSpec.settings} value={settings} onChange={setSettings} /></div></details>}
        <button className="btn btn-gold w-full justify-center !py-2.5 text-sm" disabled={!file || busy} onClick={go}>
          {busy ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />} Generate All Sides</button>
        <div className="text-[11px] text-faint">Front, back, left, right, top and bottom are drawn from your picture by {settingsSpec?.name || "the picture model"}, each with your original and the views already checked as real reference pictures, then checked for missing parts.</div>
        {err && <div className="text-[12px] text-bad">{err}</div>}
      </div>
    </div>
  );
}

export default function AllSides({ onBack, onOpenModel, onOpenParts }: { onBack: () => void; onOpenModel?: (name: string) => void; onOpenParts?: (refstudioId: string) => void }) {
  const [list, setList] = useState<Awaited<ReturnType<typeof allsides.list>>>([]);
  const [pid, setPid] = useState<string | null>(() => { try { return localStorage.getItem("allsides.project"); } catch { return null; } });
  const [st, setSt] = useState<AsState | null>(null);
  const [open, setOpen] = useState<AsView | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [shown, setShown] = useState<string | null>(null);
  const [spec, setSpec] = useState<AsState["engine"] | null>(null);
  const load = useCallback(async () => {
    try {
      setList(await allsides.list());
      if (pid) setSt(await allsides.get(pid));
    } catch (e: any) { setErr(e.message); if (String(e.message).includes("not found")) setPid(null); }
  }, [pid]);
  useEffect(() => { try { pid ? localStorage.setItem("allsides.project", pid) : localStorage.removeItem("allsides.project"); } catch { /* private window */ } setSt(null); load(); }, [pid]);
  const active = st?.jobs.some((j) => ["queued", "running"].includes(j.status)) || st?.models.some((m) => ["queued", "running"].includes(m.status));
  useEffect(() => { const t = window.setInterval(load, active ? 2500 : 12000); return () => window.clearInterval(t); }, [load, active]);
  useEffect(() => { if (st) setSettings((st.state.settings as Record<string, unknown>) || {}); }, [st?.project.id]);
  useEffect(() => { allsides.settings().then(setSpec).catch(() => null); }, []);
  const act = async (fn: () => Promise<unknown>) => { setBusy(true); setErr(""); try { await fn(); await load(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const doneModels = useMemo(() => (st?.models || []).filter((m) => m.model_name), [st]);
  useEffect(() => { if (doneModels.length && (!shown || !doneModels.some((m) => m.model_name === shown))) setShown(doneModels[doneModels.length - 1].model_name!); }, [doneModels]);

  const header = (
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]">
      <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={onBack}><ArrowLeft size={14} /> 3D models</button>
      <Layers size={15} className="text-gold" /><span className="font-medium">All Sides</span>
      {st && <span className="text-mute">· {st.project.name}</span>}
      <QualityMode className="ml-auto" />
      <select className="field !w-auto !py-1 text-xs" value={pid || ""} onChange={(e) => setPid(e.target.value || null)}>
        <option value="">New All Sides project…</option>
        {list.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.approved}/6 approved · {ago(p.updated)}</option>)}
      </select>
    </header>
  );
  if (!pid || !st) {
    return <div className="page-in flex h-full min-w-0 flex-1 flex-col">{header}
      <div className="min-h-0 flex-1 overflow-y-auto">{pid && !st ? <div className="p-10 text-center text-faint"><Loader2 className="mx-auto animate-spin" /></div>
        : <Start onCreated={(id) => setPid(id)} settingsSpec={spec} />}</div></div>;
  }
  const comps = st.state.components || [];
  const cmp = shown ? st.comparisons[shown] : null;
  const busyJob = st.jobs.find((j) => ["queued", "running"].includes(j.status));
  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      {header}
      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden lg:grid-cols-[280px_1fr_280px]">
        {/* left: reference, prompt, parts list, settings */}
        <aside className="min-h-0 space-y-4 overflow-y-auto border-r border-line p-4 text-[12.5px]">
          <div>
            <div className="label mb-1">Original reference (read-only)</div>
            {st.original?.url && <img src={st.original.url} className="w-full rounded-lg border border-line bg-surface object-contain" />}
            {st.original && <div className="mt-1 text-[10.5px] text-faint">{st.original.file} · {st.original.width}×{st.original.height} · sha256 {st.original.sha256.slice(0, 12)}
              {st.state.original_seen_as ? ` · Demon: shows the ${st.state.original_seen_as}` : ""}</div>}
          </div>
          <label className="block"><div className="label mb-1">Prompt</div>
            <textarea className="field min-h-16 resize-y text-[12px]" defaultValue={st.state.prompt || ""} key={st.project.id}
              onBlur={(e) => e.target.value !== (st.state.prompt || "") && act(() => allsides.update(st.project.id, { prompt: e.target.value }))} /></label>
          <div>
            <div className="mb-1 flex items-center justify-between"><span className="label">Parts that every view must keep ({comps.length})</span>
              <button className="text-[11px] text-faint hover:text-ink" disabled={busy || !!busyJob} onClick={() => act(() => allsides.partsList(st.project.id))} title="Demon lists the parts of the original again"><RefreshCw size={12} /></button></div>
            {comps.length === 0 && <div className="text-faint">Made by Demon from your original when the views are generated.</div>}
            {comps.map((c, i) => (
              <details key={i} className="mb-1 rounded bg-surface px-2 py-1">
                <summary className="cursor-pointer">{c.name}</summary>
                {VIEWS.map((v) => (
                  <label key={v} className="mt-1 flex items-center gap-1.5 text-[11px]"><span className="w-11 shrink-0 capitalize text-faint">{v}</span>
                    <input className="field !py-0.5 text-[11px]" defaultValue={c.views[v]}
                      onBlur={(e) => { if (e.target.value === c.views[v]) return; const n = comps.map((x, k) => k === i ? { ...x, views: { ...x.views, [v]: e.target.value } } : x); act(() => allsides.update(st.project.id, { components: n })); }} /></label>))}
              </details>))}
            {comps.length > 0 && <div className="text-[10.5px] text-faint">"hidden" = not shown from that side. Fix a wrong entry here before regenerating.</div>}
          </div>
          <details>
            <summary className="cursor-pointer text-mute">Generation settings · {st.engine.name}</summary>
            <div className="mt-2"><Settings spec={st.engine.settings} value={settings} onChange={setSettings} /></div>
            <button className="btn mt-2 w-full justify-center text-xs" disabled={busy} onClick={() => act(() => allsides.update(st.project.id, { settings }))}>Save settings</button>
          </details>
        </aside>
        {/* centre: six views, approvals, 3D */}
        <main className="min-h-0 overflow-y-auto p-4">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <button className="btn btn-gold !py-1.5 text-xs" disabled={busy || !!busyJob} onClick={() => act(() => allsides.generate(st.project.id, { settings }))}>
              <Sparkles size={14} /> Generate All Sides</button>
            <span className="text-[11px] text-faint">Approved views are never redrawn.</span>
            <button className="btn ml-auto !py-1.5 text-xs !text-ok" disabled={busy || !!busyJob || VIEWS.some((v) => !st.views[v].current)} onClick={() => act(() => allsides.approveAll(st.project.id))}>
              <Check size={14} /> Approve all images</button>
            <button className="btn btn-gold !py-1.5 text-xs" disabled={busy || !st.all_approved} title={st.limits.reconstruction} onClick={() => act(() => allsides.model(st.project.id, {}))}>
              <Box size={14} /> Generate 3D model</button>
            <button className="btn !py-1.5 text-xs" disabled={busy || !st.all_approved} title="TRELLIS.2 from your original picture; all six approved views then trim it (if consistent) and judge it"
              onClick={() => act(() => allsides.model(st.project.id, { route: "single" }))}><Box size={14} /> Build from the original picture</button>
          </div>
          {err && <div className="mb-2 text-[12px] text-bad">{err}</div>}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
            {VIEWS.map((v) => <Tile key={v} v={v} slot={st.views[v]} onOpen={() => setOpen(v)} onApprove={() => act(() => allsides.action(st.project.id, v, "approve"))} />)}
          </div>
          <div className="mt-2 text-[11px] text-faint">{st.limits.reconstruction}</div>
          <div className="mt-3 rounded-lg border border-line p-2.5 text-[12px]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">Parts route</span>
              <span className="text-faint">Build separate part meshes and assemble them, placed by the approved front and right views (3D Reference Studio).</span>
              <button className="btn ml-auto !py-1 text-xs" disabled={busy || !st.views.front.approved_id || !st.views.right.approved_id}
                onClick={() => act(async () => { const r = await allsides.partsRoute(st.project.id); onOpenParts?.(r.refstudio); })}>
                <Layers size={13} /> {st.parts_route && !st.parts_route.missing ? "Open parts project" : "Build from parts"}</button>
            </div>
            {st.parts_route && !st.parts_route.missing && <div className="mt-1 text-faint">
              {st.parts_route.parts ?? 0} parts found ({st.parts_route.approved_parts ?? 0} approved) · {st.parts_route.part_meshes ?? 0} part meshes
              {(st.parts_route.assembled || []).map((a) => <span key={a.job}> · {a.name || "assembly"} {a.status}{a.triangles ? ` ${a.triangles.toLocaleString()} triangles` : ""}{a.score != null ? ` · outline match ${a.score}%` : ""}</span>)}</div>}
          </div>
          {st.models.length > 0 && (
            <div className="mt-5 space-y-3">
              <div className="label">3D models from the approved views</div>
              {st.models.map((m) => (
                <div key={m.job} className="rounded-lg border border-line p-2.5 text-[12px]">
                  <div className="flex flex-wrap items-center gap-2"><span className="font-medium">{m.model_name || m.name}</span>
                    <span className="rounded bg-surface px-1.5 text-[10.5px] text-mute">{m.route === "single" ? "from the original picture" : "Pixal3D multi-view (4 views)"}</span>
                    {m.model_name && st.comparisons[m.model_name]?.verdict && <span className={`rounded px-1.5 text-[10.5px] font-medium ${st.comparisons[m.model_name].verdict!.status === "passed" ? "bg-ok/15 text-ok" : "bg-warn/15 text-warn"}`}>
                      {st.comparisons[m.model_name].score}% · {st.comparisons[m.model_name].verdict!.status.toUpperCase()}</span>}
                    <span className={m.status === "done" ? "text-ok" : m.status === "error" ? "text-bad" : "text-gold"}>{m.status}{m.status === "running" && m.progress != null ? ` ${Math.round(m.progress * 100)}% · ${m.message}` : ""}</span>
                    {m.triangles ? <span className="text-faint">{m.triangles.toLocaleString()} triangles</span> : null}
                    {m.model_name && <button className="btn ml-auto !py-0.5 text-[11px]" onClick={() => setShown(m.model_name!)}>Show</button>}
                    {m.model_name && onOpenModel && <button className="btn !py-0.5 text-[11px]" onClick={() => onOpenModel(m.model_name!)}>Open in 3D page</button>}</div>
                  <div className="mt-1 text-faint">{Object.keys(m.sent).length ? "Sent: " + Object.entries(m.sent).map(([v, s]) => `${v} v${s.version}`).join(", ") : "Sent: the original picture; judged against all six approved views"}
                    {m.views_check && <span className={m.views_check.all_four_used ? "text-ok" : "text-bad"}> · {m.views_check.all_four_used ? "confirmed: all four approved views reached Pixal3D, none was redrawn" : `check failed: given ${m.views_check.views_given_to_job?.join(", ")}, drawn by the job ${m.views_check.views_drawn_by_job?.join(", ") || "none"}`}</span>}</div>
                  {m.carve && <div className="text-faint">Six-view carving: {m.carve.error ? `failed (${m.carve.error})` : m.carve.rejected ? m.carve.rejected : `removed ${Math.round((m.carve.removed_area_share ?? 0) * 100)}% of the surface outside the views (${(m.carve.views_used || []).join(", ")})`}</div>}
                  {m.error && <div className="text-bad">{m.error}</div>}
                </div>))}
              {shown && <InspectViewer url={`/api/3d/${shown}/glb`} className="h-[440px]" />}
              {shown && (cmp ? (
                <div>
                  <div className="mb-1 flex items-center gap-2 text-[12px]"><span className="font-medium">Compared with the six views: outline match {cmp.score ?? "—"}%</span>
                    {cmp.verdict && <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${cmp.verdict.status === "passed" ? "bg-ok/15 text-ok" : "bg-warn/15 text-warn"}`}
                      title={`Passes at ${cmp.verdict.pass_score}% overall and ${cmp.verdict.pass_view}% in every side view`}>{cmp.verdict.status.toUpperCase()}{cmp.verdict.weak_views.length ? ` · weak: ${cmp.verdict.weak_views.join(", ")}` : ""}</span>}
                    <span className="text-faint">turned {Math.round(cmp.yaw)}°</span>
                    <button className="btn ml-auto !py-0.5 text-[11px]" disabled={busy || !!busyJob} onClick={() => act(() => allsides.compare(st.project.id, shown))}>Compare again</button></div>
                  <div className="grid grid-cols-3 gap-2 md:grid-cols-6">
                    {VIEWS.map((v) => { const r = cmp.views[v]; return (
                      <div key={v} className="rounded border border-line p-1 text-center text-[11px]">
                        {r?.diff ? <img src={`/api/assets/${r.diff}/file`} className="w-full" /> : <div className="py-6 text-faint">{r?.error || "—"}</div>}
                        <div className="capitalize">{v} {r?.iou != null ? `${Math.round(r.iou * 100)}%` : ""}</div>
                        <div className="text-[10px] text-faint">{r?.used_for_3d ? "used for 3D" : "check only"}</div></div>); })}
                  </div>
                  <div className="mt-1 text-[10.5px] text-faint">Red = only in the view picture, blue = only in the model. {cmp.method}.</div>
                </div>) : <button className="btn text-xs" disabled={busy || !!busyJob} onClick={() => act(() => allsides.compare(st.project.id, shown))}>Compare with the six views</button>)}
            </div>)}
        </main>
        {/* right: queue + history */}
        <aside className="min-h-0 space-y-4 overflow-y-auto border-l border-line p-4 text-[12px]">
          <div>
            <div className="mb-1 flex items-center justify-between"><span className="label">Queue</span>
              <button className="text-[11px] text-faint hover:text-ink" onClick={() => act(() => fetch(`/api/queue/${st.paused ? "resume" : "pause"}`, { method: "POST" }))}>
                {st.paused ? <><Play size={11} className="inline" /> Resume</> : <><Pause size={11} className="inline" /> Pause</>}</button></div>
            {st.jobs.length === 0 && <div className="text-faint">Nothing yet</div>}
            {st.jobs.slice(0, 12).map((j) => (
              <div key={j.id} className="mb-1.5 rounded bg-surface px-2 py-1.5">
                <div className="flex items-center gap-1.5"><span className="font-medium">{j.op}{j.view ? ` · ${j.view}` : ""}</span>
                  <span className={`ml-auto ${j.status === "done" ? "text-ok" : j.status === "error" ? "text-bad" : j.status === "cancelled" ? "text-faint" : "text-gold"}`}>{j.status}{j.position ? ` #${j.position}` : ""}</span></div>
                {["running", "queued"].includes(j.status) && <><div className="mt-1 h-1 overflow-hidden rounded bg-raised"><div className="h-full bg-gold" style={{ width: `${Math.round(j.progress * 100)}%` }} /></div>
                  <div className="mt-0.5 line-clamp-2 text-[10.5px] text-faint">{j.message}</div>
                  <button className="text-[10.5px] text-faint hover:text-bad" onClick={() => act(() => api.cancelJob(j.id))}>cancel</button></>}
                {j.status === "error" && <><div className="text-[10.5px] text-bad">{j.error}</div><button className="text-[10.5px] text-faint hover:text-ink" onClick={() => act(() => api.retryJob(j.id))}>retry</button></>}
              </div>))}
          </div>
          <div>
            <div className="label mb-1">History (saved automatically)</div>
            {st.history.slice(0, 60).map((h) => <div key={h.id} className="mb-1 text-[11px]"><span className="text-faint">{new Date(h.ts * 1000).toLocaleTimeString()}</span> {h.text}</div>)}
          </div>
        </aside>
      </div>
      {open && <Editor st={st} view={open} onClose={() => setOpen(null)} reload={load} />}
    </div>
  );
}
