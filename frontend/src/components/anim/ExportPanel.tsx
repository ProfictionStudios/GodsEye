import { useEffect, useState } from "react";
import { Download, Loader2 } from "lucide-react";

// Export a character version with Blender: GLB / glTF / FBX / BVH, mesh / skeleton / both, all / chosen / separate / combined animations,
// Unity / Unreal / Blender settings. Every written file is imported again in Blender and its contents shown.
export default function ExportPanel({ cid, which, animations }: { cid: string; which: string; animations: string[] }) {
  const [fmt, setFmt] = useState("fbx");
  const [preset, setPreset] = useState("unity");
  const [content, setContent] = useState("both");
  const [mode, setMode] = useState("all");
  const [keep, setKeep] = useState<string[]>(animations);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  useEffect(() => { setKeep(animations); setRes(null); }, [animations.join("|"), cid, which]);
  const go = async () => {
    setBusy(true); setErr(""); setRes(null);
    try {
      const r = await fetch(`/api/characters/${cid}/export`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ version: which, fmt, preset, content, anim_mode: mode, animations: keep.length === animations.length ? [] : keep }) });
      const b = await r.json();
      if (!r.ok) throw new Error(b.detail || r.statusText);
      setRes(b);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const sel = "input !py-1 !text-[11.5px]";
  return (
    <div className="space-y-1.5 text-[12px]">
      <div className="grid grid-cols-2 gap-1">
        <select className={sel} value={fmt} onChange={(e) => setFmt(e.target.value)}><option value="fbx">FBX</option><option value="glb">GLB</option><option value="gltf">glTF (separate)</option><option value="bvh">BVH (skeleton + motion)</option></select>
        <select className={sel} value={preset} onChange={(e) => setPreset(e.target.value)}><option value="unity">Unity</option><option value="unreal">Unreal</option><option value="blender">Blender</option><option value="generic">Generic</option></select>
        <select className={sel} value={content} disabled={fmt === "bvh"} onChange={(e) => setContent(e.target.value)}><option value="both">Mesh + skeleton</option><option value="mesh">Mesh only</option><option value="skeleton">Skeleton only</option></select>
        <select className={sel} value={mode} disabled={fmt === "bvh" || content === "mesh"} onChange={(e) => setMode(e.target.value)}><option value="all">All in one file</option><option value="separate">One file per animation</option><option value="combined">Combined into one clip</option></select>
      </div>
      {animations.length > 0 && content !== "mesh" && (
        <div className="max-h-28 overflow-auto rounded border border-line p-1">
          {animations.map((a) => (
            <label key={a} className="flex items-center gap-1.5 text-[11.5px] text-mute">
              <input type="checkbox" checked={keep.includes(a)} onChange={(e) => setKeep(e.target.checked ? [...keep, a] : keep.filter((x) => x !== a))} />{a}</label>))}
        </div>)}
      <button className="btn !py-1 text-xs" disabled={busy || (content !== "mesh" && animations.length > 0 && !keep.length)} onClick={go}>
        {busy ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Export {which}</button>
      {busy && <div className="text-[11px] text-faint">Blender is writing and re-importing the file…</div>}
      {err && <div className="text-[11.5px] text-bad">{err}</div>}
      {res && <div className="space-y-0.5">
        <a className="text-[12px] text-gold underline" href={res.url}>Download {res.file}</a>
        {res.validation?.map((v: any) => <div key={v.file} className="text-[11px] text-faint">✓ {v.file}: {v.meshes} meshes, {v.vertices} vertices, {v.bones} bones, {v.animations.length} animations ({(v.bytes / 1e6).toFixed(1)} MB)</div>)}
      </div>}
    </div>
  );
}
