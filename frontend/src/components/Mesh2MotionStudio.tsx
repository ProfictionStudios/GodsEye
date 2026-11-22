import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, Download, Loader2, PersonStanding, Trash2, Upload } from "lucide-react";
import { ago } from "./settings/parts";
import ExportPanel from "./anim/ExportPanel";

// MESH2MOTION: the Mesh2Motion app (vendor/mesh2motion-app, MIT; CC0 animations) built and served by God's Eye, with a bridge that loads God's
// Eye characters into it and saves every export back as a character version. Shared with RGB Mocap (same characters).
async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const t = await r.text();
  let b: any = null;
  try { b = t ? JSON.parse(t) : null; } catch { b = t; }
  if (!r.ok) throw new Error((b && (b.detail || b.error)) || r.statusText);
  return b as T;
}
const TABS = [
  { id: "create.html", label: "Rig & skin", hint: "Load the character, fit the skeleton template (drag the joints like Mixamo), auto-weight, paint weights, test animations, export" },
  { id: "retarget/index.html", label: "Animation library & retarget", hint: "Preview the CC0 animation library on your rig, map bones, retarget, export" },
  { id: "composer/index.html", label: "Composer", hint: "Combine animation clips into one track" },
];

export function useCharacters() {
  const [list, setList] = useState<any[]>([]);
  const load = useCallback(() => call<{ characters: any[] }>("/api/characters").then((r) => setList(r.characters)).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);
  return { list, reload: load };
}

export function CharacterPicker({ list, sel, onSel, onImported }: { list: any[]; sel: string | null; onSel: (id: string) => void; onImported: (c: any) => void }) {
  const [lib, setLib] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const fin = useRef<HTMLInputElement>(null);
  useEffect(() => { call<any[]>("/api/3d/models").then((m) => setLib(Array.isArray(m) ? m : [])).catch(() => {}); }, []);
  const imp = async (fd: FormData) => {
    setBusy(true); setErr("");
    try { onImported(await call("/api/characters", { method: "POST", body: fd })); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="space-y-2">
      <input ref={fin} type="file" hidden accept=".glb,.gltf,.fbx,.obj" onChange={(e) => { const f = e.target.files?.[0]; if (f) { const fd = new FormData(); fd.append("file", f); imp(fd); } e.target.value = ""; }} />
      <div className="flex gap-1">
        <button className="btn !py-1 text-xs" disabled={busy} onClick={() => fin.current?.click()}>{busy ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />} Import model</button>
        <select className="input min-w-0 flex-1 !py-1 !text-[11.5px]" value="" disabled={busy} onChange={(e) => { if (!e.target.value) return; const fd = new FormData(); fd.append("library", e.target.value); imp(fd); }}>
          <option value="">From the 3D library…</option>{lib.map((m: any) => <option key={m.name} value={m.name}>{m.name}</option>)}
        </select>
      </div>
      {busy && <div className="text-[11px] text-faint">Importing and analysing in Blender…</div>}
      {err && <div className="text-[11.5px] text-bad">{err}</div>}
      <div>{list.map((c) => (
        <button key={c.id} onClick={() => onSel(c.id)} className={`mb-0.5 w-full rounded-lg px-2 py-1.5 text-left ${sel === c.id ? "bg-raised" : "hover:bg-surface"}`}>
          <div className="truncate text-[12.5px]">{c.name}</div>
          <div className="text-[10.5px] text-faint">{c.versions} versions · {c.motions} motions · {ago(c.updated)}</div>
        </button>))}
        {!list.length && <div className="text-[12px] text-faint">No characters yet. Import a GLB / FBX / OBJ or pick a model from the 3D library.</div>}</div>
    </div>
  );
}

export function Analysis({ a }: { a: any }) {
  if (!a) return null;
  if (a.ok === false) return <div className="text-[12px] text-bad">Analysis failed: {a.error}</div>;
  return (
    <div className="space-y-1 text-[12px] text-mute">
      <div><b className="text-ink">{a.rigged ? "Rigged" : "Not rigged"}</b>{a.skeleton ? ` · ${a.skeleton.bones} bones` : ""} · pose: <b className="text-ink">{a.pose?.type ?? "?"}</b>
        {a.pose?.upper_arm_below_horizontal_deg != null && <span className="text-faint"> (arms {a.pose.upper_arm_below_horizontal_deg}° below horizontal)</span>}</div>
      <div>Size {a.bbox_m?.join(" × ")} m · ground offset {a.ground_offset_m} m · {a.orientation_note}</div>
      {a.skin && <div>Skin: {(a.skin.coverage * 100).toFixed(1)}% of {a.skin.vertices} vertices weighted · {a.skin.more_than_4_influences} with &gt;4 bones · {a.skin.not_normalised} not normalised · {a.skin.bound ? "bound" : "NOT bound"}</div>}
      {a.animations?.length > 0 && <div>Animations: {a.animations.map((x: any) => x.name).join(", ").slice(0, 300)}</div>}
      {a.meshes && <div className="text-faint">{a.meshes.map((m: any) => `${m.name} (${m.vertices} v)`).join(" · ")}</div>}
    </div>
  );
}

export default function Mesh2MotionStudio() {
  const { list, reload } = useCharacters();
  const [sel, setSel] = useState<string | null>(null);
  const [ch, setCh] = useState<any>(null);
  const [tab, setTab] = useState(TABS[0].id);
  const [which, setWhich] = useState("current");
  const [frameKey, setFrameKey] = useState(0);
  const [deform, setDeform] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const loadCh = useCallback(async (id: string) => { const c = await call(`/api/characters/${id}`); setCh(c); return c; }, []);
  useEffect(() => { if (sel) { loadCh(sel).then((c) => setWhich(c.current ? "current" : "original")); setDeform(null); setFrameKey((k) => k + 1); } }, [sel, loadCh]);
  useEffect(() => {   // the bridge inside Mesh2Motion reports loads and saved versions
    const on = (e: MessageEvent) => {
      if (e.origin !== location.origin || e.data?.ge !== "m2m") return;
      if (e.data.event === "saved") { setNote(`Saved version ${e.data.version.n} (${e.data.version.kind}).`); if (sel) loadCh(sel); reload(); }
      if (e.data.event === "error") setNote("Bridge: " + e.data.error);
    };
    window.addEventListener("message", on);
    return () => window.removeEventListener("message", on);
  }, [sel, loadCh, reload]);
  const cur = ch?.versions?.find((v: any) => v.n === ch.current);
  const analysis = cur?.analysis || ch?.original_analysis;
  return (
    <div className="flex min-w-0 flex-1">
      <aside className="flex w-64 shrink-0 flex-col gap-3 overflow-auto border-r border-line p-3">
        <div className="flex items-center gap-2"><PersonStanding size={16} className="text-gold" /><span className="text-[14px] font-medium">Mesh2Motion</span></div>
        <CharacterPicker list={list} sel={sel} onSel={setSel} onImported={(c) => { reload(); setSel(c.id); }} />
        {ch && <div>
          <div className="label mb-1">Versions</div>
          <button onClick={() => { setWhich("original"); setFrameKey((k) => k + 1); }} className={`mb-0.5 w-full rounded px-2 py-1 text-left text-[12px] ${which === "original" ? "bg-raised" : "hover:bg-surface"}`}>original (never changed)</button>
          {ch.versions.map((v: any) => (
            <button key={v.n} onClick={() => { setWhich(`v${v.n}`); setFrameKey((k) => k + 1); }} className={`mb-0.5 w-full rounded px-2 py-1 text-left text-[12px] ${which === `v${v.n}` || (which === "current" && v.n === ch.current) ? "bg-raised" : "hover:bg-surface"}`}>
              v{v.n} · {v.kind}{v.n === ch.current ? " · current" : ""}<div className="truncate text-[10.5px] text-faint">{v.note}</div></button>))}
        </div>}
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        {sel && ch ? (
          <>
            <div className="flex flex-wrap items-center gap-1 border-b border-line px-3 py-1.5">
              {TABS.map((t) => <button key={t.id} title={t.hint} onClick={() => { setTab(t.id); setFrameKey((k) => k + 1); }} className={`rounded-md px-2.5 py-1 text-[12px] ${tab === t.id ? "bg-gold text-[color:var(--on-accent)]" : "text-mute hover:bg-raised"}`}>{t.label}</button>)}
              <span className="ml-2 truncate text-[11.5px] text-faint">{ch.name} · {which} · exports from the workspace are saved here as new versions</span>
              {note && <span className="ml-auto text-[11.5px] text-ok">{note}</span>}
            </div>
            <iframe key={`${sel}-${tab}-${which}-${frameKey}`} title="Mesh2Motion" className="min-h-0 w-full flex-1 border-0 bg-black"
              src={`/mesh2motion/${tab}?ge_char=${encodeURIComponent(sel)}&ge_file=${encodeURIComponent(which)}`} />
          </>
        ) : (
          <div className="mx-auto max-w-2xl p-10">
            <div className="font-serif-head text-[30px]">Mesh2Motion Studio</div>
            <p className="mt-2 text-[13px] text-mute">Import a T-pose or A-pose character (GLB, FBX, OBJ) or pick one from the 3D library. Mesh2Motion fits a skeleton template you adjust
              joint by joint like Mixamo, generates skin weights, lets you paint them, previews and retargets its CC0 animation library, and exports GLB / FBX with Unity or
              Unreal bone names. God's Eye keeps the original untouched, saves every export as a new version, analyses each one in Blender and tests its deformation.</p>
            <p className="mt-2 text-[11.5px] text-faint">Mesh2Motion (MIT) by Scott Petrovic and contributors, github.com/Mesh2Motion; animation assets CC0.</p>
          </div>
        )}
      </div>
      {ch && (
        <aside className="w-72 shrink-0 space-y-3 overflow-auto border-l border-line p-3">
          <div><div className="label mb-1">Analysis ({cur ? `v${cur.n}` : "original"})</div><Analysis a={analysis} /></div>
          <div>
            <div className="label mb-1">Deformation test</div>
            <button className="btn !py-1 text-xs" disabled={!!busy || !analysis?.rigged} onClick={async () => { setBusy("deform"); try { setDeform(await call(`/api/characters/${sel}/deform-test?version=${which}`, { method: "POST" })); } catch (e: any) { setDeform({ error: e.message }); } finally { setBusy(""); } }}>
              {busy === "deform" ? <Loader2 size={13} className="animate-spin" /> : <Activity size={13} />} Test arm, elbow, knee, leg, spine, head</button>
            {!analysis?.rigged && <div className="mt-1 text-[11px] text-faint">Rig the character first (Rig & skin tab, then export).</div>}
            {deform?.error && <div className="mt-1 text-[12px] text-bad">{deform.error}</div>}
            {deform?.tests && <div className="mt-1 space-y-0.5 text-[11.5px]">
              <div className={deform.ok ? "text-ok" : "text-warn"}>{deform.passed} / {deform.ran} poses deform cleanly</div>
              {deform.tests.map((t: any) => <div key={t.test} className="flex items-start gap-1">{t.skipped ? <span className="text-faint">· {t.test}: {t.skipped}</span> : <>
                {t.ok ? <CheckCircle2 size={12} className="mt-0.5 text-ok" /> : <AlertTriangle size={12} className="mt-0.5 text-warn" />}<span>{t.test} ({t.bone}){t.problems?.length ? `: ${t.problems.join(", ")}` : ""}</span></>}</div>)}
            </div>}
          </div>
          <div>
            <div className="label mb-1">Rest pose</div>
            <div className="flex gap-1">
              {(["T", "A"] as const).map((t) => (
                <button key={t} className="btn !py-1 text-xs" disabled={!!busy || !analysis?.rigged || which === "original" && !ch.original_analysis?.rigged}
                  title={t === "T" ? "Arms horizontal" : "Arms 45° down"} onClick={async () => {
                    setBusy("pose" + t); setNote("");
                    try {
                      const fd = new FormData(); fd.append("target", t); fd.append("version", which);
                      const r = await call(`/api/characters/${sel}/convert-pose`, { method: "POST", body: fd });
                      setNote(`Saved v${r.version.n}: ${r.version.note}`); await loadCh(sel!); reload(); setWhich("current"); setDeform(null); setFrameKey((k) => k + 1);
                    } catch (e: any) { setNote("Pose conversion: " + e.message); } finally { setBusy(""); }
                  }}>{busy === "pose" + t ? <Loader2 size={13} className="animate-spin" /> : null} To {t}-pose</button>))}
            </div>
            <div className="mt-1 text-[11px] text-faint">Bakes the arm angle into the rest pose of the selected version and saves a new version. Animations made for the old rest pose are removed (re-apply them from the library).</div>
          </div>
          <div className="flex flex-wrap gap-1">
            <a className="btn !py-1 text-xs" href={`/api/characters/${sel}/file/${which}`}><Download size={13} /> Download {which}</a>
            <button className="btn-ghost btn !p-1.5" title="Delete character" onClick={async () => { if (confirm("Delete this character and all its versions and motions?")) { await call(`/api/characters/${sel}`, { method: "DELETE" }); setSel(null); setCh(null); reload(); } }}><Trash2 size={14} /></button>
          </div>
          <div><div className="label mb-1">Export ({which})</div>
            <ExportPanel cid={sel!} which={which} animations={(analysis?.animations || []).map((a: any) => a.name)} /></div>
          <div><div className="label mb-1">History</div>{(ch.history || []).slice().reverse().slice(0, 12).map((h: any, i: number) => <div key={i} className="text-[11px] text-faint">{ago(h.t)} · {h.what}</div>)}</div>
        </aside>
      )}
    </div>
  );
}
