import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Box, ChevronDown, Cloud, Cpu, ImagePlus, Loader2, RefreshCw, Sparkles, Upload, Wand2, X } from "lucide-react";
import { api, watchJob, type Job } from "../api";
import { pipeline, type PGenerator, type PNewModelOptions } from "../pipelineApi";
import AgentSelect from "./AgentSelect";
import { JobProgress } from "./Media";

// Redesign Batch 2: the New Model workspace. Left: the reference (pictures or a description). Right: the configuration (agent, generation
// model, mode, quality, geometry, textures; advanced settings folded). Generate makes an asset-pipeline project and an UNTEXTURED model:
// textures are a separate, later step. Every control here changes what the backend really does; options a model does not have are hidden.
type Pic = { id: string; url: string; name?: string };
const SLOTS = ["front", "left", "back", "right"] as const;
type Slot = (typeof SLOTS)[number];
const MODES: Record<string, [string, string]> = {
  image: ["Image to 3D", "one picture of the object"],
  multi: ["Multi-view to 3D", "front plus left, back, right pictures (missing ones are drawn)"],
  text: ["Text to 3D", "a description: a reference picture is made first, which you can keep or redo"],
};
const VIEW_MP = [[1.0, "1.0 MP (default)"], [2.4, "2.4 MP"], [4.0, "4.0 MP"]] as const;

function PicSlot({ slot, pic, active, required, onPick, onClear, onFocus, busy }: { slot: Slot; pic?: Pic; active: boolean; required: boolean;
  onPick: (f: File) => void; onClear: () => void; onFocus: () => void; busy: boolean }) {
  const fi = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  return (
    <div onClick={() => { onFocus(); if (!pic) fi.current?.click(); }} onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={() => setDrag(false)} onDrop={(e) => { e.preventDefault(); setDrag(false); onFocus(); const f = e.dataTransfer.files[0]; if (f) onPick(f); }}
      className={`relative flex aspect-square cursor-pointer items-center justify-center overflow-hidden rounded-xl border text-center transition-colors
        ${drag ? "border-gold bg-gold/5" : active ? "border-gold-dim" : "border-dashed border-line hover:border-gold-dim"}`}>
      {pic ? (
        <>
          <img src={pic.url} className="h-full w-full object-contain" alt={slot} />
          <div className="absolute right-1.5 top-1.5 flex gap-1">
            <button className="rounded-md bg-black/70 p-1 hover:bg-black" title="Replace" onClick={(e) => { e.stopPropagation(); onFocus(); fi.current?.click(); }}><RefreshCw size={12} /></button>
            <button className="rounded-md bg-black/70 p-1 hover:bg-black" title="Remove" onClick={(e) => { e.stopPropagation(); onClear(); }}><X size={12} /></button>
          </div>
        </>
      ) : (
        <div className="px-3 text-[11.5px] text-faint">{busy && active ? <Loader2 className="mx-auto animate-spin text-gold" /> : <>
          <Upload className="mx-auto mb-1.5 text-mute" size={18} />Drop, paste or click<br /><span className="text-mute">{required ? "required" : "optional"}</span></>}</div>
      )}
      <span className="absolute bottom-1.5 left-1.5 rounded bg-black/60 px-1.5 py-0.5 text-[10.5px] capitalize text-ink">{slot}</span>
      <input ref={fi} type="file" accept="image/*" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) onPick(f); e.target.value = ""; }} />
    </div>
  );
}

export default function NewModel({ onBack, onStarted }: { onBack: () => void; onStarted: (pid: string) => void }) {
  const [opt, setOpt] = useState<PNewModelOptions | null>(null);
  const [agent, setAgent] = useState("auto");
  const [gen, setGen] = useState("local_single");
  const [mode, setMode] = useState("image");
  const [pics, setPics] = useState<Partial<Record<Slot, Pic>>>({});
  const [focus, setFocus] = useState<Slot>("front");
  const [upl, setUpl] = useState(false);
  const [desc, setDesc] = useState("");
  const [hint, setHint] = useState("");
  const [picPrompt, setPicPrompt] = useState("");
  const [promptBusy, setPromptBusy] = useState(false);
  const [promptNote, setPromptNote] = useState("");
  const [imgJob, setImgJob] = useState<Job | null>(null);
  const [made, setMade] = useState<Pic[]>([]);
  const [textures, setTextures] = useState("off");
  const [variants, setVariants] = useState(1);
  const [viewMp, setViewMp] = useState(1.0);
  const [faces, setFaces] = useState<number | "">("");
  const [topology, setTopology] = useState("quad");
  const [name, setName] = useState("");
  const [category, setCategory] = useState("prop");
  const [target, setTarget] = useState("general");
  const [isolate, setIsolate] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = useCallback(() => pipeline.newModelOptions().then((o) => {
    setOpt(o); setAgent(o.agent);
    setGen((g) => (o.generators.find((x) => x.key === g && x.available) ? g : o.generators.find((x) => x.available)?.key || g));
  }).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const g: PGenerator | undefined = opt?.generators.find((x) => x.key === gen);
  useEffect(() => {          // keep mode, textures and pictures consistent with what the chosen model can do
    if (!g) return;
    if (!g.modes.includes(mode)) setMode(g.modes[0]);
    if (!g.colours && textures !== "off") setTextures("off");
  }, [g, mode, textures]);

  const upload = useCallback(async (f: File, slot: Slot) => {
    if (!f.type.startsWith("image/")) { setErr("Please choose an image file (PNG, JPG or WebP)."); return; }
    setUpl(true); setErr("");
    try {
      const a = await api.upload(f);
      setPics((p) => ({ ...p, [slot]: { id: a.id, url: a.url, name: a.name } }));
      if (!name && slot === "front") setName(f.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").slice(0, 40));
    } catch (e: any) { setErr(e.message); } finally { setUpl(false); }
  }, [name]);
  // paste a picture anywhere on this page: it goes to the selected slot, or the first empty one
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const t = e.target as HTMLElement;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA")) return;
      const f = Array.from(e.clipboardData?.files || []).find((x) => x.type.startsWith("image/"));
      if (!f || mode === "text") return;
      e.preventDefault();
      const slot = mode === "image" ? "front" : (pics[focus] ? SLOTS.find((s) => !pics[s]) || focus : focus);
      upload(f, slot);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [mode, focus, pics, upload]);

  const changeAgent = async (id: string) => {
    setAgent(id); setErr("");
    try { await pipeline.setAgent("model3d", id); } catch (e: any) { setErr(e.message); }
  };
  const writePrompt = async () => {
    setPromptBusy(true); setErr(""); setPromptNote("");
    try {
      const r = await pipeline.picturePrompt(desc, agent);
      setPicPrompt(r.prompt); setPromptNote(`Written by ${r.model}${r.note ? ` · ${r.note}` : ""}`);
      if (!name) setName(desc.split(/[,.]/)[0].slice(0, 40));
    } catch (e: any) { setErr(e.message); } finally { setPromptBusy(false); }
  };
  const makePicture = async () => {
    setErr("");
    try {
      const j = await api.imageJob({ mode: "t2i", prompt: picPrompt || desc, aspect: "1:1", count: 1 });
      setImgJob(j);
      await watchJob(j.id, (e) => {
        setImgJob(e.job);
        if (e.job.status === "done") {
          const media: Pic[] = (e.job.result?.media || []).map((m: any) => ({ id: m.asset_id, url: m.url }));
          setMade((cur) => [...media, ...cur].slice(0, 8));
          if (media[0]) setPics({ front: media[0] });
        }
        if (e.job.status === "error") setErr(e.job.error || "the picture could not be made");
      });
    } catch (e: any) { setErr(e.message); }
  };

  const multi = mode === "multi";
  const given = SLOTS.filter((s) => pics[s]);
  const missingViews = multi ? SLOTS.filter((s) => s !== "front" && !pics[s]) : [];
  const ag = opt?.agents.find((a) => a.id === agent);
  const blockers = [
    !g ? "choose a 3D generation model" : !g.available ? `${g.name} cannot run here: ${g.reason}` : "",
    !pics.front ? (mode === "text" ? "make the reference picture first (or upload one)" : "add a front picture") : "",
    !ag || ag.status !== "ok" ? `the agent cannot run: ${ag?.reason || "not available"} (choose another)` : "",
  ].filter(Boolean);

  const generate = async () => {
    if (!g || blockers.length) return;
    setBusy(true); setErr("");
    try {
      const views = multi ? Object.fromEntries(given.map((s) => [s, pics[s]!.id])) : { front: pics.front!.id };
      const r = await pipeline.newModel({
        name: name.trim() || "new model", prompt: mode === "text" ? desc : hint, views, generator: g.key, mode, textures, agent,
        // topology and polygon target only for a model that takes them (Smart Mesh); otherwise the later Geometry step decides
        category, target, topology: g.poly_target ? topology : "auto", poly_budget: g.poly_target && faces ? Number(faces) : null, isolate, variants,
        view_mp: g.view_resolution && multi && missingViews.length ? viewMp : null,
      });
      if (r.started) onStarted(r.project.id);
      else setErr(`The reference did not pass its checks, so nothing was generated: ${r.stopped}`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]">
        <button className="btn-ghost btn !px-2 !py-1 text-xs" onClick={onBack}><ArrowLeft size={14} /> All models</button>
        <span className="font-medium">New model</span>
        <span className="text-[11.5px] text-faint">geometry first: textures are a separate step after you review the mesh</span>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <div className="mx-auto grid max-w-6xl gap-5 lg:grid-cols-[minmax(0,1fr)_380px]">
          {/* ---------------------------------------------------------------- left: reference */}
          <section className="card fadeup p-5">
            <div className="mb-3 flex items-center gap-2"><ImagePlus size={15} className="text-gold" /><span className="text-[15px] font-medium">Reference</span></div>
            <div className="mb-3 flex rounded-lg bg-surface p-0.5">
              {Object.entries(MODES).map(([k, [l, tip]]) => {
                const ok = !g || g.modes.includes(k);
                return <button key={k} disabled={!ok} title={ok ? tip : `${g?.name} does not do this`} onClick={() => setMode(k)}
                  className={`flex-1 rounded-md px-2 py-1.5 text-[12.5px] transition-colors disabled:opacity-35 ${mode === k ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>{l}</button>;
              })}
            </div>
            {mode === "image" && (
              <div className="mx-auto max-w-md">
                <PicSlot slot="front" pic={pics.front} active required busy={upl} onPick={(f) => upload(f, "front")} onFocus={() => setFocus("front")}
                  onClear={() => setPics((p) => ({ ...p, front: undefined }))} />
              </div>
            )}
            {mode === "multi" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  {SLOTS.map((s) => <PicSlot key={s} slot={s} pic={pics[s]} active={focus === s} required={s === "front"} busy={upl}
                    onPick={(f) => upload(f, s)} onFocus={() => setFocus(s)} onClear={() => setPics((p) => ({ ...p, [s]: undefined }))} />)}
                </div>
                <div className="mt-2 text-[11.5px] text-faint">{missingViews.length
                  ? `Missing: ${missingViews.join(", ")}. ${g?.view_resolution ? "MiniMax H3 draws them from the front picture before the model is built." : "This model uses the pictures you give."}`
                  : "All four sides given: nothing is drawn."}</div>
              </>
            )}
            {mode === "text" && (
              <div className="space-y-3">
                <textarea className="field min-h-24 resize-none" value={desc} onChange={(e) => setDesc(e.target.value)}
                  placeholder="Describe the object, e.g. a wooden treasure chest with gold metal bands and a round lock" />
                <div className="flex flex-wrap gap-2">
                  <button className="btn !py-1.5 text-xs" disabled={desc.trim().length < 3 || promptBusy} onClick={writePrompt}
                    title="The agent turns your description into a prompt for the reference picture (you can edit it)">
                    {promptBusy ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />} Write picture prompt</button>
                  <button className="btn btn-gold !py-1.5 text-xs" disabled={(picPrompt || desc).trim().length < 3 || imgJob?.status === "running" || imgJob?.status === "queued"}
                    onClick={makePicture}><Sparkles size={13} /> {pics.front ? "Make another picture" : "Make reference picture"}</button>
                </div>
                {picPrompt !== "" && (
                  <div>
                    <div className="label mb-1">Picture prompt (sent to the image model)</div>
                    <textarea className="field min-h-20 resize-none text-[12px]" value={picPrompt} onChange={(e) => setPicPrompt(e.target.value)} />
                    {promptNote && <div className="mt-0.5 text-[11px] text-faint">{promptNote}</div>}
                  </div>
                )}
                {imgJob && imgJob.status !== "done" && <JobProgress job={imgJob} onCancel={imgJob.status === "running" ? () => api.cancelJob(imgJob.id) : undefined} />}
                {made.length > 0 && (
                  <div>
                    <div className="label mb-1">Pictures made: click one to use it</div>
                    <div className="grid grid-cols-4 gap-2">
                      {made.map((m) => <button key={m.id} onClick={() => setPics({ front: m })}
                        className={`overflow-hidden rounded-lg border ${pics.front?.id === m.id ? "border-gold" : "border-line"}`}><img src={m.url} className="aspect-square w-full object-cover" /></button>)}
                    </div>
                  </div>
                )}
              </div>
            )}
            {mode !== "text" && <textarea className="field mt-3 min-h-14 resize-none" value={hint} onChange={(e) => setHint(e.target.value)}
              placeholder="Optional: what the object is (helps the agent write the asset spec), e.g. wooden chest with gold bands" />}
          </section>

          {/* ---------------------------------------------------------------- right: configuration */}
          <section className="card fadeup space-y-4 p-5" style={{ animationDelay: ".05s" }}>
            <div className="text-[15px] font-medium">Configuration</div>
            {opt ? <>
              <AgentSelect agents={opt.agents} value={agent} onChange={changeAgent}
                does={mode === "text" ? "writes the picture prompt and the asset spec" : "reads your pictures and writes the asset spec (shape, parts, materials, risks)"} />

              <div>
                <div className="mb-1 flex items-center gap-1.5 text-[12px] text-mute"><Box size={13} className="text-gold" /> 3D generation model</div>
                <select className="field !py-1.5 text-[12.5px]" value={gen} onChange={(e) => setGen(e.target.value)}>
                  {opt.generators.map((x) => <option key={x.key} value={x.key} disabled={!x.available}>
                    {x.name} · {x.where === "local" ? "local" : "cloud"}{x.available ? "" : " (not available)"}</option>)}
                </select>
                {g && <div className="mt-1 text-[11px] leading-snug text-faint">
                  <span className={g.where === "local" ? "text-ok" : "text-warn"}>{g.where === "local" ? <><Cpu size={10} className="inline" /> Local</> : <><Cloud size={10} className="inline" /> Cloud</>}</span>
                  {" · "}{g.pictures} · {g.time}. {g.note}{!g.available && <span className="text-bad"> {g.reason}</span>}</div>}
              </div>

              <div>
                <div className="mb-1 text-[12px] text-mute">Generation mode</div>
                <div className="flex flex-wrap gap-1.5">
                  {(g?.modes || []).map((k) => <button key={k} onClick={() => setMode(k)}
                    className={`rounded-md border px-2 py-1 text-[11.5px] ${mode === k ? "border-gold text-ink" : "border-line text-mute hover:text-ink"}`}>{MODES[k][0]}</button>)}
                </div>
              </div>

              <div>
                <div className="mb-1 text-[12px] text-mute">Quality</div>
                <div className="grid grid-cols-2 gap-2">
                  <label className="text-[11px] text-faint">Variants to compare
                    <select className="field mt-0.5 !py-1 text-[12px]" value={variants} onChange={(e) => setVariants(+e.target.value)}>
                      {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n === 1 ? "1 (one model)" : `${n} independent runs`}</option>)}</select></label>
                  {g?.view_resolution && multi && missingViews.length > 0 && (
                    <label className="text-[11px] text-faint">Drawn views
                      <select className="field mt-0.5 !py-1 text-[12px]" value={viewMp} onChange={(e) => setViewMp(+e.target.value)}>
                        {VIEW_MP.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
                  )}
                </div>
                {variants > 1 && <div className="mt-0.5 text-[11px] text-faint">Each variant is its own version; you pick the best in the next step. It takes {variants}x the time.</div>}
              </div>

              <div>
                <div className="mb-1 text-[12px] text-mute">Geometry</div>
                {g?.poly_target ? (
                  <div className="grid grid-cols-2 gap-2">
                    <select className="field !py-1 text-[12px]" value={topology} onChange={(e) => setTopology(e.target.value)}>
                      <option value="quad">Quads</option><option value="triangle">Triangles</option></select>
                    <input className="field !py-1 text-[12px]" type="number" min={48} max={topology === "quad" ? 25000 : 50000} placeholder="Polygon target"
                      value={faces} onChange={(e) => setFaces(e.target.value ? +e.target.value : "")} />
                  </div>
                ) : <div className="text-[11.5px] text-faint">The generated mesh is kept exactly as made (always saved first). Polygon count, repair and retopology are optional steps in Geometry afterwards.</div>}
              </div>

              <div>
                <div className="mb-1 text-[12px] text-mute">Texture generation</div>
                <div className="flex rounded-lg bg-surface p-0.5">
                  {([["off", "Off (recommended)"], ["geometry", "Geometry only"], ["generator", "Show generator colours"]] as const).map(([k, l]) => {
                    const ok = k === "off" || !!g?.colours;
                    return <button key={k} disabled={!ok} onClick={() => setTextures(k)} title={ok ? "" : `${g?.name} makes no colours of its own`}
                      className={`flex-1 rounded-md px-2 py-1 text-[12px] disabled:opacity-35 ${textures === k ? "bg-raised text-ink" : "text-mute"}`}>{l}</button>;
                  })}
                </div>
                <div className="mt-1 text-[11px] text-faint">{textures === "off"
                  ? `You get an untextured model to review. Textures are made later in the Textures step, without changing the mesh.${g?.colours ? " The generator's own colours are kept as the Textures step's colour source for every side." : ""}`
                  : textures === "geometry"
                    ? "TRELLIS.2 skips its texture pass: about 2¾ minutes faster on the RTX 3090 (measured). The Textures step then starts from your pictures, so sides the pictures never show get less detail."
                    : "The model opens with the colours TRELLIS.2 made with it. They are a draft; the Textures step still makes the real maps."}</div>
              </div>

              <details className="rounded-lg border border-line px-3 py-2">
                <summary className="flex cursor-pointer items-center gap-1 text-[12px] text-mute"><ChevronDown size={13} /> Advanced</summary>
                <div className="mt-2 grid grid-cols-2 gap-2 text-[11px] text-faint">
                  <label className="col-span-2">Name<input className="field mt-0.5 !py-1 text-[12px]" value={name} onChange={(e) => setName(e.target.value)} placeholder="new model" /></label>
                  <label>Category<select className="field mt-0.5 !py-1 text-[12px]" value={category} onChange={(e) => setCategory(e.target.value)}>
                    {opt.categories.map((c) => <option key={c}>{c}</option>)}</select></label>
                  <label>Use<select className="field mt-0.5 !py-1 text-[12px]" value={target} onChange={(e) => setTarget(e.target.value)}>
                    {opt.targets.map((c) => <option key={c}>{c}</option>)}</select></label>
                  <label className="col-span-2">Subject in the picture<select className="field mt-0.5 !py-1 text-[12px]" value={isolate} onChange={(e) => setIsolate(e.target.value)}>
                    <option value="auto">Cut out the main subject when there are several (default)</option><option value="off">Use the picture as it is</option></select></label>
                </div>
              </details>

              {blockers.length > 0 && <ul className="space-y-0.5 text-[11.5px] text-warn">{blockers.map((b) => <li key={b}>· {b}</li>)}</ul>}
              <button className="btn btn-gold w-full justify-center !py-2.5 text-sm" disabled={busy || blockers.length > 0} onClick={generate}>
                {busy ? <><Loader2 size={15} className="animate-spin" /> Checking the reference…</> : <><Sparkles size={15} /> Generate untextured model</>}
              </button>
              <div className="text-center text-[11px] text-faint">Generate stores your picture(s) unchanged, checks them, and approves them only if every check passes. Then the agent writes the spec and the model starts.</div>
            </> : <div className="flex items-center gap-2 text-[12px] text-faint"><Loader2 size={13} className="animate-spin" /> Reading what this PC can run…</div>}
            {err && <div className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-xs text-bad">{err}</div>}
          </section>
        </div>
      </div>
    </div>
  );
}
