import { useEffect, useState } from "react";
import { AlertTriangle, Loader2, Play, Ruler, ScanSearch, Wand2 } from "lucide-react";
import { pipeline, type PDetail, type PGeoAuto, type PGeoOptions, type PVersion } from "../pipelineApi";

// Redesign Batch 3: the Geometry workspace. Manual (default): tick operations, run one stage at a time, approve each result. Automatic
// (only when switched on and started): the chosen steps run in order and each result is approved only when every gate passed.
// Every control maps to a real stage: inspect, repair, optimise (backend/blender/optimise_mesh.py), retopo, uv.

const PRESETS: { key: string; label: string }[] = [
  { key: "original", label: "Original" }, { key: "high", label: "High detail" }, { key: "balanced", label: "Balanced" },
  { key: "optimised", label: "Optimised" }, { key: "low", label: "Low poly" },
];
const DEFAULT_TARGETS: Record<string, number | null> = { original: null, high: 500000, balanced: 100000, optimised: 30000, low: 5000 };
const OPT_KEYS = ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals", "limited_dissolve", "planar", "decimate", "voxel_remesh"];

function loadTargets(): Record<string, number | null> {   // the presets are the user's own: edits are kept in this browser
  try { return { ...DEFAULT_TARGETS, ...JSON.parse(localStorage.getItem("geometry.presetTargets") || "{}") }; } catch { return DEFAULT_TARGETS; }
}

export type OptimiseSettings = { ops: string[]; preset: string; target_tris?: number; merge_mm: number; dissolve_deg: number; planar_deg: number; voxel_mm?: number };

// The optimise operations and polygon presets. Used by the optimise stage (manual) and by the automatic preset.
export function OptimisePicker({ opts, value, onChange, triangles }: { opts: PGeoOptions | null; value: OptimiseSettings;
  onChange: (s: OptimiseSettings) => void; triangles?: number }) {
  const [targets, setTargets] = useState(loadTargets);
  const set = (p: Partial<OptimiseSettings>) => onChange({ ...value, ...p });
  const pick = (key: string) => {
    const t = targets[key];
    const ops = value.ops.filter((o) => o !== "decimate");
    set({ preset: key, target_tris: t ?? undefined, ops: t ? [...ops, "decimate"] : ops });
  };
  const editTarget = (n: number) => {
    const next = { ...targets, [value.preset]: n };
    setTargets(next);
    try { localStorage.setItem("geometry.presetTargets", JSON.stringify(next)); } catch { /* private window */ }
    set({ target_tris: n });
  };
  const toggle = (k: string) => set({ ops: value.ops.includes(k) ? value.ops.filter((o) => o !== k) : [...value.ops, k] });
  const label = (k: string) => opts?.ops.find((o) => o.key === k);
  const over = value.target_tris && triangles ? triangles <= value.target_tris : false;
  return (
    <div className="space-y-2 text-[12px]">
      <div>
        <div className="mb-1 text-mute">Polygon preset (triangles; a target, not a promise: the result's real count is measured)</div>
        <div className="flex flex-wrap gap-1.5">
          {PRESETS.map((p) => <button key={p.key} onClick={() => pick(p.key)}
            className={`rounded-md border px-2 py-1 text-[11.5px] ${value.preset === p.key ? "border-gold text-ink" : "border-line text-mute hover:text-ink"}`}>
            {p.label}{targets[p.key] ? ` · ${(targets[p.key]! / 1000).toLocaleString()}K` : ""}</button>)}
        </div>
        {value.preset !== "original" && (
          <label className="mt-1.5 flex items-center gap-2 text-[11.5px] text-faint">Target triangles
            <input type="number" min={100} step={1000} className="field !w-32 !py-0.5 text-[12px]" value={value.target_tris ?? ""}
              onChange={(e) => editTarget(Math.max(100, +e.target.value || 0))} />
            {triangles ? <span>now {triangles.toLocaleString()}{over ? " (already under: nothing to reduce)" : ""}</span> : null}</label>
        )}
      </div>
      <div className="grid gap-1 sm:grid-cols-2">
        {OPT_KEYS.map((k) => {
          const o = label(k);
          const dis = k === "decimate" && value.preset === "original";
          return (
            <label key={k} className={`flex cursor-pointer items-start gap-2 rounded px-1 py-0.5 ${dis ? "opacity-40" : ""}`} title={o?.does}>
              <input type="checkbox" className="mt-0.5" disabled={dis} checked={value.ops.includes(k)} onChange={() => toggle(k)} />
              <span><span className={k === "voxel_remesh" ? "text-warn" : "text-ink"}>{o?.label || k}</span>
                <span className="block text-[11px] leading-snug text-faint">{o?.does}</span></span>
            </label>
          );
        })}
      </div>
      {value.ops.includes("voxel_remesh") && <div className="flex items-start gap-1.5 rounded border border-warn/30 bg-warn/10 px-2 py-1 text-[11.5px] text-warn">
        <AlertTriangle size={13} className="mt-0.5 shrink-0" /> A voxel remesh closes holes and joins pieces, but every feature thinner than about two voxels disappears and colours are dropped. The result is measured both ways and refused if parts are lost.</div>}
      <details className="text-[11.5px] text-faint">
        <summary className="cursor-pointer">Tolerances</summary>
        <div className="mt-1 flex flex-wrap gap-3">
          <label>merge distance (mm) <input type="number" step={0.05} min={0} className="field ml-1 inline !w-20 !py-0.5" value={value.merge_mm} onChange={(e) => set({ merge_mm: +e.target.value })} /></label>
          <label>dissolve angle (°) <input type="number" step={0.5} min={0.1} max={45} className="field ml-1 inline !w-16 !py-0.5" value={value.dissolve_deg} onChange={(e) => set({ dissolve_deg: +e.target.value })} /></label>
          <label>planar angle (°) <input type="number" step={0.5} min={0.1} max={45} className="field ml-1 inline !w-16 !py-0.5" value={value.planar_deg} onChange={(e) => set({ planar_deg: +e.target.value })} /></label>
          {value.ops.includes("voxel_remesh") && <label>voxel size (mm, empty = 1/400 of the size) <input type="number" step={0.5} min={0.05} className="field ml-1 inline !w-20 !py-0.5"
            value={value.voxel_mm ?? ""} onChange={(e) => set({ voxel_mm: e.target.value ? +e.target.value : undefined })} /></label>}
        </div>
      </details>
    </div>
  );
}

export function defaultOptimise(cleanup: string[]): OptimiseSettings {
  return { ops: [...cleanup], preset: "original", merge_mm: 0.1, dissolve_deg: 5, planar_deg: 5 };
}

export function OptimiseControls({ opts, canRun, busy, triangles, onRun }: { opts: PGeoOptions | null; canRun: boolean; busy: boolean;
  triangles?: number; onRun: (settings: Record<string, unknown>) => void }) {
  const [s, setS] = useState<OptimiseSettings>(() => defaultOptimise(opts?.cleanup || ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals"]));
  return (
    <div className="mt-3">
      <OptimisePicker opts={opts} value={s} onChange={setS} triangles={triangles} />
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
        <button className="btn btn-gold !py-1.5 text-xs" disabled={!canRun || busy || s.ops.length === 0} onClick={() => onRun({ ...s })}>
          <Wand2 size={13} /> Optimise as a new version</button>
        <span className="text-[11px] text-faint">The approved mesh is never changed. The result is measured against it both ways (lost parts, spikes, size).</span>
      </div>
    </div>
  );
}

const fmt = (n: unknown) => (typeof n === "number" ? n.toLocaleString() : n == null ? "—" : String(n));

// The current mesh's numbers from its newest inspection, the manual / automatic switch, and the automatic preset.
export function GeometryPanel({ d, opts, busy, onInspect, onStarted }: { d: PDetail; opts: PGeoOptions | null; busy: boolean;
  onInspect: () => void; onStarted: () => void }) {
  const geo = d.stages.flatMap((s) => s.versions).filter((v) => ["hd_mesh", "prod_mesh", "repaired_mesh", "optimised_mesh", "retopo_mesh", "parts"].includes(v.kind));
  const cur: PVersion | undefined = geo.find((v) => v.current) || [...geo].reverse().find((v) => v.status !== "failed_validation");
  const rep: Record<string, any> = cur?.validation?.report || {};
  const auto: PGeoAuto = d.project.state?.geometry_auto || {};
  const [mode, setMode] = useState<"manual" | "auto">(auto.status === "running" ? "auto" : "manual");
  const [steps, setSteps] = useState<string[]>(["inspect", "repair", "optimise"]);
  const [opt, setOpt] = useState<OptimiseSettings>(() => defaultOptimise(opts?.cleanup || ["merge_by_distance", "remove_degenerate", "remove_loose", "recalc_normals"]));
  const [err, setErr] = useState("");
  const [starting, setStarting] = useState(false);
  useEffect(() => { if (auto.status === "running") setMode("auto"); }, [auto.status]);
  const dims: number[] | undefined = rep.dimensions_m;
  const sx = rep.self_intersections?.share;
  const cells: [string, unknown, boolean?][] = [
    ["Size (m)", dims ? dims.map((x) => x.toFixed(3)).join(" × ") : null],
    ["Faces", rep.faces], ["Vertices", rep.vertices], ["Pieces", rep.components, (rep.components || 0) > 1],
    ["Open edges", rep.boundary_edges, (rep.boundary_edges || 0) > 0], ["Non-manifold edges", rep.non_manifold_edges, (rep.non_manifold_edges || 0) > 0],
    ["Degenerate faces", rep.degenerate_faces, (rep.degenerate_faces || 0) > 0], ["Winding problems", rep.inconsistent_winding_edges, (rep.inconsistent_winding_edges || 0) > 0],
    ["Self-intersections", sx != null ? `${(sx * 100).toFixed(2)}%` : null, (sx || 0) > 0.001],
  ];
  const STEP_LABEL: Record<string, string> = { inspect: "Validate", repair: "Repair (only if the inspection asks)", optimise: "Optimise", retopo: "Retopology", uv: "UVs" };
  const start = async () => {
    setErr(""); setStarting(true);
    try { await pipeline.geometryAuto(d.project.id, { steps, optimise: steps.includes("optimise") ? { ...opt } : {} }); onStarted(); }
    catch (e: any) { setErr(e.message); } finally { setStarting(false); }
  };
  return (
    <div className="card space-y-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Ruler size={15} className="text-gold" /><span className="text-[14px] font-medium">Geometry</span>
        {cur && <span className="text-[12px] text-mute">{cur.kind.replace(/_/g, " ")} v{cur.number}{cur.current ? " (in use)" : " (newest)"}</span>}
        <button className="btn ml-auto !py-1 text-xs" disabled={busy || !cur} onClick={onInspect} title="Measure the newest mesh again (changes nothing)">
          <ScanSearch size={13} /> Validate</button>
      </div>
      {cur && cur.validation?.report ? (
        <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] sm:grid-cols-3">
          {cells.map(([k, v, bad]) => <div key={k} className="flex justify-between gap-2 border-b border-line/50 py-0.5">
            <span className="text-faint">{k}</span><span className={bad ? "text-warn" : "text-ink"}>{fmt(v)}</span></div>)}
        </div>
      ) : <div className="text-[12px] text-faint">No measurements for this mesh yet: press Validate.</div>}
      <div className="flex rounded-lg bg-surface p-0.5 text-[12px]">
        <button onClick={() => setMode("manual")} className={`flex-1 rounded-md px-2 py-1 ${mode === "manual" ? "bg-raised text-ink" : "text-mute"}`}>Manual (choose each step)</button>
        <button onClick={() => setMode("auto")} className={`flex-1 rounded-md px-2 py-1 ${mode === "auto" ? "bg-raised text-ink" : "text-mute"}`}>Automatic preset</button>
      </div>
      {mode === "manual" ? (
        <div className="text-[11.5px] text-faint">Run the steps below one at a time. Each result is a new version that waits for your approval; nothing is applied to every model by default.</div>
      ) : (
        <div className="space-y-2 text-[12px]">
          <div className="flex flex-wrap gap-3">
            {(opts?.auto_steps || ["inspect", "repair", "optimise", "retopo", "uv"]).map((k) => (
              <label key={k} className="flex cursor-pointer items-center gap-1.5">
                <input type="checkbox" checked={steps.includes(k)} onChange={() => setSteps((s) => (s.includes(k) ? s.filter((x) => x !== k) : [...s, k]))} />
                {STEP_LABEL[k] || k}</label>))}
          </div>
          {steps.includes("optimise") && <OptimisePicker opts={opts} value={opt} onChange={setOpt} triangles={rep.triangles ?? rep.faces} />}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn btn-gold !py-1.5 text-xs" disabled={starting || auto.status === "running" || steps.length === 0} onClick={start}>
              {auto.status === "running" ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Start automatic preset</button>
            <span className="text-[11px] text-faint">Runs the ticked steps in order. A result is approved only when every gate passed (your Start is that approval); the first failure stops it.</span>
          </div>
          {(auto.status || auto.done?.length) && (
            <div className="rounded-lg bg-surface p-2.5 text-[11.5px]">
              <div className={auto.status === "stopped" ? "text-bad" : auto.status === "done" ? "text-ok" : "text-mute"}>
                {auto.status === "running" ? `Running: ${STEP_LABEL[auto.step || ""] || auto.step}` : auto.status === "done" ? "Finished" : auto.status === "stopped" ? `Stopped: ${auto.error}` : ""}</div>
              {(auto.done || []).map((x, i) => <div key={i} className="text-faint"><span className="text-mute">{STEP_LABEL[x.step] || x.step}:</span> {x.result}</div>)}
            </div>
          )}
          {err && <div className="text-bad">{err}</div>}
        </div>
      )}
    </div>
  );
}
