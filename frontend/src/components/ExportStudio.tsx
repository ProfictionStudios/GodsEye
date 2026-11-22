import { useCallback, useEffect, useState } from "react";
import { CircleAlert, Check, Download, Loader2, Package } from "lucide-react";
import { api, es, type EsState, type EsSummary } from "../api";

// Export Studio: one game model -> engine-ready files for Unity URP / HDRP or Unreal Engine 5 (+ FBX / GLB / glTF / OBJ / USD),
// each export checked by importing it into a throwaway project of that engine. Every number shown comes from the export's summary.

const mb = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.round(n / 1e3)} KB`);
const FORMAT_NAMES: Record<string, string> = { fbx: "FBX", glb: "GLB", gltf: "glTF (separate files)", obj: "OBJ", usd: "USD" };

function Run({ s, model }: { s: EsSummary; model: string }) {
  const v = s.validation;
  const ok = !v.problems.length;
  return (
    <div className={`rounded-lg border p-3 text-[12px] ${ok ? "border-line" : "border-bad/40"}`}>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-[13px]"><span className="font-medium">{s.target_name}</span>
          <span className={ok ? "text-ok" : "text-bad"}>{ok ? <Check size={13} className="inline" /> : <CircleAlert size={13} className="inline" />} {s.status}</span>
          <span className="text-faint">{new Date(s.time * 1000).toLocaleString()} · {s.seconds}s</span></span>
        <a className="btn !py-1 text-xs" href={es.zip(model, s.run)}><Download size={13} /> Download zip ({mb(s.zip_bytes)})</a>
      </div>
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5 sm:grid-cols-4">
        <span className="text-faint">Triangles (LOD0)</span><span>{s.triangles?.toLocaleString()}</span>
        <span className="text-faint">Vertices</span><span>{s.vertices?.toLocaleString()}</span>
        <span className="text-faint">Objects</span><span>{s.objects}</span>
        <span className="text-faint">Materials</span><span>{s.materials}</span>
        <span className="text-faint">Textures</span><span>{s.texture_size} px{s.ao_bake ? " · AO baked" : ""}</span>
        <span className="text-faint">LODs</span><span>{s.lods.map((l) => `${l.triangles.toLocaleString()}`).join(" / ")}</span>
        <span className="text-faint">Collision</span><span>{s.collision_pieces ?? "—"} convex pieces</span>
        <span className="text-faint">Size</span><span>{s.dimensions_m ? s.dimensions_m.map((x) => x.toFixed(2)).join(" × ") + " m" : "—"}</span>
      </div>
      {v.unreal && (
        <div className="mt-2 rounded bg-surface px-2 py-1.5">
          <span className="font-medium">Unreal {(v.unreal.engine_version || v.unreal.engine)?.split("-")[0]}</span>
          {v.unreal.lods ? <span className="text-mute"> · imported: {v.unreal.lods.length} LODs ({v.unreal.lods.map((l) => l.triangles.toLocaleString()).join(" / ")} triangles), {v.unreal.simple_collision ?? "?"} collision shapes, {v.unreal.material_slots} material slot(s) ({(v.unreal.materials || []).join(", ")}), size {v.unreal.bounds_cm?.join(" × ")} cm{v.unreal.seconds ? ` · ${v.unreal.seconds}s` : ""}</span> : null}
        </div>
      )}
      {v.unity && (
        <div className="mt-2 rounded bg-surface px-2 py-1.5">
          <span className="font-medium">Unity import: {v.unity.verdict}</span>
          <span className="text-mute"> · LOD Group {v.unity.lod_group?.length ?? 0} levels, {v.unity.colliders} colliders, material {(v.unity.materials || []).join(", ")}</span>
          {v.unity.notes?.length ? <div className="text-faint">{v.unity.notes.join(" · ")}</div> : null}
        </div>
      )}
      {s.mesh_checks && s.mesh_checks.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-mute">Mesh check ({s.mesh_checks.length} part{s.mesh_checks.length > 1 ? "s" : ""}){s.pivot ? ` · origin ${s.pivot.origin_to_bottom_centre_m.every((x) => Math.abs(x) < 0.005) ? "at the bottom centre" : `${s.pivot.origin_to_bottom_centre_m.join(", ")} m from the bottom centre`}` : ""}</summary>
          <table className="mt-1 w-full text-[11px]"><thead><tr className="text-left text-faint">
            <th className="font-normal">Part</th><th className="font-normal">Faces</th><th className="font-normal">Open edges</th><th className="font-normal">Non-manifold</th>
            <th className="font-normal">Loose verts</th><th className="font-normal">Zero-area</th><th className="font-normal">Duplicate verts</th><th className="font-normal">Flipped</th><th className="font-normal">Transforms</th></tr></thead>
            <tbody>{s.mesh_checks.map((m) => (
              <tr key={m.part}><td>{m.part}</td><td>{m.faces.toLocaleString()}</td>
                {[m.open_edges, m.non_manifold_edges, m.loose_vertices, m.zero_area_faces, m.duplicate_vertices, m.flipped_faces].map((n, i) => <td key={i} className={n ? "text-warn" : "text-ok"}>{n}</td>)}
                <td className={m.scale_applied && m.rotation_applied ? "text-ok" : "text-warn"}>{m.scale_applied && m.rotation_applied ? "applied" : "not applied"}</td></tr>))}</tbody></table>
          <div className="mt-1 text-faint">Counted on the exported mesh; nothing is changed by the count.</div>
        </details>
      )}
      <div className="mt-2 text-faint">Read back in the 3D Engine: {Object.entries(v.files_reimported).map(([f, c]) => `${f.split("/").pop()} ${c.error ? "failed" : `${c.triangles?.toLocaleString()} tris`}`).join(" · ")}</div>
      {v.problems.length > 0 && <ul className="mt-2 list-disc pl-5 text-bad">{v.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>}
    </div>
  );
}

export default function ExportStudio({ model }: { model: string }) {
  const [st, setSt] = useState<EsState | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [o, setO] = useState({ target: "unreal5", formats: ["fbx", "glb"] as string[], lods: [50, 25, 12], nlods: 3, tex: 2048, bake_ao: true, validate: true });
  const load = useCallback(() => es.get(model).then(setSt).catch((e) => setErr(e.message)), [model]);
  useEffect(() => { setSt(null); load(); }, [load]);
  const running = st?.running || [];
  useEffect(() => { const t = window.setInterval(load, running.length ? 2000 : 15000); return () => window.clearInterval(t); }, [load, running.length]);
  if (!st) return <div className="flex items-center gap-2 text-sm text-faint"><Loader2 size={14} className="animate-spin" /> Loading…</div>;
  const engineMissing = (o.target === "unreal5" && !st.unreal) || (o.target.startsWith("unity") && !st.unity.includes(o.target.split("_")[1]));
  const go = async () => {
    setBusy(true); setErr("");
    try { await es.start(model, { target: o.target, formats: o.formats, lods: o.lods.slice(0, o.nlods), tex: o.tex, bake_ao: o.bake_ao, validate: o.validate && !engineMissing }); await load(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-line p-4">
        <div className="mb-3 flex items-center gap-2 text-[13px] font-medium"><Package size={15} className="text-gold" /> Export Studio · {model}</div>
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <div className="label mb-1.5">Target engine</div>
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(st.targets).map(([k, v]) => (
                <button key={k} className={`btn !py-1 text-xs ${o.target === k ? "!border-gold !text-gold" : ""}`} onClick={() => setO({ ...o, target: k })}>{v}</button>))}
            </div>
            <div className="mt-1.5 text-[11px] text-faint">
              {o.target === "unreal5" ? (st.unreal ? `SM_ static mesh FBX + LOD FBX files, UCX_ collision, T_ textures (DirectX normal, ORM). Checked by importing into a throwaway project with Unreal ${(st.unreal.match(/UE_([\d.]+)/) || [])[1] || "5"}.` : "Unreal Engine 5 is not installed: the files can be written but not checked.")
                : o.target.startsWith("unity") ? (st.unity.includes(o.target.split("_")[1]) ? "A .unitypackage (Lit material, LOD Group, convex colliders), checked by importing it into a throwaway Unity project." : "No Unity editor with this pipeline was found: the package can be written but not checked.")
                : "Only the file formats below."}</div>
            <div className="label mb-1.5 mt-3">Also as files</div>
            <div className="flex flex-wrap gap-3 text-[12px]">
              {st.formats.map((f) => (
                <label key={f} className="flex items-center gap-1.5"><input type="checkbox" checked={o.formats.includes(f)}
                  onChange={(e) => setO({ ...o, formats: e.target.checked ? [...o.formats, f] : o.formats.filter((x) => x !== f) })} />{FORMAT_NAMES[f] || f}</label>))}
            </div>
          </div>
          <div>
            <div className="label mb-1.5">LODs (share of LOD0's triangles)</div>
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              <select className="field !w-auto !py-1" value={o.nlods} onChange={(e) => setO({ ...o, nlods: +e.target.value })}>
                {[0, 1, 2, 3].map((n) => <option key={n} value={n}>{n === 0 ? "LOD0 only" : `LOD0 + ${n}`}</option>)}</select>
              {o.lods.slice(0, o.nlods).map((v, i) => (
                <label key={i} className="flex items-center gap-1">LOD{i + 1}<input type="number" min={1} max={95} className="field !w-16 !py-1" value={v}
                  onChange={(e) => { const l = [...o.lods]; l[i] = Math.max(1, Math.min(95, +e.target.value || 1)); setO({ ...o, lods: l }); }} />%</label>))}
            </div>
            <div className="mt-3 grid grid-cols-2 gap-2 text-[12px]">
              <label><div className="label mb-1">Texture size</div><select className="field !py-1" value={o.tex} onChange={(e) => setO({ ...o, tex: +e.target.value })}>
                {st.tex_sizes.map((t) => <option key={t} value={t}>{t} × {t}</option>)}</select></label>
              <div className="space-y-1.5 pt-5">
                <label className="flex items-center gap-1.5"><input type="checkbox" checked={o.bake_ao} onChange={(e) => setO({ ...o, bake_ao: e.target.checked })} /> Bake ambient occlusion (GPU)</label>
                <label className={`flex items-center gap-1.5 ${engineMissing ? "text-faint" : ""}`}><input type="checkbox" disabled={engineMissing} checked={o.validate && !engineMissing} onChange={(e) => setO({ ...o, validate: e.target.checked })} /> Check in the engine</label>
              </div>
            </div>
          </div>
        </div>
        <div className="mt-4 flex items-center gap-3">
          <button className="btn btn-gold" disabled={busy || running.length > 0} onClick={go}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Package size={14} />} Export</button>
          {running.map((r) => <span key={r.id} className="flex min-w-0 items-center gap-2 text-[12px] text-gold"><Loader2 size={12} className="animate-spin" />
            <span className="truncate">{r.status === "queued" ? "queued" : `${Math.round(r.progress * 100)}% · ${r.message}`}</span>
            <button className="text-faint hover:text-bad" onClick={() => api.cancelJob(r.id).then(load)}>cancel</button></span>)}
          {err && <span className="text-[12px] text-bad">{err}</span>}
        </div>
      </div>
      {st.runs.length > 0 && <div className="space-y-2"><div className="label">Exports</div>{st.runs.map((s) => <Run key={s.run} s={s} model={model} />)}</div>}
    </div>
  );
}
