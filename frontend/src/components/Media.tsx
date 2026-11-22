import { useState } from "react";
import { Box, Check, Download, FileArchive, FolderOpen, Loader2, Maximize2, Pencil, Trash2, X } from "lucide-react";
import { api, type Job, type Media } from "../api";
import { useApp } from "../store";
import ModelViewer from "./ModelViewer";

export const dl = (url: string) => `${url}${url.includes("?") ? "&" : "?"}download=true`;

export function CopyPath({ path }: { path: string }) {
  const [ok, setOk] = useState(false);
  return (
    <button className="inline-flex items-center gap-1.5 text-left font-mono text-[11px] text-faint hover:text-mute" title="Copy path"
      onClick={() => { navigator.clipboard.writeText(path); setOk(true); setTimeout(() => setOk(false), 1200); }}>
      {ok ? <Check size={11} className="text-ok" /> : <FolderOpen size={11} />} <span className="break-all">{path}</span>
    </button>
  );
}

/** Trash button with a confirm step. Deletes the file from disk (and removes it from every chat), then calls onDelete's follow-up. */
export function DeleteBtn({ what, onDelete, className = "btn !py-1 text-xs" }: { what: string; onDelete: () => Promise<any>; className?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <button className={`${className} hover:!border-bad hover:!text-bad`} disabled={busy} title={`Delete this ${what} from disk`}
      onClick={async (e) => {
        e.stopPropagation();
        if (!confirm(`Delete this ${what}? The file is removed from disk and from your chats. This cannot be undone.`)) return;
        setBusy(true);
        try { await onDelete(); window.dispatchEvent(new Event("ge-storage")); } catch (err: any) { alert("Could not delete: " + err.message); setBusy(false); }
      }}>
      {busy ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />} Delete
    </button>
  );
}

export function JobProgress({ job, gpu, onCancel }: { job: Job; gpu?: any; onCancel?: () => void }) {
  const active = job.status === "queued" || job.status === "running";
  return (
    <div className="card fadeup w-full max-w-xl p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2 text-[13px] font-medium">
          {active ? <Loader2 size={15} className="animate-spin text-gold" /> : job.status === "done" ? <Check size={15} className="text-ok" /> : <X size={15} className="text-bad" />}
          {job.kind === "video" ? "Video generation" : job.kind === "prompt3d" ? "Prompt → 3D model" : job.kind === "model3d" ? "3D generation" : job.kind === "retopo3d" ? "Game mesh rebuild" : "Image generation"}
          <span className="font-normal text-faint">· {job.status}</span>
        </div>
        {active && onCancel && <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={onCancel}>Cancel</button>}
      </div>
      <ol className="mb-3 space-y-1">
        {job.stages.map((s, i) => {
          const cur = active && i === job.stage, done = job.status === "done" || i < job.stage;
          return (
            <li key={s} className={`flex items-center gap-2 text-xs ${cur ? "text-ink" : done ? "text-mute" : "text-faint"}`}>
              <span className={`flex h-4 w-4 items-center justify-center rounded-full border text-[9px] ${done ? "border-ok/60 text-ok" : cur ? "border-gold text-gold" : "border-line"}`}>{done ? "✓" : i + 1}</span>{s}
            </li>
          );
        })}
      </ol>
      <div className="h-1.5 overflow-hidden rounded bg-raised"><div className="h-full rounded bg-gold transition-all duration-500" style={{ width: `${Math.max(2, Math.round(job.progress * 100))}%` }} /></div>
      <div className="mt-2 flex items-center justify-between gap-3 text-[11px] text-faint">
        <span className="truncate">{job.error ? <span className="text-bad">{job.error}</span> : job.message}</span>
        {gpu?.available && <span className="shrink-0">VRAM {(gpu.used_mb / 1024).toFixed(1)}/{(gpu.total_mb / 1024).toFixed(0)} GB</span>}
      </div>
    </div>
  );
}

export function ImageCard({ m, onUse, onMake3D }: { m: Media; onUse?: (m: Media) => void; onMake3D?: (m: Media) => void }) {
  const [big, setBig] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <>
      <figure className="card fadeup group w-full max-w-md overflow-hidden">
        <div className={`relative ${loaded ? "" : "shimmer aspect-square"}`}>
          <img src={m.url} alt={m.prompt ?? "generated image"} className="block w-full cursor-zoom-in" onLoad={() => setLoaded(true)} onClick={() => setBig(true)} />
          <div className="absolute right-2 top-2 flex gap-1.5 opacity-0 transition-opacity group-hover:opacity-100">
            <button className="rounded-lg bg-black/60 p-1.5 backdrop-blur hover:bg-black/80" title="View full size" onClick={() => setBig(true)}><Maximize2 size={15} /></button>
            <a className="rounded-lg bg-black/60 p-1.5 backdrop-blur hover:bg-black/80" title="Download" href={dl(m.url)}><Download size={15} /></a>
          </div>
        </div>
        <figcaption className="space-y-2 p-3">
          <div className="flex flex-wrap gap-1.5">
            <a className="btn !py-1 text-xs" href={dl(m.url)}><Download size={13} /> Download</a>
            {onUse && <button className="btn !py-1 text-xs" onClick={() => onUse(m)}><Pencil size={13} /> Edit this</button>}
            {onMake3D && <button className="btn !py-1 text-xs" onClick={() => onMake3D(m)}><Box size={13} /> Make 3D</button>}
            {m.asset_id && <DeleteBtn what="image" onDelete={async () => { await api.deleteAsset(m.asset_id!); setGone(true); }} />}
          </div>
          <div className="text-[11px] text-faint">{m.width}×{m.height} · seed {m.seed}</div>
          {m.path && <CopyPath path={m.path} />}
        </figcaption>
      </figure>
      {big && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-6" onClick={() => setBig(false)}>
          <img src={m.url} className="max-h-full max-w-full rounded-lg" />
          <button className="absolute right-5 top-5 btn" onClick={() => setBig(false)}><X size={16} /></button>
        </div>
      )}
    </>
  );
}

export function VideoCard({ m }: { m: Media }) {
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <figure className="card fadeup w-full max-w-xl overflow-hidden">
      <video src={m.url} controls playsInline className="block w-full bg-black" />
      <figcaption className="flex items-center justify-between p-3">
        {m.path && <CopyPath path={m.path} />}
        <span className="flex gap-1.5">
          <a className="btn !py-1 text-xs" href={dl(m.url)}><Download size={13} /> Download</a>
          {m.asset_id && <DeleteBtn what="video" onDelete={async () => { await api.deleteAsset(m.asset_id!); setGone(true); }} />}
        </span>
      </figcaption>
    </figure>
  );
}

export function ModelCard({ m }: { m: Media }) {
  const { openIn3D } = useApp();
  const name = m.name!;
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <figure className="card fadeup w-full max-w-xl overflow-hidden">
      <ModelViewer url={m.url} autoRotate grid={false} className="h-72 w-full bg-viewport" />
      <figcaption className="space-y-2 p-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <button className="btn btn-gold !py-1 text-xs" onClick={() => openIn3D(name)}><Box size={13} /> Open in 3D Generator</button>
          <a className="btn !py-1 text-xs" href={`/api/3d/${name}/glb?download=true`}><Download size={13} /> GLB</a>
          {!!m.textures && <a className="btn !py-1 text-xs" href={`/api/3d/${name}/textures.zip`}><FileArchive size={13} /> Textures</a>}
          <DeleteBtn what="3D model" onDelete={async () => { await api.deleteModel3d(name); setGone(true); }} />
        </div>
        <div className="text-[11px] text-faint">{m.name} · {m.triangles?.toLocaleString()} triangles · {m.textures} texture maps · verified in 3D Engine</div>
        {m.dir && <CopyPath path={m.dir + "\\model.glb"} />}
      </figcaption>
    </figure>
  );
}

export function MediaList({ items, onUse, onMake3D }: { items: Media[]; onUse?: (m: Media) => void; onMake3D?: (m: Media) => void }) {
  const imgs = items.filter((i) => i.type === "image");
  return (
    <div className="mt-3 space-y-3">
      {imgs.length > 0 && (
        <div className={`grid gap-3 ${imgs.length > 1 ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1"} max-w-3xl`}>
          {imgs.map((m) => <ImageCard key={m.asset_id ?? m.url} m={m} onUse={onUse} onMake3D={onMake3D} />)}
        </div>
      )}
      {items.filter((i) => i.type === "model3d").map((m) => <ModelCard key={m.url} m={m} />)}
      {items.filter((i) => i.type === "video").map((m) => <VideoCard key={m.url} m={m} />)}
    </div>
  );
}
