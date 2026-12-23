import { useEffect, useRef, useState } from "react";
import {
  Box, ChevronDown, ChevronRight, Film, FolderInput, FolderOpen, FolderPlus, ListChecks, Loader2, MessageSquarePlus, PanelLeftClose, PanelLeftOpen,
  Pencil, RefreshCw, Search, Settings, Trash2, Image as ImageIcon, Activity, Code2, Plug, Layers, Bot, Plus, PenTool, PersonStanding, Radio, MousePointerClick,
} from "lucide-react";
import { api, type Service } from "../api";
import { useApp, type Page } from "../store";
import { SVC_KEY } from "../models";
import { LogoMark, Wordmark } from "./Logo";
import { Toggle } from "./ui";

// workspaces at the top (like Claude's Projects / Artifacts row); Settings sits at the bottom
// grouped like Claude's sidebar: work first, then God's Eye's own studios, then the machine side
const NAV: { id: Page; label: string; icon: any; group: string }[] = [
  { id: "agents", label: "Agents", icon: Bot, group: "" },
  { id: "code", label: "Code", icon: Code2, group: "" },
  { id: "noca", label: "Computer agent", icon: MousePointerClick, group: "" },
  { id: "image", label: "Images", icon: ImageIcon, group: "Studio" },
  { id: "video", label: "Video", icon: Film, group: "Studio" },
  { id: "3d", label: "3D models", icon: Box, group: "Studio" },
  { id: "refstudio", label: "3D Reference Studio", icon: Layers, group: "Studio" },
  { id: "cad", label: "CAD", icon: PenTool, group: "Studio" },
  { id: "m2m", label: "Mesh2Motion", icon: PersonStanding, group: "Studio" },
  { id: "mocap", label: "RGB Mocap", icon: Radio, group: "Studio" },
  { id: "tasks", label: "Tasks", icon: ListChecks, group: "System" },
  { id: "integrations", label: "Integrations", icon: Plug, group: "System" },
];
const ALL_NAV = [...NAV, { id: "settings" as Page, label: "Settings", icon: Settings }];

function Dot({ s }: { s?: Service }) {
  const c = s?.state === "connected" ? "bg-ok" : s?.state === "error" ? "bg-warn" : "bg-bad";
  return <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${c}`} />;
}

/** One small button at the bottom. Opens a panel with connections, performance switches and the animation switch. */
function StatusPanel({ services, healing, healMsg, heal }: {
  services: [string, Service | undefined, string][]; healing: string | null; healMsg: Record<string, { ok: boolean; text: string }>; heal: (l: string) => void;
}) {
  const { status, settings, saveSettings, motion, setMotion, model } = useApp();
  const [open, setOpen] = useState(false);
  const [maxBusy, setMaxBusy] = useState(false);
  const [info, setInfo] = useState<any>(null);
  const [tps, setTps] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    let alive = true;
    const load = () => { api.maxInfo().then((x) => alive && setInfo(x)).catch(() => {}); api.speed(model).then((x) => alive && setTps(x.last?.tps ?? null)).catch(() => {}); };
    load();
    const t = setInterval(load, 4000);
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => { alive = false; clearInterval(t); document.removeEventListener("mousedown", away); };
  }, [open, model, settings.max_mode]);

  const gpu = status?.gpu;
  const allOk = services.every(([, s]) => s?.state === "connected");
  const toggleMax = async (v: boolean) => { setMaxBusy(true); try { await api.setMax(v); await saveSettings({}); } finally { setMaxBusy(false); } };
  const p = info?.power;

  return (
    <div ref={box} className="relative border-t border-line p-3">
      {open && (
        <div className="pop absolute bottom-full left-3 right-3 z-30 mb-1 space-y-4 rounded-xl border border-line bg-panel p-4 shadow-2xl">
          <div>
            <div className="label mb-2">Connections</div>
            <div className="space-y-2">
              {services.map(([n, s, v]) => {
                const key = SVC_KEY[n] ?? n.toLowerCase();
                return (
                  <div key={n} title={s?.error || ""}>
                    <div className="flex items-center justify-between text-[13px]">
                      <span className="flex items-center gap-2"><Dot s={s} />{n}</span>
                      <span className="flex items-center gap-1.5 text-[12px] text-faint">
                        {s?.state === "connected" ? v || "connected" : s?.state ?? "…"}
                        <button className="btn-ghost btn !p-1" title={`Check ${n} and fix it automatically`} disabled={healing !== null} onClick={() => heal(n)}>
                          <RefreshCw size={12} className={healing === key ? "animate-spin text-gold" : ""} />
                        </button>
                      </span>
                    </div>
                    {healMsg[key] && <div className={`mt-1 text-[11px] leading-snug ${healMsg[key].ok ? "text-ok" : "text-warn"}`}>{healMsg[key].text}</div>}
                  </div>
                );
              })}
            </div>
            {gpu?.available && (
              <div className="mt-3">
                <div className="mb-1 flex justify-between text-[12px] text-faint"><span>Graphics memory</span><span>{(gpu.used_mb / 1024).toFixed(1)} / {(gpu.total_mb / 1024).toFixed(0)} GB</span></div>
                <div className="h-1 overflow-hidden rounded bg-raised"><div className="h-full rounded bg-gold transition-all duration-500" style={{ width: `${(gpu.used_mb / gpu.total_mb) * 100}%` }} /></div>
              </div>
            )}
          </div>

          <div>
            <div className="label mb-1">Performance</div>
            <div className="flex items-center justify-between py-1.5">
              <div><div className="text-[13px]">Max Power</div><div className="text-[11px] text-faint">{info ? `${info.effective.num_ctx / 1024}k memory${p && !p.error ? ` · ${Math.round(p.limit_w)} W` : ""}` : ""}</div></div>
              <Toggle on={!!settings.max_mode} onChange={toggleMax} disabled={maxBusy} label="Max Power" />
            </div>
            <div className="flex items-center justify-between py-1.5">
              <div><div className="text-[13px]">Use CPU, RAM and SSD too</div><div className="text-[11px] text-faint">{settings.combined ? "Combined mode" : "GPU only"}</div></div>
              <Toggle on={!!settings.combined} onChange={(v) => saveSettings({ combined: v })} label="Combined mode" />
            </div>
            <div className="flex items-center justify-between py-1.5">
              <div><div className="text-[13px]">Animations</div><div className="text-[11px] text-faint">{motion ? "On" : "Off"}</div></div>
              <Toggle on={motion} onChange={setMotion} label="Animations" />
            </div>
            {tps != null && <div className="mt-1 text-[11px] text-faint">Last reply: {tps} tokens/s</div>}
          </div>
        </div>
      )}
      <button className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[12px] text-mute transition-colors hover:bg-raised" onClick={() => setOpen(!open)}>
        <Activity size={14} className={allOk ? "text-ok" : "text-warn"} />
        <span className="flex-1">{allOk ? "All systems ready" : "Needs attention"}</span>
        <span className="flex gap-1">{services.map(([n, s]) => <Dot key={n} s={s} />)}</span>
        <ChevronDown size={13} className={`transition-transform ${open ? "" : "rotate-180"}`} />
      </button>
    </div>
  );
}

export default function Sidebar() {
  const { taskCount, tasks, page, setPage, collapsed, setCollapsed, conversations, refreshConversations, activeId, setActiveId, newChat, status, refreshStatus } = useApp();
  const { folders, refreshFolders, openFolder, folderId } = useApp();
  const [q, setQ] = useState("");
  const [searching, setSearching] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [moving, setMoving] = useState<string | null>(null);
  const [adding, setAdding] = useState<{ name: string; pm: boolean } | null>(null);
  const [healing, setHealing] = useState<string | null>(null);
  const [healMsg, setHealMsg] = useState<Record<string, { ok: boolean; text: string }>>({});
  const timer = useRef<number>(undefined);

  const createFolder = async () => {
    if (!adding?.name.trim()) return;
    const f = await api.createFolder(adding.name.trim(), "", adding.pm);
    setAdding(null); await refreshFolders(); openFolder(f.id);
  };
  const heal = async (label: string) => {
    const key = SVC_KEY[label] ?? label.toLowerCase();
    setHealing(key);
    try {
      const r = await api.heal(key);
      setHealMsg((m) => ({ ...m, [key]: { ok: r.ok, text: [...r.actions, r.message].join(". ") } }));
    } catch (e: any) { setHealMsg((m) => ({ ...m, [key]: { ok: false, text: e.message } })); }
    finally { setHealing(null); refreshStatus(); setTimeout(() => setHealMsg((m) => { const { [key]: _x, ...rest } = m; return rest; }), 12000); }
  };
  useEffect(() => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => refreshConversations(q), 200);
  }, [q, refreshConversations]);

  const services: [string, Service | undefined, string][] = [
    ["Demon AI", status?.ollama, status?.ollama.state === "connected" ? `v${status.ollama.version}` : ""],
    ["Davency", status?.comfyui, status?.comfyui.state === "connected" ? `v${status.comfyui.version}` : ""],
    ["3D Engine", status?.blender, status?.blender.state === "connected" ? `v${status.blender.version}` : ""],
  ];

  const chatRow = (c: any, nested: boolean) => (
    <div key={c.id}>
      <div onClick={() => { setActiveId(c.id); setPage("chat"); }}
        className={`group flex cursor-pointer items-center gap-1 rounded-lg py-1.5 pr-2 text-[13px] transition-colors ${nested ? "pl-8" : "pl-3"} ${activeId === c.id && page === "chat" ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>
        {renaming === c.id ? (
          <input autoFocus defaultValue={c.title} className="field !py-0.5" onClick={(e) => e.stopPropagation()}
            onBlur={async (e) => { await api.rename(c.id, e.target.value || c.title); setRenaming(null); refreshConversations(q); }}
            onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
        ) : <span className="min-w-0 flex-1 truncate">{c.title}</span>}
        <span className="hidden items-center gap-1.5 group-hover:flex">
          <button className="text-faint hover:text-ink" title="Move to a folder" onClick={(e) => { e.stopPropagation(); setMoving(moving === c.id ? null : c.id); }}><FolderInput size={13} /></button>
          <button className="text-faint hover:text-ink" title="Rename" onClick={(e) => { e.stopPropagation(); setRenaming(c.id); }}><Pencil size={13} /></button>
          <button className="text-faint hover:text-bad" title="Delete"
            onClick={async (e) => { e.stopPropagation(); if (confirm("Delete this conversation?")) { await api.remove(c.id); if (activeId === c.id) setActiveId(null); refreshConversations(q); refreshFolders(); } }}><Trash2 size={13} /></button>
        </span>
      </div>
      {moving === c.id && (
        <div className="slidedown mx-2 mb-1 rounded-lg border border-line bg-surface p-1 text-[12px]">
          {c.folder_id && <button className="block w-full rounded px-2 py-1 text-left text-mute hover:bg-raised" onClick={async () => { await api.moveChat(c.id, ""); setMoving(null); refreshConversations(q); refreshFolders(); }}>No folder</button>}
          {folders.filter((f) => f.id !== c.folder_id).map((f) => (
            <button key={f.id} className="block w-full truncate rounded px-2 py-1 text-left text-mute hover:bg-raised hover:text-ink" onClick={async () => { await api.moveChat(c.id, f.id); setMoving(null); refreshConversations(q); refreshFolders(); }}>{f.name}</button>
          ))}
          {folders.length === 0 && <div className="px-2 py-1 text-faint">Create a folder first.</div>}
        </div>
      )}
    </div>
  );

  const badge = (n: number) => <span className="ml-auto flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-gold px-1 text-[11px] font-semibold text-[color:var(--on-accent)]">{n}</span>;

  if (collapsed) {
    return (
      <aside className="flex w-[56px] shrink-0 flex-col items-center gap-1 border-r border-line bg-panel py-3">
        <button className="btn-ghost btn !p-2" onClick={() => setCollapsed(false)} title="Expand sidebar"><PanelLeftOpen size={18} /></button>
        <div className="my-2"><LogoMark size={24} /></div>
        <button className="btn-ghost btn !p-2.5" onClick={() => newChat()} title="New chat"><MessageSquarePlus size={18} /></button>
        <button className="btn-ghost btn !p-2.5" onClick={() => { setCollapsed(false); setSearching(true); }} title="Search chats"><Search size={18} /></button>
        {ALL_NAV.map((n) => (
          <button key={n.id} title={n.label} onClick={() => setPage(n.id)} className={`btn-ghost btn relative !p-2.5 ${page === n.id ? "!bg-raised !text-gold" : ""}`}>
            <n.icon size={18} />{n.id === "tasks" && taskCount > 0 && <span className="absolute right-1 top-1 h-2 w-2 rounded-full bg-gold" />}
          </button>
        ))}
        <div className="mt-auto flex flex-col gap-2 pb-2">{services.map(([n, s]) => <div key={n} title={`${n}: ${s?.state}`} className="flex justify-center"><Dot s={s} /></div>)}</div>
      </aside>
    );
  }

  const firstTask = tasks.running[0];

  return (
    <aside className="flex w-[264px] shrink-0 flex-col border-r border-line bg-panel">
      <div className="flex items-center justify-between px-4 pb-3 pt-4">
        <Wordmark />
        <button className="btn-ghost btn !p-1.5" onClick={() => setCollapsed(true)} title="Collapse sidebar"><PanelLeftClose size={17} /></button>
      </div>

      <div className="space-y-0.5 px-2">
        <button onClick={() => newChat()} className={`mb-1 flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13.5px] font-medium transition-colors ${page === "chat" && !activeId ? "bg-raised text-ink" : "text-ink hover:bg-surface"}`}>
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-gold text-[color:var(--on-accent)]"><Plus size={15} strokeWidth={2.5} /></span> New chat</button>
        <button onClick={() => { setSearching((s) => !s); if (searching) setQ(""); }} className={`flex w-full items-center gap-3 rounded-lg px-3 py-1.5 text-[13px] transition-colors ${searching ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>
          <Search size={16} /> Search</button>
        {searching && <div className="slidedown px-1 pb-1 pt-1"><input autoFocus className="field" placeholder="Search chats…" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") { setSearching(false); setQ(""); } }} /></div>}
        {NAV.map((n, i) => (<div key={n.id}>
          {n.group && n.group !== NAV[i - 1]?.group && <div className="label px-3 pb-1 pt-3">{n.group}</div>}
          <button onClick={() => setPage(n.id)}
            className={`flex w-full items-center gap-3 rounded-lg px-3 py-1.5 text-[13px] transition-colors ${page === n.id ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>
            <n.icon size={16} className={page === n.id ? "text-gold" : ""} /> {n.label}
            {n.id === "tasks" && taskCount > 0 && badge(taskCount)}
          </button>
        </div>))}
      </div>

      <div className="mt-3 min-h-[120px] flex-1 overflow-y-auto px-2 pb-2">
        <div className="flex items-center justify-between px-2 pb-1"><span className="label">Projects</span>
          <button className="text-faint transition-colors hover:text-gold" title="New folder" onClick={() => setAdding({ name: "", pm: true })}><FolderPlus size={14} /></button></div>
        {adding && (
          <div className="slidedown mb-2 space-y-2 rounded-lg border border-line bg-surface p-2.5">
            <input autoFocus className="field" placeholder="Folder name" value={adding.name} onChange={(e) => setAdding({ ...adding, name: e.target.value })}
              onKeyDown={(e) => { if (e.key === "Enter") createFolder(); if (e.key === "Escape") setAdding(null); }} />
            <label className="flex cursor-pointer items-center justify-between gap-2 text-[12px] text-mute">Keep its memory in a MEMORY.md file<Toggle on={adding.pm} onChange={(v) => setAdding({ ...adding, pm: v })} label="Project memory" /></label>
            <div className="flex gap-2"><button className="btn btn-gold !py-1 text-xs" onClick={createFolder}>Create</button><button className="btn !py-1 text-xs" onClick={() => setAdding(null)}>Cancel</button></div>
          </div>
        )}
        {folders.length === 0 && !adding && <div className="px-2 pb-1 text-[12px] text-faint">Group chats into projects with their own memory.</div>}
        {folders.map((f) => {
          const isOpen = !!open[f.id];
          return (
            <div key={f.id}>
              <div className={`group flex items-center gap-1 rounded-lg px-1.5 py-1.5 text-[13px] transition-colors ${page === "folder" && folderId === f.id ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>
                <button className="text-faint hover:text-ink" onClick={() => setOpen((o) => ({ ...o, [f.id]: !isOpen }))}>{isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</button>
                <button className="flex min-w-0 flex-1 items-center gap-1.5 text-left" onClick={() => { openFolder(f.id); setOpen((o) => ({ ...o, [f.id]: true })); }} title="Open folder"><FolderOpen size={14} className="shrink-0 text-gold" /><span className="truncate">{f.name}</span></button>
                <span className="text-[11px] text-faint group-hover:hidden">{f.chats || ""}</span>
                <button className="hidden text-faint hover:text-gold group-hover:block" title="New chat in this folder" onClick={() => newChat(f.id)}><MessageSquarePlus size={13} /></button>
              </div>
              {isOpen && <div className="slidedown">{conversations.filter((c) => c.folder_id === f.id).map((c) => chatRow(c, true))}</div>}
            </div>
          );
        })}

        <div className="label mt-4 px-2 pb-1">{q ? "Search results" : "Recents"}</div>
        {conversations.length === 0 && <div className="px-2 py-1 text-[12px] text-faint">{q ? "No matching chats." : "No chats yet."}</div>}
        {conversations.filter((c) => !c.folder_id || q).map((c) => chatRow(c, false))}
      </div>

      <nav className="border-t border-line px-2 py-2">
        <button onClick={() => setPage("settings")}
          className={`flex w-full items-center gap-3 rounded-lg px-3 py-1.5 text-[13px] transition-colors ${page === "settings" || page === "models" ? "bg-raised text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}>
          <Settings size={16} className={page === "settings" ? "text-gold" : ""} /> Settings
        </button>
      </nav>

      {taskCount > 0 && (
        <button className="slidedown mx-3 mb-2 rounded-lg border border-line bg-surface px-3 py-2 text-left" onClick={() => setPage("tasks")}>
          <div className="flex items-center gap-2 text-[12px] text-ink"><Loader2 size={12} className="animate-spin text-gold" />
            <span className="truncate">{firstTask ? firstTask.message || "Working" : "Answering"}</span></div>
          {firstTask && <div className="mt-1.5 h-1 overflow-hidden rounded bg-raised"><div className="h-full rounded bg-gold transition-all duration-500" style={{ width: `${Math.max(4, Math.round(firstTask.progress * 100))}%` }} /></div>}
        </button>
      )}

      <StatusPanel services={services} healing={healing} healMsg={healMsg} heal={heal} />
    </aside>
  );
}
