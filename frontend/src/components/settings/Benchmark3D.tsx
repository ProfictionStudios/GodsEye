import { useEffect, useState } from "react";
import { Loader2, Play, Upload } from "lucide-react";
import { aim } from "../../aimApi";
import { api } from "../../api";
import { Card, Pill, ago } from "./parts";

const ORBIT = ["front", "left", "back", "right"];

export default function Benchmark3D() {
  const [b, setB] = useState<any>(null);
  const [src, setSrc] = useState<"picture" | "views">("picture");
  const [file, setFile] = useState<{ id: string; url: string; name: string } | null>(null);
  const [set, setSet] = useState("");
  const [pick, setPick] = useState<string[]>(["trellis2_pixal3d"]);
  const [seed, setSeed] = useState(1234);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const load = () => aim.bench().then(setB).catch((e) => setMsg({ ok: false, text: e.message }));
  useEffect(() => { load(); aim.models3d().then((m) => setNames(Object.fromEntries(m.models.map((x) => [x.id, x.name])))).catch(() => {}); }, []);
  useEffect(() => { if (b?.runs?.some((r: any) => !r.done)) { const t = window.setTimeout(load, 5000); return () => window.clearTimeout(t); } }, [b]);
  if (!b) return <Card title="Benchmark">{msg ? <div className="text-[12px] text-bad">Could not load the benchmark: {msg.text}</div> : <Loader2 size={16} className="animate-spin text-faint" />}</Card>;
  const can = (m: string) => b.runnable[m] === "ok";
  const single = ["trellis2_pixal3d", "hunyuan3d_2", "hunyuan3d_21"];
  const multi = ["pixal3d_mv", "hunyuan3d_2mv", "hunyuan3d_2mv_turbo"];
  const list = src === "picture" ? single : multi;
  const start = async () => {
    setBusy("start"); setMsg(null);
    try {
      const vs = b.view_sets.find((v: any) => v.project === set);
      await aim.benchStart({ ...(src === "picture" ? { asset_id: file?.id } : { views: vs?.views }), models: pick.filter((m) => list.includes(m)), seed, label: src === "picture" ? file?.name : vs?.name });
      setMsg({ ok: true, text: "Benchmark queued. It runs in the GPU queue; progress shows in the job bar." }); load();
    } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  return (
    <>
      <Card title="Benchmark">
        <p className="mb-3 text-[12px] leading-relaxed text-faint">The same picture (or the same four views) and the same seed go through each model. Measured on this PC: generation time, peak VRAM, the outline match with every given picture at real size,
          and mesh validity (non-finite vertices, collapsed parts, open and non-manifold edges, pieces). Not scored: how good the surface and textures look. That needs your eyes, so the textured previews are shown side by side.
          The raw generator output is measured, before God's Eye's repair and retopology.</p>
        <div className="mb-3 flex gap-1 rounded-lg bg-surface p-0.5 text-[12px]">
          {(["picture", "views"] as const).map((k) => <button key={k} onClick={() => setSrc(k)} className={`flex-1 rounded-md px-2 py-1 ${src === k ? "bg-gold font-medium text-[color:var(--on-accent)]" : "text-mute"}`}>{k === "picture" ? "One picture" : "Four approved views"}</button>)}
        </div>
        {src === "picture" ? (
          <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-dashed border-line p-3 text-[12px] text-mute">
            {file ? <img src={file.url} className="h-14 w-14 rounded object-cover" /> : <Upload size={16} />}{file ? file.name : "Choose the reference picture"}
            <input type="file" accept="image/*" className="hidden" onChange={async (e) => { const f = e.target.files?.[0]; if (f) { const a = await api.upload(f); setFile({ id: a.id, url: a.url, name: a.name }); } }} />
          </label>
        ) : (
          <select className="field" value={set} onChange={(e) => setSet(e.target.value)}>
            <option value="">Choose an All Sides project (front, left, back and right approved)</option>
            {b.view_sets.map((v: any) => <option key={v.project} value={v.project}>{v.name}</option>)}
          </select>
        )}
        <div className="mt-3 space-y-1">
          {list.map((m) => (
            <label key={m} className={`flex items-center justify-between gap-3 rounded-lg bg-surface px-3 py-2 text-[12px] ${can(m) ? "" : "opacity-60"}`}>
              <span className="flex items-center gap-2"><input type="checkbox" disabled={!can(m)} checked={pick.includes(m) && can(m)} onChange={(e) => setPick((p) => e.target.checked ? [...p, m] : p.filter((x) => x !== m))} />{names[m] ?? m}</span>
              <span className="text-faint">{can(m) ? "ready" : b.runnable[m]}</span>
            </label>))}
        </div>
        <div className="mt-3 flex items-center gap-3">
          <label className="text-[12px] text-faint">Seed <input className="field ml-1 !w-28" type="number" value={seed} onChange={(e) => setSeed(+e.target.value)} /></label>
          <button className="btn btn-gold text-xs" disabled={!!busy || !pick.some((m) => list.includes(m) && can(m)) || (src === "picture" ? !file : !set)} onClick={start}>
            {busy ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Run benchmark</button>
        </div>
        {msg && <div className={`mt-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
      </Card>
      {b.runs.map((r: any) => (
        <Card key={r.id} title={`${r.label || "Benchmark"} · ${r.inputs.join(", ")} · seed ${r.seed}`} right={<span className="flex gap-1">{!r.done && <Pill tone="gold">running</Pill>}<Pill>{ago(r.time)}</Pill></span>}>
          <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${Math.max(1, Math.min(3, r.results.length))}, minmax(0, 1fr))` }}>
            {r.results.map((x: any) => (
              <div key={x.model} className={`rounded-lg bg-surface p-3 text-[12px] ${r.best === x.model ? "ring-1 ring-gold" : ""}`}>
                <div className="mb-2 flex items-center justify-between gap-2"><b className="text-ink">{x.name}</b>{r.best === x.model && <Pill tone="gold">best outline</Pill>}</div>
                {x.preview && <img src={`/api/aim/benchmark/${r.id}/file/${x.preview}`} className="mb-2 aspect-square w-full rounded bg-raised object-contain" />}
                {x.skipped && <div className="text-faint">skipped: {x.skipped}</div>}
                {x.error && <div className="text-bad">failed: {x.error}</div>}
                {x.measure_error && <div className="text-bad">measuring failed: {x.measure_error}</div>}
                {x.outline && <div>Outline match <b className="text-ink">{x.outline.score}%</b> <span className="text-faint">({Object.entries(x.outline.views).map(([v, s]: any) => `${v} ${Math.round(s * 100)}%`).join(", ")}{x.outline.spread != null ? `; spread ${Math.round(x.outline.spread * 100)}` : ""})</span></div>}
                {x.seconds != null && <div>Time <b className="text-ink">{x.seconds}s</b></div>}
                {x.vram?.peak_mb && <div>Peak VRAM <b className="text-ink">{(x.vram.peak_mb / 1024).toFixed(1)} GB</b> <span className="text-faint">(+{((x.vram.added_mb ?? 0) / 1024).toFixed(1)} GB over the {((x.vram.before_mb ?? 0) / 1024).toFixed(1)} GB before)</span></div>}
                {x.mesh && <>
                  <div>Mesh <b className={x.mesh.valid ? "text-ok" : "text-bad"}>{x.mesh.valid ? "valid" : "invalid"}</b> · {x.mesh.triangles?.toLocaleString()} triangles</div>
                  <div className="text-faint">open edges {x.mesh.open_edges ?? "?"} · non-manifold {x.mesh.non_manifold_edges ?? "?"} · pieces {x.mesh.pieces ?? "?"} · {x.mesh.closed_parts}/{x.mesh.parts} closed</div>
                  <div className="text-faint">textures: {x.mesh.texture_maps?.length ? `${x.mesh.texture_maps.length} map(s)` : "none (shape only)"} · size {x.mesh.size_m?.map((v: number) => v.toFixed(2)).join(" × ")} m</div>
                </>}
              </div>))}
          </div>
          <div className="mt-2 text-[11px] text-faint">{r.best_rule}. Missing views are not drawn: the same pictures go to every model.</div>
        </Card>))}
    </>
  );
}
