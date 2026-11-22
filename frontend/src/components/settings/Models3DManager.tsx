import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, Download, Loader2, ShieldCheck, Star, Trash2, X } from "lucide-react";
import { aim, type Model3D, type Models3DState } from "../../aimApi";
import { Card, Fact, Pill } from "./parts";

export default function Models3DManager() {
  const [st, setSt] = useState<Models3DState | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const load = () => aim.models3d().then((s) => { setSt(s); setErr(""); return s; }).catch((e) => setErr(e.message));
  useEffect(() => { load(); return () => window.clearTimeout(timer.current); }, []);
  // while a download runs, follow its real byte count
  useEffect(() => {
    if (st?.models.some((m) => m.download && ["starting", "downloading", "checking"].includes(m.download.state))) timer.current = window.setTimeout(load, 2000);
  }, [st]);
  if (!st) return <Card title="3D Generation Models">{err ? <div className="text-sm text-bad">{err}</div> : <Loader2 size={16} className="animate-spin text-faint" />}</Card>;
  const byId = Object.fromEntries(st.models.map((m) => [m.id, m]));
  const native = st.models.filter((m) => m.native);
  const other = st.models.filter((m) => !m.native);
  return (
    <>
      <Card title="What builds the geometry">
        <p className="mb-3 text-[12px] leading-relaxed text-faint">This is separate from the AI agent: a coding agent writes code and plans, a 3D model generates geometry. Every stage uses the tool that is good at it.</p>
        <Fact k="Single picture -> 3D" v={<b className="text-ink">{byId[st.defaults.single]?.name}</b>} />
        <Fact k="Multi-view -> 3D" v={<b className="text-ink">{byId[st.defaults.multi]?.name}</b>} />
        <Fact k="Textures" v="the 3D model's own texture stage, then baked onto the game mesh in 3D Engine (Blender)" />
        <Fact k="Mesh repair, retopology" v="3D Engine (Blender): weld, hole filling, fragment removal; QuadriFlow quads with a decimation fallback" />
        <Fact k="PBR maps" v="baked in 3D Engine: base colour, normal, roughness, metallic, AO" />
        <Fact k="Davency" v={st.davency} />
        <Fact k="Model folder" v={`${st.disk.folder} · ${st.disk.free_gb} GB free of ${st.disk.total_gb} GB`} />
        {st.disk.free_gb < 40 && <div className="mt-2 rounded-lg bg-warn/10 p-2 text-[12px] text-warn">Disk is getting full ({st.disk.free_gb} GB free). Downloads are refused if they would leave less than 2 GB.</div>}
      </Card>
      <Card title="Models Davency can run (built-in nodes)">
        <div className="space-y-2">{native.map((m) => <Row key={m.id} m={m} open={open === m.id} toggle={() => setOpen(open === m.id ? null : m.id)} reload={load} />)}</div>
      </Card>
      <Card title="Models that need their own environment">
        <p className="mb-3 text-[12px] text-faint">Not offered as one-click installs: each needs its own Python environment with compiled CUDA extensions, which could break Davency if mixed in. They are listed so you can see why.</p>
        <div className="space-y-2">{other.map((m) => <Row key={m.id} m={m} open={open === m.id} toggle={() => setOpen(open === m.id ? null : m.id)} reload={load} />)}</div>
      </Card>
      {err && <div className="text-[12px] text-bad">{err}</div>}
    </>
  );
}

function Row({ m, open, toggle, reload }: { m: Model3D; open: boolean; toggle: () => void; reload: () => Promise<any> }) {
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [plan, setPlan] = useState<any>(null);
  const dl = m.download;
  const going = dl && ["starting", "downloading", "checking"].includes(dl.state);
  const act = async (tag: string, fn: () => Promise<any>, ok?: (r: any) => string) => {
    setBusy(tag); setMsg(null);
    try { const r = await fn(); if (ok) setMsg({ ok: true, text: ok(r) }); await reload(); } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  const state = m.installed ? <Pill tone="ok">installed</Pill> : going ? <Pill tone="gold">downloading</Pill> : m.native ? <Pill>not installed · {m.download_gb} GB</Pill> : <Pill tone="warn">own environment</Pill>;
  return (
    <div className="rounded-lg bg-surface">
      <button className="flex w-full items-center justify-between gap-3 p-3 text-left" onClick={toggle}>
        <span className="flex min-w-0 items-center gap-2">{open ? <ChevronDown size={13} className="shrink-0 text-faint" /> : <ChevronRight size={13} className="shrink-0 text-faint" />}
          <span className="truncate text-[13px] font-medium">{m.name}</span><span className="hidden truncate text-[11px] text-faint sm:inline">· {m.vendor}</span></span>
        <span className="flex shrink-0 flex-wrap justify-end gap-1">
          {m.default_for.map((r) => <Pill key={r} tone="gold">default: {r === "single" ? "single picture" : "multi-view"}</Pill>)}
          {m.multiview && <Pill>multi-view</Pill>}{state}
          {m.native && m.installed && !m.integrated && <Pill tone="warn">not in the pipeline yet</Pill>}
        </span>
      </button>
      {going && dl && (
        <div className="px-4 pb-3">
          <div className="h-1.5 overflow-hidden rounded bg-raised"><div className="h-full bg-gold" style={{ width: `${Math.min(100, (dl.done_gb / Math.max(0.01, dl.total_gb)) * 100)}%` }} /></div>
          <div className="mt-1 flex justify-between text-[11px] text-faint"><span>{dl.state === "checking" ? `checking SHA-256 of ${dl.file}` : `${dl.file ?? ""} · ${dl.done_gb} / ${dl.total_gb} GB${dl.speed_mbs ? ` · ${dl.speed_mbs} MB/s` : ""}`}</span>
            <button className="hover:text-bad" onClick={() => act("cancel", () => aim.cancel(m.id))}>Cancel</button></div>
        </div>)}
      {dl?.state === "error" && <div className="px-4 pb-2 text-[12px] text-bad">Download failed: {dl.error}</div>}
      {open && (
        <div className="space-y-3 border-t border-line px-4 pb-4 pt-3">
          <div>
            <Fact k="Version" v={m.version} />
            <Fact k="Architecture" v={m.architecture} />
            <Fact k="Input" v={m.inputs} />
            <Fact k="Output" v={m.outputs} />
            <Fact k="Texture / PBR" v={`${m.texture} · ${m.pbr}`} />
            <Fact k="Part segmentation" v={m.segmentation} />
            <Fact k="VRAM" v={m.vram} />
            <Fact k="Windows / CUDA" v={`${m.windows}${m.native ? " · runs on Davency's PyTorch 2.12.1 + CUDA 13.0" : ""}`} />
            <Fact k="Licence" v={m.license} />
            <Fact k="Measured here" v={m.measured || "not measured yet: run the benchmark below"} />
            {m.test_note && <Fact k="Note" v={m.test_note} />}
            {m.size_note && <Fact k="Weights" v={m.size_note} />}
            {m.files.length > 0 && <Fact k="Files" v={<span className="space-y-0.5">{m.files.map((f) => <span key={f.file} className="flex items-center gap-1.5 font-mono text-[11px]">
              {f.present ? <Check size={11} className="text-ok" /> : <X size={11} className="text-warn" />}{f.folder}/{f.file} · {f.size_gb} GB · <a className="text-gold hover:underline" target="_blank" rel="noreferrer" href={`https://huggingface.co/${f.repo}`}>{f.repo}</a></span>)}</span>} />}
          </div>
          <div className="flex flex-wrap gap-2">
            {m.can_download && !going && <button className="btn btn-gold !py-1 text-xs" disabled={!!busy} onClick={() => act("plan", async () => setPlan(await aim.plan(m.id)))}>
              {busy === "plan" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Download</button>}
            {m.installed && <button className="btn !py-1 text-xs" disabled={!!busy} title="SHA-256 of every file against the official repo (takes a while for large files)"
              onClick={() => act("verify", () => aim.verify(m.id), (r) => r.ok ? `Verified: ${r.files.length} file(s) match the official SHA-256${r.files.some((f: any) => f.note) ? " (some checked by size only)" : ""}` : `Problem: ${r.files.filter((f: any) => !f.ok).map((f: any) => `${f.file}: ${f.problem}`).join("; ")}`)}>
              {busy === "verify" ? <Loader2 size={13} className="animate-spin" /> : <ShieldCheck size={13} />} Verify installation</button>}
            {m.roles.filter((r) => r === "single" || r === "multi").map((r) => !m.default_for.includes(r) && (
              <button key={r} className="btn !py-1 text-xs" disabled={!!busy || !m.installed || !m.integrated} title={!m.integrated ? "becomes selectable once it is wired into the pipeline and has beaten the current default on the benchmark" : ""}
                onClick={() => act("def", () => aim.setDefault(r, m.id), () => `Default for ${r === "single" ? "single picture" : "multi-view"} builds`)}><Star size={13} /> Set as {r === "single" ? "single-picture" : "multi-view"} default</button>))}
            {m.installed && m.default_for.length === 0 && m.files.length > 0 && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" disabled={!!busy}
              onClick={() => { if (confirm(`Delete ${m.name}'s weight files? Files other installed models also use are kept.`)) act("rm", () => aim.remove(m.id), (r) => `Removed ${r.removed.join(", ") || "nothing"} (${r.freed_gb} GB freed)${r.kept_shared.length ? `; kept shared: ${r.kept_shared.join(", ")}` : ""}`); }}><Trash2 size={13} /> Remove</button>}
          </div>
          {msg && <div className={`text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
        </div>
      )}
      {plan && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6" onClick={() => setPlan(null)}>
          <div className="card w-full max-w-lg p-5" onClick={(e) => e.stopPropagation()}>
            <div className="text-[15px] font-medium">Download {plan.name}?</div>
            <div className="mt-3 space-y-1 text-[12px]">
              <Fact k="Download" v={`${plan.download_gb} GB`} />
              <Fact k="Free space" v={`${plan.free_gb} GB now, ${plan.free_after_gb} GB after (${plan.folder})`} />
              <Fact k="VRAM" v={plan.vram} />
              <Fact k="Licence" v={plan.license} />
              <Fact k="From" v={<span className="space-y-0.5">{plan.files.map((f: any) => <a key={f.file} className="block break-all text-gold hover:underline" target="_blank" rel="noreferrer" href={f.source}>{f.source}</a>)}</span>} />
              <Fact k="Checked" v="every file's SHA-256 against the official repo before it is moved into Davency's folder; nothing in ComfyUI, Ollama, Blender or CUDA is changed" />
            </div>
            {!plan.fits && <div className="mt-3 rounded-lg bg-bad/10 p-2 text-[12px] text-bad">Not enough disk space (2 GB must stay free).</div>}
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn text-xs" onClick={() => setPlan(null)}>Cancel</button>
              <button className="btn btn-gold text-xs" disabled={!plan.fits} onClick={() => { setPlan(null); act("dl", () => aim.download(m.id), () => "Download started"); }}><Download size={13} /> Download {plan.download_gb} GB</button>
            </div>
          </div>
        </div>)}
    </div>
  );
}
