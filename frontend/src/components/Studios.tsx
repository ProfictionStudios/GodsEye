import { useCallback, useEffect, useRef, useState } from "react";
import { Film, Image as ImageIcon, Loader2, Sparkles, Upload, X, Wand2, AlertTriangle } from "lucide-react";
import { api, watchJob, type Job, type Media } from "../api";
import { useApp } from "../store";
import { ImageCard, JobProgress, VideoCard } from "./Media";

function Page({ icon: Icon, title, sub, children }: { icon: any; title: string; sub: string; children: React.ReactNode }) {
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[13px]"><Icon size={16} className="text-gold" /><span className="font-medium">{title}</span><span className="text-faint">· {sub}</span></header>
      <div className="grid min-h-0 flex-1 grid-cols-[340px_minmax(0,1fr)]">{children}</div>
    </div>
  );
}

const ASPECTS = ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"];

export function ImageStudio() {
  const { setPage, openIn3D } = useApp();
  const [mode, setMode] = useState<"t2i" | "edit">("t2i");
  const [prompt, setPrompt] = useState("");
  const [aspect, setAspect] = useState("1:1");
  const [custom, setCustom] = useState(false);
  const [w, setW] = useState(1024);
  const [h, setH] = useState(1024);
  const [count, setCount] = useState(1);
  const [seed, setSeed] = useState("");
  const [quality, setQuality] = useState<"high" | "max">("max");
  const [enhance, setEnhance] = useState(true);
  const [ref, setRef] = useState<{ id: string; url: string } | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [gpu, setGpu] = useState<any>(null);
  const [gallery, setGallery] = useState<Media[]>([]);
  const [caps, setCaps] = useState<Record<string, any>>({});
  const [err, setErr] = useState<string | null>(null);
  const fi = useRef<HTMLInputElement>(null);
  const running = job?.status === "queued" || job?.status === "running";

  const refresh = useCallback(async () => {
    try {
      const a = await api.assets("image");
      setGallery(a.map((x) => ({ type: "image", asset_id: x.id, url: `/api/assets/${x.id}/file`, seed: x.meta.seed, width: x.meta.width, height: x.meta.height, path: x.path, prompt: x.meta.prompt })));
    } catch { /* ignore */ }
  }, []);
  useEffect(() => { refresh(); api.capabilities().then(setCaps).catch(() => {}); }, [refresh]);

  const upload = async (f?: File) => {
    if (!f) return;
    try { const a = await api.upload(f); setRef({ id: a.id, url: a.url }); setMode("edit"); } catch (e: any) { setErr(e.message); }
  };
  const active: string = caps[mode]?.active ?? mode;          // the workflow that will actually run (MiniMax H3 when installed)
  const h3 = active.endsWith("_h3");
  const missing: any[] = caps[active]?.missing ?? [];
  const [nT, nE] = [caps.t2i?.active_name ?? "Z-Image Turbo", caps.edit?.active_name ?? "Qwen-Image-Edit 2511"];
  const sub = `${nT === nE ? `${nT} (create + edit)` : `${nT} · ${nE}`} via Davency`;

  const go = async () => {
    setErr(null);
    try {
      const custom_ = custom && !h3;
      const j = await api.imageJob({ mode, prompt, aspect, width: custom_ ? w : undefined, height: custom_ ? h : undefined, count, quality, enhance, seed: seed ? Number(seed) : undefined, asset_id: mode === "edit" ? ref?.id : undefined });
      setJob(j);
      await watchJob(j.id, (e) => { setJob(e.job); setGpu(e.gpu); if (e.job.status === "done") refresh(); });
    } catch (e: any) { setErr(e.message); }
  };

  return (
    <Page icon={ImageIcon} title="Image Generation" sub={sub}>
      <div className="min-h-0 space-y-4 overflow-y-auto border-r border-line bg-panel p-4">
        <div className="grid grid-cols-2 gap-1 rounded-xl bg-surface p-1">
          {([["t2i", "Text → Image"], ["edit", "Edit / Image → Image"]] as const).map(([k, l]) => (
            <button key={k} onClick={() => setMode(k)} className={`rounded-lg px-2 py-1.5 text-xs ${mode === k ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>{l}</button>
          ))}
        </div>
        {mode === "edit" && (
          <div>
            <div className="label mb-1.5">Reference image</div>
            <div className="relative flex h-40 cursor-pointer items-center justify-center overflow-hidden rounded-xl border border-dashed border-line hover:border-gold-dim" onClick={() => fi.current?.click()}
              onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); upload(e.dataTransfer.files[0]); }}>
              {ref ? <><img src={ref.url} className="h-full w-full object-contain" /><button className="absolute right-2 top-2 rounded-lg bg-black/70 p-1" onClick={(e) => { e.stopPropagation(); setRef(null); }}><X size={13} /></button></>
                : <div className="text-center text-xs text-faint"><Upload size={18} className="mx-auto mb-1" />Drop / click to upload<br />or choose one from the gallery</div>}
              <input ref={fi} hidden type="file" accept="image/*" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
            </div>
          </div>
        )}
        <div>
          <div className="label mb-1.5">{mode === "edit" ? "Instruction" : "Prompt"}</div>
          <textarea className="field min-h-28 resize-none" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder={mode === "edit" ? "Make it black with gold stitching" : "A realistic red boxing glove, studio lighting, sharp focus"} />
        </div>
        {h3 ? (
          <div className="space-y-2">
            <div><div className="label mb-1.5">Quality</div>
              <select className="field" value={quality} onChange={(e) => setQuality(e.target.value as "high" | "max")}>
                <option value="max">Max · 4 MP, native 2048×2048 (recommended)</option>
                <option value="high">High · 2.4 MP (a few seconds faster)</option>
              </select></div>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-mute"><input type="checkbox" checked={enhance} onChange={(e) => setEnhance(e.target.checked)} />
              Prompt enhancer (H3 expands your prompt for more detail; turn off for exact wording)</label>
          </div>
        ) : (
          <div>
            <div className="label mb-1.5">Negative prompt</div>
            <input className="field" disabled placeholder="Not supported by Z-Image-Turbo (runs at CFG 1)" />
          </div>
        )}
        {mode === "t2i" && (
          <div>
            <div className="mb-1.5 flex items-center justify-between"><div className="label">{h3 ? "Aspect ratio" : "Resolution"}</div>
              {!h3 && <button className="text-[11px] text-faint underline hover:text-mute" onClick={() => setCustom(!custom)}>{custom ? "Use presets" : "Custom"}</button>}</div>
            {custom && !h3 ? (
              <div className="grid grid-cols-2 gap-2"><input className="field" type="number" step={16} min={256} max={2048} value={w} onChange={(e) => setW(+e.target.value)} /><input className="field" type="number" step={16} min={256} max={2048} value={h} onChange={(e) => setH(+e.target.value)} /></div>
            ) : (
              <div className="grid grid-cols-4 gap-1.5">{ASPECTS.map((a) => <button key={a} onClick={() => setAspect(a)} className={`rounded-lg border px-1 py-1.5 text-xs ${aspect === a ? "border-gold-dim bg-raised text-gold" : "border-line text-mute hover:text-ink"}`}>{a}</button>)}</div>
            )}
          </div>
        )}
        <div className="grid grid-cols-2 gap-3">
          <div><div className="label mb-1.5">Variations</div><select className="field" value={count} onChange={(e) => setCount(+e.target.value)}>{(mode === "t2i" && !h3 ? [1, 2, 3, 4, 6, 8] : [1, 2, 3, 4]).map((n) => <option key={n} value={n}>{n}</option>)}</select></div>
          <div><div className="label mb-1.5">Seed</div><input className="field" placeholder="random" value={seed} onChange={(e) => setSeed(e.target.value.replace(/\D/g, ""))} /></div>
        </div>
        {missing.length > 0 && <div className="flex gap-2 rounded-lg border border-warn/30 bg-warn/10 p-3 text-xs text-warn"><AlertTriangle size={14} className="mt-0.5 shrink-0" /><div>Missing: {missing.map((m: any) => `${m.file} (${m.size_gb} GB)`).join(", ")}. Nothing is downloaded without your approval.</div></div>}
        <button className="btn btn-gold w-full justify-center !py-2.5 text-sm" disabled={running || !prompt.trim() || (mode === "edit" && !ref) || missing.length > 0} onClick={go}>
          {running ? <><Loader2 size={15} className="animate-spin" /> Generating…</> : <><Wand2 size={15} /> {mode === "edit" ? "Apply edit" : "Generate"}</>}
        </button>
        {err && <div className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
      </div>
      <div className="min-h-0 overflow-y-auto p-6">
        {job && <div className="mb-6"><JobProgress job={job} gpu={gpu} onCancel={() => api.cancelJob(job.id)} /></div>}
        <div className="label mb-3">Gallery</div>
        {gallery.length === 0 && !running && <div className="text-sm text-faint">Generated images will appear here.</div>}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {gallery.map((m) => (
            <ImageCard key={m.asset_id} m={m} onUse={(x) => { setRef({ id: x.asset_id!, url: x.url }); setMode("edit"); }}
              onMake3D={async (x) => { try { await api.model3dJob({ asset_id: x.asset_id }); setPage("3d"); } catch (e: any) { setErr(e.message); } }} />
          ))}
        </div>
      </div>
    </Page>
  );
}

export function VideoStudio() {
  const [caps, setCaps] = useState<Record<string, any> | null>(null);
  const [turbo, setTurbo] = useState(true);
  const [prompt, setPrompt] = useState("");
  const [negative, setNegative] = useState("");
  const [resolution, setResolution] = useState("480p");
  const [orientation, setOrientation] = useState("landscape");
  const [duration, setDuration] = useState(4);
  const [fps, setFps] = useState(24);
  const [seed, setSeed] = useState("");
  const [ref, setRef] = useState<{ id: string; url: string } | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [gpu, setGpu] = useState<any>(null);
  const [gallery, setGallery] = useState<Media[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const fi = useRef<HTMLInputElement>(null);
  const running = job?.status === "queued" || job?.status === "running";

  const refresh = useCallback(async () => {
    try {
      const a = await api.assets("video");
      setGallery(a.map((x) => ({ type: "video", asset_id: x.id, url: `/api/assets/${x.id}/file`, path: x.path, seed: x.meta.seed, width: x.meta.width, height: x.meta.height, prompt: x.meta.prompt })));
    } catch { /* ignore */ }
  }, []);
  useEffect(() => { api.capabilities().then(setCaps).catch(() => {}); refresh(); }, [refresh]);
  const active: string = caps?.video?.active ?? "video";      // MiniMax H3 (with sound) when installed, else Wan 2.2 5B
  const h3 = active === "video_h3";
  const cap = caps ? caps[active] : null;

  const upload = async (f?: File) => {
    if (!f) return;
    try { const a = await api.upload(f); setRef({ id: a.id, url: a.url }); } catch (e: any) { setErr(e.message); }
  };
  const go = async () => {
    setErr(null);
    try {
      const j = await api.videoJob({ prompt, negative: h3 ? "" : negative, resolution, orientation, duration, fps: h3 ? 24 : fps, turbo, seed: seed ? Number(seed) : undefined, asset_id: ref?.id });
      setJob(j);
      await watchJob(j.id, (e) => { setJob(e.job); setGpu(e.gpu); if (e.job.status === "done") refresh(); });
    } catch (e: any) { setErr(e.message); }
  };

  const ready = !!cap?.available;
  const sizeLabel = (() => {
    if (h3 && ref) return `${resolution === "720p" ? "0.9" : "0.4"} MP, shaped like the start image`;
    const m: Record<string, [number, number]> = h3
      ? { "480p-landscape": [864, 480], "480p-portrait": [480, 864], "480p-square": [640, 640], "720p-landscape": [1280, 736], "720p-portrait": [736, 1280], "720p-square": [960, 960] }
      : { "480p-landscape": [832, 480], "480p-portrait": [480, 832], "480p-square": [640, 640], "720p-landscape": [1280, 704], "720p-portrait": [704, 1280], "720p-square": [960, 960] };
    const s = m[`${resolution}-${orientation}`]; return `${s[0]}×${s[1]}`;
  })();
  const rate = h3 ? 24 : fps;
  const frames = h3 ? (() => { const f = Math.max(5, Math.round(duration * 24)); return f + (((5 - (f % 17)) % 17) + 17) % 17; })()   // H3: 17k+5 frames
    : Math.max(9, Math.round((duration * fps) / 4) * 4 + 1);                                                                          // Wan: 4n+1 frames
  const durations = h3 ? [2, 3, 4, 5, 6, 8, 10] : [2, 3, 4, 5, 6, 8];
  useEffect(() => { if (!durations.includes(duration)) setDuration(8); }, [h3]);   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Page icon={Film} title="Video Generation" sub={`${caps?.video?.active_name ?? "Wan 2.2 5B"} via Davency · text → video, image → video${h3 ? " · with sound" : ""}`}>
      <div className="min-h-0 space-y-4 overflow-y-auto border-r-2 border-line bg-panel p-4">
        {!ready && cap && (
          <div className="flex gap-2 border border-warn/40 rounded-lg bg-warn/10 p-3 text-xs text-warn"><AlertTriangle size={14} className="mt-0.5 shrink-0" />
            <div>The video model is not fully installed. Missing: {cap.missing.map((m: any) => `${m.file} (${m.size_gb} GB)`).join(", ")}.</div></div>
        )}
        <div>
          <div className="label mb-1.5">Start image (optional, makes it image → video)</div>
          <div className="relative flex h-32 cursor-pointer items-center justify-center overflow-hidden rounded-lg border border-dashed border-line hover:border-gold" onClick={() => fi.current?.click()}
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); upload(e.dataTransfer.files[0]); }}>
            {ref ? <><img src={ref.url} className="h-full w-full object-contain" /><button className="absolute right-2 top-2 rounded-lg bg-black/70 p-1" onClick={(e) => { e.stopPropagation(); setRef(null); }}><X size={13} /></button></>
              : <div className="text-center text-xs text-faint"><Upload size={18} className="mx-auto mb-1" />Drop / click to add a start image<br />or leave empty for text → video</div>}
            <input ref={fi} hidden type="file" accept="image/*" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
          </div>
        </div>
        <div>
          <div className="label mb-1.5">Prompt</div>
          <textarea className="field min-h-28 resize-none" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="A soldier walks through a destroyed city at dusk, dust in the air, cinematic, slow camera push-in" />
        </div>
        {h3 ? (
          <div className="text-[11px] text-faint">H3 makes the sound too: describe dialogue, effects and music in the prompt.</div>
        ) : (
          <div>
            <div className="label mb-1.5">Negative prompt (optional)</div>
            <input className="field" value={negative} onChange={(e) => setNegative(e.target.value)} placeholder="Leave empty to use the model's built-in default" />
          </div>
        )}
        <div className="grid grid-cols-2 gap-3">
          <div><div className="label mb-1.5">Resolution</div><select className="field" value={resolution} onChange={(e) => setResolution(e.target.value)}><option value="480p">480p (fast)</option><option value="720p">720p (slow)</option></select></div>
          <div><div className="label mb-1.5">Shape</div><select className="field" value={orientation} disabled={h3 && !!ref} onChange={(e) => setOrientation(e.target.value)}><option value="landscape">Landscape</option><option value="portrait">Portrait</option><option value="square">Square</option></select></div>
          <div><div className="label mb-1.5">Duration</div><select className="field" value={duration} onChange={(e) => setDuration(+e.target.value)}>{durations.map((d) => <option key={d} value={d}>{d} s</option>)}</select></div>
          {h3 ? (
            <div><div className="label mb-1.5">Speed</div><select className="field" value={turbo ? "turbo" : "full"} onChange={(e) => setTurbo(e.target.value === "turbo")}><option value="turbo">Turbo · 8 steps</option><option value="full">Full · 20 steps (slower)</option></select></div>
          ) : (
            <div><div className="label mb-1.5">Frame rate</div><select className="field" value={fps} onChange={(e) => setFps(+e.target.value)}><option value={24}>24 fps (native)</option><option value={16}>16 fps</option></select></div>
          )}
        </div>
        <div><div className="label mb-1.5">Seed</div><input className="field" placeholder="random" value={seed} onChange={(e) => setSeed(e.target.value.replace(/\D/g, ""))} /></div>
        <div className="text-[11px] text-faint">{sizeLabel} · {frames} frames · {duration}s at {rate} fps{h3 ? " · with sound" : ""}</div>
        <button className="btn btn-gold w-full justify-center !py-2.5 text-sm" disabled={running || !ready || prompt.trim().length < 3} onClick={go}>
          {running ? <><Loader2 size={15} className="animate-spin" /> Generating…</> : <><Sparkles size={15} /> {ref ? "Animate image" : "Generate video"}</>}
        </button>
        {err && <div className="border border-bad/40 rounded-lg bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
      </div>
      <div className="min-h-0 overflow-y-auto p-6">
        {job && <div className="mb-6"><JobProgress job={job} gpu={gpu} onCancel={() => api.cancelJob(job.id)} /></div>}
        <div className="label mb-3">Videos</div>
        {gallery.length === 0 && !running && <div className="text-sm text-faint">Generated videos will appear here with a player and a download button.</div>}
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">{gallery.map((m) => <VideoCard key={m.asset_id} m={m} />)}</div>
      </div>
    </Page>
  );
}