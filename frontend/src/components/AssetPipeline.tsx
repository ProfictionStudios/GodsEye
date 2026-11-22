import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronDown, ChevronRight, Cloud, Layers, Loader2, Lock, Plus, RefreshCw, Sparkles, Upload, X } from "lucide-react";
import { api } from "../api";
import { ACTIVE, pipeline, type PCheck, type PDetail, type PNew, type PProject, type PRepairPlan, type PStage, type PSubjects, type PTripo, type PVersion } from "../pipelineApi";
import InspectViewer from "./InspectViewer";
import ModelViewer from "./ModelViewer";
import { Toggle } from "./ui";

// 3D Asset Pipeline (docs/pipeline/GODSEYE_PIPELINE_ARCHITECTURE.md): one asset, its stages in order, every output a version with
// its measured checks. Every button calls the backend; a stage that cannot run says why instead of offering a button that does nothing.

const VIEWS = ["front", "left", "back", "right", "top", "bottom"] as const;
const CATEGORIES = ["prop", "character", "creature", "vehicle", "weapon", "furniture", "architecture", "other"];
const TARGETS: [string, string][] = [["game", "Game asset"], ["render", "High-detail render"], ["animation", "Animation"], ["print", "3D print"], ["general", "General"]];
const EMPTY: PNew = { name: "", category: "prop", input_mode: "image", target: "game", topology: "auto", poly_budget: null, texture: "pbr", segmentation: false, rig: false };

const tone = (state?: string) =>
  state === "APPROVED" || state === "PASSED" ? "bg-ok/15 text-ok"
    : state === "WAITING_FOR_USER" ? "bg-gold/15 text-gold"
      : state === "RETRY_REQUIRED" || state === "FAILED" || state === "REJECTED" ? "bg-bad/15 text-bad"
        : state === "BLOCKED" ? "bg-warn/15 text-warn"
          : state && ACTIVE.has(state) ? "bg-raised text-ink" : "bg-raised text-mute";

const fmt = (v: unknown) => (typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : v.toFixed(3)) : Array.isArray(v) ? v.join(", ") : String(v));

function Checks({ checks }: { checks: PCheck[] }) {
  const [all, setAll] = useState(false);
  const gate = checks.filter((c) => c.gate !== false);
  const rep = checks.filter((c) => c.gate === false);
  const shown = all ? [...gate, ...rep] : [...gate, ...rep.filter((c) => !c.passed)];
  return (
    <div className="mt-2 text-[11.5px]">
      <table className="w-full">
        <tbody>
          {shown.map((c, i) => (
            <tr key={i} className="border-t border-line/50 align-top">
              <td className="py-0.5 pr-2">{c.passed ? <Check size={12} className="text-ok" /> : <X size={12} className={c.gate === false ? "text-warn" : "text-bad"} />}</td>
              <td className="py-0.5 pr-2 text-mute">{c.name}{c.gate === false && <span className="text-faint"> (reported)</span>}{c.note && <div className="text-faint">{c.note}</div>}</td>
              <td className="py-0.5 pr-2 text-right text-ink">{fmt(c.value)}</td>
              <td className="py-0.5 text-right text-faint">{c.limit}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {rep.some((c) => c.passed) && <button className="mt-1 text-[11px] text-faint hover:text-ink" onClick={() => setAll(!all)}>{all ? "Hide passed reports" : `Show all ${checks.length} checks`}</button>}
    </div>
  );
}

// The full inspection of a mesh version (backend/blender/inspect_mesh.py), every number as measured.
function Measurements({ r }: { r: Record<string, any> }) {
  const w = r.walls || {};
  const sx = r.self_intersections || {};
  const rows: [string, unknown][] = [
    ["vertices (after merging seams)", r.vertices], ["faces", `${fmt(r.faces)} (${fmt(r.triangles)} tris, ${fmt(r.quads)} quads, ${fmt(r.ngons)} n-gons)`],
    ["edges", r.edges], ["open edges", r.boundary_edges], ["non-manifold edges", r.non_manifold_edges], ["wire edges", r.wire_edges],
    ["inconsistently wound edges", r.inconsistent_winding_edges], ["degenerate faces", r.degenerate_faces],
    ["duplicate vertices (seams)", r.duplicate_vertices], ["non-finite vertices", r.nonfinite_vertices],
    ["self-intersections", `${fmt(sx.pairs)} pairs, ${((sx.share || 0) * 100).toFixed(2)}% of faces`],
    ["connected pieces", `${fmt(r.components)} (${fmt(r.components_closed)} closed)`], ["signed volume (m³)", r.signed_volume_m3],
    ["surface area (m²)", r.area_m2], ["size (m)", r.dimensions_m],
    ["walls p10 / p50 / p90 (mm)", w.wall_mm_p10_p50_p90], ["thin walls (under 1% of size)", w.thin_share !== undefined ? `${(w.thin_share * 100).toFixed(1)}%` : "—"],
    ["cavity enclosure (skin from 0.9)", w.enclosure_median], ["objects / materials / images / UV layers", `${r.objects} / ${r.materials} / ${r.images} / ${r.uv_layers}`],
  ];
  return (
    <div className="mt-2 rounded border border-line/60 p-2 text-[11.5px]">
      <table className="w-full"><tbody>{rows.map(([k, val]) => (
        <tr key={k} className="border-t border-line/40 first:border-0"><td className="py-0.5 pr-2 text-mute">{k}</td><td className="py-0.5 text-right">{val === undefined || val === null ? "—" : fmt(val)}</td></tr>
      ))}</tbody></table>
      {Array.isArray(r.largest_components) && r.largest_components.length > 1 && (
        <div className="mt-1 text-faint">Largest pieces: {r.largest_components.slice(0, 6).map((c: any) => `${fmt(c.faces)} faces${c.open_edges ? `, ${c.open_edges} open` : ""}`).join(" · ")}</div>
      )}
    </div>
  );
}

// A parts version: select / hide / isolate parts in 3D, each part's measured state, and edits that make a new version.
type PartRow = { name: string; faces: number; area_share?: number; closed: boolean; open_edges: number; non_manifold_edges: number; cap_area_share: number };

function PartsPanel({ v, onEdit }: { v: PVersion; onEdit: (ops: Record<string, unknown>[]) => Promise<void> }) {
  const parts: PartRow[] = v.settings?.segment?.parts || [];
  const [sel, setSel] = useState<string[]>([]);
  const [hidden, setHidden] = useState<string[]>([]);
  const [focus, setFocus] = useState<string | null>(null);
  const [rename, setRename] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const run = async (ops: Record<string, unknown>[]) => { setBusy(true); try { await onEdit(ops); setSel([]); } finally { setBusy(false); } };
  const toggle = (n: string) => setSel((s) => (s.includes(n) ? s.filter((x) => x !== n) : [...s, n]));
  const isolate = (n: string) => setHidden(parts.map((p) => p.name).filter((x) => x !== n));
  return (
    <div className="mt-2 rounded-lg border border-line/60 p-2">
      <ModelViewer url={pipeline.file(v.id, "mesh")} className="h-[340px] w-full rounded bg-viewport" selected={focus}
        onSelect={(n) => { setFocus(n); if (n && !sel.includes(n)) setSel((s) => [...s, n]); }} hidden={hidden} />
      <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
        <button className="btn !py-0.5 text-[11px]" onClick={() => setHidden([])}>Show all</button>
        <button className="btn !py-0.5 text-[11px]" disabled={sel.length < 2 || busy} onClick={() => run([{ op: "merge", parts: sel, name: sel[0] }])}>Merge selected ({sel.length})</button>
        <span className="text-faint">Click a part in 3D or tick it below. Every edit makes a new version; this one is kept.</span>
      </div>
      <table className="mt-2 w-full text-[11.5px]">
        <thead><tr className="text-faint"><th></th><th className="text-left">part</th><th className="text-right">surface</th><th className="text-right">state (measured)</th><th className="text-right">cap</th><th></th></tr></thead>
        <tbody>
          {parts.map((p) => (
            <tr key={p.name} className={`border-t border-line/40 ${focus === p.name ? "bg-raised/60" : ""}`}>
              <td className="py-1 pr-1"><input type="checkbox" checked={sel.includes(p.name)} onChange={() => toggle(p.name)} /></td>
              <td className="py-1 pr-2">
                {rename[p.name] !== undefined
                  ? <span className="flex gap-1"><input className="field !w-32 !py-0 text-[11px]" value={rename[p.name]} onChange={(e) => setRename({ ...rename, [p.name]: e.target.value })} />
                    <button className="text-ok" disabled={busy} onClick={() => { run([{ op: "rename", part: p.name, name: rename[p.name] }]); setRename(({ [p.name]: _, ...r }) => r); }}><Check size={12} /></button>
                    <button className="text-faint" onClick={() => setRename(({ [p.name]: _, ...r }) => r)}><X size={12} /></button></span>
                  : <button className="text-ink hover:text-gold" onClick={() => setFocus(p.name)} title="Highlight in 3D">{p.name}</button>}
              </td>
              <td className="py-1 text-right text-mute">{p.area_share !== undefined ? `${(p.area_share * 100).toFixed(1)}%` : "—"}</td>
              <td className={`py-1 text-right ${p.closed ? "text-ok" : "text-warn"}`}>{p.closed ? "closed volume" : `open: ${p.open_edges} open, ${p.non_manifold_edges} non-manifold`}</td>
              <td className={`py-1 text-right ${p.cap_area_share > 0.25 ? "text-warn" : "text-mute"}`} title={p.cap_area_share > 0.25 ? "Mostly flat cap: a patch of another part's skin; the surface under it was never generated" : "Flat caps where the part was cut"}>{(p.cap_area_share * 100).toFixed(0)}%</td>
              <td className="py-1 pl-2 text-right whitespace-nowrap">
                <button className="text-faint hover:text-ink" onClick={() => setHidden((h) => (h.includes(p.name) ? h.filter((x) => x !== p.name) : [...h, p.name]))}>{hidden.includes(p.name) ? "show" : "hide"}</button>
                <button className="ml-1.5 text-faint hover:text-ink" onClick={() => isolate(p.name)}>isolate</button>
                <button className="ml-1.5 text-faint hover:text-ink" onClick={() => setRename({ ...rename, [p.name]: p.name })}>rename</button>
                {!p.closed && <button className="ml-1.5 text-faint hover:text-ink" disabled={busy} onClick={() => run([{ op: "cap", part: p.name }])}>cap</button>}
                <button className="ml-1.5 text-faint hover:text-ink" disabled={busy} onClick={() => run([{ op: "split_loose", part: p.name }])}>split</button>
                <button className="ml-1.5 text-faint hover:text-bad" disabled={busy || parts.length < 2} onClick={() => run([{ op: "delete", part: p.name }])}>delete</button>
                <a className="ml-1.5 text-faint hover:text-ink" href={pipeline.file(v.id, `part:${p.name}`)} download={`${p.name}.glb`}>glb</a>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function VersionCard({ v, waiting, compare, onCompare, onAction, onPartsEdit }: {
  v: PVersion; waiting: boolean; compare: boolean; onCompare?: () => void; onAction: (a: "approve" | "reject" | "restore") => void;
  onPartsEdit?: (vid: string, ops: Record<string, unknown>[]) => Promise<void>;
}) {
  const [show3d, setShow3d] = useState(false);
  const [meas, setMeas] = useState(false);
  const mesh = v.files.find((f) => f.role === "mesh");
  const pic = v.files.find((f) => f.role === "picture") || v.files.find((f) => f.role === "uv_preview") || v.files.find((f) => f.role === "preview");
  const views = v.files.filter((f) => f.role.startsWith("view_"));
  const glb = mesh && /\.(glb|gltf)$/i.test(mesh.name);
  const badge = v.stale ? ["stale", "bg-warn/15 text-warn"] : v.approved ? ["approved", "bg-ok/15 text-ok"]
    : v.status === "failed_validation" ? ["failed checks", "bg-bad/15 text-bad"] : v.status === "rejected" ? ["rejected", "bg-bad/15 text-bad"]
      : v.status === "validated" ? ["checks passed", "bg-gold/15 text-gold"] : [v.status, "bg-raised text-mute"];
  return (
    <div className={`rounded-lg border p-3 ${v.approved && !v.stale ? "border-ok/40" : "border-line"}`}>
      <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
        <span className="font-medium">{v.kind.replace("_", " ")} v{v.number}</span>
        <span className={`rounded px-1.5 py-0.5 text-[10.5px] ${badge[1]}`}>{badge[0]}</span>
        {v.current && <span className="rounded bg-ok/15 px-1.5 py-0.5 text-[10.5px] text-ok">current</span>}
        <span className="text-faint">{v.provider}{v.model ? ` · ${v.model}` : ""}</span>
        {onCompare && <label className="ml-auto flex cursor-pointer items-center gap-1 text-[11px] text-mute"><input type="checkbox" checked={compare} onChange={onCompare} /> compare</label>}
      </div>
      {v.stale && <div className="mt-1 text-[11.5px] text-warn">{v.stale}</div>}
      <div className="mt-2 flex gap-3">
        {pic && <a href={pipeline.file(v.id, pic.role)} target="_blank" rel="noreferrer" className="shrink-0">
          <img src={pipeline.file(v.id, pic.role)} className={`${pic.role === "uv_preview" ? "h-40 w-40" : "h-28 w-28"} rounded border border-line bg-viewport object-contain`}
            title={pic.role === "uv_preview" ? "UV layout: grey = used, red = overlapping (click to open full size)" : pic.name} /></a>}
        {views.map((f) => <img key={f.role} src={pipeline.file(v.id, f.role)} className="h-28 w-28 shrink-0 rounded border border-line bg-viewport object-contain" title={f.role.slice(5)} />)}
        <div className="min-w-0 flex-1 text-[12px] text-mute">{v.summary || "No summary yet."}</div>
      </div>
      {v.kind === "parts" && onPartsEdit ? <PartsPanel v={v} onEdit={(ops) => onPartsEdit(v.id, ops)} /> : <>
      {mesh && (glb
        ? <button className="btn mt-2 !py-1 text-[11.5px]" onClick={() => setShow3d(!show3d)}><Layers size={12} /> {show3d ? "Hide 3D view" : "Inspect in 3D"}</button>
        : <div className="mt-2 text-[11.5px] text-faint">{mesh.name}: the browser viewer shows GLB only; open it in Blender.</div>)}
      {show3d && glb && <InspectViewer url={pipeline.file(v.id, "mesh")} className="mt-2 h-[380px]" />}
      </>}
      {v.validation ? <Checks checks={v.validation.checks} /> : <div className="mt-2 text-[11.5px] text-faint">Not measured yet.</div>}
      {v.validation?.report && <button className="mt-1 text-[11px] text-faint hover:text-ink" onClick={() => setMeas(!meas)}>{meas ? "Hide measurements" : "All measurements"}</button>}
      {meas && v.validation?.report && <Measurements r={v.validation.report} />}
      {waiting && v.status === "validated" && !v.approved && (
        <div className="mt-2 flex gap-2">
          <button className="btn btn-gold !py-1 text-xs" onClick={() => onAction("approve")}><Check size={13} /> Approve</button>
          <button className="btn !py-1 text-xs" onClick={() => onAction("reject")}><X size={13} /> Reject</button>
        </div>
      )}
      {v.approved && !v.current && !v.stale && (
        <button className="btn mt-2 !py-1 text-xs" onClick={() => onAction("restore")} title="Make this approved version the current one again; what was made from the other version becomes stale (kept)">
          <RefreshCw size={12} /> Make current</button>
      )}
    </div>
  );
}

function ReferenceInput({ multi, busy, onRun }: { multi: boolean; busy: boolean; onRun: (s: Record<string, unknown>) => void }) {
  const [pics, setPics] = useState<Record<string, { id: string; url: string }>>({});
  const [subj, setSubj] = useState<PSubjects | null>(null);
  const [pick, setPick] = useState(1);
  const [isolate, setIsolate] = useState(true);
  const [err, setErr] = useState("");
  const [up, setUp] = useState("");
  const fi = useRef<HTMLInputElement>(null);
  const slot = useRef<string>("front");
  const upload = async (f?: File) => {
    if (!f) return;
    const view = slot.current;
    setUp(view); setErr("");
    try {
      const a = await api.upload(f);
      setPics((p) => ({ ...p, [view]: { id: a.id, url: a.url } }));
      if (view === "front") { setSubj(null); setPick(1); setSubj(await pipeline.subjects(a.id)); }
    } catch (e: any) { setErr(e.message); } finally { setUp(""); }
  };
  const choose = (view: string) => { slot.current = view; fi.current?.click(); };
  const front = pics.front;
  return (
    <div className="mt-3 space-y-2">
      <input ref={fi} type="file" accept="image/*" hidden onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
      <div className="flex flex-wrap gap-2">
        {(multi ? VIEWS : (["front"] as const)).map((v) => (
          <button key={v} onClick={() => choose(v)} className="relative flex h-24 w-24 flex-col items-center justify-center overflow-hidden rounded-lg border border-dashed border-line text-[11px] text-mute hover:border-gold-dim">
            {pics[v] ? <img src={pics[v].url} className="h-full w-full object-contain" /> : up === v ? <Loader2 size={16} className="animate-spin text-gold" /> : <><Upload size={15} className="mb-1" />{multi ? v : "picture"}</>}
            {multi && pics[v] && <span className="absolute bottom-0 left-0 right-0 bg-black/60 text-[10px] text-ink">{v}</span>}
          </button>
        ))}
      </div>
      {multi && <div className="text-[11px] text-faint">Front is required. The installed multi-view models take front, left, back and right; top and bottom are stored but no model receives them.</div>}
      {front && subj && (
        <div>
          <div className="mb-1 text-[11.5px] text-mute">{subj.count > 1 ? `${subj.count} separate subjects found (${subj.method}). Click the one to build:` : `One subject found (${subj.method}).`}</div>
          <div className="relative inline-block max-w-full">
            <img src={front.url} className="max-h-64 max-w-full rounded border border-line" />
            {subj.count > 1 && subj.subjects.map((s, i) => (
              <button key={i} onClick={() => setPick(i + 1)} title={`Subject ${i + 1}: ${(s.share * 100).toFixed(0)}% of the subject area`}
                className={`absolute border-2 ${pick === i + 1 ? "border-gold bg-gold/10" : "border-white/50 hover:border-white"}`}
                style={{ left: `${(s.box[0] / subj.width) * 100}%`, top: `${(s.box[1] / subj.height) * 100}%`,
                  width: `${((s.box[2] - s.box[0]) / subj.width) * 100}%`, height: `${((s.box[3] - s.box[1]) / subj.height) * 100}%` }}>
                <span className="absolute left-0 top-0 bg-black/70 px-1 text-[10px] text-ink">{i + 1}</span>
              </button>
            ))}
          </div>
        </div>
      )}
      <label className="flex items-center gap-2 text-[12px] text-mute"><Toggle on={isolate} onChange={setIsolate} label="Isolate one subject" /> Build one subject per picture (recommended)</label>
      {err && <div className="text-[11.5px] text-bad">{err}</div>}
      <button className="btn btn-gold !py-1.5 text-xs" disabled={!front || busy}
        onClick={() => onRun(multi ? { views: Object.fromEntries(Object.entries(pics).map(([k, v]) => [k, v.id])), isolate: isolate ? "auto" : "off", subject: pick }
          : { asset_id: front!.id, isolate: isolate ? "auto" : "off", subject: pick })}>
        {busy ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Store reference
      </button>
    </div>
  );
}

const OP_LABEL: Record<string, string> = {
  merge_seams: "Merge seam vertices", remove_degenerate: "Remove zero-area faces", fix_non_manifold: "Cut non-manifold edges",
  remove_fragments: "Remove loose fragments", fill_holes: "Fill small holes", quick_cap: "Quick Cap every hole (flat)",
  fix_normals: "Make every face point outward", thicken_skin: "Thicken hollow skin into a closed shell",
};

function RepairControls({ pid, refresh, busy, canRun, onRun }: { pid: string; refresh: number; busy: boolean; canRun: boolean;
  onRun: (settings: Record<string, unknown>) => void }) {
  const [plan, setPlan] = useState<PRepairPlan | null>(null);
  const [ops, setOps] = useState<string[]>([]);
  const [holes, setHoles] = useState(64);
  const [skin, setSkin] = useState(1.5);
  useEffect(() => {
    pipeline.repairPlan(pid).then((p) => { setPlan(p); setOps(p.plan.map((x) => x.op)); }).catch(() => setPlan(null));
  }, [pid, refresh]);
  if (!plan) return null;
  return (
    <div className="mt-3 text-[12px]">
      {plan.version && <div className="text-mute">From the newest inspection of {plan.version.kind.replace("_", " ")} v{plan.version.number}:</div>}
      {plan.note && <div className="text-warn">{plan.note}</div>}
      {plan.plan.length === 0 && !plan.note && <div className="text-ok">The inspection found nothing a deterministic repair can improve.</div>}
      {plan.plan.map((p) => (
        <label key={p.op} className="mt-1 flex cursor-pointer items-start gap-2">
          <input type="checkbox" className="mt-0.5" checked={ops.includes(p.op)} onChange={() => setOps((o) => (o.includes(p.op) ? o.filter((x) => x !== p.op) : [...o, p.op]))} />
          <span><span className="text-ink">{OP_LABEL[p.op] || p.op}</span> <span className="text-faint">· {p.reason}</span></span>
        </label>
      ))}
      {plan.unrepairable.map((u, i) => <div key={i} className="mt-1 text-bad">{u}</div>)}
      {plan.plan.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
          {ops.includes("fill_holes") && <label className="text-mute">largest hole to fill (edges) <input type="number" min={3} className="field ml-1 inline !w-20 !py-0.5" value={holes} onChange={(e) => setHoles(+e.target.value)} /></label>}
          {ops.includes("thicken_skin") && <label className="text-mute">skin thickening (voxels) <input type="number" step={0.5} min={1} max={4} className="field ml-1 inline !w-16 !py-0.5" value={skin} onChange={(e) => setSkin(+e.target.value)} /></label>}
          <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun || busy || ops.length === 0}
            onClick={() => onRun({ ops: plan.plan.map((p) => p.op).filter((o) => ops.includes(o)), max_hole_edges: holes, skin_voxels: skin })}>
            Repair as a new version</button>
          <span className="text-[11px] text-faint">The input is never changed. A result that measures worse is not used.</span>
        </div>
      )}
    </div>
  );
}

function Compare({ versions }: { versions: PVersion[] }) {
  const pick = (v: PVersion, name: string) => v.validation?.checks.find((c) => c.name.startsWith(name))?.value;
  const rows: [string, string][] = [["triangles", "triangles"], ["hollow skin", "hollow skin"], ["open edges", "open edges"], ["non-manifold", "non-manifold edges"],
    ["self-intersecting faces", "self-intersecting"], ["components", "connected components"], ["volume (m³)", "signed volume"], ["size (m)", "size (m)"]];
  return (
    <div className="mt-3 rounded-lg border border-gold/40 p-3">
      <div className="mb-2 text-[12.5px] font-medium">Compare {versions.map((v) => `v${v.number}`).join(" and ")}</div>
      <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${versions.length}, minmax(0, 1fr))` }}>
        {versions.map((v) => {
          const m = v.files.find((f) => f.role === "mesh");
          return <div key={v.id}>{m && /\.(glb|gltf)$/i.test(m.name) ? <InspectViewer url={pipeline.file(v.id, "mesh")} className="h-[300px]" /> : <div className="text-[11px] text-faint">no GLB</div>}</div>;
        })}
      </div>
      <table className="mt-2 w-full text-[11.5px]">
        <tbody>
          {rows.map(([label, name]) => (
            <tr key={label} className="border-t border-line/50"><td className="py-0.5 text-mute">{label}</td>
              {versions.map((v) => <td key={v.id} className="py-0.5 text-right">{pick(v, name) === undefined ? "—" : fmt(pick(v, name))}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StageRow({ s, d, busy, onRun, onRetry, onVersion, onPartsEdit }: {
  s: PStage; d: PDetail; busy: boolean; onRun: (stage: string, b: { provider?: string; settings?: Record<string, unknown>; variants?: number }) => void;
  onRetry: (rid: string) => void; onVersion: (vid: string, a: "approve" | "reject" | "restore") => void;
  onPartsEdit: (vid: string, ops: Record<string, unknown>[]) => Promise<void>;
}) {
  const r = s.latest_run;
  const [open, setOpen] = useState((!!r && r.state !== "APPROVED") || (!r && s.ready));
  const provs = s.providers.filter((x) => !(x as { editor?: boolean }).editor);
  const [prov, setProv] = useState<string>(provs.find((p) => p.available)?.key || provs[0]?.key);
  const [views, setViews] = useState("auto");
  const [variants, setVariants] = useState(1);
  const [gran, setGran] = useState("balanced");
  const [topo, setTopo] = useState(d.project.spec?.topology === "triangle" ? "triangle" : "quad");
  const [faces, setFaces] = useState<number | "">(d.project.spec?.poly_budget || "");
  const [smooth, setSmooth] = useState(2);
  const [cmp, setCmp] = useState<string[]>([]);
  const p = provs.find((x) => x.key === prov) || provs[0];
  const active = !!r && ACTIVE.has(r.state);
  const waiting = r?.state === "WAITING_FOR_USER";
  const status = r ? r.label : s.ready ? "Ready" : "Not started";
  const isMesh = s.stage === "hd_mesh" || s.stage === "prod_mesh";
  const canRun = s.ready && p?.available && !active && !busy;
  const meshVersions = s.versions.filter((v) => v.files.some((f) => f.role === "mesh"));
  const runIds = new Set(s.runs.filter((x) => x.state === "WAITING_FOR_USER").map((x) => x.id));
  return (
    <div className="card p-4">
      <button className="flex w-full items-center gap-2 text-left" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={15} className="text-mute" /> : <ChevronRight size={15} className="text-mute" />}
        <span className="text-[14px] font-medium">{s.title}</span>
        {!s.required && <span className="text-[11px] text-faint">when measurements ask for it</span>}
        <span className={`ml-auto rounded-md px-2 py-0.5 text-[11px] ${tone(r?.state)}`}>{active && <Loader2 size={11} className="mr-1 inline animate-spin" />}{status}</span>
      </button>
      {open && (
        <div className="mt-2 pl-6">
          <div className="text-[12px] text-mute">{s.description}</div>
          {provs.length > 1 ? (
            <select className="field mt-2 !w-auto max-w-full !py-1 text-xs" value={prov} onChange={(e) => setProv(e.target.value)}>
              {provs.map((x) => <option key={x.key} value={x.key}>{x.title}{x.available ? "" : " (cannot run)"}</option>)}
            </select>
          ) : p && <div className="mt-1 text-[11.5px] text-faint">{p.local ? "" : <Cloud size={11} className="mr-1 inline" />}{p.title}</div>}
          {p && !p.available && <div className="mt-1 text-[11.5px] text-warn"><Lock size={11} className="mr-1 inline" />{p.reason}</div>}
          {!s.ready && s.blocked_by.filter((b) => b !== p?.reason).map((b, i) => <div key={i} className="mt-1 text-[11.5px] text-warn">{b}</div>)}

          {s.stage === "reference" && <ReferenceInput multi={d.project.spec?.input_mode === "multi_image"} busy={busy || active}
            onRun={(settings) => onRun("reference", { provider: prov, settings })} />}
          {isMesh && (
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              <select className="field !w-auto !py-1 text-xs" value={views} onChange={(e) => setViews(e.target.value)}>
                <option value="auto">Views: automatic</option><option value="single">Front only</option><option value="multi">Multi-view</option></select>
              <select className="field !w-auto !py-1 text-xs" value={variants} onChange={(e) => setVariants(+e.target.value)}>
                <option value={1}>1 variant</option><option value={2}>2 variants to compare</option><option value={3}>3 variants</option></select>
              <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun} onClick={() => onRun(s.stage, { provider: prov, settings: { views }, variants })}>
                <Sparkles size={13} /> {s.stage === "hd_mesh" ? "Generate HD mesh" : "Generate Smart mesh"}</button>
            </div>
          )}
          {s.stage === "texture" && (
            <button className="btn btn-gold mt-3 !px-5 !py-2 text-sm tracking-wide" disabled={!canRun} onClick={() => onRun("texture", { provider: prov })}
              title={canRun ? "" : [...s.blocked_by].join("\n")}><Sparkles size={15} /> GENERATE TEXTURES</button>
          )}
          {s.stage === "repair" && <RepairControls pid={d.project.id} refresh={d.events.length} busy={busy} canRun={!!p?.available && !active}
            onRun={(settings) => onRun("repair", { provider: prov, settings })} />}
          {s.stage === "segment" && (
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              <select className="field !w-auto !py-1 text-xs" value={gran} onChange={(e) => setGran(e.target.value)}>
                <option value="simple">Simple (large volumes)</option><option value="balanced">Balanced</option><option value="detailed">Detailed (small parts too)</option></select>
              <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun} onClick={() => onRun("segment", { provider: prov, settings: { granularity: gran } })}>Segment the current mesh</button>
              <span className="text-[11px] text-faint">Parts are volumes cut at their necks; thin sheets are their own parts. Caps are flat.</span>
            </div>
          )}
          {s.stage === "retopo" && (
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              <select className="field !w-auto !py-1 text-xs" value={topo} onChange={(e) => setTopo(e.target.value)}>
                <option value="quad">Quads (editing, rigging, animation)</option><option value="triangle">Triangles (static props: most detail per polygon)</option></select>
              <label className="text-mute">faces <input type="number" min={300} className="field ml-1 inline !w-24 !py-0.5" placeholder="quality mode" value={faces}
                onChange={(e) => setFaces(e.target.value ? +e.target.value : "")} /></label>
              <select className="field !w-auto !py-1 text-xs" value={smooth} onChange={(e) => setSmooth(+e.target.value)}>
                {["No smoothing", "Light smoothing", "Medium smoothing", "Strong smoothing"].map((l, i) => <option key={l} value={i}>{l}</option>)}</select>
              <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun}
                onClick={() => onRun("retopo", { provider: prov, settings: { topology: topo, smoothing: smooth, ...(faces ? { faces } : {}) } })}>Retopologize</button>
              <span className="w-full text-[11px] text-faint">Runs as a job. No UVs or textures are made here; a parts version is done part by part. The result is checked against the source (outline, surface lost, size, budget).</span>
            </div>
          )}
          {s.stage === "uv" && (
            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
              <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun} onClick={() => onRun("uv", { provider: prov })}>Unwrap UVs</button>
              <span className="text-[11px] text-faint">One shared layout for every part; measured for overlap, stretch and coverage. The geometry is checked to stay unchanged.</span>
            </div>
          )}
          {!["reference", "hd_mesh", "prod_mesh", "texture", "repair", "segment", "retopo", "uv"].includes(s.stage) && (
            <button className="btn btn-gold mt-3 !py-1.5 text-xs" disabled={!canRun} onClick={() => onRun(s.stage, { provider: prov })}>
              {s.stage === "inspect" ? "Inspect newest mesh" : `Run ${s.title}`}</button>
          )}

          {r && (
            <div className="mt-3 rounded-lg bg-surface p-2.5 text-[11.5px]">
              <div className="flex items-center gap-2"><span className="text-mute">Latest run</span><span>attempt {r.attempt}</span><span className="text-faint">{r.provider}</span>
                {["RETRY_REQUIRED", "BLOCKED", "REJECTED"].includes(r.state) && <button className="btn ml-auto !py-0.5 text-[11px]" onClick={() => onRetry(r.id)}><RefreshCw size={11} /> Retry</button>}</div>
              {r.job && <div className="mt-1.5"><div className="h-1.5 overflow-hidden rounded bg-line"><div className="h-full bg-gold" style={{ width: `${Math.round((r.job.progress || 0) * 100)}%` }} /></div>
                <div className="mt-1 text-faint">{r.job.message}</div></div>}
              {r.error && <div className="mt-1 text-bad">{r.error}</div>}
              <div className="mt-1 space-y-0.5">{r.history.slice(-5).map((h, i) => <div key={i} className="text-faint"><span className="text-mute">{h.state}</span> {h.note}</div>)}</div>
            </div>
          )}
          {cmp.length >= 2 && <Compare versions={meshVersions.filter((v) => cmp.includes(v.id))} />}
          <div className="mt-3 space-y-2">
            {[...s.versions].reverse().map((v) => (
              <VersionCard key={v.id} v={v} waiting={!!v.run_id && runIds.has(v.run_id)} compare={cmp.includes(v.id)} onPartsEdit={onPartsEdit}
                onCompare={isMesh && meshVersions.length > 1 ? () => setCmp((c) => (c.includes(v.id) ? c.filter((x) => x !== v.id) : [...c, v.id].slice(-3))) : undefined}
                onAction={(a) => onVersion(v.id, a)} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function TripoPanel({ onClose }: { onClose: () => void }) {
  const [t, setT] = useState<PTripo | null>(null);
  const [key, setKey] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { pipeline.tripo().then(setT).catch((e) => setErr(e.message)); }, []);
  const set = async (b: { enabled?: boolean; key?: string; remove_key?: boolean }) => {
    setErr("");
    try { setT(await pipeline.setTripo(b)); setKey(""); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="card mb-4 p-4 text-[12.5px]">
      <div className="mb-2 flex items-center gap-2"><Cloud size={15} className="text-gold" /><span className="font-medium">Tripo cloud provider (optional)</span>
        <button className="btn-ghost btn ml-auto !p-1" onClick={onClose}><X size={14} /></button></div>
      <p className="text-mute">Off by default. When on, the HD mesh stage can use Tripo H3.1 and the Smart mesh stage Tripo P2 (quads or triangles with a face budget). Pictures are uploaded to Tripo and each task uses Tripo credits. Local-only mode blocks it. The key is stored encrypted on this PC and never shown again.</p>
      {t && <>
        <label className="mt-3 flex items-center gap-2"><Toggle on={t.enabled} onChange={(v) => set({ enabled: v })} label="Tripo on" /> Use Tripo when I pick it in a stage</label>
        <div className="mt-2 flex items-center gap-2">
          <input className="field !py-1 text-xs" type="password" placeholder={t.has_key ? "A key is saved (enter a new one to replace it)" : "Tripo API key"} value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="btn !py-1 text-xs" disabled={!key.trim()} onClick={() => set({ key })}>Save key</button>
          {t.has_key && <button className="btn !py-1 text-xs" onClick={() => set({ remove_key: true })}>Remove key</button>}
        </div>
        <div className={`mt-2 text-[11.5px] ${t.available ? "text-ok" : "text-warn"}`}>{t.available ? "Tripo can run." : t.reason}</div>
      </>}
      {err && <div className="mt-2 text-bad">{err}</div>}
    </div>
  );
}

function NewAsset({ onMade, onCancel }: { onMade: (p: PProject) => void; onCancel: () => void }) {
  const [f, setF] = useState<PNew>(EMPTY);
  const [err, setErr] = useState("");
  const sel = (k: keyof PNew, opts: [string, string][]) => (
    <select className="field !py-1.5 text-xs" value={String(f[k])} onChange={(e) => setF({ ...f, [k]: e.target.value })}>{opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
  );
  const make = async () => {
    setErr("");
    try { onMade(await pipeline.create(f)); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="card mx-auto max-w-xl p-5">
      <div className="mb-3 text-[15px] font-medium">New asset</div>
      <div className="grid grid-cols-2 gap-3 text-xs">
        <label className="col-span-2"><div className="label mb-1">Name</div><input className="field" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Stone pillar" /></label>
        <label><div className="label mb-1">Category</div>{sel("category", CATEGORIES.map((c) => [c, c]))}</label>
        <label><div className="label mb-1">Target</div>{sel("target", TARGETS)}</label>
        <label><div className="label mb-1">Input</div>{sel("input_mode", [["image", "One picture"], ["multi_image", "Several views"], ["text", "Text (picture made first)"]])}</label>
        <label><div className="label mb-1">Topology</div>{sel("topology", [["auto", "Automatic"], ["quad", "Quads"], ["triangle", "Triangles"]])}</label>
        <label><div className="label mb-1">Polygon budget (faces)</div><input className="field" type="number" min={500} value={f.poly_budget ?? ""} placeholder="from the quality mode"
          onChange={(e) => setF({ ...f, poly_budget: e.target.value ? +e.target.value : null })} /></label>
        <label><div className="label mb-1">Textures</div>{sel("texture", [["pbr", "PBR textures (later, by button)"], ["none", "No textures"]])}</label>
        <label className="flex items-center gap-2 text-mute"><Toggle on={f.segmentation} onChange={(v) => setF({ ...f, segmentation: v })} label="Segmentation" /> Split into parts</label>
        <label className="flex items-center gap-2 text-mute"><Toggle on={f.rig} onChange={(v) => setF({ ...f, rig: v })} label="Rig" /> Needs a rig</label>
      </div>
      {err && <div className="mt-3 text-xs text-bad">{err}</div>}
      <div className="mt-4 flex gap-2"><button className="btn btn-gold !py-1.5 text-xs" disabled={f.name.trim().length < 2} onClick={make}><Plus size={13} /> Create</button>
        <button className="btn !py-1.5 text-xs" onClick={onCancel}>Cancel</button></div>
    </div>
  );
}

export default function AssetPipeline({ onBack }: { onBack: () => void }) {
  const [list, setList] = useState<PProject[]>([]);
  const [sel, setSel] = useState<string | null>(() => { try { return localStorage.getItem("pipeline.open"); } catch { return null; } });
  const [d, setD] = useState<PDetail | null>(null);
  const [creating, setCreating] = useState(false);
  const [tripo, setTripo] = useState(false);
  const [busy, setBusy] = useState(false);
  const [specBusy, setSpecBusy] = useState(false);
  const [err, setErr] = useState("");

  const loadList = useCallback(() => pipeline.projects().then(setList).catch((e) => setErr(e.message)), []);
  const load = useCallback(async (pid: string) => {
    try { setD(await pipeline.project(pid)); } catch (e: any) { setErr(e.message); setD(null); }
  }, []);
  useEffect(() => { loadList(); }, [loadList]);
  useEffect(() => {
    try { if (sel) localStorage.setItem("pipeline.open", sel); } catch { /* private window */ }
    if (sel) load(sel); else setD(null);
  }, [sel, load]);
  const anyActive = !!d?.stages.some((s) => s.latest_run && ACTIVE.has(s.latest_run.state));
  useEffect(() => {
    if (!sel || !anyActive) return;
    const t = setInterval(() => load(sel), 3000);
    return () => clearInterval(t);
  }, [sel, anyActive, load]);

  const act = async (f: () => Promise<unknown>) => {
    setBusy(true); setErr("");
    try { await f(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); if (sel) load(sel); }
  };
  const writeSpec = async (force: boolean) => {
    if (!sel) return;
    setSpecBusy(true); setErr("");
    try { await pipeline.spec(sel, force); } catch (e: any) { setErr(e.message); } finally { setSpecBusy(false); load(sel); }
  };
  const sp = d?.project.spec;
  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]">
        <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={onBack}><ArrowLeft size={14} /> All models</button>
        <Layers size={15} className="text-gold" /><span className="font-medium">Asset Pipeline</span>
        <span className="text-[11.5px] text-faint">one stage at a time, every output a version with measured checks</span>
        <button className="btn ml-auto !py-1 text-xs" onClick={() => setTripo(!tripo)}><Cloud size={13} /> Tripo</button>
      </header>
      <div className="flex min-h-0 flex-1">
        <aside className="w-60 shrink-0 overflow-y-auto border-r border-line p-3">
          <button className="btn btn-gold mb-3 w-full justify-center !py-1.5 text-xs" onClick={() => { setCreating(true); setSel(null); }}><Plus size={13} /> New asset</button>
          {list.length === 0 && <div className="text-[12px] text-faint">No asset projects yet.</div>}
          {list.map((p) => (
            <button key={p.id} onClick={() => { setCreating(false); setSel(p.id); }}
              className={`mb-1 w-full rounded-lg px-2.5 py-2 text-left text-[12.5px] ${sel === p.id ? "bg-raised text-ink" : "text-mute hover:bg-raised/60"}`}>
              <div className="truncate">{p.name}</div><div className="text-[11px] text-faint">{p.spec?.category} · {p.spec?.target}</div>
            </button>
          ))}
        </aside>
        <main className="min-w-0 flex-1 overflow-y-auto p-5">
          {tripo && <TripoPanel onClose={() => { setTripo(false); if (sel) load(sel); }} />}
          {err && <div className="mb-3 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
          {creating ? <NewAsset onCancel={() => setCreating(false)} onMade={(p) => { setCreating(false); loadList(); setSel(p.id); }} />
            : !d ? <div className="mt-20 text-center text-[13px] text-faint">Pick an asset or make a new one.</div>
              : (
                <div className="mx-auto max-w-4xl space-y-3">
                  <div className="card p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[17px] font-semibold">{d.project.name}</span>
                      {sp && [sp.category, sp.target, sp.input_mode.replace("_", " "), sp.topology, sp.poly_budget ? `${sp.poly_budget.toLocaleString()} faces` : "", sp.texture === "none" ? "no textures" : "PBR",
                        sp.segmentation ? "parts" : "", sp.rig ? "rig" : ""].filter(Boolean).map((x) => <span key={x} className="rounded bg-raised px-1.5 py-0.5 text-[11px] text-mute">{x}</span>)}
                      <button className="btn ml-auto !py-1 text-xs" disabled={specBusy} onClick={() => writeSpec(!!sp?.spec?.summary)}>
                        {specBusy ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} {sp?.spec?.summary ? "Rewrite spec" : "Write spec with Demon"}</button>
                    </div>
                    {sp?.spec?.summary ? (
                      <div className="mt-2 text-[12px] text-mute">
                        <div className="text-ink">{sp.spec.summary}</div>
                        {Array.isArray(sp.spec.key_features) && <div className="mt-1">Features: {sp.spec.key_features.join("; ")}</div>}
                        {Array.isArray(sp.spec.risks) && sp.spec.risks.length > 0 && <div className="mt-1 text-warn">Risks: {sp.spec.risks.join("; ")}</div>}
                        <div className="mt-1 text-[11px] text-faint">Written once by {sp.spec_model}; later stages read it from the project instead of asking again.</div>
                      </div>
                    ) : <div className="mt-2 text-[12px] text-faint">No spec details yet. Demon writes them once from these fields and the approved picture.</div>}
                  </div>
                  {d.stages.map((s) => (
                    <StageRow key={s.stage} s={s} d={d} busy={busy}
                      onRun={(stage, b) => act(() => pipeline.run(d.project.id, stage, b))}
                      onRetry={(rid) => act(() => pipeline.retry(rid))}
                      onPartsEdit={(vid, ops) => act(() => pipeline.partsEdit(vid, ops))}
                      onVersion={(vid, a) => act(() => (a === "approve" ? pipeline.approve(vid) : a === "restore" ? pipeline.approve(vid, "restored as the current version") : pipeline.reject(vid)))} />
                  ))}
                  <details className="card p-4 text-[12px]">
                    <summary className="cursor-pointer text-mute">Project history ({d.events.length})</summary>
                    <div className="mt-2 space-y-0.5">{d.events.map((e) => <div key={e.id} className="text-faint"><span className="text-mute">{new Date(e.ts * 1000).toLocaleTimeString()}</span> {e.text}</div>)}</div>
                  </details>
                </div>
              )}
        </main>
      </div>
    </div>
  );
}
