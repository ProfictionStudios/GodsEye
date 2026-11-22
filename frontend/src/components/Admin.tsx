import { useEffect, useState } from "react";
import { Boxes, Check, Loader2, Play, RefreshCw, Settings as Cog, X } from "lucide-react";
import { api, type Service } from "../api";
import { useApp } from "../store";
import { modelLabel, SVC_KEY } from "../models";
import { THEMES } from "../themes";
import { LearningCard, PerformanceCard, StorageCard } from "./Perf";
import { ModelManager } from "./ModelManager";
import { More, SwitchRow, Setting } from "./ui";
import AgentManager from "./settings/AgentManager";
import Models3DManager from "./settings/Models3DManager";
import Benchmark3D from "./settings/Benchmark3D";
import GpuPanel from "./settings/GpuPanel";
import RoutingPanel from "./settings/RoutingPanel";
import ContextLength from "./settings/ContextLength";
import ProjectGraphs from "./settings/ProjectGraphs";
import ModelRegistry from "./settings/ModelRegistry";
import AgentMemory from "./settings/AgentMemory";
import AgentSkills from "./settings/AgentSkills";
import Dependencies from "./settings/Dependencies";
import { aim, type AgentsState, type Models3DState } from "../aimApi";

const badge = (s?: Service) => {
  const c = s?.state === "connected" ? "border-ok/40 bg-ok/10 text-ok" : s?.state === "error" ? "border-warn/40 bg-warn/10 text-warn" : "border-bad/40 bg-bad/10 text-bad";
  return <span className={`rounded-full border px-2 py-0.5 text-[11px] ${c}`}>{s?.state ?? "checking"}</span>;
};
const Shell = ({ icon: I, title, children }: { icon: any; title: string; children: React.ReactNode }) => (
  <div className="page-in flex h-full min-w-0 flex-1 flex-col">
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-6 text-[14px]"><I size={16} className="text-gold" /><span className="font-medium">{title}</span></header>
    <div className="min-h-0 flex-1 overflow-y-auto p-6"><div className="mx-auto max-w-3xl space-y-5">{children}</div></div>
  </div>
);
const Card = ({ title, right, children }: { title?: string; right?: React.ReactNode; children: React.ReactNode }) => (
  <section className="card fadeup p-5">{(title || right) && <div className="mb-2 flex items-center justify-between gap-3"><div className="text-[15px] font-medium">{title}</div>{right}</div>}{children}</section>
);

function AppearanceCard() {
  const { theme, setTheme, motion, setMotion } = useApp();
  return (
    <>
      <Card title="Theme">
        <div className="stagger grid gap-3 sm:grid-cols-3">
          {THEMES.map((t) => (
            <button key={t.id} className="tile lift !p-3" data-active={theme === t.id} onClick={() => setTheme(t.id)}>
              <span className="flex h-12 w-full overflow-hidden rounded-md border" style={{ background: t.bg, borderColor: t.accent }}>
                <span className="w-1/3" style={{ background: t.panel }} />
                <span className="flex flex-1 flex-col justify-center gap-1.5 px-2.5">
                  <i style={{ background: t.ink, height: 4, width: "75%", display: "block", borderRadius: 2 }} />
                  <i style={{ background: t.accent, height: 4, width: "50%", display: "block", borderRadius: 2 }} />
                </span>
              </span>
              <span className="text-[13px] text-ink">{t.name}{theme === t.id ? " ✓" : ""}</span>
            </button>
          ))}
        </div>
      </Card>
      <Card title="Motion">
        <SwitchRow title="Animations" hint="Page transitions, sliding switches and fades. Turn off for a completely still interface." on={motion} onChange={setMotion} />
      </Card>
    </>
  );
}

export function ModelsContent({ demon = true, media = true }: { demon?: boolean; media?: boolean }) {
  const { status, saveSettings, settings } = useApp();
  const [caps, setCaps] = useState<Record<string, any>>({});
  const [wf, setWf] = useState<any>(null);
  useEffect(() => { if (media) { api.capabilities().then(setCaps); api.workflows().then(setWf).catch(() => {}); } }, [media]);
  const ol = status?.ollama;
  return (
    <>
      {demon && (ol?.state !== "connected" ? <Card title="Demon models (local, run by Demon AI)" right={badge(ol)}><div className="text-sm text-bad">{ol?.error}</div></Card> : <ModelManager />)}
      {media && caps.t2i_h3 && (
        <Card title="Which Davency model runs each media task">
          <p className="mb-3 text-[12px] text-faint">Automatic uses the best model that is fully installed. Pick a specific one to override it, for example the fast model for quick drafts.</p>
          {([["t2i", "Images", ["t2i_h3", "t2i"]], ["edit", "Image editing", ["edit_h3", "edit"]], ["video", "Video", ["video_h3", "video"]]] as [string, string, string[]][]).map(([task, label, keys]) => {
            const cur = (settings.engines ?? {})[task] ?? "";
            const opts = [["", "Automatic"], ...keys.map((k) => [k, caps[k]?.engine ?? k])];
            return (
              <div key={task} className="row">
                <div className="text-[13.5px] text-ink">{label}</div>
                <div className="flex flex-wrap gap-1 rounded-lg bg-surface p-0.5">
                  {opts.map(([k, name]) => {
                    const ready = !k || caps[k]?.available;
                    return (
                      <button key={k || "auto"} disabled={!ready} title={ready ? "" : `Not installed yet (${caps[k]?.missing_gb} GB missing)`}
                        onClick={() => saveSettings({ engines: { ...(settings.engines ?? {}), [task]: k } })}
                        className={`rounded-md px-2.5 py-1 text-[12px] transition-colors disabled:opacity-40 ${cur === k ? "bg-gold font-medium text-[color:var(--on-accent)]" : "text-mute hover:text-ink"}`}>
                        {name}{k && !ready ? " · downloading" : ""}</button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </Card>
      )}
      {media && ["t2i_h3", "edit_h3", "video_h3", "t2i", "edit", "3d", "video"].map((k) => caps[k] && (
        <Card key={k} title={caps[k].title} right={<span className={`rounded-full border px-2 py-0.5 text-[11px] ${caps[k].available ? "border-ok/40 text-ok" : "border-warn/40 text-warn"}`}>{caps[k].available ? "ready" : caps[k].installed ? "installed, not wired" : "needs models"}</span>}>
          <p className="mb-3 text-xs text-faint">{caps[k].notes}</p>
          <table className="w-full text-xs"><tbody>
            {caps[k].files.map((f: any) => (
              <tr key={f.file} className="border-t border-line"><td className="break-all py-1.5 pr-2 font-mono text-[11px]">{f.file}</td><td className="text-faint">{f.folder}</td><td className="text-right text-faint">{f.size_gb} GB</td>
                <td className="pl-3 text-right">{f.present ? <Check size={14} className="ml-auto text-ok" /> : <X size={14} className="ml-auto text-warn" />}</td></tr>
            ))}
          </tbody></table>
        </Card>
      ))}
      {media && wf && (
        <Card title="Davency workflows & installed loaders">
          <div className="space-y-1.5 text-xs">{wf.workflows.map((w: any) => <div key={w.task} className="flex justify-between"><span>{w.title}</span><span className="font-mono text-faint">{w.file}</span></div>)}</div>
          <div className="mt-4 grid gap-3 text-xs">
            {["UNETLoader", "CLIPLoader", "VAELoader", "LoraLoaderModelOnly", "CheckpointLoaderSimple"].map((k) => (
              <div key={k}><div className="label mb-1">{k}</div><div className="text-mute">{wf.installed[k]?.length ? wf.installed[k].join(" · ") : <span className="text-faint">none</span>}</div></div>
            ))}
            {wf.installed.node_count && <div className="text-faint">{wf.installed.node_count} nodes available in the running Davency.</div>}
          </div>
        </Card>
      )}
    </>
  );
}

// Settings > Motion Models: one card per job, the exact model or tool doing it, where it runs, what it does and does not do.
function MotionModels() {
  const [cats, setCats] = useState<any[] | null>(null);
  useEffect(() => { fetch("/api/mocap/models").then((r) => r.json()).then((r) => setCats(r.categories)).catch(() => setCats([])); }, []);
  if (!cats) return <Card title="Motion models"><Loader2 size={14} className="animate-spin" /></Card>;
  return (<>{cats.map((c) => (
    <Card key={c.id} title={c.title}>
      {c.models.map((m: any) => (
        <div key={m.name} className="border-t border-line py-2 text-[12px] first:border-t-0">
          <div className="flex items-center justify-between gap-2"><span className="text-[13px] text-ink">{m.name}</span>
            <span className={m.installed ? "text-ok" : "text-warn"}>{m.installed ? "installed" : "not installed: Settings > Dependencies"}</span></div>
          <div className="text-faint">{m.version ?? ""} · {m.licence} · runs {m.runs}</div>
          <div className="text-mute">Does: {m.does}</div>
          <div className="text-faint">Does not: {m.does_not}</div>
        </div>))}
    </Card>))}</>);
}

export function ModelsPage() {
  return <Shell icon={Boxes} title="Models"><ModelsContent /></Shell>;
}

// What is in use right now (General): the active agent, the 3D models, the texture route, connection state.
function ActiveSummary({ go }: { go: (t: Tab) => void }) {
  const { status } = useApp();
  const [a, setA] = useState<AgentsState | null>(null);
  const [m, setM] = useState<Models3DState | null>(null);
  const [mo, setMo] = useState<any>(null);
  useEffect(() => { aim.agents().then(setA).catch(() => {}); aim.models3d().then(setM).catch(() => {});
    fetch("/api/mocap/models").then((r) => r.json()).then((r) => setMo(Object.fromEntries(r.categories.map((c: any) => [c.id, c.models])))).catch(() => {}); }, []);
  const act = a?.providers.find((p) => p.active);
  const name = (id?: string) => m?.models.find((x) => x.id === id)?.name ?? id ?? "…";
  const row = (k: string, v: React.ReactNode, t: Tab) => (
    <div className="row"><div className="text-[13px] text-mute">{k}</div><button className="text-right text-[13px] text-ink hover:text-gold" onClick={() => go(t)}>{v}</button></div>);
  return (
    <Card title="In use now">
      {row("Active AI agent", act ? `${act.name}${act.cloud === false ? " · local" : " · cloud"}${a?.settings.local_only ? " · local-only mode" : ""}` : "…", "AI Agent Manager")}
      {row("3D from one picture", name(m?.defaults.single), "3D Generation Models")}
      {row("3D from several views", name(m?.defaults.multi), "3D Generation Models")}
      {row("Textures and PBR", "model texture + 3D Engine bake", "3D Generation Models")}
      {row("Installed 3D models", m ? `${m.models.filter((x) => x.installed).length} of ${m.models.length} known` : "…", "3D Generation Models")}
      {row("Motion capture", mo ? (mo.capture.find((x: any) => x.installed)?.name ?? "MediaPipe Pose not downloaded") : "…", "Motion Models")}
      {row("Text to motion", mo ? (mo.text[0]?.installed ? "MoMask (local)" : "MoMask not installed") : "…", "Motion Models")}
      {row("Connections", `Demon ${status?.ollama.state ?? "…"} · Davency ${status?.comfyui.state ?? "…"} · 3D Engine ${status?.blender.state ?? "…"}`, "API Connections")}
    </Card>
  );
}

function BlenderCard({ heal, busy }: { heal: (n: string) => void; busy: string }) {
  const { status } = useApp();
  const b = status?.blender;
  return (
    <Card title="3D Engine (Blender)" right={badge(b)}>
      <div className="text-[12px] text-faint">{b?.state === "connected" ? `Blender ${b.version}${b.path ? ` · ${b.path}` : ""}` : b?.error}</div>
      <ul className="mt-3 list-disc space-y-1 pl-5 text-[12px] text-mute">
        <li>Runs headless for every 3D job: geometry check and repair, QuadriFlow retopology, UV unwrap, PBR bakes, LODs, collision, part assembly, exports (GLB, FBX, OBJ, STL, .blend).</li>
        <li>"Open in Blender" on a model opens it in a Blender window and checks the scene through the Blender MCP server.</li>
        <li>Each run is its own process; God's Eye waits for it and stops it on a timeout, so none is left running on its own.</li>
      </ul>
      <button className="btn mt-3 !py-1 text-xs" onClick={() => heal("3D Engine")} disabled={!!busy}>{busy === "3D Engine" ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Check and fix</button>
    </Card>
  );
}

function ApiKeysCard({ go }: { go: (t: Tab) => void }) {
  const [a, setA] = useState<AgentsState | null>(null);
  useEffect(() => { aim.agents().then(setA).catch(() => {}); }, []);
  const apis = a?.providers.filter((p) => p.type !== "ollama") ?? [];
  return (
    <Card title="AI providers and keys" right={<button className="btn !py-1 text-xs" onClick={() => go("AI Agent Manager")}>Manage</button>}>
      <p className="mb-2 text-[12px] text-faint">API keys are encrypted with Windows DPAPI for your account and never shown again, never written to project files, browser storage or logs. CLI agents use their own sign-in.</p>
      {apis.map((p) => (
        <div key={p.id} className="flex items-center justify-between gap-3 border-t border-line py-1.5 text-[12px]">
          <span className="text-ink">{p.name} <span className="text-faint">· {p.vendor}</span></span>
          <span className="text-faint">{p.type === "openai" ? (p.key_set ? "key saved" : p.needs_key ? "no key" : "no key needed") : `${p.auth.state}${p.type === "cli" && p.installed ? (p.enabled ? " · enabled" : " · disabled") : ""}`}</span>
        </div>))}
      {a?.unsupported?.map((u: any) => <div key={u.id} className="border-t border-line py-1.5 text-[12px] text-faint"><span className="text-mute">{u.name}</span> · {u.why}</div>)}
    </Card>
  );
}

function MaxCard() {
  const { settings, saveSettings } = useApp();
  const [info, setInfo] = useState<any>(null);
  const [note, setNote] = useState("");
  const [bench, setBench] = useState<any>(null);
  const [benchBusy, setBenchBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = () => api.maxInfo().then((i) => { setInfo(i); setBench((b: any) => b ?? i.benchmark); }).catch(() => {});
  useEffect(() => { load(); }, [settings.max_mode]);
  const p = info?.power;
  const set = async (v: boolean) => { setBusy(true); try { const r = await api.setMax(v); await saveSettings({}); setNote(r.power?.note ?? ""); load(); } finally { setBusy(false); } };
  const v = bench?.verdict;
  return (
    <Card title="Max Power">
      <SwitchRow title="Max Power" hint="More chat memory, models stay loaded longer, deeper web research, higher GPU power limit." on={!!settings.max_mode} onChange={set} disabled={busy} />
      {info && (() => {
        const st = info.profiles.standard, mx = info.profiles.max, on = !!info.enabled;
        const rows: [string, string, string][] = [
          ["Chat memory", `${st.num_ctx.toLocaleString()} tokens`, `${mx.num_ctx.toLocaleString()} tokens`],
          ["Model stays loaded", st.keep_alive, mx.keep_alive],
          ["Web research rounds", String(st.max_rounds), String(mx.max_rounds)],
          ["GPU power limit", `${info.power_limits.standard} W`, `${info.power_limits.max} W`],
        ];
        return (
          <table className="mt-2 w-full text-[13px]"><thead><tr className="text-left text-[12px] text-faint"><th className="pb-1.5 font-normal" /><th className={`font-normal ${!on ? "text-gold" : ""}`}>Standard</th><th className={`font-normal ${on ? "text-gold" : ""}`}>Max Power</th></tr></thead>
            <tbody>{rows.map(([k, a2, b2]) => <tr key={k} className="border-t border-line"><td className="py-2 text-mute">{k}</td><td className={!on ? "text-ink" : "text-faint"}>{a2}</td><td className={on ? "text-ink" : "text-faint"}>{b2}</td></tr>)}</tbody></table>
        );
      })()}
      {p && !p.error && <div className="mt-2 text-[12px] text-faint">GPU now: {p.limit_w} W limit · {Math.round(p.draw_w)} W in use · {Math.round(p.clock_mhz)} MHz</div>}
      {note && <div className="mt-3 rounded-lg bg-surface p-3 text-[12px] text-mute">{note}</div>}
      {p && !p.error && settings.max_mode && p.limit_w < p.max_w && (
        <button className="btn btn-gold mt-3 text-xs" onClick={async () => { setNote("Applying…"); const r = await api.maxElevate(); setNote(r.note); load(); }}>Raise GPU power limit to {p.max_w} W</button>
      )}
      <More label="Does it make replies faster?">
        <p>No. Chat speed is limited by graphics-memory bandwidth, so Max Power does not raise tokens per second on this card. It helps with longer conversations, research, and a higher power ceiling for image, video and 3D work.</p>
        <p>The GPU power limit needs Administrator rights and resets when Windows restarts. God's Eye applies it for you when it can.</p>
        <div className="flex items-center justify-between gap-3 pt-1">
          <span>{bench ? <>Tensor-core speed: <b className="text-ink">{bench.bf16_tflops} TFLOPS</b> {v?.text ? `· ${v.text}` : ""}</> : "Tensor-core speed has not been measured yet."}</span>
          <button className="btn !py-1 text-xs" disabled={benchBusy} onClick={async () => { setBenchBusy(true); try { setBench(await api.benchmark()); } finally { setBenchBusy(false); } }}>{benchBusy ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} Measure</button>
        </div>
        <p>The third-party "gpu-unlock" tool is a firmware-level change that cannot be switched on from an app, and your image, video and 3D models would not speed up with it, so it is not included.</p>
      </More>
    </Card>
  );
}
function InternetCard() {
  const { settings, saveSettings } = useApp();
  const [r, setR] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Card title="Internet">
      <SwitchRow title="Let Demon search the web" hint="It can search and read public pages to answer with current information, and cite its sources." on={!!settings.internet} onChange={(v) => saveSettings({ internet: v })} />
      <More label="Details and test">
        <p>Only the search text and page addresses leave your PC. Private and local addresses are blocked, and web text is treated as untrusted.</p>
        <button className="btn text-xs" disabled={busy} onClick={async () => { setBusy(true); try { setR(await api.internetTest()); } finally { setBusy(false); } }}>{busy ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Test internet tools</button>
        {r && (
          <div className="space-y-1">
            <div>Search: {r.search?.ok ? <span className="text-ok">working</span> : <span className="text-bad">failed {r.search?.error}</span>}</div>
            <div>Page reading: {r.fetch?.ok ? <span className="text-ok">working</span> : <span className="text-bad">failed {r.fetch?.error}</span>}</div>
            <div>Private addresses blocked: {r.private_blocked ? <span className="text-ok">yes</span> : <span className="text-bad">NO</span>}</div>
          </div>
        )}
      </More>
    </Card>
  );
}

function MemoryCard() {
  const { settings, saveSettings } = useApp();
  const [items, setItems] = useState<{ id: string; text: string; source: string; folder?: string | null }[]>([]);
  const [text, setText] = useState("");
  const [all, setAll] = useState(false);
  const load = () => api.memoryAll().then(setItems).catch(() => {});
  useEffect(() => { load(); }, []);
  const shown = all ? items : items.slice(0, 6);
  return (
    <Card title="Memory">
      <SwitchRow title="Overall memory" hint="Learns from all your chats and can look back at earlier ones." on={settings.memory !== false} onChange={(v) => saveSettings({ memory: v })} />
      <SwitchRow title="Folder memory only" hint="In a folder with project memory, use only that folder's notes and chats." on={!!settings.folder_memory_only} onChange={(v) => saveSettings({ folder_memory_only: v })} />
      <SwitchRow title="Learn automatically" hint="Save lasting facts after each reply." on={settings.auto_learn !== false} onChange={(v) => saveSettings({ auto_learn: v })} />
      <div className="mt-4 flex gap-2"><input className="field" placeholder="Add something for Demon to remember…" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={async (e) => { if (e.key === "Enter" && text.trim()) { await api.addMemory(text); setText(""); load(); } }} />
        <button className="btn" onClick={async () => { if (text.trim()) { await api.addMemory(text); setText(""); load(); } }}>Add</button></div>
      <ul className="mt-3 space-y-1">
        {items.length === 0 && <li className="text-[12px] text-faint">Nothing remembered yet.</li>}
        {shown.map((m) => <li key={m.id} className="flex items-center justify-between gap-3 rounded-lg bg-surface px-3 py-2 text-[13px]"><span>{m.text} <span className="text-[11px] text-faint">{m.folder ? `· ${m.folder}` : ""}</span></span>
          <button className="text-faint transition-colors hover:text-bad" title="Forget this" onClick={async () => { await api.delMemory(m.id); load(); }}><X size={13} /></button></li>)}
      </ul>
      {items.length > 6 && <button className="mt-2 text-[12px] text-faint hover:text-mute" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${items.length}`}</button>}
      <More label="Where is it stored?"><p>Locally, in <span className="font-mono">E:\GodsEye\memory</span>. Overall facts are mirrored in <span className="font-mono">_overall\MEMORY.md</span>, and each folder with project memory has its own MEMORY.md. This is retrieval memory; the model itself is not retrained.</p></More>
    </Card>
  );
}

const TABS = ["General", "Dependencies", "Model Registry", "AI Agent Manager", "3D Generation Models", "Motion Models", "Image Generation Models", "Local Model Storage", "GPU and VRAM",
  "Blender Integration", "API Connections", "Context and Memory", "Agent Memory", "Agent Skills", "Automatic AI Routing"] as const;
type Tab = (typeof TABS)[number];

export function SettingsPage() {
  const { status, refreshStatus, settings, saveSettings, models, setModel } = useApp();
  const [tab, setTab] = useState<Tab>("General");
  const [deep, setDeep] = useState<Service | null>(null);
  const [busy, setBusy] = useState("");
  const [prompt, setPrompt] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => { setPrompt(settings.system_prompt ?? ""); }, [settings.system_prompt]);
  useEffect(() => { if (tab === "API Connections") api.comfyDeep().then(setDeep).catch(() => {}); }, [tab]);

  const heal = async (n: string) => {
    setBusy(n);
    try { await api.heal(SVC_KEY[n]); await refreshStatus(); } finally { setBusy(""); }
  };
  const svc: [string, Service | undefined, string][] = [
    ["Demon AI", status?.ollama, status?.ollama.state === "connected" ? `v${status.ollama.version} · ${models.length} models` : ""],
    ["Davency", deep ?? status?.comfyui, status?.comfyui.state === "connected" ? `v${status.comfyui.version}` : ""],
    ["3D Engine", status?.blender, status?.blender.state === "connected" ? `v${status.blender.version}` : ""],
  ];

  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-6 text-[14px]"><Cog size={16} className="text-gold" /><span className="font-medium">Settings</span></header>
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <nav className="flex shrink-0 gap-1 overflow-x-auto border-b border-line p-3 md:w-48 md:flex-col md:border-b-0 md:border-r">
          {TABS.map((t) => (
            <button key={t} onClick={() => setTab(t)} className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-left text-[13px] transition-colors ${tab === t ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>{t}</button>
          ))}
        </nav>
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          <div key={tab} className="page-in mx-auto max-w-2xl space-y-5">
            {tab === "General" && (
              <>
                <Card title="Chat">
                  <Setting title="Model" hint="Demon uses this model by default."><select className="field !w-52" value={settings.preferred_model || ""} onChange={async (e) => { await saveSettings({ preferred_model: e.target.value }); if (e.target.value) setModel(e.target.value); }}>
                    <option value="">Automatic</option>{models.map((m) => <option key={m} value={m}>{modelLabel(m)}</option>)}</select></Setting>
                  <ContextLength compact />
                  <Setting title="Creativity" hint={`Lower is more precise, higher is more varied (${settings.temperature}).`}><input type="range" min={0} max={1.5} step={0.05} className="w-52 accent-gold" value={settings.temperature ?? 0.7} onChange={(e) => saveSettings({ temperature: +e.target.value })} /></Setting>
                  <SwitchRow title="Show reasoning" hint="Shows how Demon thought it through. Slower." on={!!settings.show_thinking} onChange={(v) => saveSettings({ show_thinking: v })} />
                  <More label="System prompt">
                    <textarea className="field min-h-28" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
                    <div className="flex items-center gap-3"><button className="btn text-xs" onClick={async () => { await saveSettings({ system_prompt: prompt }); setSaved(true); setTimeout(() => setSaved(false), 1500); }}>Save</button>{saved && <span className="text-ok">saved</span>}</div>
                  </More>
                </Card>
                <InternetCard />
                <ActiveSummary go={setTab} />
                <AppearanceCard />
              </>
            )}
            {tab === "Dependencies" && <Dependencies />}
        {tab === "Model Registry" && <ModelRegistry />}
        {tab === "Agent Memory" && <AgentMemory />}
        {tab === "Agent Skills" && <AgentSkills />}
        {tab === "AI Agent Manager" && <AgentManager />}
            {tab === "3D Generation Models" && (<><Models3DManager /><Benchmark3D /></>)}
            {tab === "Motion Models" && <MotionModels />}
            {tab === "Image Generation Models" && <ModelsContent demon={false} />}
            {tab === "Local Model Storage" && (<><StorageCard /><ModelsContent media={false} /></>)}
            {tab === "GPU and VRAM" && (<><GpuPanel /><MaxCard /><PerformanceCard /></>)}
            {tab === "Blender Integration" && <BlenderCard heal={heal} busy={busy} />}
            {tab === "Context and Memory" && (<><ContextLength /><ProjectGraphs /><MemoryCard /><LearningCard /></>)}
            {tab === "Automatic AI Routing" && <RoutingPanel />}
            {tab === "API Connections" && (
              <>
                <Card title="Services">
                  {svc.map(([n, s, v]) => (
                    <div key={n} className="row">
                      <div className="min-w-0"><div className="flex items-center gap-2 text-[13.5px]">{n} {badge(s)}</div>
                        <div className="mt-0.5 text-[12px] text-faint">{s?.state === "connected" ? v : s?.error}</div></div>
                      <button className="btn !py-1 text-xs" onClick={() => heal(n)} disabled={!!busy}>{busy === n ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Check and fix</button>
                    </div>
                  ))}
                </Card>
                <ApiKeysCard go={setTab} />
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
