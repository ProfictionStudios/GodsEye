import { useCallback, useEffect, useRef, useState } from "react";
import QualityMode from "./QualityMode";
import { ArrowLeft, Axis3d, Box, FileArchive, FolderOpen, Grid3x3, Layers, Loader2, Plus, RotateCcw, ScanEye, Shield, Sparkles, Trash2, Undo2, Upload, Wand2, X, Grid2x2 } from "lucide-react";
import { api, watchJob, type Job, type Build3D, type FailedBuild3D } from "../api";
import { useApp } from "../store";
import ModelViewer, { type PartState, type Shading, type Tool, type ViewDir, type ViewerInfo, type WireMode } from "./ModelViewer";
import { changedParts, EditBar, EMPTY_EDITS, ExportSection, PartInspector, PartsList, serverEdits, ToolBar, UVView, type EditState } from "./ModelEditor";
import { BlenderSection, UnityProjectSection } from "./Handoff";
import { CopyPath, JobProgress } from "./Media";
import { Toggle } from "./ui";
import AllSides from "./AllSides";
import AssetPipeline from "./AssetPipeline";
import NewModel from "./NewModel";
import { pipeline, type PGalleryItem, type PReferencePic } from "../pipelineApi";

const fmt = (n?: number | null) => (n == null ? "—" : n.toLocaleString());
const BUDGETS = [["low", "Low", "about 2,000 quads, mobile / background props"], ["medium", "Medium", "about 6,000 quads, most game props"],
  ["high", "High", "about 15,000 quads, hero props"], ["ultra", "Ultra", "about 30,000 quads, close-ups"]] as const;
const SMOOTH = ["Off", "Light", "Medium", "Strong"];
const COLORS = [["auto", "Auto"], ["picture", "From the picture"], ["generator", "From the 3D generator"]] as const;
interface GameOpts { budget: string; tex: number; smooth: number; normal: boolean; colors: string; parts: string }
// budget "" and tex 0 = follow the quality mode (header). Until 22 Nov 2026 this page sent "medium" / 2K, which overrode ULTRA (30k / 4K).
const DEFAULT_OPTS: GameOpts = { budget: "", tex: 0, smooth: 2, normal: true, colors: "auto", parts: "auto" };
type QMode = { label: string; budget: string; tex: number };
const VIEWS: [ViewDir, string, string][] = [["front", "Front", "1"], ["back", "Back", "Ctrl+1"], ["left", "Left", "Ctrl+3"], ["right", "Right", "3"], ["top", "Top", "7"], ["bottom", "Bottom", "Ctrl+7"]];

function Section({ title, children, right }: { title: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <section className="border-b border-line px-4 py-3.5">
      <div className="mb-2.5 flex items-center justify-between"><div className="label">{title}</div>{right}</div>
      {children}
    </section>
  );
}
const Row = ({ k, v }: { k: string; v: React.ReactNode }) => (
  <div className="flex items-baseline justify-between gap-3 py-0.5 text-xs"><span className="text-faint">{k}</span><span className="text-right text-ink">{v}</span></div>
);

/** The game-mesh options, shared by "New model" and "Modify". */
function GameOptions({ o, set, qmode }: { o: GameOpts; set: (o: GameOpts) => void; qmode?: QMode | null }) {
  const budgets: ReadonlyArray<readonly [string, string, string]> = qmode !== undefined
    ? [["", "Mode", qmode ? `follows the quality mode: ${qmode.label} (${BUDGETS.find((b) => b[0] === qmode.budget)?.[2] ?? qmode.budget}, ${qmode.tex / 1024}K textures)` : "follows the quality mode"], ...BUDGETS]
    : BUDGETS;
  return (
    <div className="space-y-3 text-xs">
      <div>
        <div className="label mb-1.5">Polygon budget</div>
        <div className={`grid gap-1 ${budgets.length > 4 ? "grid-cols-5" : "grid-cols-4"}`}>
          {budgets.map(([k, l]) => (
            <button key={k || "mode"} onClick={() => set({ ...o, budget: k, ...(k === "" ? { tex: 0 } : {}) })} className={`rounded-lg border px-2 py-1.5 transition-colors ${o.budget === k ? "border-gold bg-gold/10 text-ink" : "border-line text-mute hover:text-ink"}`}>{l}</button>
          ))}
        </div>
        <div className="mt-1 text-[11px] text-faint">{budgets.find((b) => b[0] === o.budget)?.[2]}</div>
      </div>
      <div className="flex items-center justify-between gap-2"><span className="text-mute">Surface smoothing</span>
        <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={o.smooth} onChange={(e) => set({ ...o, smooth: +e.target.value })}>{SMOOTH.map((s, i) => <option key={s} value={i}>{s}</option>)}</select></div>
      <div className="flex items-center justify-between gap-2"><span className="text-mute">Texture size</span>
        <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={o.tex} onChange={(e) => set({ ...o, tex: +e.target.value })}>
          {qmode !== undefined && <option value={0}>Quality mode{qmode ? ` (${qmode.tex / 1024}K)` : ""}</option>}
          {[1024, 2048, 4096, 8192].map((t) => <option key={t} value={t}>{t / 1024}K{t === 8192 ? " (slow, large files)" : ""}</option>)}</select></div>
      <div className="flex items-center justify-between gap-2"><span className="text-mute">Colours</span>
        <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={o.colors} onChange={(e) => set({ ...o, colors: e.target.value })}>{COLORS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
      <label className="flex cursor-pointer items-center justify-between gap-2"><span className="text-mute">Normal map (keeps fine detail)</span><Toggle on={o.normal} onChange={(v) => set({ ...o, normal: v })} label="Normal map" /></label>
      <label className="flex cursor-pointer items-center justify-between gap-2"><span className="text-mute">Split into parts (by material, named by Demon)</span><Toggle on={o.parts !== "off"} onChange={(v) => set({ ...o, parts: v ? "auto" : "off" })} label="Split into parts" /></label>
      <p className="text-[11px] leading-relaxed text-faint">The 3D Engine rebuilds the AI mesh as clean, even quads, smooths away the voxel “scales”, unwraps new UVs and bakes the full PBR set onto them (colour, normal, roughness, metallic, ambient occlusion), splits it into parts (one per connected region of one material, each with its own pivot), and makes LOD1/LOD2, convex collision pieces and Unity URP/HDRP packages. Where the generator left metallic or roughness flat, the materials Demon finds in your picture fill them in. <b className="text-mute">Auto</b> colours project your picture (from its own camera angle, onto visible surfaces only) when the generator's colours do not match it.</p>
    </div>
  );
}

const SIDES = ["left", "back", "right"] as const;
type Pic = { id: string; url: string };

/** How the 3D model gets its shape: generated side and back views (multi-view) or the one picture only. */
function ViewOptions({ mode, setMode, extra, setExtra, mvReady, allowUploads }: {
  mode: string; setMode: (m: string) => void; extra: Record<string, Pic | undefined>; setExtra: (e: Record<string, Pic | undefined>) => void; mvReady: boolean; allowUploads: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const add = async (side: string, f?: File) => {
    if (!f || !f.type.startsWith("image/")) return;
    setBusy(side);
    try { const a = await api.upload(f); setExtra({ ...extra, [side]: { id: a.id, url: a.url } }); } finally { setBusy(null); }
  };
  return (
    <div className="mt-3 space-y-2">
      <div className="label">Shape from</div>
      <div className="grid grid-cols-2 gap-1 rounded-lg bg-surface p-0.5 text-[12px]">
        {([["single", "This picture only", "Best results in testing so far"], ["multi", "Front, sides and back (experimental)", "Draws the missing views first; scored lower than one picture in testing"]] as const).map(([k, l, hint]) => (
          <button key={k} disabled={k === "multi" && !mvReady} onClick={() => setMode(k)} title={k === "multi" && !mvReady ? "The Pixal3D multi-view model is not installed" : hint}
            className={`rounded-md px-2 py-1.5 transition-colors disabled:opacity-40 ${mode === k ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>{l}</button>
        ))}
      </div>
      {mode === "multi" && allowUploads && (
        <div>
          <div className="mb-1 text-[11px] text-warn">Experimental: in testing this scored lower than one picture. Real photos of the other sides work better than drawn ones.</div>
          <div className="mb-1 text-[11px] text-faint">Add pictures of the other sides (optional); the missing ones are drawn from your picture.</div>
          <div className="grid grid-cols-3 gap-2">
            {SIDES.map((s) => (
              <label key={s} className="relative flex aspect-square cursor-pointer items-center justify-center overflow-hidden rounded-lg border border-dashed border-line text-[11px] text-faint hover:border-gold-dim">
                {extra[s] ? <><img src={extra[s]!.url} className="h-full w-full object-contain" />
                  <button className="absolute right-1 top-1 rounded bg-black/70 p-0.5" onClick={(e) => { e.preventDefault(); setExtra({ ...extra, [s]: undefined }); }}><X size={11} /></button></>
                  : busy === s ? <Loader2 size={14} className="animate-spin text-gold" /> : <span className="text-center capitalize">{s}<br /><span className="normal-case">will be drawn</span></span>}
                <input type="file" accept="image/*" hidden onChange={(e) => { add(s, e.target.files?.[0]); e.target.value = ""; }} />
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** What the automatic checks found: the reference picture, the generated mesh, and how close the result is to the picture. */
function QualityChecks({ d, name }: { d: any; name: string }) {
  const g = d.geometry, s = d.similarity, probs: string[] = d.reference_problems ?? [];
  const views = d.views?.views ? Object.keys(d.views.views) : [];
  const uv = d.retopo?.uv_texture_checks, mats = d.retopo?.materials, proj = d.retopo?.reference_projection, pbr = d.retopo?.pbr;
  if (!g && !s && !views.length && !probs.length && !uv && !mats) return null;
  const pct = (x?: number) => (x == null ? "—" : `${(x * 100).toFixed(x < 0.01 && x > 0 ? 2 : 1)}%`);
  const tone = (n?: number | null) => (n == null ? "text-faint" : n >= 7 ? "text-ok" : n >= 4 ? "text-warn" : "text-bad");
  return (
    <Section title="Quality checks" right={d.mode ? <span className="text-[10.5px] text-faint">{d.mode}</span> : null}>
      {views.length > 0 && (
        <div className="mb-2.5">
          <div className="mb-1 text-[11px] text-faint">Views used{d.views.generated?.length ? ` (drawn by Davency: ${d.views.generated.join(", ")})` : ""}</div>
          <div className="grid grid-cols-4 gap-1">
            {["front", "left", "back", "right"].filter((v) => views.includes(v)).map((v) => (
              <a key={v} href={`/api/3d/${name}/file/views/${v}.png`} target="_blank" rel="noreferrer" title={v}>
                <img loading="lazy" src={`/api/3d/${name}/file/views/${v}.png`} className="aspect-square w-full rounded border border-line bg-black object-contain" />
                <div className="text-center text-[10px] capitalize text-faint">{v}</div>
              </a>
            ))}
          </div>
        </div>
      )}
      {s && !s.skipped && (
        <div className="mb-2 text-xs">
          <Row k="Shape vs picture" v={<span className={tone(s.shape)}>{s.shape ?? "—"}/10</span>} />
          <Row k="Colours vs picture" v={<span className={tone(s.colours)}>{s.colours ?? "—"}/10</span>} />
          {s.differences?.length > 0 && <ul className="mt-1 space-y-0.5 text-[11px] text-mute">{s.differences.map((x: string) => <li key={x}>• {x}</li>)}</ul>}
          <div className="mt-1 text-[10.5px] text-faint">Judged by {s.model} from a straight-on render.</div>
        </div>
      )}
      {g && (
        <div className="text-xs">
          <Row k="Geometry" v={<span className={g.verdict === "ok" ? "text-ok" : g.verdict === "warning" ? "text-warn" : "text-bad"}>{g.verdict}</span>} />
          <Row k="Pieces" v={`${g.kept_pieces}${g.pieces > g.kept_pieces ? ` (of ${g.pieces})` : ""}`} />
          <Row k="Holes (open edges)" v={g.open_edges ? `${fmt(g.open_edges)} (${(g.open_edge_ratio * 100).toFixed(1)}%)` : "none"} />
          {(g.removed?.floating_fragments > 0 || g.removed?.ground_slab || g.removed?.dust > 0) && (
            <Row k="Removed" v={[g.removed.ground_slab && "ground slab", g.removed.floating_fragments && `${g.removed.floating_fragments} floating pieces`, g.removed.dust && `${g.removed.dust} specks`].filter(Boolean).join(", ")} />
          )}
          {g.reasons?.map((r: string) => <div key={r} className="mt-1 text-[11px] text-warn">! {r}</div>)}
        </div>
      )}
      {probs.length > 0 && <div className="mt-2 text-[11px] text-warn">Picture: {probs.join("; ")}</div>}
      {mats?.regions?.length > 0 && (
        <div className="mt-3 text-xs">
          <div className="mb-1 text-[11px] text-faint">Materials from the picture{mats.from_reference?.length ? ` (used for ${mats.from_reference.join(" and ")})` : ""}</div>
          {mats.regions.map((r: any) => (
            <div key={r.name} className="flex items-center gap-2 py-0.5">
              <span className="h-3 w-3 shrink-0 rounded-sm border border-line" style={{ background: r.color }} />
              <span className="min-w-0 flex-1 truncate text-mute">{r.name}</span>
              <span className="text-faint">{r.metallic ? "metal" : "non-metal"} · rough {r.roughness}</span>
              <span className="w-10 text-right tabular-nums text-ink">{Math.round((r.share ?? 0) * 100)}%</span>
            </div>
          ))}
        </div>
      )}
      {mats?.note && <div className="mt-2 text-[11px] text-faint">{mats.note}</div>}
      {uv && uv.verdict !== "skipped" && (
        <div className="mt-3 text-xs">
          <Row k="Textures" v={<span className={uv.verdict === "ok" ? "text-ok" : "text-warn"}>{uv.verdict}</span>} />
          {pbr && <Row k="PBR maps" v={Object.entries(pbr).map(([k, v]) => `${k}${typeof v === "number" ? ` ${v}` : ""}`).join(", ")} />}
          <Row k="UV overlap" v={pct(uv.uv_overlap)} /><Row k="Stretched UVs" v={pct(uv.stretched_area)} /><Row k="Texture used" v={pct(uv.texture_used)} />
          {uv.unbaked_colour_area != null && <Row k="Unbaked colour" v={pct(uv.unbaked_colour_area)} />}
          {uv.invalid_normal_texels != null && <Row k="Invalid normal pixels" v={pct(uv.invalid_normal_texels)} />}
          {uv.reasons?.map((r: string) => <div key={r} className="mt-1 text-[11px] text-warn">! {r}</div>)}
        </div>
      )}
      {proj && (
        <div className="mt-2 text-[11px] text-faint">{proj.view ? `Picture projected from ${proj.view} (outline match ${Math.round(proj.silhouette_match * 100)}%) onto ${Math.round(proj.covered * 100)}% of the surface.` : `Picture not projected: ${proj.skipped}`}</div>
      )}
    </Section>
  );
}

function ModelCard({ m, onOpen, onDelete }: { m: any; onOpen: () => void; onDelete: () => void }) {
  const [hover, setHover] = useState(false);
  const v = Math.round(m.updated ?? m.created);
  return (
    <div className="card lift group overflow-hidden" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      <button className="relative block aspect-square w-full bg-viewport" onClick={onOpen} title="Open this model">
        <img loading="lazy" src={`/api/3d/${m.name}/preview?style=${hover && m.game ? "wire" : "textured"}&v=${v}`} className="h-full w-full object-cover" alt={m.name} />
        <span className={`absolute left-2 top-2 rounded-md bg-black/60 px-1.5 py-0.5 text-[10.5px] ${m.game ? "text-ok" : "text-warn"}`}>{m.game ? "Game-ready" : (m as any).game_status === "needs_improvement" ? "Needs improvement" : (m as any).game_status === "not_checked" ? "Not checked" : "High poly"}</span>
        {m.game && <span className="absolute bottom-2 left-2 rounded-md bg-black/60 px-1.5 py-0.5 text-[10.5px] text-white opacity-0 transition-opacity group-hover:opacity-100">wireframe</span>}
      </button>
      <div className="flex items-start justify-between gap-2 p-3">
        <div className="min-w-0">
          <div className="truncate text-[13.5px] text-ink">{m.name.replace(/_/g, " ")}</div>
          <div className="text-[11.5px] text-faint">{m.game ? `${fmt(m.quads)} quads · ${Math.round((m.quad_ratio ?? 0) * 100)}% quads` : `${fmt(m.triangles)} triangles`}</div>
        </div>
        <div className="flex shrink-0 gap-1">
          <button className="btn !px-2 !py-1 text-xs" onClick={onOpen}>View</button>
          <button className="btn !px-2 !py-1 text-xs hover:!border-bad hover:!text-bad" title="Delete this model" onClick={onDelete}><Trash2 size={13} /></button>
        </div>
      </div>
    </div>
  );
}

// one tile of the main 3D screen (a pipeline project or a library model). Top level, so re-renders of the page never remount the tiles.
function GalleryTile({ name, thumb, badge, sub, open }: { name: string; thumb: string | null; badge: string; sub: string; open: () => void }) {
  return (
    <button className="card lift group overflow-hidden text-left" onClick={open} title={`Open ${name}`}>
      <div className="relative aspect-square w-full bg-viewport">
        {thumb ? <img loading="lazy" src={thumb} className="h-full w-full object-cover" alt={name} /> : <Box size={34} strokeWidth={1.2} className="absolute inset-0 m-auto text-line" />}
        <span className={`absolute left-2 top-2 rounded px-1.5 py-0.5 text-[10.5px] ${badge === "Project" ? "bg-gold/20 text-gold" : "bg-black/60 text-mute"}`}>{badge}</span>
      </div>
      <div className="p-2.5"><div className="truncate text-[13px]">{name}</div><div className="truncate text-[11px] text-faint">{sub}</div></div>
    </button>
  );
}

const ago = (s: number) => (s < 60 ? `${Math.max(0, Math.round(s))}s` : s < 3600 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`);

/** Builds that are not models yet: queued or running ones (their real stage, phase, progress and last report) and failed ones (the
 *  error, Retry / Recover). A model appears in the grid only after it passed its final check and was moved into the library. */
function BuildsStrip({ onFinished }: { onFinished: () => void }) {
  const { setPage } = useApp();
  const [b, setB] = useState<{ active: Build3D[]; failed: FailedBuild3D[] } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [showFailed, setShowFailed] = useState(false);
  const prev = useRef<string[]>([]);
  useEffect(() => {
    let stop = false;
    const tick = () => api.builds3d().then((d) => {
      if (stop) return;
      const ids = d.active.map((a) => a.job);
      if (prev.current.some((id) => !ids.includes(id))) onFinished();   // a build ended: its model (if it passed) is now in the grid
      prev.current = ids;
      setB(d);
    }).catch(() => {});
    tick();
    const t = window.setInterval(tick, 3000);
    return () => { stop = true; window.clearInterval(t); };
  }, [onFinished]);
  if (!b || (!b.active.length && !b.failed.length)) return null;
  const now = Date.now() / 1000;
  const act = async (id: string, f: () => Promise<any>) => { setBusy(id); setMsg(null); try { await f(); } catch (e: any) { setMsg(e.message); } finally { setBusy(null); } };
  return (
    <div className="mb-5 space-y-2">
      {msg && <div className="card border-bad p-2 text-xs text-bad">{msg}</div>}
      {b.active.map((a) => (
        <div key={a.job} className="card flex flex-wrap items-center gap-x-3 gap-y-1 p-3 text-xs">
          <Loader2 size={14} className="animate-spin text-gold" />
          <span className="font-medium">{a.rebuild_of ? `Rebuilding ${a.rebuild_of}` : a.recover_of ? `Recovering ${a.name}` : a.name || a.kind}</span>
          <span className="rounded bg-gold/15 px-1.5 py-0.5 text-[10px] font-medium text-gold">{a.status === "queued" ? "Queued" : a.phase}</span>
          {a.status === "running" && a.stages?.length ? <span className="text-mute">stage {(a.stage_index ?? 0) + 1}/{a.stages.length}: {a.stage}</span> : null}
          {a.status === "running" && <span className="tabular-nums text-faint">{Math.round((a.progress ?? 0) * 100)}%</span>}
          <span className="text-faint">{a.status === "running" ? `running ${ago(now - (a.started ?? a.created ?? now))}` : `waiting ${ago(now - (a.created ?? now))}`}</span>
          {a.status === "running" && a.heartbeat && <span className={now - a.heartbeat > 120 ? "text-warn" : "text-faint"}>last update {ago(now - a.heartbeat)} ago</span>}
          <span className="max-w-[40ch] truncate text-faint" title={a.message}>{a.message}</span>
          <span className="font-mono text-[10px] text-faint">task {a.job}</span>
          <span className="ml-auto flex gap-1.5">
            <button className="btn !py-0.5 text-[11px]" onClick={() => setPage("tasks")}>Log</button>
            <button className="btn !py-0.5 text-[11px] hover:!border-bad hover:!text-bad" disabled={busy === a.job} onClick={() => act(a.job, () => api.cancelJob(a.job))}><X size={12} /> Cancel</button>
          </span>
          <div className="basis-full text-[10.5px] text-faint">Not in the library yet: it is built in a staging folder and appears below only after it passes its final check.</div>
        </div>
      ))}
      {b.failed.length > 0 && (
        <div className="card p-2 text-xs">
          <button className="flex items-center gap-1 text-bad" onClick={() => setShowFailed(!showFailed)}><X size={12} /> {b.failed.length} failed build{b.failed.length > 1 ? "s" : ""} (last 3 days, not in the library) {showFailed ? "▾" : "▸"}</button>
          {showFailed && b.failed.map((f, i) => (
            <div key={f.job ?? f.name + i} className="mt-2 border-t border-line pt-2">
              <div className="flex flex-wrap items-center gap-2"><span className="font-medium">{f.name}</span>{f.job && <span className="font-mono text-[10px] text-faint">task {f.job}</span>}
                <span className="ml-auto flex gap-1.5">
                  {f.job && <button className="btn !py-0.5 text-[11px]" disabled={busy === f.job} onClick={() => act(f.job!, () => api.retryJob(f.job!))}><RotateCcw size={12} /> Retry</button>}
                  {f.job && f.can_recover && <button className="btn !py-0.5 text-[11px]" title="Rebuild from the mesh Davency already generated" disabled={busy === f.job} onClick={() => act(f.job!, () => api.recoverJob(f.job!))}><RotateCcw size={12} /> Recover</button>}
                </span></div>
              <div className="mt-1 text-[11px] text-bad">{f.error}</div>
              {f.kept_in && <div className="mt-1 text-[10.5px] text-faint">files kept for inspection: {f.kept_in}</div>}
            </div>))}
        </div>
      )}
    </div>
  );
}

export default function ThreeDGenerator() {
  const { openModel3d, status, setPage } = useApp();
  const [view, setView] = useState<"library" | "new" | "newmodel" | "model" | "allsides" | "pipeline">("library");
  const [lib, setLib] = useState<any[]>([]);
  const [gal, setGal] = useState<{ projects: PGalleryItem[]; references: PReferencePic[] }>({ projects: [], references: [] });
  const [q, setQ] = useState("");
  const [shelf, setShelf] = useState<"recent" | "projects" | "library" | "references">("recent");
  const refreshGal = useCallback(() => { pipeline.gallery().then(setGal).catch(() => {}); }, []);
  const openProject = (pid: string) => { try { localStorage.setItem("pipeline.open", pid); } catch { /* private window */ } setView("pipeline"); };
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<any>(null);
  const [file, setFile] = useState<{ id: string; url: string; name: string } | null>(null);
  const [prompt, setPrompt] = useState("");
  const [name, setName] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [rjob, setRjob] = useState<Job | null>(null);
  const [gpu, setGpu] = useState<any>(null);
  const [caps, setCaps] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [upl, setUpl] = useState(false);
  const [info, setInfo] = useState<ViewerInfo | null>(null);
  const [wire, setWire] = useState<WireMode>("off");
  const [shading, setShading] = useState<Shading>("pbr");
  const [grid, setGrid] = useState(true);
  const [spin, setSpin] = useState(false);
  const [reset, setReset] = useState(0);
  const [tab, setTab] = useState<"model" | "uv" | "reference">("model");
  const [src, setSrc] = useState<"image" | "prompt">("image");
  const [instr, setInstr] = useState("");
  const [cands, setCands] = useState(1);
  const [newOpts, setNewOpts] = useState<GameOpts>(DEFAULT_OPTS);
  const [qmode, setQmode] = useState<QMode | null>(null);   // the header's quality mode, shown as the default budget
  useEffect(() => {
    const load = () => fetch("/api/quality-modes").then((r) => r.json()).then((m) => setQmode(m.modes?.[m.current] ?? null)).catch(() => {});
    load();
    const t = setInterval(load, 5000);   // the header switch can change it at any time
    return () => clearInterval(t);
  }, []);
  const [handoff, setHandoff] = useState({ unity: false, blender: false });   // after the model: Unity package + check, open in Blender
  const [modOpts, setModOpts] = useState<GameOpts>(DEFAULT_OPTS);
  const [mvReady, setMvReady] = useState(false);
  const [viewMode, setViewMode] = useState("single");
  const [extra, setExtra] = useState<Record<string, Pic | undefined>>({});
  // editor: selection, visibility, edit stack (undo/redo before "Apply to files"), tools, views
  const [selPart, setSelPart] = useState<string | null>(null);
  const [hidden, setHidden] = useState<string[]>([]);
  const [explode, setExplode] = useState(0);
  const [edits, setEdits] = useState<EditState>(EMPTY_EDITS);
  const [past, setPast] = useState<EditState[]>([]);
  const [future, setFuture] = useState<EditState[]>([]);
  const [orig, setOrig] = useState<Record<string, PartState>>({});
  const [tool, setTool] = useState<Tool>("none");
  const [ortho, setOrtho] = useState(false);
  const [viewReq, setViewReq] = useState<{ dir: ViewDir; n: number }>({ dir: "persp", n: 0 });
  const [lod, setLod] = useState(0);
  const [showCol, setShowCol] = useState(false);
  const [pivotReq, setPivotReq] = useState<{ name: string; where: "center" | "bottom"; n: number } | null>(null);
  const [heightM, setHeightM] = useState("");
  const [rootPivot, setRootPivot] = useState("");
  const [ejob, setEjob] = useState<Job | null>(null);
  const fi = useRef<HTMLInputElement>(null);
  const running = job?.status === "queued" || job?.status === "running";
  const rebuilding = rjob?.status === "queued" || rjob?.status === "running";
  const editing = ejob?.status === "queued" || ejob?.status === "running";

  const refreshLib = useCallback(async () => { try { setLib(await api.models3d()); } catch { /* ignore */ } }, []);
  const loadDetail = useCallback((n: string, keepView = false) => {
    setInfo(null);
    if (!keepView) { setTab("model"); setHidden([]); setLod(0); setShowCol(false); setExplode(0); }
    setSelPart(null); setEdits(EMPTY_EDITS); setPast([]); setFuture([]); setOrig({}); setTool("none"); setHeightM(""); setRootPivot("");
    api.model3d(n).then((d) => { setDetail(d); setModOpts({ ...DEFAULT_OPTS, ...(d.options ?? {}) }); }).catch((e) => { setDetail(null); setErr(e.message); });
  }, []);
  const commit = (next: EditState) => { setPast((p) => [...p, edits].slice(-100)); setEdits(next); setFuture([]); };
  const undo = () => { if (!past.length) return; setFuture((f) => [edits, ...f]); setEdits(past[past.length - 1]); setPast((p) => p.slice(0, -1)); };
  const redo = () => { if (!future.length) return; setPast((p) => [...p, edits]); setEdits(future[0]); setFuture((f) => f.slice(1)); };
  const onPartEdit = (name: string, st: PartState) => commit({ ...edits, states: { ...edits.states, [name]: st } });
  const pending = changedParts(edits, orig).length + Object.entries(edits.rename).filter(([k, v]) => v.trim() && v.trim() !== k).length + (heightM ? 1 : 0) + (rootPivot ? 1 : 0);
  const runEdit = async (start: () => Promise<Job>) => {
    if (!sel) return;
    setErr(null);
    try {
      const j = await start();
      setEjob(j);
      await watchJob(j.id, (e) => { setEjob(e.job); if (e.job.status === "done") { loadDetail(sel, true); refreshLib(); } if (e.job.status === "error") setErr(e.job.error ?? "edit failed"); });
    } catch (e: any) { setErr(e.message); }
  };
  const applyEdits = () => {
    const body = serverEdits(edits, orig, { height_m: heightM ? +heightM : null, root_pivot: rootPivot || null });
    if (Object.keys(body).length) runEdit(() => api.edit3d(sel!, body));
  };
  const unityCheck = async (pl: "urp" | "hdrp") => {
    if (!sel) return;
    try { await api.unityCheck3d(sel, pl); setDetail((d: any) => ({ ...d, unity_check_running: [...(d?.unity_check_running ?? []), pl] })); } catch (e: any) { setErr(e.message); }
  };
  // while a Unity check runs in the background, refresh the model's report until it has the result
  useEffect(() => {
    if (!sel || !detail?.unity_check_running?.length) return;
    const t = setInterval(() => api.model3d(sel).then((d) => setDetail((cur: any) => ({ ...cur, unity_checks: d.unity_checks, unity_check_running: d.unity_check_running }))).catch(() => {}), 8000);
    return () => clearInterval(t);
  }, [sel, detail?.unity_check_running?.length]);
  // keyboard: Q W E R P tools, Ctrl+Z / Ctrl+Y, H hide, Esc deselect, 1 3 7 views (Ctrl = opposite side), 5 ortho / perspective
  useEffect(() => {
    if (view !== "model") return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "z" && !e.shiftKey) { e.preventDefault(); undo(); return; }
      if ((e.ctrlKey || e.metaKey) && (k === "y" || (k === "z" && e.shiftKey))) { e.preventDefault(); redo(); return; }
      if (e.altKey || e.metaKey) return;
      const vk: Record<string, [ViewDir, ViewDir]> = { "1": ["front", "back"], "3": ["right", "left"], "7": ["top", "bottom"] };
      if (vk[k]) { setViewReq((v) => ({ dir: vk[k][e.ctrlKey ? 1 : 0], n: v.n + 1 })); e.preventDefault(); return; }
      if (e.ctrlKey) return;
      if (k === "5") setOrtho((o) => !o);
      else if (k === "0") setViewReq((v) => ({ dir: "persp", n: v.n + 1 }));
      else if (lod === 0 && ({ q: 1, w: 1, e: 1, r: 1, p: 1 } as any)[k]) setTool(({ q: "none", w: "move", e: "rotate", r: "scale", p: "pivot" } as any)[k]);
      else if (k === "h" && selPart) setHidden((h) => (h.includes(selPart) ? h.filter((x) => x !== selPart) : [...h, selPart]));
      else if (k === "escape") { setSelPart(null); setTool("none"); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  useEffect(() => { if (view === "library") refreshGal(); }, [view, refreshGal]);
  useEffect(() => {
    refreshLib();
    api.capabilities().then((c) => { setCaps(c["3d"]); setMvReady(!!c["3d_mv"]?.available); }).catch(() => {});
  }, [refreshLib]);
  useEffect(() => { if (openModel3d) { setSel(openModel3d); setView("model"); } }, [openModel3d]);
  useEffect(() => { if (sel && view === "model") loadDetail(sel); }, [sel, view, loadDetail]);

  const openModel = (n: string) => { setSel(n); setView("model"); setErr(null); };
  const del = async (n: string) => {
    let used = "";
    try {
      const u = await api.modelUsage(n);
      if (u.busy.length) { alert(`"${n}" is being worked on by task ${u.busy[0].id} (${u.busy[0].status}). Cancel it or wait before deleting.`); return; }
      if (u.used_by.length) used = "\n\nIt is used by:\n" + u.used_by.map((x) => `• ${x.kind} "${x.project_name}" (${x.as})`).join("\n") + "\nThose will show it as deleted.";
    } catch { /* usage unknown: ask anyway */ }
    if (!confirm(`Delete 3D model "${n}"? Its files (game mesh, high poly, textures, source) are removed from disk and from your chats. This cannot be undone.${used}`)) return;
    try { await api.deleteModel3d(n); if (sel === n) { setSel(null); setView("library"); } await refreshLib(); window.dispatchEvent(new Event("ge-storage")); }
    catch (e: any) { alert("Could not delete: " + e.message); }
  };

  const upload = async (f?: File) => {
    if (!f) return;
    if (!f.type.startsWith("image/")) { setErr("Please choose an image file (PNG, JPG or WebP)."); return; }
    setUpl(true); setErr(null);
    try { const a = await api.upload(f); setFile({ id: a.id, url: a.url, name: a.name }); } catch (e: any) { setErr(e.message); } finally { setUpl(false); }
  };

  const generate = async (rawOnly = false) => {
    if (src === "image" && !file) return;
    if (src === "prompt" && instr.trim().length < 3) return;
    setErr(null);
    try {
      // rawOnly ("Generate only"): the 3D generator's mesh as it comes out; no analysis, smoothing, quad rebuild, bake or hand-off
      const game = rawOnly ? { retopo: false, raw_only: true, smooth: 0, views: viewMode }
        : { retopo: true, budget: newOpts.budget, tex: newOpts.tex, normal: newOpts.normal, colors: newOpts.colors, smooth: newOpts.smooth, views: viewMode, parts: newOpts.parts,
          deliver: { ...(handoff.unity ? { unity: "auto" } : {}), ...(handoff.blender ? { blender: true } : {}) } };
      const view_assets = Object.fromEntries(Object.entries(extra).filter(([, v]) => v).map(([k, v]) => [k, v!.id]));
      const j = src === "prompt"
        ? await api.prompt3dJob({ prompt: instr, candidates: cands, name: name || undefined, ...game })
        : await api.model3dJob({ asset_id: file!.id, prompt, name: name || undefined, ...game, view_assets });
      setJob(j);
      await watchJob(j.id, (e) => { setJob(e.job); setGpu(e.gpu); if (e.job.status === "done") { const n = e.job.result?.model?.name; refreshLib().then(() => n && openModel(n)); } });
    } catch (e: any) { setErr(e.message); }
  };

  const rebuild = async () => {
    if (!sel) return;
    setErr(null);
    try {
      const j = await api.rebuild3d(sel, modOpts);
      setRjob(j);
      await watchJob(j.id, (e) => { setRjob(e.job); setGpu(e.gpu); if (e.job.status === "done") { loadDetail(sel); refreshLib(); } });
    } catch (e: any) { setErr(e.message); }
  };

  const missing3d: any[] = caps?.missing ?? [];
  const rep = detail?.report, ver = detail?.verify, topo = detail?.topology;
  const analysis = job?.result?.analysis ?? detail?.analysis;
  const glb = sel && detail ? `/api/3d/${sel}/glb?v=${detail.glb_bytes}-${detail.verify?.vertices}` : null;
  const edges = sel && detail?.files?.edges && lod === 0 ? `/api/3d/${sel}/file/edges.bin?v=${detail.glb_bytes}` : null;
  const refUrl = sel && detail?.reference_file ? `/api/3d/${sel}/file/${detail.reference_file}` : null;
  const lodList: any[] = detail?.retopo?.lods ?? [];
  const lodUrl = lod > 0 && sel ? `/api/3d/${sel}/file/${lodList.find((l) => l.level === lod)?.file}?v=${detail?.glb_bytes}` : glb;
  const partEdges = lod === 0 && detail?.retopo?.parts?.length ? Object.fromEntries(detail.retopo.parts.map((p: any) => [p.name, p.edges])) : null;
  const colUrl = showCol && sel && detail?.files?.collision ? `/api/3d/${sel}/file/collision/model_collision.glb?v=${detail.glb_bytes}` : null;
  const sizeEst = detail?.retopo?.size_estimate?.height_m;
  const canEdit = lod === 0 && !!detail?.files?.blend;

  // ------------------------------------------------------------ library: a grid of your models
  if (view === "library") {
    // Redesign Batch 2: one obvious way in (New model), then everything made so far, searchable. Projects are the pipeline's assets (every
    // version kept: the model history); Library holds finished game meshes; References are the pictures models were made from.
    const match = (s: string) => !q.trim() || s.toLowerCase().includes(q.trim().toLowerCase());
    const projs = gal.projects.filter((p) => match(p.name));
    const libs = lib.filter((m) => match(String(m.name).replace(/_/g, " ")));
    const refs = gal.references.filter((r) => match(r.project));
    const recent = [
      ...projs.map((p) => ({ key: "p" + p.id, name: p.name, time: p.updated, thumb: p.thumb, badge: "Project", sub: p.status, open: () => openProject(p.id) })),
      ...libs.map((m) => ({ key: "m" + m.name, name: String(m.name).replace(/_/g, " "), time: m.updated ?? m.created ?? 0,
        thumb: `/api/3d/${m.name}/preview?style=textured&v=${Math.round(m.updated ?? m.created)}`, badge: "Library", sub: m.game ? "game mesh" : "high poly",
        open: () => openModel(m.name) })),
    ].sort((a, b) => b.time - a.time).slice(0, 48);
    const shelves: [typeof shelf, string, number][] = [["recent", "Recent", recent.length], ["projects", "Projects", projs.length],
      ["library", "Library", libs.length], ["references", "References", refs.length]];
    const Tile = GalleryTile;
    const grid = { gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))" };
    const empty = lib.length === 0 && gal.projects.length === 0;
    return (
      <div className="page-in flex h-full min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-5">
          <div className="flex items-center gap-2 text-[14px]"><Box size={16} className="text-gold" /><span className="font-medium">3D models</span></div>
          <input className="field !w-64 !py-1 text-[12.5px]" placeholder="Search models, projects, references" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="ml-auto flex gap-2">
            <button className="btn-ghost btn !py-1.5 text-xs" onClick={() => setView("allsides")} title="One picture -> six consistent views you fix one by one -> a model"><Layers size={14} /> All Sides</button>
            <button className="btn-ghost btn !py-1.5 text-xs" onClick={() => setView("new")} title="The older one-step flow: generate, rebuild as a game mesh and bake textures in one go"><Wand2 size={14} /> One-step game mesh</button>
            <button className="btn btn-gold !px-4 !py-1.5 text-[13px] font-medium" onClick={() => setView("newmodel")}><Plus size={15} /> New model</button>
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          {running && job && <div className="mx-auto mb-5 max-w-xl cursor-pointer" onClick={() => setView("new")}><JobProgress job={job} gpu={gpu} onCancel={() => api.cancelJob(job.id)} /></div>}
          <BuildsStrip onFinished={refreshLib} />
          {empty ? (
            <div className="fadeup mx-auto mt-16 max-w-md text-center">
              <Box size={44} strokeWidth={1.2} className="mx-auto mb-4 text-line" />
              <h2 className="text-[20px] font-semibold tracking-tight">No 3D models yet</h2>
              <p className="mt-2 text-[14px] text-mute">Start from a picture, several views or a description. You get an untextured model to review first; textures, topology and export come after.</p>
              <button className="btn btn-gold mx-auto mt-5" onClick={() => setView("newmodel")}><Plus size={15} /> New model</button>
            </div>
          ) : (
            <>
              <div className="mb-4 flex gap-1">
                {shelves.map(([k, l, n]) => <button key={k} onClick={() => setShelf(k)}
                  className={`rounded-md px-3 py-1 text-[12.5px] ${shelf === k ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>{l} <span className="text-faint">{n}</span></button>)}
                {shelf === "projects" && <button className="btn-ghost btn ml-auto !py-1 text-xs" onClick={() => setView("pipeline")} title="Every project with its stages and versions"><Layers size={13} /> Open the Asset Pipeline</button>}
              </div>
              {shelf === "recent" && <div className="stagger grid gap-4" style={grid}>{recent.map(({ key, ...it }) => <Tile key={key} {...it} />)}</div>}
              {shelf === "projects" && <div className="stagger grid gap-4" style={grid}>{projs.map((p) => <Tile key={p.id} name={p.name} thumb={p.thumb} badge="Project"
                sub={`${p.status}${p.generator ? ` · ${p.generator}` : ""}`} open={() => openProject(p.id)} />)}</div>}
              {shelf === "library" && <div className="stagger grid gap-4" style={grid}>{libs.map((m) => <ModelCard key={m.name} m={m} onOpen={() => openModel(m.name)} onDelete={() => del(m.name)} />)}</div>}
              {shelf === "references" && <div className="stagger grid gap-4" style={grid}>{refs.map((r) => (
                <button key={r.version_id + r.view} className="card lift overflow-hidden text-left" onClick={() => openProject(r.project_id)} title={`Open ${r.project}`}>
                  <img loading="lazy" src={r.url} className="aspect-square w-full bg-viewport object-contain" alt={r.project} />
                  <div className="p-2.5"><div className="truncate text-[13px]">{r.project}</div><div className="text-[11px] capitalize text-faint">{r.view}</div></div>
                </button>))}</div>}
              {((shelf === "recent" && !recent.length) || (shelf === "projects" && !projs.length) || (shelf === "library" && !libs.length) || (shelf === "references" && !refs.length))
                && <div className="mt-10 text-center text-[13px] text-faint">{q ? "Nothing matches the search." : "Nothing here yet."}</div>}
            </>
          )}
        </div>
      </div>
    );
  }
  if (view === "newmodel") {
    return <NewModel onBack={() => setView("library")} onStarted={(pid) => openProject(pid)} />;
  }

  // ------------------------------------------------------------ new model
  if (view === "pipeline") {
    return <AssetPipeline onBack={() => { setView("library"); refreshLib(); }} />;
  }
  if (view === "allsides") {
    return <AllSides onBack={() => setView("library")} onOpenModel={(n) => { refreshLib(); openModel(n); }}
      onOpenParts={(id) => { try { localStorage.setItem("refstudio.open", id); } catch { /* private window */ } window.dispatchEvent(new CustomEvent("ge-open-refstudio", { detail: id })); setPage("refstudio"); }} />;
  }
  if (view === "new") {
    return (
      <div className="page-in flex h-full min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]">
          <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={() => setView("library")}><ArrowLeft size={14} /> All models</button>
          <span className="font-medium">New 3D model</span>
          <button className="btn !px-2.5 !py-1 text-xs !border-gold/50 !text-gold" onClick={() => setView("allsides")} title="One picture -> six consistent views you can fix one by one -> a 3D model from the approved views"><Layers size={13} /> ALL SIDES</button>
          <QualityMode className="ml-auto" />
          <span className="text-[11px] text-faint">Davency {status?.comfyui.state} · 3D Engine {status?.blender.state}</span>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          <div className="mx-auto grid max-w-4xl gap-5 md:grid-cols-2">
            <div className="card fadeup p-5">
              <div className="mb-3 flex rounded-lg bg-surface p-0.5">
                {([["image", "From a picture"], ["prompt", "From a description"]] as const).map(([k, l]) => (
                  <button key={k} onClick={() => setSrc(k)} className={`flex-1 rounded-md px-2 py-1.5 text-[12.5px] transition-colors ${src === k ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>{l}</button>
                ))}
              </div>
              {src === "image" ? (
                <div onClick={() => fi.current?.click()} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
                  onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]); }}
                  className={`relative flex aspect-square cursor-pointer items-center justify-center overflow-hidden rounded-xl border border-dashed text-center transition-colors ${drag ? "border-gold bg-gold/5" : "border-line hover:border-gold-dim"}`}>
                  {file ? (
                    <>
                      <img src={file.url} className="h-full w-full object-contain" />
                      <button className="absolute right-2 top-2 rounded-lg bg-black/70 p-1.5 hover:bg-black" onClick={(e) => { e.stopPropagation(); setFile(null); }}><X size={14} /></button>
                    </>
                  ) : (
                    <div className="px-6 text-xs text-faint">{upl ? <Loader2 className="mx-auto animate-spin text-gold" /> : <><Upload className="mx-auto mb-2 text-mute" size={22} />Drop a picture of one object<br />or click to browse</>}</div>
                  )}
                  <input ref={fi} type="file" accept="image/*" hidden onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
                </div>
              ) : (
                <>
                  <textarea className="field min-h-40 resize-none" value={instr} onChange={(e) => setInstr(e.target.value)} placeholder="e.g. a stylised red health potion in a round glass flask with a cork" />
                  <div className="mt-2 flex items-center justify-between gap-2 text-xs text-faint">
                    <span>Pictures to try</span>
                    <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={cands} onChange={(e) => setCands(+e.target.value)}>
                      <option value={1}>1 (fastest)</option><option value={2}>2, Demon picks best</option><option value={3}>3, Demon picks best</option></select>
                  </div>
                  {job?.result?.reference && <img src={job.result.reference.url} className="mt-3 w-full rounded-lg border border-line" />}
                </>
              )}
              <ViewOptions mode={viewMode} setMode={setViewMode} extra={extra} setExtra={setExtra} mvReady={mvReady} allowUploads={src === "image"} />
              {src === "image" && <textarea className="field mt-3 min-h-16 resize-none" placeholder="Optional hint, e.g. leather boxing glove with visible stitching" value={prompt} onChange={(e) => setPrompt(e.target.value)} />}
              <input className="field mt-2" placeholder="Name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="card fadeup p-5" style={{ animationDelay: ".05s" }}>
              <div className="mb-3 text-[15px] font-medium">Game mesh</div>
              <GameOptions o={newOpts} set={setNewOpts} qmode={qmode} />
              <div className="mt-3 space-y-2 border-t border-line pt-3 text-xs">
                <div className="label">When it is done</div>
                <label className="flex cursor-pointer items-center justify-between gap-2"><span className="text-mute">Unity package + import check (pipeline of your latest Unity project)</span><Toggle on={handoff.unity} onChange={(v) => setHandoff({ ...handoff, unity: v })} label="Unity package" /></label>
                <label className="flex cursor-pointer items-center justify-between gap-2"><span className="text-mute">Open in Blender (checked through MCP)</span><Toggle on={handoff.blender} onChange={(v) => setHandoff({ ...handoff, blender: v })} label="Open in Blender" /></label>
              </div>
              <div className="mt-4 space-y-2">
                {missing3d.length > 0 && <div className="rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">Missing models: {missing3d.map((m: any) => m.file).join(", ")}</div>}
                <button className="btn btn-gold w-full justify-center !py-2.5 text-sm" disabled={(src === "image" ? !file : instr.trim().length < 3) || running || missing3d.length > 0} onClick={() => generate(false)}>
                  {running ? <><Loader2 size={15} className="animate-spin" /> Generating…</> : <><Sparkles size={15} /> Generate 3D model</>}
                </button>
                <div className="text-center text-[11px] text-faint">{viewMode === "multi" ? `About ${8 + (3 - SIDES.filter((s) => extra[s]).length)} to 12 minutes on the RTX 3090 (each missing view takes about a minute to draw).` : "About 6 to 8 minutes on the RTX 3090."}</div>
                <button className="btn w-full justify-center !py-2 text-[13px]" disabled={(src === "image" ? !file : instr.trim().length < 3) || running || missing3d.length > 0} onClick={() => generate(true)}
                  title="The 3D generator's model exactly as it comes out: no analysis, smoothing, quad rebuild or texture bake">
                  <Box size={14} /> Generate only (no processing)</button>
                <div className="text-center text-[11px] text-faint">The generator's own high-poly mesh and textures, unchanged{viewMode === "multi" ? " (the multi-view model may give a shape without colours: colours come from the views during processing)" : ""}. Faster; you can still rebuild it as a game mesh later.</div>
                {err && <div className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
              </div>
            </div>
          </div>
          {job && <div className="mx-auto mt-5 max-w-4xl"><JobProgress job={job} gpu={gpu} onCancel={running ? () => api.cancelJob(job.id) : undefined} /></div>}
        </div>
      </div>
    );
  }

  // ------------------------------------------------------------ one model: viewer + modify
  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]">
        <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={() => { setView("library"); refreshLib(); }}><ArrowLeft size={14} /> All models</button>
        <span className="truncate font-medium">{sel?.replace(/_/g, " ")}</span>
        {detail && (() => { const g = detail.game_ready || {}; const ok = g.status === "game_ready";
          return <span className={`rounded-md px-1.5 py-0.5 text-[11px] ${ok ? "bg-ok/15 text-ok" : "bg-warn/15 text-warn"}`}
            title={ok ? "Passed: " + Object.keys(g.checks || {}).join(", ") : (g.failed || []).concat((g.not_checked || []).map((x: string) => `not checked: ${x}`)).join(" · ")}>
            {ok ? "GAME READY" : g.status === "needs_improvement" ? `NEEDS IMPROVEMENT (${(g.failed || []).length})` : g.status === "not_checked" ? "Game mesh · not fully checked" : "High poly"}</span>; })()}
        <button className="btn btn-gold ml-auto !py-1.5 text-xs" onClick={() => setView("new")}><Plus size={14} /> New model</button>
      </header>
      {detail?.build_state?.busy && (
        <div className="flex items-center gap-2 border-b border-line bg-gold/10 px-5 py-1.5 text-[11.5px] text-gold">
          <Loader2 size={12} className="animate-spin" /> {detail.build_state.busy.kind === "retopo3d" ? "Rebuild" : "Edit"} running (task {detail.build_state.busy.job}, {detail.build_state.busy.status === "queued" ? "queued" : detail.build_state.busy.phase}):
          the viewer shows the current version; the new one replaces it only after it passes its check.</div>)}
      {detail?.build_state?.failed_final_check && (
        <div className="border-b border-line bg-bad/10 px-5 py-1.5 text-[11.5px] text-bad">This model FAILED its final check and is not a finished model: {(detail.build_state.problems || []).join("; ")}</div>)}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_340px]">
        <div className="relative flex min-h-0 min-w-0 flex-col bg-panel">
          <div className="flex h-11 shrink-0 items-center justify-between border-b border-line px-3">
            <div className="flex items-center gap-1">
              <button className={`btn-ghost btn !px-2.5 !py-1 text-xs ${tab === "model" ? "!bg-raised !text-ink" : ""}`} onClick={() => setTab("model")}><Box size={13} /> Model</button>
              <button className={`btn-ghost btn !px-2.5 !py-1 text-xs ${tab === "uv" ? "!bg-raised !text-ink" : ""}`} onClick={() => setTab("uv")} disabled={!detail?.files?.uv_edges}><Grid2x2 size={13} /> UV</button>
              <button className={`btn-ghost btn !px-2.5 !py-1 text-xs ${tab === "reference" ? "!bg-raised !text-ink" : ""}`} onClick={() => setTab("reference")} disabled={!refUrl}><ScanEye size={13} /> Reference</button>
            </div>
            <div className="flex items-center gap-1.5">
              <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={shading} onChange={(e) => setShading(e.target.value as Shading)} title="Material preview">
                <option value="pbr">Material</option><option value="nonormal">No normal map</option><option value="base">Colour only</option><option value="clay">Clay</option><option value="normals">Normals</option>
              </select>
              <div className="flex overflow-hidden rounded-lg border border-line" title="Topology view">
                {([["off", "Solid"], ["overlay", "Textured + wire"], ["only", "Wireframe"]] as const).map(([k, l]) => (
                  <button key={k} onClick={() => setWire(k)} className={`flex items-center gap-1 px-2.5 py-1 text-xs transition-colors ${wire === k ? "bg-gold/15 text-gold" : "text-mute hover:bg-raised hover:text-ink"}`}>{k === "only" && <Axis3d size={12} />}{l}</button>
                ))}
              </div>
              <button className={`btn !px-2 !py-1 ${grid ? "!border-gold-dim !text-gold" : ""}`} title="Grid" onClick={() => setGrid(!grid)}><Grid3x3 size={14} /></button>
              <button className={`btn !px-2 !py-1 ${spin ? "!border-gold-dim !text-gold" : ""}`} title="Auto-rotate" onClick={() => setSpin(!spin)}><Layers size={14} /></button>
              <button className="btn !px-2 !py-1" title="Reset camera" onClick={() => setReset((r) => r + 1)}><RotateCcw size={14} /></button>
            </div>
          </div>
          {tab === "model" && (
            <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-line px-3">
              <ToolBar tool={tool} setTool={setTool} disabled={!canEdit || !selPart} />
              <div className="flex items-center gap-1.5">
                <div className="flex overflow-hidden rounded-lg border border-line" title="Projection (5)">
                  {([[false, "Persp"], [true, "Ortho"]] as const).map(([k, l]) => (
                    <button key={l} onClick={() => setOrtho(k)} className={`px-2 py-1 text-xs ${ortho === k ? "bg-gold/15 text-gold" : "text-mute hover:bg-raised hover:text-ink"}`}>{l}</button>
                  ))}
                </div>
                <div className="flex overflow-hidden rounded-lg border border-line">
                  {VIEWS.map(([k, l, key]) => (
                    <button key={k} title={`${l} view (${key})`} onClick={() => setViewReq((v) => ({ dir: k, n: v.n + 1 }))} className="px-1.5 py-1 text-[11px] text-mute hover:bg-raised hover:text-ink">{l}</button>
                  ))}
                </div>
                {lodList.length > 1 && (
                  <select className="field !w-auto !py-1 !pl-2 text-xs" value={lod} onChange={(e) => { setLod(+e.target.value); setTool("none"); }} title="Level of detail to preview">
                    {lodList.map((l) => <option key={l.level} value={l.level}>LOD{l.level} · {fmt(l.triangles)} tris</option>)}
                  </select>
                )}
                {detail?.files?.collision && <button className={`btn !px-2 !py-1 ${showCol ? "!border-gold-dim !text-gold" : ""}`} title="Show the convex collision pieces" onClick={() => setShowCol(!showCol)}><Shield size={14} /></button>}
              </div>
            </div>
          )}
          <div className="relative min-h-0 flex-1">
            <ModelViewer url={tab === "model" ? lodUrl : null} edgesUrl={edges} partEdges={partEdges} wire={wire} shading={shading} grid={grid} autoRotate={spin} resetKey={reset}
              onInfo={(i) => { setInfo(i); if (lod === 0) setOrig(Object.fromEntries(i.parts.map((p) => [p.name, p.state]))); }}
              ortho={ortho} view={viewReq} selected={lod === 0 ? selPart : null} onSelect={(n) => lod === 0 && setSelPart(n)} hidden={lod === 0 ? hidden : []} explode={lod === 0 ? explode : 0}
              states={lod === 0 ? edits.states : undefined} tool={canEdit ? tool : "none"} onEdit={onPartEdit} overlayUrl={colUrl} pivotRequest={pivotReq}
              className={`h-full w-full bg-viewport ${tab === "model" ? "" : "hidden"}`} />
            {tab === "model" && canEdit && (
              <EditBar count={pending} canUndo={past.length > 0} canRedo={future.length > 0} onUndo={undo} onRedo={redo} onApply={applyEdits} busy={editing}
                onDiscard={() => { commit(EMPTY_EDITS); setHeightM(""); setRootPivot(""); }} />
            )}
            {tab === "uv" && sel && detail && <UVView name={sel} d={detail} selected={selPart} onSelect={setSelPart} />}
            {tab === "reference" && refUrl && <div className="flex h-full items-center justify-center p-8"><img src={refUrl} className="max-h-full max-w-full rounded-xl border border-line" /></div>}
            {rebuilding && rjob && (
              <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/55 backdrop-blur-[2px]"><JobProgress job={rjob} gpu={gpu} onCancel={() => api.cancelJob(rjob.id)} /></div>
            )}
            {editing && ejob && (
              <div className="absolute inset-0 z-30 flex items-center justify-center bg-black/55 backdrop-blur-[2px]"><JobProgress job={ejob} gpu={gpu} /></div>
            )}
          </div>
          <div className="flex h-8 shrink-0 items-center justify-between border-t border-line px-4 text-[11px] text-faint">
            <span>{tab === "uv" ? "Scroll zoom · drag pan · click an island" : canEdit ? "Click a part to select · Q W E R P tools · H hide · 1 3 7 views · 5 ortho" : "Left-drag orbit · Right-drag pan · Scroll zoom"}</span>
            {topo ? <span>{fmt(topo.quads)} quads · {fmt(topo.game_triangles)} triangles in a game engine</span> : info && <span>{fmt(info.triangles)} triangles</span>}
          </div>
        </div>

        <div className="flex min-h-0 flex-col overflow-y-auto border-l border-line bg-panel">
          {detail && ver ? (
            <>
              <Section title="Model" right={detail.retopo ? <span className="rounded bg-ok/10 px-1.5 py-0.5 text-[10px] text-ok">{Math.round((topo?.quad_ratio ?? 0) * 100)}% quads</span> : <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn">not game-ready</span>}>
                {topo ? <><Row k="Quads" v={fmt(topo.quads)} /><Row k="Triangles in an engine" v={fmt(topo.game_triangles)} /><Row k="Vertices" v={fmt(topo.vertices)} /></>
                  : <><Row k="Triangles" v={fmt(ver.triangles)} /><Row k="Vertices" v={fmt(ver.vertices)} /></>}
                <Row k="Size (m)" v={ver.dimensions_m?.join(" × ")} />
                {detail.retopo?.reference_projection && <Row k="Colours" v={detail.retopo.reference_projection.view ? `from your picture (${detail.retopo.reference_projection.view})` : "from the 3D generator"} />}
                {!detail.retopo && <p className="mt-2 text-[11px] leading-relaxed text-warn">This model still has the raw AI mesh ({fmt(ver.triangles)} triangles). Press Rebuild below to make a clean quad version for games.</p>}
              </Section>
              {(detail.retopo?.parts?.length > 0 || (info?.parts?.length ?? 0) > 0) && (
                <Section title="Parts" right={lod > 0 ? <span className="text-[10.5px] text-faint">LOD{lod} is one mesh</span> : null}>
                  {(() => { const iso = detail.retopo?.isolation?.parts ? detail.retopo.isolation : detail.verify?.health?.isolation; return iso ? (
                    <div className={`mb-2 rounded px-2 py-1 text-[11px] ${iso.kind === "independent closed parts" ? "bg-ok/10 text-ok" : iso.kind === "one object" ? "bg-surface text-mute" : "bg-warn/10 text-warn"}`}
                      title={(iso.parts || []).map((p: any) => `${p.name}: ${p.closed ? "closed" : `${p.open_edges} open edges`}`).join(" · ")}>
                      {iso.kind} · {iso.closed_parts}/{iso.total_parts} closed volumes · {iso.note}</div>) : null; })()}
                  <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className="text-faint">Explode</span>
                    <input type="range" min={0} max={1} step={0.05} value={explode} onChange={(e) => setExplode(+e.target.value)} className="w-24 accent-[var(--color-gold)]" disabled={lod > 0} />
                    <button className="btn-ghost btn !px-1.5 !py-0.5 text-[11px]" onClick={() => setExplode(0)}>Assemble</button>
                    <button className="btn-ghost btn !px-1.5 !py-0.5 text-[11px]" disabled={!selPart} title="Hide every part except the selected one"
                      onClick={() => selPart && setHidden([...(detail.retopo?.parts ?? []).map((p: any) => p.name), ...((info?.parts ?? []).map((p) => p.name))].filter((n, i, a) => n !== selPart && a.indexOf(n) === i))}>Isolate</button>
                    <button className="btn-ghost btn !px-1.5 !py-0.5 text-[11px]" onClick={() => setHidden([])}>Show all</button>
                  </div>
                  <PartsList d={detail} selected={selPart} onSelect={setSelPart} hidden={hidden} setHidden={setHidden} rename={edits.rename} liveNames={(info?.parts ?? []).map((p) => p.name)} />
                  {!detail.files?.blend && <p className="mt-2 text-[11px] leading-relaxed text-faint">Rebuild this model once (Modify below) to get named parts with pivots, LODs, collision and Unity packages.</p>}
                </Section>
              )}
              {selPart && canEdit && (
                <Section title="Selected part" right={<button className="text-[11px] text-faint hover:text-ink" onClick={() => setSelPart(null)}>close</button>}>
                  <PartInspector d={detail} name={selPart} rename={edits.rename[selPart] ?? ""} setRename={(v) => setEdits({ ...edits, rename: { ...edits.rename, [selPart]: v } })}
                    state={edits.states[selPart] ?? orig[selPart]} orig={orig[selPart]} onPivot={(where) => setPivotReq((r) => ({ name: selPart, where, n: (r?.n ?? 0) + 1 }))}
                    onReset={() => { const st = { ...edits.states }; delete st[selPart]; commit({ ...edits, states: st }); }} />
                </Section>
              )}
              {canEdit && (
                <Section title="Size and origin">
                  <div className="space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2"><span className="text-mute">Real height (m)</span>
                      <input className="field !w-24 !py-1 text-right text-xs" type="number" min={0.005} step={0.01} placeholder={ver.dimensions_m?.[2]?.toFixed?.(3) ?? ""} value={heightM} onChange={(e) => setHeightM(e.target.value)} /></div>
                    {sizeEst && <div className="flex items-center justify-between gap-2 text-[11px] text-faint"><span>Demon thinks the real object is about {sizeEst} m tall</span><button className="btn !px-2 !py-0.5 text-[11px]" onClick={() => setHeightM(String(sizeEst))}>Use</button></div>}
                    <div className="flex items-center justify-between gap-2"><span className="text-mute">Model origin</span>
                      <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={rootPivot} onChange={(e) => setRootPivot(e.target.value)}>
                        <option value="">keep</option><option value="bottom">bottom centre</option><option value="center">centre</option></select></div>
                    <p className="text-[11px] leading-relaxed text-faint">Exports are in metres with Y up in engines. Scaling changes every file (mesh, LODs, collision); the textures stay the same.</p>
                    {detail.history > 0 && <button className="btn w-full justify-center text-xs" disabled={editing} onClick={() => runEdit(() => api.undo3d(sel!))}><Undo2 size={13} /> Undo the last applied edit</button>}
                    {detail.retopo?.edit_log?.length > 0 && <div className="text-[10.5px] text-faint">Last edit: {detail.retopo.edit_log[detail.retopo.edit_log.length - 1].what}</div>}
                  </div>
                </Section>
              )}
              {sel && <QualityChecks d={detail} name={sel} />}
              <Section title="Modify">
                <GameOptions o={modOpts} set={setModOpts} />
                <button className="btn btn-gold mt-3 w-full justify-center" disabled={rebuilding} onClick={rebuild}>{rebuilding ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />} {detail.retopo ? "Rebuild with these settings" : "Make game-ready"}</button>
                <div className="mt-1.5 text-center text-[11px] text-faint">About a minute (2K textures). The original AI mesh is kept, so you can rebuild any time; a rebuild replaces part edits.</div>
                {err && <div className="mt-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
              </Section>
              <Section title="Download">
                <a className="btn btn-gold w-full justify-center" href={`/api/3d/${sel}/package.zip`}><FileArchive size={14} /> Game package (all formats, LODs, collision, textures)</a>
                <div className="mt-2">{sel && <ExportSection name={sel} d={detail} onCheck={unityCheck} />}</div>
                {sel && <div className="mt-2.5"><UnityProjectSection name={sel} d={detail} onChanged={() => loadDetail(sel, true)} /></div>}
                {sel && <div className="mt-2.5"><BlenderSection name={sel} d={detail} onReexport={runEdit} onChanged={() => loadDetail(sel, true)} /></div>}
                {detail.files?.highpoly && <a className="mt-2 block text-center text-[11.5px] text-faint hover:text-ink" href={`/api/3d/${sel}/file/highpoly.glb`} download>High-poly original (GLB)</a>}
                <div className="mt-2 text-[11px] leading-relaxed text-faint">FBX and OBJ keep the quads. GLB stores triangles (every format a game engine imports ends up triangulated on the GPU).</div>
              </Section>
              {detail.textures?.length > 0 && (
                <Section title="Textures">
                  <div className="grid grid-cols-2 gap-2">
                    {detail.textures.map((t: any) => (
                      <a key={t.file} href={`/api/3d/${sel}/file/${t.file}`} target="_blank" rel="noreferrer" className="rounded-lg bg-surface p-1.5 text-[11px] hover:bg-raised">
                        <img loading="lazy" src={`/api/3d/${sel}/file/${t.file}?v=${detail.glb_bytes}`} className="aspect-square w-full rounded object-cover" />
                        <div className="mt-1 truncate text-ink">{t.roles.join(" + ").replace("_", " ")}</div><div className="text-faint">{t.size.join("×")}</div>
                      </a>
                    ))}
                  </div>
                </Section>
              )}
              {analysis && !analysis.skipped && (
                <Section title="Demon's look at the picture">
                  <div className="space-y-1 text-xs leading-relaxed text-mute">
                    {["object_type", "shape", "materials"].map((k) => analysis[k] ? <div key={k}><span className="text-faint">{k.replace(/_/g, " ")}: </span>{String(analysis[k])}</div> : null)}
                  </div>
                </Section>
              )}
              <Section title="What the 3D Engine did">
                <ul className="space-y-1 text-[11px] text-mute">
                  {(detail.retopo?.actions ?? rep?.actions ?? []).map((a: string) => <li key={a}>✓ {a}</li>)}
                  {(detail.retopo?.warnings ?? rep?.warnings ?? []).map((a: string) => <li key={a} className="text-warn">! {a}</li>)}
                </ul>
                <div className="mt-3 space-y-1 text-[11px] text-faint"><div className="flex items-center gap-1"><FolderOpen size={11} /> Folder</div><CopyPath path={detail.dir} /></div>
              </Section>
              <div className="p-4"><button className="btn w-full justify-center text-xs hover:!border-bad hover:!text-bad" onClick={() => sel && del(sel)}><Trash2 size={13} /> Delete this model</button></div>
            </>
          ) : <div className="p-5 text-xs text-faint">{err ?? "Loading…"}</div>}
        </div>
      </div>
    </div>
  );
}
