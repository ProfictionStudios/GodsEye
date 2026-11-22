/** The 3D page's editing pieces: part hierarchy + inspector, UV view, edit stack -> server edits, Unity / file exports. */
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Box, CheckCircle2, Download, Eye, EyeOff, Loader2, Move3d, MousePointer2, Redo2, RotateCw, Scaling, Crosshair, Undo2, XCircle } from "lucide-react";
import type { PartState, Tool } from "./ModelViewer";

export interface EditState { states: Record<string, PartState>; rename: Record<string, string> }
export const EMPTY_EDITS: EditState = { states: {}, rename: {} };

const fmt = (n?: number | null) => (n == null ? "—" : n.toLocaleString());
const near = (a: number[], b: number[], eps = 1e-5) => a.length === b.length && a.every((v, i) => Math.abs(v - b[i]) < eps);
export const sameState = (a: PartState, b: PartState) => near(a.position, b.position) && near(a.quaternion, b.quaternion) && near(a.scale, b.scale) && near(a.shift, b.shift);

export function changedParts(e: EditState, orig: Record<string, PartState>): string[] {
  return Object.entries(e.states).filter(([n, st]) => orig[n] && !sameState(st, orig[n])).map(([n]) => n);
}

/** Viewer state -> the server's edit format. The server sets the transform with the part's ORIGINAL pivot and then moves the pivot,
 *  so the position sent is where the original pivot ends up (new pivot minus the rotated, scaled pivot shift). */
export function serverEdits(e: EditState, orig: Record<string, PartState>, extra: { height_m?: number | null; root_pivot?: string | null }) {
  const transforms: Record<string, any> = {}, pivots: Record<string, number[]> = {};
  for (const n of changedParts(e, orig)) {
    const st = e.states[n];
    const q = new THREE.Quaternion().fromArray(st.quaternion);
    const off = new THREE.Vector3().fromArray(st.shift).multiply(new THREE.Vector3().fromArray(st.scale)).applyQuaternion(q);
    transforms[n] = { position: new THREE.Vector3().fromArray(st.position).sub(off).toArray(), quaternion: st.quaternion, scale: st.scale };
    if (st.shift.some((v) => Math.abs(v) > 1e-7)) pivots[n] = st.position;
  }
  const rename = Object.fromEntries(Object.entries(e.rename).filter(([k, v]) => v.trim() && v.trim() !== k));
  const out: any = {};
  if (Object.keys(transforms).length) out.transforms = transforms;
  if (Object.keys(pivots).length) out.pivots = pivots;
  if (Object.keys(rename).length) out.rename = rename;
  if (extra.height_m) out.height_m = extra.height_m;
  if (extra.root_pivot) out.root_pivot = extra.root_pivot;
  return out;
}

const TOOLS: [Tool, string, any, string][] = [["none", "Select", MousePointer2, "Q"], ["move", "Move", Move3d, "W"], ["rotate", "Rotate", RotateCw, "E"],
  ["scale", "Scale", Scaling, "R"], ["pivot", "Pivot", Crosshair, "P"]];

export function ToolBar({ tool, setTool, disabled }: { tool: Tool; setTool: (t: Tool) => void; disabled?: boolean }) {
  return (
    <div className={`flex overflow-hidden rounded-lg border border-line ${disabled ? "pointer-events-none opacity-40" : ""}`}>
      {TOOLS.map(([k, l, Icon, key]) => (
        <button key={k} title={`${l} (${key})${k === "pivot" ? ": drag the gizmo to move the part's pivot; the mesh stays put" : ""}`} onClick={() => setTool(k)}
          className={`flex items-center gap-1 px-2 py-1 text-xs transition-colors ${tool === k ? "bg-gold/15 text-gold" : "text-mute hover:bg-raised hover:text-ink"}`}>
          <Icon size={12} /><span className="hidden xl:inline">{l}</span>
        </button>
      ))}
    </div>
  );
}

export function EditBar({ count, canUndo, canRedo, onUndo, onRedo, onApply, onDiscard, busy }: {
  count: number; canUndo: boolean; canRedo: boolean; onUndo: () => void; onRedo: () => void; onApply: () => void; onDiscard: () => void; busy: boolean;
}) {
  if (!count && !canUndo && !canRedo) return null;
  return (
    <div className="pointer-events-auto absolute left-1/2 top-3 z-20 flex -translate-x-1/2 items-center gap-1.5 rounded-xl border border-line bg-panel/95 px-2.5 py-1.5 text-xs shadow-lg backdrop-blur">
      <span className="px-1 text-mute">{count ? `${count} unsaved change${count > 1 ? "s" : ""}` : "No unsaved changes"}</span>
      <button className="btn !px-1.5 !py-1" title="Undo (Ctrl+Z)" disabled={!canUndo} onClick={onUndo}><Undo2 size={13} /></button>
      <button className="btn !px-1.5 !py-1" title="Redo (Ctrl+Y)" disabled={!canRedo} onClick={onRedo}><Redo2 size={13} /></button>
      <button className="btn !py-1 text-xs" disabled={!count || busy} onClick={onDiscard}>Discard</button>
      <button className="btn btn-gold !py-1 text-xs" disabled={!count || busy} onClick={onApply}>{busy ? <Loader2 size={13} className="animate-spin" /> : null} Apply to files</button>
    </div>
  );
}

/** Hierarchy: the model root and its parts, with visibility and selection. */
export function PartsList({ d, selected, onSelect, hidden, setHidden, rename, liveNames }: {
  d: any; selected: string | null; onSelect: (n: string | null) => void; hidden: string[]; setHidden: (h: string[]) => void; rename: Record<string, string>; liveNames: string[];
}) {
  const parts: any[] = d.retopo?.parts ?? [];
  const names = parts.length ? parts.map((p) => p.name) : liveNames;
  if (!names.length) return null;
  const byName = Object.fromEntries(parts.map((p) => [p.name, p]));
  const allHidden = names.every((n) => hidden.includes(n));
  return (
    <div className="text-xs">
      <div className="flex items-center gap-1.5 py-1 text-mute">
        <Box size={12} className="text-gold" /><span className="min-w-0 flex-1 truncate">{d.retopo?.root ?? d.name}</span>
        <span className="text-[10.5px] text-faint">{names.length} part{names.length > 1 ? "s" : ""}</span>
        <button className="rounded p-0.5 hover:bg-raised" title={allHidden ? "Show all" : "Hide all"} onClick={() => setHidden(allHidden ? [] : [...names])}>{allHidden ? <EyeOff size={12} /> : <Eye size={12} />}</button>
      </div>
      <div className="max-h-64 overflow-y-auto">
        {names.map((n) => {
          const p = byName[n] ?? {};
          const hid = hidden.includes(n);
          return (
            <div key={n} onClick={() => onSelect(n === selected ? null : n)}
              className={`group ml-3 flex cursor-pointer items-center gap-2 rounded-md border-l border-line py-1 pl-2 pr-1 ${n === selected ? "bg-gold/10 text-ink" : "text-mute hover:bg-raised"}`}>
              <span className="h-2.5 w-2.5 shrink-0 rounded-sm border border-line" style={{ background: p.colour ?? "#777" }} />
              <span className={`min-w-0 flex-1 truncate ${hid ? "opacity-40" : ""}`} title={n}>{rename[n] || p.display || n}</span>
              {p.triangles != null && <span className="text-[10.5px] tabular-nums text-faint">{fmt(p.triangles)}</span>}
              <button className="rounded p-0.5 opacity-60 hover:bg-surface hover:opacity-100" title={hid ? "Show" : "Hide"}
                onClick={(e) => { e.stopPropagation(); setHidden(hid ? hidden.filter((x) => x !== n) : [...hidden, n]); }}>{hid ? <EyeOff size={12} /> : <Eye size={12} />}</button>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Mesh + material inspector for the selected part (or the whole model). */
export function PartInspector({ d, name, rename, setRename, state, orig, onPivot, onReset }: {
  d: any; name: string; rename: string; setRename: (v: string) => void; state?: PartState; orig?: PartState;
  onPivot: (where: "center" | "bottom") => void; onReset: () => void;
}) {
  const p = (d.retopo?.parts ?? []).find((x: any) => x.name === name) ?? {};
  const mat = (d.retopo?.materials?.regions ?? []).find((r: any) => r.name === p.material);
  const size = p.bbox_min && p.bbox_max ? p.bbox_max.map((v: number, i: number) => Math.abs(v - p.bbox_min[i])) : null;
  const moved = state && orig && !sameState(state, orig);
  const r3 = (v?: number[]) => (v ? v.map((x) => x.toFixed(3)).join(", ") : "—");
  return (
    <div className="space-y-2 text-xs">
      <label className="block">
        <span className="text-[11px] text-faint">Name</span>
        <input className="field mt-0.5 !py-1 text-xs" value={rename} placeholder={p.display || name} onChange={(e) => setRename(e.target.value)} />
      </label>
      <div>
        <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Faces</span><span>{fmt(p.faces)} ({fmt(p.quads)} quads)</span></div>
        <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Triangles in an engine</span><span>{fmt(p.triangles)}</span></div>
        <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Vertices</span><span>{fmt(p.vertices)}</span></div>
        <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Share of the surface</span><span>{p.area_share != null ? `${(p.area_share * 100).toFixed(1)}%` : "—"}</span></div>
        {size && <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Size (m)</span><span>{size.map((v: number) => v.toFixed(3)).join(" × ")}</span></div>}
        <div className="flex items-baseline justify-between py-0.5"><span className="text-faint">Pivot</span><span className="tabular-nums">{r3(state?.position ?? p.pivot)}</span></div>
      </div>
      <div className="rounded-lg bg-surface p-2">
        <div className="mb-1 text-[11px] text-faint">Material</div>
        <div className="flex items-center gap-2">
          <span className="h-3 w-3 rounded-sm border border-line" style={{ background: p.colour ?? "#777" }} />
          <span className="min-w-0 flex-1 truncate text-mute">{p.material || "game_material"}</span>
          {mat && <span className="text-faint">{mat.metallic ? "metal" : "non-metal"} · rough {mat.roughness}</span>}
        </div>
        <div className="mt-1 text-[10.5px] leading-relaxed text-faint">All parts share one material and one texture set (a single atlas), so the model is one draw call per LOD in an engine.</div>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <button className="btn !py-1 text-xs" onClick={() => onPivot("center")} title="Put this part's pivot at the centre of its bounds">Pivot to centre</button>
        <button className="btn !py-1 text-xs" onClick={() => onPivot("bottom")} title="Put this part's pivot at the bottom centre of its bounds">Pivot to bottom</button>
        <button className="btn !py-1 text-xs" disabled={!moved} onClick={onReset}>Reset part</button>
      </div>
    </div>
  );
}

/** UV layout of every part over the colour map; the selected part is drawn in gold. Wheel to zoom, drag to pan, click an island to select. */
export function UVView({ name, d, selected, onSelect }: { name: string; d: any; selected: string | null; onSelect: (n: string | null) => void }) {
  const box = useRef<HTMLDivElement>(null), cv = useRef<HTMLCanvasElement>(null);
  const [segs, setSegs] = useState<Float32Array | null>(null);
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [tex, setTex] = useState(true);
  const [vw, setVw] = useState({ z: 1, x: 0, y: 0 });
  const [size, setSize] = useState({ w: 600, h: 600 });
  const parts: any[] = d.retopo?.parts ?? [];
  const ver = d.glb_bytes;
  useEffect(() => {
    let off = false;
    fetch(`/api/3d/${name}/file/uv_edges.bin?v=${ver}`).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject())).then((b) => !off && setSegs(new Float32Array(b))).catch(() => setSegs(null));
    const im = new Image(); im.onload = () => !off && setImg(im); im.src = `/api/3d/${name}/file/textures/base_color.png?v=${ver}`;
    return () => { off = true; };
  }, [name, ver]);
  useEffect(() => {
    const el = box.current; if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth || 1, h: el.clientHeight || 1 })); ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const layout = useMemo(() => { const S = Math.min(size.w, size.h) * 0.92 * vw.z; return { S, ox: (size.w - S) / 2 + vw.x, oy: (size.h - S) / 2 + vw.y }; }, [size, vw]);
  useEffect(() => {
    const c = cv.current; if (!c) return;
    const dpr = Math.min(window.devicePixelRatio, 2);
    c.width = size.w * dpr; c.height = size.h * dpr; c.style.width = `${size.w}px`; c.style.height = `${size.h}px`;
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, size.w, size.h);
    const { S, ox, oy } = layout;
    g.fillStyle = "#16161b"; g.fillRect(ox, oy, S, S);
    if (img && tex) { g.globalAlpha = 0.9; g.drawImage(img, ox, oy, S, S); g.globalAlpha = 1; }
    g.strokeStyle = "rgba(255,255,255,0.25)"; g.lineWidth = 1; g.strokeRect(ox, oy, S, S);
    if (!segs) return;
    const draw = (off: number, n: number, style: string, w: number) => {
      g.strokeStyle = style; g.lineWidth = w; g.beginPath();
      for (let i = off; i < off + n; i++) {
        const k = i * 4;
        g.moveTo(ox + segs[k] * S, oy + (1 - segs[k + 1]) * S); g.lineTo(ox + segs[k + 2] * S, oy + (1 - segs[k + 3]) * S);
      }
      g.stroke();
    };
    const ranges = parts.length ? parts.map((p) => [p.name, ...(p.uv_edges ?? [0, 0])] as [string, number, number]) : [["", 0, segs.length / 4] as [string, number, number]];
    for (const [n, off, cnt] of ranges) if (n !== selected) draw(off, cnt, selected ? "rgba(255,255,255,0.22)" : "rgba(255,255,255,0.5)", 0.6);
    const sel = ranges.find((r) => r[0] === selected);
    if (sel) draw(sel[1], sel[2], "rgba(245,197,66,0.95)", 1.2);
  }, [segs, img, tex, selected, layout, size, parts]);
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const pick = (cx: number, cy: number) => {
    if (!segs || !parts.length) return;
    const { S, ox, oy } = layout;
    const u = (cx - ox) / S, v = 1 - (cy - oy) / S;
    let best = Infinity, who: string | null = null;
    for (const p of parts) {
      const [off, n] = p.uv_edges ?? [0, 0];
      for (let i = off; i < off + n; i++) {
        const k = i * 4, mx = (segs[k] + segs[k + 2]) / 2, my = (segs[k + 1] + segs[k + 3]) / 2;
        const dd = (mx - u) ** 2 + (my - v) ** 2;
        if (dd < best) { best = dd; who = p.name; }
      }
    }
    onSelect(Math.sqrt(best) * S < 24 ? who : null);
  };
  return (
    <div ref={box} className="relative h-full w-full select-none overflow-hidden bg-viewport"
      onWheel={(e) => { const z = Math.min(12, Math.max(0.5, vw.z * (e.deltaY < 0 ? 1.15 : 1 / 1.15))); setVw({ ...vw, z }); }}
      onPointerDown={(e) => { drag.current = { x: e.clientX, y: e.clientY, vx: vw.x, vy: vw.y, moved: false }; (e.target as HTMLElement).setPointerCapture(e.pointerId); }}
      onPointerMove={(e) => { const g = drag.current; if (!g) return; const dx = e.clientX - g.x, dy = e.clientY - g.y; if (Math.hypot(dx, dy) > 3) g.moved = true; if (g.moved) setVw({ ...vw, x: g.vx + dx, y: g.vy + dy }); }}
      onPointerUp={(e) => { const g = drag.current; drag.current = null; if (g && !g.moved) { const r = box.current!.getBoundingClientRect(); pick(e.clientX - r.left, e.clientY - r.top); } }}>
      <canvas ref={cv} className="absolute inset-0" />
      <div className="absolute left-3 top-3 flex items-center gap-2 rounded-lg bg-black/55 px-2.5 py-1.5 text-[11px] text-mute">
        <label className="flex cursor-pointer items-center gap-1"><input type="checkbox" checked={tex} onChange={(e) => setTex(e.target.checked)} /> colour map</label>
        <button className="hover:text-ink" onClick={() => setVw({ z: 1, x: 0, y: 0 })}>fit</button>
        <span className="text-faint">{selected ? `${selected}: gold` : "click an island to select its part"}</span>
      </div>
      {!segs && <div className="absolute inset-0 flex items-center justify-center text-xs text-faint">No UV layout for this model yet (rebuild it once to get one).</div>}
    </div>
  );
}

/** Downloads (all formats, LODs, collision, Unity packages) and the headless Unity import check. */
export function ExportSection({ name, d, onCheck }: { name: string; d: any; onCheck: (p: "urp" | "hdrp") => void }) {
  const f = d.files ?? {};
  const lods: any[] = d.retopo?.lods ?? [];
  const col = d.retopo?.collision;
  const checks = d.unity_checks ?? {};
  const running: string[] = d.unity_check_running ?? [];
  const a = (href: string, label: string, ok = true, title?: string) => (
    <a key={href} title={title} className={`btn justify-center text-xs ${ok ? "" : "pointer-events-none opacity-40"}`} href={href} download><Download size={12} /> {label}</a>
  );
  return (
    <div className="space-y-2.5">
      <div className="grid grid-cols-2 gap-2">
        {a(`/api/3d/${name}/unity/urp.unitypackage`, "Unity URP", !!f.unity_fbx, "Unity package: parts as LOD0, LOD1, LOD2, convex colliders, URP Lit material")}
        {a(`/api/3d/${name}/unity/hdrp.unitypackage`, "Unity HDRP", !!f.unity_fbx, "Unity package: parts as LOD0, LOD1, LOD2, convex colliders, HDRP Lit material")}
      </div>
      <div className="grid grid-cols-3 gap-2">
        {a(`/api/3d/${name}/file/model.fbx`, "FBX", !!f.fbx)}{a(`/api/3d/${name}/file/model.obj`, "OBJ", !!f.obj)}{a(`/api/3d/${name}/glb?download=true`, "GLB")}
        {a(`/api/3d/${name}/file/model.stl`, "STL", !!f.stl, "one welded mesh, no textures (3D printing)")}{a(`/api/3d/${name}/file/model.blend`, "Blender", !!f.blend, "the editable scene: root, parts, material")}
        {a(`/api/3d/${name}/file/collision/model_collision.fbx`, "Collision", !!f.collision, "convex pieces named UCX_ (Unity / Unreal)")}
      </div>
      {lods.length > 1 && (
        <div className="text-[11px] text-faint">
          LODs: {lods.map((l) => `LOD${l.level} ${fmt(l.triangles)} tris`).join(" · ")}
          <span className="ml-1">({lods.filter((l) => l.level > 0).map((l) => <a key={l.level} className="underline hover:text-ink" href={`/api/3d/${name}/file/${l.fbx}`} download>LOD{l.level} FBX</a>).reduce((acc: any[], x, i) => (i ? [...acc, " ", x] : [x]), [])})</span>
        </div>
      )}
      {col && <div className="text-[11px] text-faint">Collision: {col.pieces} convex piece{col.pieces > 1 ? "s" : ""} ({col.triangles?.join(", ")} triangles), hull volume {col.hull_volume_ratio}× the mesh.</div>}
      <div className="rounded-lg bg-surface p-2.5 text-xs">
        <div className="mb-1.5 flex items-center justify-between"><span className="text-mute">Check in Unity</span><span className="text-[10.5px] text-faint">headless, in a throwaway project</span></div>
        {(["urp", "hdrp"] as const).map((pl) => {
          const c = checks[pl], v = c?.verdict;
          return (
            <div key={pl} className="border-t border-line/60 py-1.5 first:border-0">
              <div className="flex items-center gap-2">
                <span className="w-11 font-medium uppercase">{pl}</span>
                {running.includes(pl) ? <span className="flex items-center gap-1 text-faint"><Loader2 size={12} className="animate-spin" /> importing in Unity…</span>
                  : v ? <span className={`flex items-center gap-1 ${v.verdict === "ok" ? "text-ok" : v.verdict === "skipped" ? "text-faint" : "text-bad"}`}>{v.verdict === "ok" ? <CheckCircle2 size={12} /> : <XCircle size={12} />}{v.verdict}</span>
                  : <span className="text-faint">not checked</span>}
                {c?.editor && <span className="text-[10.5px] text-faint">Unity {c.editor}</span>}
                <button className="btn ml-auto !px-2 !py-0.5 text-[11px]" disabled={running.includes(pl) || !f.unity_fbx} onClick={() => onCheck(pl)}>{v ? "Re-check" : "Check"}</button>
              </div>
              {v?.reasons?.map((r: string) => <div key={r} className="mt-0.5 text-[11px] text-bad">! {r}</div>)}
              {v?.warnings?.map((r: string) => <div key={r} className="mt-0.5 text-[11px] text-warn">Unity: {r}</div>)}
              {v?.notes?.map((r: string) => <div key={r} className="mt-0.5 text-[10.5px] text-faint">{r}</div>)}
            </div>
          );
        })}
        <div className="mt-1 text-[10.5px] leading-relaxed text-faint">Imports the package into a separate Unity project made from the editor and pipeline version of your own projects, then reads back hierarchy, LOD Group, colliders, material, texture settings and orientation. The first check per pipeline takes a few minutes.</div>
      </div>
    </div>
  );
}
