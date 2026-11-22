import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Download, ExternalLink, Loader2, Play, Square, XCircle } from "lucide-react";
import { Card, Pill } from "./parts";

// Settings > Dependencies: every program and model God's Eye uses, detected on this PC, with a download button each (backend: app/deps.py).
async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const t = await r.text();
  let b: any = null;
  try { b = t ? JSON.parse(t) : null; } catch { b = t; }
  if (!r.ok) throw new Error((b && (b.detail || b.error)) || r.statusText);
  return b as T;
}
const post = (u: string, d: any) => call(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(d) });

function JobLine({ job }: { job: any }) {
  if (!job) return null;
  return (
    <div className="mt-1.5 text-[11.5px]">
      {job.status === "running" && <div className="meter mb-1"><i style={{ width: `${Math.max(2, Math.round((job.progress ?? 0) * 100))}%` }} /></div>}
      <div className={job.status === "failed" ? "text-bad" : job.status === "done" ? "text-ok" : "text-faint"}>{job.message}</div>
      {job.log?.length > 0 && <details><summary className="cursor-pointer text-faint">log</summary><pre className="max-h-40 overflow-auto whitespace-pre-wrap text-[10.5px] text-faint">{job.log.join("\n")}</pre></details>}
    </div>
  );
}

export default function Dependencies() {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => call("/api/core/deps").then(setD).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const running = d && [...d.tools, ...d.ollama_models, ...d.comfy_models].some((x: any) => x.job?.status === "running");
  useEffect(() => { if (!running) return; const i = window.setInterval(load, 2000); return () => window.clearInterval(i); }, [running, load]);
  const install = async (x: any, size: string) => {
    if (!confirm(`Download and install ${x.name} (${size})?${x.license ? `\nLicence: ${x.license}. Installing accepts its licence terms.` : ""}${x.page ? `\nSource: ${x.page}` : ""}`)) return;
    try { await post("/api/core/deps/install", { id: x.id, confirm: true }); load(); } catch (e: any) { setErr(e.message); }
  };
  const Row = ({ x, installed, size, extra }: { x: any; installed: boolean; size: string; extra?: React.ReactNode }) => (
    <div className="flex items-start gap-3 border-t border-line py-2.5 first:border-t-0">
      {installed ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-ok" /> : <XCircle size={16} className="mt-0.5 shrink-0 text-faint" />}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-ink">{x.name}<span className="text-[11px] text-faint">{size}</span>{x.license && <Pill>{x.license}</Pill>}</div>
        <div className="text-[12px] text-mute">{x.why}</div>
        {x.detected?.path && <div className="truncate text-[11px] text-faint">{x.detected.version ? `${x.detected.version} · ` : ""}{x.detected.path}</div>}
        {extra}
        <JobLine job={x.job} />
      </div>
      <div className="flex shrink-0 gap-1">
        {x.page && <a className="btn-ghost btn !p-1.5" href={x.page} target="_blank" rel="noreferrer" title="Official download page"><ExternalLink size={14} /></a>}
        {x.job?.status === "running" ? <button className="btn !py-1 text-xs" onClick={() => post("/api/core/deps/cancel", { id: x.id }).then(load)}><Square size={12} /> Stop</button>
          : x.job?.status === "done" && x.method === "installer" ? <button className="btn btn-gold !py-1 text-xs" onClick={() => post("/api/core/deps/run-installer", { id: x.id, confirm: true })}><Play size={12} /> Run installer</button>
          : <button className="btn !py-1 text-xs" disabled={installed && x.method !== "winget"} onClick={() => install(x, size)}><Download size={12} /> {installed ? "Update" : "Download"}</button>}
      </div>
    </div>
  );
  if (!d) return <Card title="Dependencies">{err ? <div className="text-bad">{err}</div> : <Loader2 size={16} className="animate-spin text-faint" />}</Card>;
  const groups = [...new Set(d.tools.map((t: any) => t.group))] as string[];
  return (
    <>
      <Card title="Dependencies" right={<span className="text-[11.5px] text-faint">Free disk: {Object.entries(d.disk).map(([k, v]) => `${k}: ${v} GB`).join(" · ")}</span>}>
        <p className="text-[12px] text-faint">Everything God's Eye uses, checked on this PC. After a fresh install from GitHub, start here: Ollama and a model for chat and agents,
          ComfyUI and its model packs for images / video / 3D, Blender for the 3D Engine, FreeCAD for CAD Studio. Programs come from each vendor's official package (winget),
          models from Ollama's library and the official Hugging Face repositories. Nothing downloads until you confirm; big model packs check free disk space first.</p>
        {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
      </Card>
      {groups.map((g) => (
        <Card key={g} title={g}>{d.tools.filter((t: any) => t.group === g).map((t: any) => <Row key={t.id} x={t} installed={!!t.detected?.installed} size={t.size} />)}</Card>
      ))}
      <Card title="Ollama models (Demon)">
        <p className="mb-1 text-[11.5px] text-faint">Needs Ollama running. Measured results for each model: Settings &gt; Model Registry.</p>
        {d.ollama_models.map((m: any) => <Row key={m.id} x={m} installed={m.installed} size={m.size} />)}
      </Card>
      <Card title="ComfyUI model packs (Davency)">
        <p className="mb-1 text-[11.5px] text-faint">Downloaded into ComfyUI's models folder, resumable. 3D generation models (Hunyuan3D, TRELLIS.2) are in Settings &gt; 3D Generation Models.</p>
        {d.comfy_models.map((m: any) => <Row key={m.id} x={m} installed={m.installed} size={m.installed ? m.size : `${m.missing_gb} GB to download`}
          extra={<details className="text-[11px] text-faint"><summary className="cursor-pointer">{m.files.length} files{m.missing.length ? `, ${m.missing.length} missing` : ""}</summary>
            {m.files.map((f: any) => <div key={f.file}>{m.missing.includes(f.file) ? "○" : "●"} {f.folder}/{f.file} · {f.size_gb} GB</div>)}</details>} />)}
      </Card>
    </>
  );
}
