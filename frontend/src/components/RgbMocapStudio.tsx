import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, CircleStop, Eye, Film, Loader2, Pause, Play, Radio, Save, Sparkles, Trash2, Upload, Video, Wand2 } from "lucide-react";
import { CharacterPicker, useCharacters } from "./Mesh2MotionStudio";
import { MocapScene } from "./anim/MocapScene";
import ExportPanel from "./anim/ExportPanel";
import BoneMapPanel from "./anim/BoneMapPanel";
import { createLandmarker, draw2D, hipCenter, pickPerson, resample, toFrame, trackVideo, type Delegate, type Frame, type ModelKind } from "../lib/pose";
import { ago } from "./settings/parts";

// RGB MOCAP: motion capture from a video or the webcam with MediaPipe Pose (in the browser, GPU), cleaned and retargeted onto a God's Eye
// character in Blender (a new version each time). Shares its characters with Mesh2Motion Studio.
async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const t = await r.text();
  let b: any = null;
  try { b = t ? JSON.parse(t) : null; } catch { b = t; }
  if (!r.ok) throw new Error((b && (b.detail || b.error)) || r.statusText);
  return b as T;
}
type Cfg = { model: ModelKind; delegate: Delegate; persons: number; fps: number };
type Tab = "video" | "webcam" | "cameras" | "prompt";

export default function RgbMocapStudio() {
  const { list, reload } = useCharacters();
  const [sel, setSel] = useState<string | null>(null);
  const [ch, setCh] = useState<any>(null);
  const [tab, setTab] = useState<Tab>("video");
  const [status, setStatus] = useState<any>(null);
  const [cfg, setCfg] = useState<Cfg>({ model: "heavy", delegate: "GPU", persons: 2, fps: 30 });
  const [charNote, setCharNote] = useState("");
  const sceneEl = useRef<HTMLDivElement>(null);
  const scene = useRef<MocapScene | null>(null);
  const [preview, setPreview] = useState<{ v?: number; clip?: string; track?: any; name?: string } | null>(null);
  const [time, setTime] = useState({ t: 0, d: 0 });
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);

  useEffect(() => { call("/api/mocap/status").then(setStatus).catch(() => {}); }, []);
  const loadCh = useCallback(async (id: string) => { const c = await call(`/api/characters/${id}`); setCh(c); return c; }, []);
  useEffect(() => { if (sel) loadCh(sel); else setCh(null); setPreview(null); }, [sel, loadCh]);
  useEffect(() => {
    if (!sceneEl.current) return;
    const s = new MocapScene(sceneEl.current);
    s.onTime = (t, d) => setTime({ t, d });
    scene.current = s;
    return () => { s.dispose(); scene.current = null; };
  }, []);
  // the character in the 3D view: the current version (rigged), or the version being previewed
  useEffect(() => {
    const s = scene.current;
    if (!s) return;
    if (!sel || !ch) { s.loadCharacter(null); setCharNote(""); return; }
    const which = preview?.v ? `v${preview.v}` : ch.current ? "current" : "original";
    s.loadCharacter(`/api/characters/${sel}/file/${which}?t=${ch.updated}`).then(() => {
      if (!s.retarget || s.retarget.missing.length) setCharNote(s.retarget ? `Live retarget needs these bones: ${s.retarget.missing.join(", ")} (rig the character in Mesh2Motion, or map bones below)` : "");
      else setCharNote("");
      if (preview?.clip) { const n = s.play(preview.clip); setPlaying(!!n); }
      if (preview?.track) { s.playTrack(preview.track); setPlaying(true); }
    }).catch((e) => setCharNote("Could not load the character: " + e.message));
  }, [sel, ch?.updated, preview?.v, preview?.clip, preview?.track]);
  useEffect(() => { if (scene.current) scene.current.speed = speed; }, [speed]);

  const mpReady = status?.mediapipe?.[cfg.model];
  return (
    <div className="flex min-w-0 flex-1">
      <aside className="flex w-64 shrink-0 flex-col gap-3 overflow-auto border-r border-line p-3">
        <div className="flex items-center gap-2"><Radio size={16} className="text-gold" /><span className="text-[14px] font-medium">RGB Mocap</span></div>
        <CharacterPicker list={list} sel={sel} onSel={setSel} onImported={(c) => { reload(); setSel(c.id); }} />
        <div>
          <div className="label mb-1">Pose model</div>
          <div className="grid grid-cols-2 gap-1">
            <select className="input !py-1 !text-[11.5px]" value={cfg.model} onChange={(e) => setCfg({ ...cfg, model: e.target.value as ModelKind })}>
              <option value="heavy">Heavy (most accurate)</option><option value="full">Full</option><option value="lite">Lite (fastest)</option></select>
            <select className="input !py-1 !text-[11.5px]" value={cfg.delegate} onChange={(e) => setCfg({ ...cfg, delegate: e.target.value as Delegate })}>
              <option value="GPU">GPU</option><option value="CPU">CPU</option></select>
            <label className="col-span-2 flex items-center gap-1 text-[11.5px] text-faint">People to look for
              <input type="number" min={1} max={5} className="input w-14 !py-0.5 !text-[11.5px]" value={cfg.persons} onChange={(e) => setCfg({ ...cfg, persons: Math.max(1, Math.min(5, +e.target.value || 1)) })} /></label>
          </div>
          {status && !mpReady && <div className="mt-1 text-[11.5px] text-warn">The {cfg.model} model is not downloaded: Settings &gt; Dependencies &gt; MediaPipe Pose.</div>}
          <div className="mt-1 text-[10.5px] text-faint">MediaPipe Pose Landmarker (Google, Apache-2.0): 33 landmarks per person, 2D in the image and 3D in metres. One camera measures depth only approximately; every point carries its confidence.</div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center gap-1 border-b border-line px-3 py-1.5">
          {([["video", "Video", Film], ["webcam", "Live webcam", Camera], ["cameras", "Several cameras", Video], ["prompt", "Prompt to motion", Sparkles]] as const).map(([id, label, Icon]) => (
            <button key={id} onClick={() => setTab(id)} className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-[12px] ${tab === id ? "bg-gold text-[color:var(--on-accent)]" : "text-mute hover:bg-raised"}`}><Icon size={13} />{label}</button>))}
          {charNote && <span className="ml-2 text-[11.5px] text-warn">{charNote}</span>}
        </div>
        <div className="@container min-h-0 flex-1">
        <div className="flex h-full flex-col @3xl:flex-row">
          <div className="min-h-0 flex-1 overflow-auto @3xl:border-r @3xl:border-line">
            {!sel ? <div className="p-6 text-[13px] text-mute">Pick or import a character first: the captured motion is retargeted onto it.</div>
              : tab === "video" ? <VideoCapture cfg={cfg} scene={scene} cid={sel} onSaved={() => loadCh(sel)} ready={!!mpReady} />
                : tab === "webcam" ? <WebcamCapture cfg={cfg} scene={scene} cid={sel} onSaved={() => loadCh(sel)} ready={!!mpReady} />
                  : tab === "cameras" ? <CamerasCapture cfg={cfg} cid={sel} onSaved={() => loadCh(sel)} ready={!!mpReady} />
                    : <PromptCapture cid={sel} ch={ch} status={status} onSaved={() => loadCh(sel)} />}
          </div>
          <div className="relative h-[45%] min-h-[240px] shrink-0 border-t border-line @3xl:h-auto @3xl:flex-1 @3xl:border-t-0">
            <div ref={sceneEl} className="absolute inset-0" />
            <div className="pointer-events-none absolute left-2 top-2 text-[11px] text-faint">{preview?.track ? `Motion before baking (blue skeleton): ${preview.name}` : preview ? `Preview: v${preview.v} · ${preview.clip}` : "Character (live retarget) · landmarks on the left"}</div>
          </div>
        </div>
        </div>
        {preview && (
          <div className="flex items-center gap-2 border-t border-line px-3 py-1.5 text-[12px]">
            <button className="btn-ghost btn !p-1" onClick={() => { const s = scene.current; if (!s) return; s.playing = !s.playing; setPlaying(s.playing); }}>{playing ? <Pause size={14} /> : <Play size={14} />}</button>
            <input type="range" className="flex-1" min={0} max={time.d || 1} step={0.001} value={time.t} onChange={(e) => { const s = scene.current; if (s) { s.playing = false; setPlaying(false); s.setTime(+e.target.value); } }} />
            <span className="w-24 text-right tabular-nums text-faint">{time.t.toFixed(2)} / {time.d.toFixed(2)} s</span>
            <select className="input !py-0.5 !text-[11px]" value={speed} onChange={(e) => setSpeed(+e.target.value)}>{[0.25, 0.5, 1, 1.5, 2].map((v) => <option key={v} value={v}>{v}×</option>)}</select>
            <button className="btn-ghost btn !py-0.5 text-[11px]" onClick={() => setPreview(null)}>Back to live</button>
          </div>)}
      </div>

      {ch && <MotionsPanel ch={ch} reloadCh={() => loadCh(ch.id).then(() => reload())} onPreview={(v, clip) => setPreview({ v, clip })}
        onPreviewTrack={(track, name) => setPreview({ track, name })} />}
    </div>
  );
}

// ------------------------------------------------------------------ video
function VideoCapture({ cfg, scene, cid, onSaved, ready }: { cfg: Cfg; scene: React.RefObject<MocapScene | null>; cid: string; onSaved: () => void; ready: boolean }) {
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [err, setErr] = useState("");
  const [range, setRange] = useState<[number, number]>([0, 0]);
  const [fps, setFps] = useState(30);
  const [prog, setProg] = useState<{ i: number; n: number; rate: number } | null>(null);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [model, setModel] = useState("");
  const [cur, setCur] = useState(0);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyConv, setBusyConv] = useState(false);
  const vid = useRef<HTMLVideoElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const stop = useRef(false);
  const pick = useRef<{ x: number; y: number } | null>(null);
  const fin = useRef<HTMLInputElement>(null);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  const open = (f: File) => { setFile(f); setErr(""); setFrames([]); setName(f.name.replace(/\.[^.]+$/, "")); setUrl(URL.createObjectURL(f)); pick.current = null; };
  const convert = async () => {
    if (!file) return;
    setBusyConv(true); setErr("");
    try {
      const fd = new FormData(); fd.append("file", file);
      const r = await fetch("/api/mocap/transcode", { method: "POST", body: fd });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      const blob = await r.blob();
      const f2 = new File([blob], file.name.replace(/\.[^.]+$/, "") + ".mp4", { type: "video/mp4" });
      open(f2);
    } catch (e: any) { setErr(e.message); } finally { setBusyConv(false); }
  };
  const seek = (v: HTMLVideoElement, t: number) => new Promise<void>((res) => { v.addEventListener("seeked", () => res(), { once: true }); v.currentTime = t; });
  const run = async () => {
    const v = vid.current, c = cv.current;
    if (!v || !c) return;
    stop.current = false; setErr(""); setFrames([]);
    let lmk;
    try { lmk = await createLandmarker(cfg.model, cfg.delegate, cfg.persons, "VIDEO"); } catch (e: any) { setErr("Could not start MediaPipe: " + e.message); return; }
    setModel(lmk.model);
    v.pause();
    const [t0, t1] = range;
    const n = Math.max(1, Math.floor((t1 - t0) * fps) + 1);
    const out: Frame[] = [];
    let target = pick.current;
    const ctx = c.getContext("2d")!;
    const start = performance.now();
    for (let i = 0; i < n && !stop.current; i++) {
      const t = t0 + i / fps;
      await seek(v, Math.min(t, v.duration - 1e-3));
      const r = lmk.lm.detectForVideo(v, Math.round(t * 1000) + 1);
      const k = pickPerson(r as any, target);
      const f = toFrame(r as any, k, t * 1000);
      if (f.world) target = hipCenter(f);
      out.push(f);
      c.width = v.videoWidth; c.height = v.videoHeight;
      draw2D(ctx, r as any, k, c.width, c.height);
      scene.current?.showLandmarks(f.world);
      scene.current?.pose(f.world);
      if (i % 3 === 0) setProg({ i: i + 1, n, rate: (i + 1) / ((performance.now() - start) / 1000) });
    }
    lmk.lm.close();
    setProg(null);
    setFrames(out); setCur(0);
  };
  const show = (i: number) => {
    const f = frames[i];
    setCur(i);
    if (!f) return;
    scene.current?.showLandmarks(f.world);
    scene.current?.pose(f.world);
    const v = vid.current, c = cv.current;
    if (v && c) seek(v, f.t / 1000).then(() => {
      const ctx = c.getContext("2d")!;
      ctx.clearRect(0, 0, c.width, c.height);
      if (f.image) draw2D(ctx, { landmarks: [f.image.map((p) => ({ x: p[0], y: p[1], z: 0, visibility: p[2] }))], worldLandmarks: [] }, 0, c.width, c.height);
    });
  };
  const save = async () => {
    const v = vid.current;
    if (!v || !frames.length) return;
    setSaving(true); setErr("");
    try {
      const fd = new FormData();
      fd.append("meta", JSON.stringify({ name: name || "video capture", source: "video", model, format: "mediapipe", fps, image_size: [v.videoWidth, v.videoHeight],
        settings: { range, persons: cfg.persons, model: cfg.model, delegate: cfg.delegate } }));
      fd.append("track", new Blob([JSON.stringify({ world: frames.map((f) => f.world), image: frames.map((f) => f.image) })], { type: "application/json" }), "track.json");
      if (file) fd.append("video", file, file.name);
      await call(`/api/characters/${cid}/motions`, { method: "POST", body: fd });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  };
  const found = frames.filter((f) => f.world).length;
  return (
    <div className="space-y-2 p-3">
      <input ref={fin} type="file" hidden accept="video/mp4,video/quicktime,video/x-msvideo,video/webm,.mp4,.mov,.avi,.webm,.mkv" onChange={(e) => { const f = e.target.files?.[0]; if (f) open(f); e.target.value = ""; }} />
      <div className="flex flex-wrap items-center gap-1">
        <button className="btn !py-1 text-xs" onClick={() => fin.current?.click()}><Upload size={13} /> Open video (MP4, MOV, AVI, WebM)</button>
        {file && <span className="truncate text-[11.5px] text-faint">{file.name} · {(file.size / 1e6).toFixed(1)} MB</span>}
      </div>
      {url && (
        <div className="relative w-full bg-black">
          <video ref={vid} src={url} className="block w-full" controls={!prog} muted playsInline
            onLoadedMetadata={(e) => { const d = e.currentTarget.duration; setRange([0, Math.round(d * 100) / 100]); }}
            onError={() => setErr("The browser cannot decode this video (common for AVI and some MOV files). Convert it to MP4 first.")} />
          <canvas ref={cv} className="absolute inset-0 h-full w-full cursor-crosshair" style={{ pointerEvents: prog ? "none" : "auto" }}
            title="Click a person to track that person"
            onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); pick.current = { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height }; }} />
        </div>)}
      {err && <div className="text-[12px] text-bad">{err} {err.includes("Convert") && <button className="btn !py-0.5 text-[11px]" disabled={busyConv} onClick={convert}>{busyConv ? <Loader2 size={12} className="animate-spin" /> : null} Convert to MP4</button>}</div>}
      {url && (
        <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-faint">
          <label>From <input type="number" step={0.1} min={0} className="input w-16 !py-0.5 !text-[11.5px]" value={range[0]} onChange={(e) => setRange([+e.target.value, range[1]])} /> s</label>
          <label>to <input type="number" step={0.1} min={0} className="input w-16 !py-0.5 !text-[11.5px]" value={range[1]} onChange={(e) => setRange([range[0], +e.target.value])} /> s</label>
          <label>at <select className="input !py-0.5 !text-[11.5px]" value={fps} onChange={(e) => setFps(+e.target.value)}>{[15, 24, 25, 30, 50, 60].map((v) => <option key={v} value={v}>{v} fps</option>)}</select></label>
          {!prog ? <button className="btn !py-1 text-xs" disabled={!ready} onClick={run}><Video size={13} /> Track motion</button>
            : <button className="btn !py-1 text-xs" onClick={() => { stop.current = true; }}><CircleStop size={13} /> Stop</button>}
          <span>Click a person in the video first to choose who is tracked (otherwise the largest).</span>
        </div>)}
      {prog && (
        <div>
          <div className="h-1.5 w-full overflow-hidden rounded bg-raised"><div className="h-full bg-gold" style={{ width: `${(prog.i / prog.n) * 100}%` }} /></div>
          <div className="mt-0.5 text-[11px] text-faint">Frame {prog.i} / {prog.n} · {prog.rate.toFixed(1)} frames/s · about {Math.ceil((prog.n - prog.i) / Math.max(0.1, prog.rate))} s left</div>
        </div>)}
      {frames.length > 0 && (
        <div className="space-y-1.5 rounded-lg border border-line p-2">
          <div className="text-[12px]">{frames.length} frames · person found in {found} ({Math.round((found / frames.length) * 100)}%) · {model}</div>
          <input type="range" className="w-full" min={0} max={frames.length - 1} value={cur} onChange={(e) => show(+e.target.value)} />
          <div className="flex items-center gap-1">
            <input className="input min-w-0 flex-1 !py-1 !text-[12px]" value={name} onChange={(e) => setName(e.target.value)} placeholder="Motion name" />
            <button className="btn !py-1 text-xs" disabled={saving || !found} onClick={save}>{saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save motion</button>
          </div>
          <div className="text-[10.5px] text-faint">Saved with the source video under the character. Apply it from the Motions panel: it is cleaned, smoothed and retargeted in Blender as a new version.</div>
        </div>)}
    </div>
  );
}

// ------------------------------------------------------------------ webcam
function WebcamCapture({ cfg, scene, cid, onSaved, ready }: { cfg: Cfg; scene: React.RefObject<MocapScene | null>; cid: string; onSaved: () => void; ready: boolean }) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [dev, setDev] = useState("");
  const [on, setOn] = useState(false);
  const [err, setErr] = useState("");
  const [stats, setStats] = useState({ fps: 0, ms: 0, latency: null as number | null, person: false, model: "" });
  const [live, setLive] = useState(true);
  const [rec, setRec] = useState(false);
  const [recorded, setRecorded] = useState<{ frames: Frame[]; video: Blob | null; size: [number, number] } | null>(null);
  const [name, setName] = useState("webcam take");
  const [saving, setSaving] = useState(false);
  const vid = useRef<HTMLVideoElement>(null);
  const cv = useRef<HTMLCanvasElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const lmk = useRef<any>(null);
  const recFrames = useRef<Frame[]>([]);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const recOn = useRef(false);
  const liveOn = useRef(true);
  useEffect(() => { liveOn.current = live; }, [live]);
  const stopCam = () => {
    stream.current?.getTracks().forEach((t) => t.stop()); stream.current = null;
    lmk.current?.lm.close(); lmk.current = null; setOn(false);
    scene.current?.pose(null); scene.current?.showLandmarks(null);
  };
  useEffect(() => () => stopCam(), []);
  const start = async () => {
    setErr("");
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { deviceId: dev ? { exact: dev } : undefined, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
      stream.current = s;
      setDevices((await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput"));
      const v = vid.current!;
      v.srcObject = s; await v.play();
      lmk.current = await createLandmarker(cfg.model, cfg.delegate, cfg.persons, "VIDEO");
      setOn(true);
      let n = 0, t0 = performance.now(), last = -1, target: { x: number; y: number } | null = null;
      const step = (now: number, meta: any) => {
        if (!stream.current || !lmk.current) return;
        const a = performance.now();
        const ts = Math.max(last + 1, Math.round(now));
        last = ts;
        const r = lmk.current.lm.detectForVideo(v, ts);
        const b = performance.now();
        const k = pickPerson(r, target);
        const f = toFrame(r, k, ts);
        target = f.world ? hipCenter(f) : target;
        const c = cv.current;
        if (c) { c.width = v.videoWidth; c.height = v.videoHeight; draw2D(c.getContext("2d")!, r, k, c.width, c.height); }
        scene.current?.showLandmarks(f.world);
        if (liveOn.current) scene.current?.pose(f.world); else scene.current?.pose(null);
        if (recOn.current) recFrames.current.push(f);
        n++;
        if (b - t0 > 500) {
          setStats({ fps: (n * 1000) / (b - t0), ms: b - a, latency: meta?.captureTime ? b - meta.captureTime : null, person: !!f.world, model: lmk.current.model });
          n = 0; t0 = b;
        }
        v.requestVideoFrameCallback(step);
      };
      v.requestVideoFrameCallback(step);
    } catch (e: any) { setErr(e.message || String(e)); stopCam(); }
  };
  const toggleRec = () => {
    if (!rec) {
      recFrames.current = []; chunks.current = [];
      try {
        const mr = new MediaRecorder(stream.current!, { mimeType: "video/webm" });
        mr.ondataavailable = (e) => chunks.current.push(e.data);
        mr.start(1000); recorder.current = mr;
      } catch { recorder.current = null; }
      recOn.current = true; setRec(true); setRecorded(null);
    } else {
      recOn.current = false; setRec(false);
      const v = vid.current!;
      const done = () => setRecorded({ frames: resample(recFrames.current, 30), video: chunks.current.length ? new Blob(chunks.current, { type: "video/webm" }) : null, size: [v.videoWidth, v.videoHeight] });
      if (recorder.current) { recorder.current.onstop = done; recorder.current.stop(); } else done();
    }
  };
  const save = async () => {
    if (!recorded) return;
    setSaving(true); setErr("");
    try {
      const fd = new FormData();
      fd.append("meta", JSON.stringify({ name, source: "webcam", model: stats.model, format: "mediapipe", fps: 30, image_size: recorded.size, settings: { persons: cfg.persons, model: cfg.model } }));
      fd.append("track", new Blob([JSON.stringify({ world: recorded.frames.map((f) => f.world), image: recorded.frames.map((f) => f.image) })], { type: "application/json" }), "track.json");
      if (recorded.video) fd.append("video", recorded.video, "webcam.webm");
      await call(`/api/characters/${cid}/motions`, { method: "POST", body: fd });
      setRecorded(null); onSaved();
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  };
  return (
    <div className="space-y-2 p-3">
      <div className="flex flex-wrap items-center gap-1">
        {!on ? <button className="btn !py-1 text-xs" disabled={!ready} onClick={start}><Camera size={13} /> Start camera</button>
          : <button className="btn !py-1 text-xs" onClick={stopCam}><CircleStop size={13} /> Stop camera</button>}
        {devices.length > 1 && <select className="input !py-1 !text-[11.5px]" value={dev} onChange={(e) => setDev(e.target.value)}><option value="">Default camera</option>{devices.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || d.deviceId.slice(0, 8)}</option>)}</select>}
        <label className="flex items-center gap-1 text-[11.5px] text-mute"><input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> Retarget live onto the character</label>
        {on && <button className={`btn !py-1 text-xs ${rec ? "!border-bad !text-bad" : ""}`} onClick={toggleRec}>{rec ? <CircleStop size={13} /> : <span className="inline-block h-2.5 w-2.5 rounded-full bg-bad" />} {rec ? "Stop recording" : "Record"}</button>}
      </div>
      <div className="relative w-full bg-black">
        <video ref={vid} className="block w-full -scale-x-100" muted playsInline />
        <canvas ref={cv} className="absolute inset-0 h-full w-full -scale-x-100" />
        {on && !stats.person && <div className="absolute left-2 top-2 rounded bg-black/70 px-2 py-0.5 text-[12px] text-warn">No person detected: the character stays at rest</div>}
      </div>
      {on && <div className="flex flex-wrap gap-3 text-[11.5px] text-faint">
        <span>{stats.fps.toFixed(1)} results/s</span><span>model time {stats.ms.toFixed(0)} ms</span>
        <span>{stats.latency != null ? `camera-to-result ${stats.latency.toFixed(0)} ms` : "camera latency: not reported by this camera"}</span>
        <span>{stats.model}</span>{rec && <span className="text-bad">● recording {recFrames.current.length} frames</span>}</div>}
      {err && <div className="text-[12px] text-bad">{err}</div>}
      {recorded && (
        <div className="space-y-1 rounded-lg border border-line p-2 text-[12px]">
          <div>{recorded.frames.length} frames at 30 fps ({(recorded.frames.length / 30).toFixed(1)} s) · person in {recorded.frames.filter((f) => f.world).length}</div>
          <div className="flex items-center gap-1">
            <input className="input min-w-0 flex-1 !py-1 !text-[12px]" value={name} onChange={(e) => setName(e.target.value)} />
            <button className="btn !py-1 text-xs" disabled={saving} onClick={save}>{saving ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save motion</button>
            <button className="btn-ghost btn !py-1 text-xs" onClick={() => setRecorded(null)}>Discard</button>
          </div>
        </div>)}
      <div className="text-[10.5px] text-faint">The camera image stays on this PC: MediaPipe runs in this browser tab. The view is mirrored like a mirror; the motion is not.</div>
    </div>
  );
}

// ------------------------------------------------------------------ several cameras
function CamerasCapture({ cfg, cid, onSaved, ready }: { cfg: Cfg; cid: string; onSaved: () => void; ready: boolean }) {
  const [cals, setCals] = useState<any[]>([]);
  const [cal, setCal] = useState("");
  const [calDetail, setCalDetail] = useState<any>(null);
  const [board, setBoard] = useState({ cols: 9, rows: 6, square_mm: 40 });
  const [calVids, setCalVids] = useState<(File | null)[]>([null, null]);
  const [calBusy, setCalBusy] = useState(false);
  const [vids, setVids] = useState<(File | null)[]>([]);
  const [sync, setSync] = useState<"auto" | "manual" | "none">("auto");
  const [offs, setOffs] = useState<number[]>([]);
  const [fps, setFps] = useState(30);
  const [prog, setProg] = useState<string>("");
  const [name, setName] = useState("cameras take");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const stop = useRef(false);
  const loadCals = () => call("/api/mocap/calibrations").then((r) => setCals(r.calibrations)).catch(() => {});
  useEffect(() => { loadCals(); }, []);
  useEffect(() => {
    if (!cal) { setCalDetail(null); return; }
    call(`/api/mocap/calibrations/${cal}`).then((c) => { setCalDetail(c); setVids(c.cameras.map(() => null)); setOffs(c.cameras.map(() => 0)); }).catch(() => setCalDetail(null));
  }, [cal]);
  const calibrate = async () => {
    setCalBusy(true); setErr("");
    try {
      const fd = new FormData();
      calVids.forEach((f) => f && fd.append("videos", f, f.name));
      fd.append("cols", String(board.cols)); fd.append("rows", String(board.rows)); fd.append("square_mm", String(board.square_mm));
      const c = await call("/api/mocap/calibrations", { method: "POST", body: fd });
      await loadCals(); setCal(c.id);
    } catch (e: any) { setErr(e.message); } finally { setCalBusy(false); }
  };
  const importJson = async (f: File) => {
    setErr("");
    try { const c = await call("/api/mocap/calibrations/import", { method: "POST", headers: { "Content-Type": "application/json" }, body: await f.text() }); await loadCals(); setCal(c.id); }
    catch (e: any) { setErr(e.message); }
  };
  const run = async () => {
    if (!calDetail) return;
    stop.current = false; setErr(""); setRes(null);
    try {
      const tracks: any[] = [];
      let model = "";
      for (let i = 0; i < vids.length; i++) {
        const url = URL.createObjectURL(vids[i]!);
        try {
          const r = await trackVideo(url, { ...cfg, fps }, (k, n, rate) => setProg(`Camera ${i + 1}/${vids.length}: frame ${k}/${n} · ${rate.toFixed(1)} frames/s`), () => stop.current);
          tracks.push(r.frames.map((f) => f.image));
          model = r.model;
        } finally { URL.revokeObjectURL(url); }
        if (stop.current) { setProg(""); return; }
      }
      setProg("Triangulating…");
      const r = await call(`/api/characters/${cid}/motions/multicam`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, calibration: cal, fps, model, tracks, offsets: sync === "auto" ? "auto" : sync === "manual" ? offs : null }) });
      setRes(r); onSaved();
    } catch (e: any) { setErr(e.message); } finally { setProg(""); }
  };
  const nCam = calDetail?.cameras.length ?? 0;
  return (
    <div className="space-y-3 p-3 text-[12px]">
      <div className="space-y-1 rounded-lg border border-line p-2">
        <div className="label">1 · Calibration</div>
        <select className="input w-full !py-1 !text-[12px]" value={cal} onChange={(e) => setCal(e.target.value)}>
          <option value="">Choose a calibration…</option>
          {cals.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.cameras} cameras · {c.source}{c.rms_px?.[0] != null ? ` · ${c.rms_px.join(" / ")} px` : ""}</option>)}
        </select>
        {calDetail && <div className="text-[11px] text-faint">{calDetail.cameras.map((c: any, i: number) => `camera ${i + 1}: ${c.size?.join("×") ?? "?"}${c.rms_px != null ? `, error ${c.rms_px} px` : ""}${c.baseline_m != null ? `, ${c.baseline_m} m from camera 1` : ""}`).join(" · ")}</div>}
        <details>
          <summary className="cursor-pointer text-[11.5px] text-mute">New calibration from checkerboard videos</summary>
          <div className="mt-1 space-y-1">
            <div className="text-[11px] text-faint">Print a checkerboard, film it with every camera at the same time while moving it slowly through the space (tilt it, fill the picture). Enter its inner corners (not squares) and one square's size.</div>
            <div className="flex flex-wrap gap-2 text-[11.5px] text-faint">
              <label>Inner corners <input type="number" className="input w-12 !py-0.5" value={board.cols} onChange={(e) => setBoard({ ...board, cols: +e.target.value })} /> × <input type="number" className="input w-12 !py-0.5" value={board.rows} onChange={(e) => setBoard({ ...board, rows: +e.target.value })} /></label>
              <label>Square <input type="number" className="input w-14 !py-0.5" value={board.square_mm} onChange={(e) => setBoard({ ...board, square_mm: +e.target.value })} /> mm</label>
            </div>
            {calVids.map((f, i) => (
              <label key={i} className="flex items-center gap-1 text-[11.5px]">Camera {i + 1}
                <input type="file" accept="video/*,.avi,.mov,.mkv" className="text-[11px]" onChange={(e) => { const a = [...calVids]; a[i] = e.target.files?.[0] ?? null; setCalVids(a); }} />{f && <span className="text-faint">{(f.size / 1e6).toFixed(0)} MB</span>}</label>))}
            <div className="flex gap-1">
              {calVids.length < 4 && <button className="btn-ghost btn !py-0.5 text-[11px]" onClick={() => setCalVids([...calVids, null])}>+ camera</button>}
              {calVids.length > 2 && <button className="btn-ghost btn !py-0.5 text-[11px]" onClick={() => setCalVids(calVids.slice(0, -1))}>− camera</button>}
              <button className="btn !py-1 text-xs" disabled={calBusy || calVids.some((f) => !f)} onClick={calibrate}>{calBusy ? <Loader2 size={13} className="animate-spin" /> : null} Calibrate</button>
            </div>
            {calBusy && <div className="text-[11px] text-faint">Finding the board in every frame and solving the cameras (OpenCV)…</div>}
          </div>
        </details>
        <label className="flex items-center gap-1 text-[11.5px] text-mute">Or import known camera matrices (JSON)
          <input type="file" accept=".json,application/json" className="text-[11px]" onChange={(e) => { const f = e.target.files?.[0]; if (f) importJson(f); e.target.value = ""; }} /></label>
      </div>
      {calDetail && (
        <div className="space-y-1 rounded-lg border border-line p-2">
          <div className="label">2 · The take: one video per camera</div>
          {vids.map((f, i) => (
            <div key={i} className="flex flex-wrap items-center gap-1 text-[11.5px]">Camera {i + 1}
              <input type="file" accept="video/*,.avi,.mov,.mkv" className="text-[11px]" onChange={(e) => { const a = [...vids]; a[i] = e.target.files?.[0] ?? null; setVids(a); }} />
              {sync === "manual" && <label className="text-faint">starts <input type="number" className="input w-14 !py-0.5" value={offs[i] ?? 0} onChange={(e) => { const a = [...offs]; a[i] = +e.target.value; setOffs(a); }} /> frames later</label>}
            </div>))}
          <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-faint">
            <label>Sync <select className="input !py-0.5 !text-[11.5px]" value={sync} onChange={(e) => setSync(e.target.value as any)}><option value="auto">automatic (from the motion)</option><option value="manual">by hand (frames)</option><option value="none">already in sync</option></select></label>
            <label>at <select className="input !py-0.5 !text-[11.5px]" value={fps} onChange={(e) => setFps(+e.target.value)}>{[24, 25, 30, 50, 60].map((v) => <option key={v} value={v}>{v} fps</option>)}</select></label>
            <input className="input min-w-0 flex-1 !py-0.5 !text-[11.5px]" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          {!prog ? <button className="btn !py-1 text-xs" disabled={!ready || vids.some((f) => !f) || nCam < 2} onClick={run}><Video size={13} /> Track every camera and triangulate</button>
            : <div className="flex items-center gap-2"><Loader2 size={13} className="animate-spin" /><span className="text-faint">{prog}</span><button className="btn-ghost btn !py-0.5 text-[11px]" onClick={() => { stop.current = true; }}>Stop</button></div>}
        </div>)}
      {err && <div className="text-bad">{err}</div>}
      {res && <div className="space-y-0.5 rounded-lg border border-line p-2 text-[11.5px] text-mute">
        <div className="text-ok">Saved motion "{res.motion.name}": {res.motion.frames} frames, real 3D positions</div>
        <div>Reprojection error {res.report.mean_reprojection_px} px · sync {res.report.sync} (offsets {res.report.offsets.join(", ")}) · floor from {res.report.up_from}</div>
        <div className="text-faint">Points seen by: {Object.entries(res.report.points_by_camera_count).map(([k, v]) => `${k} cameras ${v}`).join(", ")}</div>
      </div>}
      <div className="text-[10.5px] text-faint">Each camera is tracked by MediaPipe in this browser; OpenCV triangulates the 2D landmarks with the calibration into real positions, so depth and root motion are measured, not guessed. Every joint keeps its reprojection error as confidence.</div>
    </div>
  );
}

// ------------------------------------------------------------------ prompt to motion (MoMask)
function PromptCapture({ cid, ch, status, onSaved }: { cid: string; ch: any; status: any; onSaved: () => void }) {
  const [p, setP] = useState({ text: "", style: "", duration_s: 4, guidance: 4, temperature: 1, variations: 1, speed: 1, intensity: 1, loop: false, in_place: false, fps: 30, seed: 0 });
  const [cont, setCont] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const mm = status?.momask;
  const textMotions = (ch?.motions || []).filter((m: any) => m.source === "text");
  const go = async () => {
    setBusy(true); setErr(""); setRes(null);
    try {
      const r = await call(`/api/characters/${cid}/motions/generate`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...p, seed: p.seed || undefined, continue_from: cont || undefined }) });
      setRes(r); onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const num = (k: keyof typeof p, label: string, min: number, max: number, step: number, fmt = (v: number) => String(v)) => (
    <label className="text-[11px] text-faint">{label} {fmt(p[k] as number)}
      <input type="range" className="w-full" min={min} max={max} step={step} value={p[k] as number} onChange={(e) => setP({ ...p, [k]: +e.target.value })} /></label>);
  if (mm && !mm.installed) return <div className="p-4 text-[12.5px] text-warn">MoMask is not installed: Settings &gt; Dependencies &gt; MoMask text-to-motion (about 1.5 GB of models and its own Python environment on D:).</div>;
  return (
    <div className="space-y-2 p-3 text-[12px]">
      <textarea className="input min-h-[70px] w-full !text-[12.5px]" placeholder="Describe the motion: “a person walks forward, stops and waves with the right hand”" value={p.text} onChange={(e) => setP({ ...p, text: e.target.value })} />
      <input className="input w-full !py-1 !text-[12px]" placeholder="Style (optional, added to the text): tired, happy, sneaky…" value={p.style} onChange={(e) => setP({ ...p, style: e.target.value })} />
      <div className="grid grid-cols-2 gap-x-3 gap-y-1">
        {num("duration_s", "Duration", 0, 9.8, 0.2, (v) => (v ? `${v.toFixed(1)} s` : "auto"))}
        {num("speed", "Speed", 0.25, 3, 0.05, (v) => `${v.toFixed(2)}×`)}
        {num("intensity", "Intensity", 0.5, 1.5, 0.05, (v) => `${Math.round(v * 100)}%`)}
        {num("guidance", "Follow the text", 1, 8, 0.5, (v) => v.toFixed(1))}
        {num("temperature", "Variety", 0.5, 1.5, 0.05, (v) => v.toFixed(2))}
        {num("variations", "Variations", 1, 4, 1)}
        <label className="flex items-center gap-1 text-[11.5px] text-mute"><input type="checkbox" checked={p.loop} onChange={(e) => setP({ ...p, loop: e.target.checked })} /> Loop (end blends into the start)</label>
        <label className="flex items-center gap-1 text-[11.5px] text-mute"><input type="checkbox" checked={p.in_place} onChange={(e) => setP({ ...p, in_place: e.target.checked })} /> In place (no root motion)</label>
        <label className="text-[11px] text-faint">Frame rate <select className="input !py-0.5 !text-[11px]" value={p.fps} onChange={(e) => setP({ ...p, fps: +e.target.value })}>{[20, 24, 25, 30, 60].map((v) => <option key={v} value={v}>{v} fps</option>)}</select></label>
        <label className="text-[11px] text-faint">Seed <input type="number" className="input w-20 !py-0.5 !text-[11px]" value={p.seed} onChange={(e) => setP({ ...p, seed: +e.target.value })} /> <span>(0 = random)</span></label>
      </div>
      {textMotions.length > 0 && (
        <label className="block text-[11px] text-faint">Start from the end of
          <select className="input mt-0.5 w-full !py-0.5 !text-[11.5px]" value={cont} onChange={(e) => setCont(e.target.value)}>
            <option value="">(a fresh start)</option>{textMotions.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>)}
      <button className="btn !py-1 text-xs" disabled={busy || !p.text.trim()} onClick={go}>{busy ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} Generate</button>
      {busy && <div className="text-[11px] text-faint">MoMask is generating (it loads its models first, about 15 s on the GPU; on the CPU when the GPU is full)…</div>}
      {err && <div className="text-bad">{err}</div>}
      {res && <div className="space-y-0.5 rounded-lg border border-line p-2 text-[11.5px] text-mute">
        <div className="text-ok">Saved {res.motions.length} motion{res.motions.length > 1 ? "s" : ""}: {res.motions.map((m: any) => `${m.name} (${m.seconds} s)`).join(", ")}</div>
        <div>On the {String(res.device).startsWith("cuda") ? "GPU" : "CPU"} in {res.seconds} s (models loaded in {res.load_seconds} s) · seed {res.seed} · “{res.prompt}”</div>
        <div className="text-faint">Preview or retarget them in the Motions panel; refine any part there.</div>
      </div>}
      <div className="text-[10.5px] text-faint">{mm?.model ?? "MoMask"}: text to 3D human motion (22 joints, up to 9.8 s), running locally in its own environment. Speed, loop, intensity, frame rate and style words are applied by God's Eye.</div>
    </div>
  );
}

function RefineBox({ ch, m, reloadCh, onDone }: { ch: any; m: any; reloadCh: () => Promise<any>; onDone: (nm: any) => void }) {
  const [r, setR] = useState({ text: "", start_s: 0, end_s: Math.min(2, m.seconds || 2), seed: 0 });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  return (
    <details className="rounded border border-line p-1.5">
      <summary className="cursor-pointer text-[11.5px] text-mute"><Wand2 size={12} className="mr-1 inline" />Refine a part of this motion</summary>
      <div className="mt-1 space-y-1">
        <input className="input w-full !py-1 !text-[11.5px]" placeholder={`New text for that part (default: “${m.prompt}”)`} value={r.text} onChange={(e) => setR({ ...r, text: e.target.value })} />
        <div className="flex items-center gap-1 text-[11px] text-faint">From <input type="number" step={0.1} min={0} max={m.seconds} className="input w-16 !py-0.5" value={r.start_s} onChange={(e) => setR({ ...r, start_s: +e.target.value })} />
          to <input type="number" step={0.1} min={0} max={m.seconds} className="input w-16 !py-0.5" value={r.end_s} onChange={(e) => setR({ ...r, end_s: +e.target.value })} /> s (of {m.seconds} s)</div>
        <button className="btn !py-0.5 text-[11px]" disabled={busy || r.end_s <= r.start_s} onClick={async () => {
          setBusy(true); setErr("");
          try { const x = await call(`/api/characters/${ch.id}/motions/${m.id}/refine`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...r, seed: r.seed || undefined }) }); await reloadCh(); onDone(x.motion); }
          catch (e: any) { setErr(e.message); } finally { setBusy(false); }
        }}>{busy ? <Loader2 size={12} className="animate-spin" /> : <Wand2 size={12} />} Regenerate that part</button>
        <div className="text-[10.5px] text-faint">MoMask regenerates only that time range and keeps the rest; the result is a new motion, this one stays.</div>
        {err && <div className="text-[11px] text-bad">{err}</div>}
      </div>
    </details>
  );
}

// ------------------------------------------------------------------ motions of the character: apply (retarget), preview, export
function MotionsPanel({ ch, reloadCh, onPreview, onPreviewTrack }: { ch: any; reloadCh: () => Promise<any>; onPreview: (v: number, clip: string) => void; onPreviewTrack: (t: any, name: string) => void }) {
  const [selM, setSelM] = useState<string | null>(null);
  const [opt, setOpt] = useState({ version: "current", smooth: 0.5, root_xy: "in_place", vertical: "ground_lock", fov_deg: 60 });
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState("");
  const motions = (ch.motions || []).slice().reverse();
  const m = motions.find((x: any) => x.id === selM) || motions[0];
  const versions = ch.versions || [];
  const verObj = opt.version === "current" ? versions.find((v: any) => v.n === ch.current) : versions.find((v: any) => `v${v.n}` === opt.version);
  const expWhich = ch.current ? "current" : "original";
  const expAnims = ((versions.find((v: any) => v.n === ch.current)?.analysis?.animations) || []).map((a: any) => a.name);
  const apply = async () => {
    if (!m) return;
    setBusy(true); setErr(""); setRes(null);
    try {
      const r = await call(`/api/characters/${ch.id}/motions/${m.id}/apply`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...opt, mapping }) });
      setRes(r); await reloadCh();
      onPreview(r.version.n, r.retarget.action);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <aside className="w-80 shrink-0 space-y-3 overflow-auto border-l border-line p-3">
      <div>
        <div className="label mb-1">Motions of {ch.name}</div>
        {motions.map((x: any) => (
          <button key={x.id} onClick={() => { setSelM(x.id); setRes(null); }} className={`mb-0.5 w-full rounded-lg px-2 py-1.5 text-left ${m?.id === x.id ? "bg-raised" : "hover:bg-surface"}`}>
            <div className="truncate text-[12.5px]">{x.name}</div>
            <div className="text-[10.5px] text-faint">{x.source} · {x.seconds} s · confidence {(x.confidence * 100).toFixed(0)}% · {ago(x.created)}</div>
          </button>))}
        {!motions.length && <div className="text-[12px] text-faint">No motions yet: track a video or record the webcam.</div>}
      </div>
      {m && (
        <div className="space-y-1.5 rounded-lg border border-line p-2 text-[12px]">
          <div className="text-[11px] text-faint">Model: {m.model} · {m.frames} frames at {m.fps} fps · person in {m.frames_with_person ?? "?"} frames
            {m.low_confidence_joints?.length ? ` · low confidence: ${m.low_confidence_joints.join(", ")}` : ""}</div>
          {m.video && <a className="text-[11px] text-gold underline" href={`/api/characters/${ch.id}/motions/${m.id}/video`} target="_blank">Source video</a>}
          {m.prompt && <div className="text-[11px] text-mute">“{m.prompt}”{m.momask?.refined_from ? " · refined" : ""}{m.momask?.continued_from ? " · continues another motion" : ""}</div>}
          <button className="btn-ghost btn !py-0.5 text-[11px]" onClick={async () => {
            try { onPreviewTrack(await call(`/api/characters/${ch.id}/motions/${m.id}/track?cleaned=true&smooth=${opt.smooth}`), m.name); } catch (e: any) { setErr(e.message); }
          }}><Eye size={12} /> Preview the motion (skeleton)</button>
          {m.source === "text" && <RefineBox ch={ch} m={m} reloadCh={reloadCh} onDone={(nm) => setSelM(nm.id)} />}
          <div className="grid grid-cols-2 gap-1">
            <label className="col-span-2 text-[11px] text-faint">Apply to
              <select className="input mt-0.5 w-full !py-0.5 !text-[11.5px]" value={opt.version} onChange={(e) => setOpt({ ...opt, version: e.target.value })}>
                <option value="current">current version</option><option value="original">original</option>{versions.map((v: any) => <option key={v.n} value={`v${v.n}`}>v{v.n} · {v.kind}</option>)}</select></label>
            <label className="col-span-2 text-[11px] text-faint">Smoothing {opt.smooth.toFixed(2)}
              <input type="range" className="w-full" min={0} max={1} step={0.05} value={opt.smooth} onChange={(e) => setOpt({ ...opt, smooth: +e.target.value })} /></label>
            <label className="text-[11px] text-faint">Root motion
              <select className="input mt-0.5 w-full !py-0.5 !text-[11.5px]" value={opt.root_xy} onChange={(e) => setOpt({ ...opt, root_xy: e.target.value })}>
                <option value="in_place">In place</option><option value="track">{m.root === "absolute" ? "From the track" : "From the video (estimate)"}</option>{m.root === "absolute" && <option value="track_from_start">From the track, start here</option>}</select></label>
            <label className="text-[11px] text-faint">Height
              <select className="input mt-0.5 w-full !py-0.5 !text-[11.5px]" value={opt.vertical} onChange={(e) => setOpt({ ...opt, vertical: e.target.value })}>
                <option value="ground_lock">Feet on the floor</option><option value="track">{m.root === "absolute" ? "From the track" : "From the video (jumps)"}</option></select></label>
            {m.root !== "absolute" && (opt.root_xy !== "in_place" || opt.vertical === "track") && (
              <label className="col-span-2 text-[11px] text-faint">Camera field of view {opt.fov_deg}°
                <input type="range" className="w-full" min={30} max={110} value={opt.fov_deg} onChange={(e) => setOpt({ ...opt, fov_deg: +e.target.value })} /></label>)}
          </div>
          {verObj && !verObj.analysis?.rigged && <div className="text-[11.5px] text-warn">This version is not rigged.</div>}
          <details><summary className="cursor-pointer text-[11.5px] text-mute">Bone mapping</summary>
            <div className="mt-1"><BoneMapPanel cid={ch.id} which={opt.version} value={mapping} onChange={setMapping} /></div></details>
          <div className="flex gap-1">
            <button className="btn !py-1 text-xs" disabled={busy} onClick={apply}>{busy ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Retarget in Blender</button>
            <button className="btn-ghost btn !p-1.5" title="Delete motion" onClick={async () => { if (confirm(`Delete motion "${m.name}"?`)) { await call(`/api/characters/${ch.id}/motions/${m.id}`, { method: "DELETE" }); reloadCh(); } }}><Trash2 size={13} /></button>
          </div>
          {busy && <div className="text-[11px] text-faint">Cleaning, smoothing and baking onto the skeleton in Blender…</div>}
          {err && <div className="text-[11.5px] text-bad">{err}</div>}
          {res && <div className="space-y-0.5 text-[11px] text-mute">
            <div className="text-ok">Saved v{res.version.n}: "{res.retarget.action}", {res.retarget.frames} frames at {res.retarget.scene_fps} fps</div>
            <div>Scale {res.retarget.scale} · facing {res.retarget.facing_yaw_deg}° · root {res.retarget.root_xy} · height {res.retarget.vertical}</div>
            <div>Confidence {(res.cleaning.confidence * 100).toFixed(0)}%{res.cleaning.low_confidence_joints?.length ? `, weak: ${res.cleaning.low_confidence_joints.join(", ")}` : ""}</div>
            {res.root?.note && <div className="text-warn">{res.root.note} (camera about {res.root.median_distance_m} m away)</div>}
          </div>}
        </div>)}
      <div>
        <div className="label mb-1">Animated versions</div>
        {versions.filter((v: any) => v.analysis?.animations?.length).slice().reverse().slice(0, 8).map((v: any) => (
          <div key={v.n} className="mb-1 text-[11.5px]">
            <div className="text-mute">v{v.n} · {v.kind}{v.n === ch.current ? " · current" : ""}</div>
            <div className="flex flex-wrap gap-1">{v.analysis.animations.map((a: any) => <button key={a.name} className="rounded border border-line px-1.5 py-0.5 text-[10.5px] hover:bg-raised" onClick={() => onPreview(v.n, a.name)}>▶ {a.name}</button>)}</div>
          </div>))}
      </div>
      <div><div className="label mb-1">Export ({expWhich})</div><ExportPanel cid={ch.id} which={expWhich} animations={expAnims} /></div>
    </aside>
  );
}
