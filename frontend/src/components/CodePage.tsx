import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUp, Check, ChevronDown, ChevronRight, Circle, CircleDot, Code2, ExternalLink, Eye, File as FileIcon, FilePlus2, FileText, Folder, FolderOpen, Globe, Loader2,
  MessageSquare, PanelLeft, Pencil, Play, Plug, Plus, RotateCw, Search, ShieldAlert, ShieldCheck, Square, Terminal, Trash2, Undo2, X,
} from "lucide-react";
import { api, codeApi, streamPost, type AgentInfo, type CodeEntry } from "../api";
import { LogoMark } from "./Logo";
import { Toggle } from "./ui";
import { EffortMenu, useCtxTable } from "./Chat";
import { useApp } from "../store";
import { EFFORTS, modelLabel } from "../models";

interface Tool { name: string; summary: string; sources?: { title: string; url: string }[]; diff?: string | null; output?: string }
interface Verify { ok: boolean | null; command: string; summary: string; text?: string; attempt?: number }
interface Todo { content: string; status: string }
interface Ctx { used: number; max: number }
interface Approval { id: string; kind: "edit" | "command" | "mcp"; detail: string; danger?: boolean; always?: string | null; args?: string; decision?: string }
interface Proc { name: string; cmd: string; running: boolean; url: string | null; started: number; tail: string }
interface McpServer { id: string; name: string; source: string; transport: string; url?: string | null; command?: string | null; running: boolean }
interface CMsg {
  id: string; role: "user" | "assistant"; text: string; tools: Tool[];
  kind?: "doc" | "need" | "compact" | "info"; needPaths?: string[]; origPrompt?: string; resolved?: boolean; saved?: string;
  error?: string; note?: string; agent?: string; thinking?: string; secs?: number; todos?: Todo[]; ctx?: Ctx; md?: string; approvals?: Approval[];
  verify?: Verify | null; undo?: string | null; created?: string[]; modified?: string[]; undone?: string; model?: string;
}
const uid = () => Math.random().toString(36).slice(2, 10);
const ago = (t: number) => { const s = Date.now() / 1000 - t; return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)}m ago` : s < 86400 ? `${Math.floor(s / 3600)}h ago` : `${Math.floor(s / 86400)}d ago`; };
const ktok = (n: number) => (n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n));
const lsGet = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const lsSet = (k: string, v: string) => { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch { /* ignore */ } };
const BEST_CODE = ["qwen3.6:27b", "qwen3.8:27b", "qwen3.6:35b", "qwen3.5:27b"];
const COMMANDS = [
  { cmd: "/clear", desc: "Start a new chat" },
  { cmd: "/compact", desc: "Summarise this chat to free up context" },
  { cmd: "/context", desc: "Show what fills the context window" },
  { cmd: "/init", desc: "Read the project and write DEMON.md" },
  { cmd: "/help", desc: "Show commands and shortcuts" },
];
const VERBS = ["Thinking", "Pondering", "Working", "Mulling", "Figuring", "Brewing", "Crafting"];
const GLYPHS = ["·", "✢", "✳", "✶", "✻", "✽", "✻", "✶", "✳", "✢"];
const PART_COLORS: Record<string, string> = {
  "Messages": "var(--color-gold)", "System tools": "#f97316", "MCP tools": "#14b8a6", "System prompt": "#9ca3af", "Memory files": "#6b7280", "Compacted summary": "#a78bfa",
};

/** One folder level of the file tree. Clicking a file adds it to your prompt as context. */
function Dir({ root, rel, level, picked, toggle }: { root: string; rel: string; level: number; picked: string[]; toggle: (rel: string) => void }) {
  const [items, setItems] = useState<CodeEntry[] | null>(null);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  useEffect(() => { setItems(null); codeApi.tree(root, rel).then(setItems).catch(() => setItems([])); }, [root, rel]);
  if (!items) return <div className="py-1 text-[12px] text-faint" style={{ paddingLeft: 12 + level * 14 }}>…</div>;
  return (
    <div>
      {items.map((e) => {
        const on = picked.includes(e.rel);
        return (
          <div key={e.rel}>
            <button className={`flex w-full items-center gap-1.5 rounded-md py-[3px] pr-2 text-left text-[13px] transition-colors ${on ? "bg-gold/15 text-ink" : "text-mute hover:bg-surface hover:text-ink"}`}
              style={{ paddingLeft: 8 + level * 14 }} onClick={() => (e.dir ? setOpen((o) => ({ ...o, [e.rel]: !o[e.rel] })) : toggle(e.rel))} title={e.dir ? "Open folder" : on ? "Remove from prompt" : "Add to prompt"}>
              {e.dir ? (open[e.rel] ? <ChevronDown size={12} className="shrink-0 text-faint" /> : <ChevronRight size={12} className="shrink-0 text-faint" />) : <span className="w-3 shrink-0" />}
              {e.dir ? <Folder size={13} className="shrink-0 text-gold" /> : on ? <Check size={13} className="shrink-0 text-gold" /> : <FileIcon size={13} className="shrink-0 text-faint" />}
              <span className="truncate">{e.name}</span>
            </button>
            {e.dir && open[e.rel] && <div className="slidedown"><Dir root={root} rel={e.rel} level={level + 1} picked={picked} toggle={toggle} /></div>}
          </div>
        );
      })}
      {items.length === 0 && <div className="py-1 text-[12px] text-faint" style={{ paddingLeft: 12 + level * 14 }}>empty</div>}
    </div>
  );
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="mt-1 max-h-72 overflow-auto rounded-md border border-line bg-[color:var(--code-bg)] py-1.5 font-mono text-[11.5px] leading-[1.45]">
      {diff.split("\n").filter((l) => !l.startsWith("---") && !l.startsWith("+++")).map((l, i) => (
        <div key={i} className={`px-3 ${l.startsWith("+") ? "bg-ok/15 text-ok" : l.startsWith("-") ? "bg-bad/15 text-bad" : l.startsWith("@@") ? "text-faint" : "text-[color:var(--code-fg)]"}`}>{l || " "}</div>
      ))}
    </pre>
  );
}

function ToolLine({ t }: { t: Tool }) {
  const [open, setOpen] = useState(true);
  const isVerify = t.name === "verify";
  const passed = isVerify && /passed|exit 0\b/.test(t.summary);
  const [outOpen, setOutOpen] = useState(isVerify && !passed);   // failed checks show their output straight away
  const bad = /block|error|declined|failed|refused|syntax error|exit -?[1-9]/.test(t.summary);
  const wrote = /^(edited|created)/.test(t.summary);
  const Icon = isVerify ? (passed ? ShieldCheck : ShieldAlert) : wrote ? Pencil : /web/.test(t.summary) ? Globe : /^(ran|running|started|stopped)/.test(t.summary) ? Terminal
    : /MCP/.test(t.summary) ? Plug : /search|found /.test(t.summary) ? Search : bad ? X : Eye;
  return (
    <div>
      <div className={`flex items-center gap-2 text-[12px] ${passed ? "text-ok" : bad ? "text-warn" : wrote ? "text-gold" : "text-faint"}`}>
        <Icon size={12} className="shrink-0" /><span className="truncate font-mono">{t.summary}</span>
        {t.sources && t.sources.length === 1 && <a className="shrink-0 text-gold hover:underline" href={t.sources[0].url} target="_blank" rel="noreferrer">open</a>}
        {t.diff && <button className="shrink-0 text-faint hover:text-ink" onClick={() => setOpen(!open)}>{open ? "hide diff" : "show diff"}</button>}
        {t.output && <button className="shrink-0 text-faint hover:text-ink" onClick={() => setOutOpen(!outOpen)}>{outOpen ? "hide output" : "show output"}</button>}
      </div>
      {t.diff && open && <DiffView diff={t.diff} />}
      {t.output && outOpen && <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded-md border border-line bg-[color:var(--code-bg)] px-3 py-1.5 font-mono text-[11.5px] leading-[1.45] text-[color:var(--code-fg)]">{t.output}</pre>}
    </div>
  );
}

/** End of a turn that changed files: the real verification result, and one-click undo of everything the turn changed. */
function TurnResult({ m, onUndo }: { m: CMsg; onUndo: () => void }) {
  const files = (m.created?.length ?? 0) + (m.modified?.length ?? 0);
  if (!m.verify && !m.undo) return null;
  const v = m.verify;
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-[12px]">
      {v ? (
        <span className={`flex items-center gap-1.5 ${v.ok ? "text-ok" : v.ok === false ? "text-bad" : "text-warn"}`}>
          {v.ok ? <ShieldCheck size={13} /> : <ShieldAlert size={13} />}
          {v.ok ? "Verified" : v.ok === false ? "Verification failed" : "Not verified"}: <span className="font-mono">{v.summary}</span>{v.attempt && v.attempt > 1 ? ` (run ${v.attempt})` : ""}
        </span>
      ) : <span className="flex items-center gap-1.5 text-faint"><ShieldAlert size={13} /> No build or test command in this project, only per-file syntax checks ran</span>}
      {files > 0 && <span className="text-faint">· {m.modified?.length ?? 0} changed, {m.created?.length ?? 0} created</span>}
      {m.undo && !m.undone && <button className="btn ml-auto !py-0.5 text-[11.5px]" title={[...(m.modified ?? []), ...(m.created ?? [])].join("\n")} onClick={onUndo}><Undo2 size={12} /> Undo these changes</button>}
      {m.undone && <span className="ml-auto text-faint">{m.undone}</span>}
    </div>
  );
}

function TodoList({ items }: { items: Todo[] }) {
  return (
    <div className="space-y-1 rounded-lg border border-line px-3 py-2">
      {items.map((t, i) => (
        <div key={i} className={`flex items-start gap-2 text-[13px] ${t.status === "completed" ? "text-faint line-through" : t.status === "in_progress" ? "text-ink" : "text-mute"}`}>
          {t.status === "completed" ? <Check size={14} className="mt-0.5 shrink-0 text-ok" /> : t.status === "in_progress" ? <CircleDot size={14} className="mt-0.5 shrink-0 text-gold" /> : <Circle size={14} className="mt-0.5 shrink-0" />}
          <span>{t.content}</span>
        </div>
      ))}
    </div>
  );
}

/** Pauses the agent until you choose, like Claude Code's permission prompts. */
function ApprovalCard({ a, onDecide }: { a: Approval; onDecide: (id: string, d: "once" | "always" | "deny") => void }) {
  const title = a.kind === "edit" ? "Allow Demon to change files?" : a.kind === "command" ? "Run this command?" : "Use this MCP tool?";
  return (
    <div className={`fadeup rounded-xl border p-4 ${a.danger ? "border-bad/60 bg-bad/10" : "border-warn/50 bg-warn/10"}`}>
      <div className="text-[14px] text-ink">{title}</div>
      {a.kind === "command" ? <pre className="mt-2 whitespace-pre-wrap rounded-md bg-[color:var(--code-bg)] px-3 py-2 font-mono text-[12.5px] text-[color:var(--code-fg)]">{a.detail}</pre>
        : <div className="mt-1 text-[12.5px] text-mute">{a.detail}</div>}
      {a.args && <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap rounded-md bg-[color:var(--code-bg)] px-3 py-2 font-mono text-[11.5px] text-[color:var(--code-fg)]">{a.args}</pre>}
      {a.danger && <div className="mt-2 text-[12px] text-bad">This command can delete or change things beyond normal project work. Read it carefully.</div>}
      {a.decision ? <div className="mt-2 text-[12px] text-faint">{a.decision === "deny" ? "Denied." : a.decision === "always" ? "Always allowed." : "Allowed once."}</div> : (
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="btn btn-gold" onClick={() => onDecide(a.id, "once")}><Check size={14} /> {a.kind === "edit" ? "Allow" : "Allow once"}</button>
          {(a.kind === "edit" || a.always) && <button className="btn" onClick={() => onDecide(a.id, "always")}>
            {a.kind === "edit" ? "Always allow edits here" : a.kind === "command" ? <>Always allow <span className="font-mono">{a.always}</span></> : "Always allow this tool"}</button>}
          <button className="btn" onClick={() => onDecide(a.id, "deny")}>Deny</button>
        </div>
      )}
    </div>
  );
}

/** The Claude Code style working line: animated glyph, a verb, elapsed time, tokens, and how to interrupt. */
function Working({ verb, since, tokens }: { verb: string; since: number; tokens: number }) {
  const { motion } = useApp();
  const [tick, setTick] = useState(0);
  useEffect(() => { const t = setInterval(() => setTick((x) => x + 1), 120); return () => clearInterval(t); }, []);
  const secs = Math.max(0, Math.floor((Date.now() - since) / 1000));
  return (
    <div className="flex items-center gap-2 text-[13px]">
      <span className="w-4 text-center text-[16px] leading-none text-gold">{motion ? GLYPHS[tick % GLYPHS.length] : "✻"}</span>
      <span className="text-ink">{verb}…</span>
      <span className="text-faint">({secs}s{tokens ? ` · ↓ ${ktok(tokens)} tokens` : ""} · esc to interrupt)</span>
    </div>
  );
}

function Ring({ pct }: { pct: number }) {
  const r = 7, c = 2 * Math.PI * r;
  const color = pct >= 80 ? "var(--color-bad)" : pct >= 60 ? "var(--color-warn)" : "var(--color-gold)";
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" className="-rotate-90">
      <circle cx="9" cy="9" r={r} fill="none" stroke="var(--color-raised)" strokeWidth="2.5" />
      <circle cx="9" cy="9" r={r} fill="none" stroke={color} strokeWidth="2.5" strokeDasharray={c} strokeDashoffset={c * (1 - pct / 100)} style={{ transition: "stroke-dashoffset .4s" }} />
    </svg>
  );
}

type Breakdown = Awaited<ReturnType<typeof codeApi.context>>;

/** Like Claude Code's context panel: what fills the window, how much is left, and Compact session. */
function ContextPanel({ data, measured, onCompact, busy }: { data: Breakdown | null; measured: Ctx | null; onCompact: () => void; busy: boolean }) {
  if (!data) return <div className="p-4 text-[12px] text-faint">Measuring…</div>;
  const mx = data.max;
  const used = Math.max(data.used, measured?.used ?? 0);
  const pct = Math.round((used / mx) * 100);
  const rows = [...data.parts.map((p) => ({ ...p, color: PART_COLORS[p.name] ?? "#6b7280" })), { name: "Autocompact buffer", tokens: data.autocompact_buffer, color: "#3f3f46" }];
  const free = Math.max(0, mx - used - data.autocompact_buffer);
  return (
    <div className="space-y-3 p-4">
      <div className="text-[14px] font-medium text-ink">Context</div>
      <div className="flex items-baseline justify-between text-[13px]"><span className="text-ink">{pct}% used</span><span className="text-faint">{ktok(used)} / {ktok(mx)}</span></div>
      <div className="flex h-1.5 overflow-hidden rounded-full bg-raised">
        {rows.map((r) => r.tokens > 0 && <div key={r.name} style={{ width: `${(r.tokens / mx) * 100}%`, background: r.color }} className="transition-all duration-500" />)}
      </div>
      <div className="space-y-1.5">
        {rows.map((r) => (
          <div key={r.name} className="flex items-center gap-2 text-[12.5px]">
            <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: r.color }} />
            <span className="flex-1 text-mute">{r.name}</span><span className="w-14 text-right text-ink">{ktok(r.tokens)}</span><span className="w-12 text-right text-faint">{((r.tokens / mx) * 100).toFixed(1)}%</span>
          </div>
        ))}
        <div className="flex items-center gap-2 text-[12.5px]"><span className="h-2.5 w-2.5 shrink-0 rounded-sm border border-line" /><span className="flex-1 text-mute">Free space</span>
          <span className="w-14 text-right text-ink">{ktok(free)}</span><span className="w-12 text-right text-faint">{((free / mx) * 100).toFixed(1)}%</span></div>
      </div>
      {(data.memory_files.length > 0 || data.mcp_tools.length > 0 || data.mcp_unloaded.length > 0) && (
        <div className="space-y-0.5 border-t border-line pt-2 text-[12px] text-faint">
          {data.memory_files.length > 0 && <div>Memory files: {data.memory_files.join(", ")}</div>}
          {data.mcp_tools.length > 0 && <div>MCP tools: {data.mcp_tools.length}</div>}
          {data.mcp_unloaded.length > 0 && <div>Not connected yet: {data.mcp_unloaded.join(", ")} (counted after the first message)</div>}
        </div>
      )}
      <div className="flex items-center justify-between border-t border-line pt-3 text-[12.5px]">
        <span className="text-mute">{ktok(Math.max(0, Math.round(mx * 0.8) - used))} until auto-compact</span>
        <button className="btn !py-1 text-xs" disabled={busy} onClick={onCompact}>Compact session</button>
      </div>
    </div>
  );
}

function Popover({ open, onClose, children, className = "" }: { open: boolean; onClose: () => void; children: React.ReactNode; className?: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node) && !(e.target as HTMLElement).closest?.("[data-pop-trigger]")) onClose(); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open, onClose]);
  if (!open) return null;
  return <div ref={box} className={`pop absolute bottom-full z-30 mb-2 rounded-xl border border-line bg-panel shadow-2xl ${className}`}>{children}</div>;
}

export default function CodePage() {
  const { models, model: appModel, settings, page, setCtx: setAppCtx, setCodeRoot } = useApp();
  const [root, setRoot] = useState<string | null>(null);
  const [recent, setRecent] = useState<string[]>([]);
  const [pathIn, setPathIn] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [msgs, setMsgs] = useState<CMsg[]>([]);
  const [running, setRunning] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  // ---- per-project preferences (saved and restored for each folder)
  const [agent, setAgent] = useState("demon");
  const [cmodel, setCmodel] = useState("");
  const [effort, setEffort] = useState(2);
  const [web, setWeb] = useState(false);
  const [edit, setEdit] = useState(false);
  const [mdAuto, setMdAuto] = useState(true);
  const [side, setSide] = useState<"chats" | "files" | "">("chats");
  const [mcpOn, setMcpOn] = useState<string[]>([]);
  const [cmds, setCmds] = useState(true);
  const [verify, setVerify] = useState(true);
  const [allow, setAllow] = useState<{ commands: string[]; mcp: string[] }>({ commands: [], mcp: [] });
  const prefsFor = useRef<string | null>(null);
  // ---- chats, context, tools, processes
  const [sid, setSid] = useState<string | null>(null);
  const [chats, setChats] = useState<{ id: string; title: string; updated: number }[]>([]);
  const [ctx, setCtx] = useState<Ctx | null>(null);
  const [ctxOpen, setCtxOpen] = useState(false);
  const [ctxData, setCtxData] = useState<Breakdown | null>(null);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [mcpServers, setMcpServers] = useState<McpServer[]>([]);
  // the app-wide context panel shows this tab's project and context use while the tab is on screen
  useEffect(() => { setCodeRoot(root); }, [root, setCodeRoot]);
  const [repo, setRepo] = useState<any>(null);   // repository map of the open folder (languages, verify command, git)
  useEffect(() => { setRepo(null); if (root) codeApi.repomap(root).then(setRepo).catch(() => {}); }, [root]);
  useEffect(() => {
    if (page === "code") setAppCtx({ used: ctx?.used ?? 0, max: ctx?.max ?? 0, label: "Code session", model: agent === "demon" ? cmodel || appModel : undefined });
  }, [page, ctx, setAppCtx, agent, cmodel, appModel]);
  const [mcpInfo, setMcpInfo] = useState<Record<string, string>>({});
  const [procsList, setProcs] = useState<Proc[]>([]);
  const [preview, setPreview] = useState<string | null>(null);
  const [previewKey, setPreviewKey] = useState(0);
  const [folderMenu, setFolderMenu] = useState(false);
  const [live, setLive] = useState<{ verb: string; since: number; tokens: number }>({ verb: "Thinking", since: Date.now(), tokens: 0 });
  const ctrl = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const ta = useRef<HTMLTextAreaElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const cur = agents.find((a) => a.id === agent);
  const agentName = agent === "demon" ? "Demon" : cur?.name ?? agent;
  const model = cmodel && (!models.length || models.includes(cmodel)) ? cmodel : appModel;   // a folder's saved model may have been deleted since
  const ctxTable = useCtxTable();
  useEffect(() => {   // warm-up: the Code agent's model is loaded at its context while you type
    if (!model || page !== "code" || agent !== "demon" || !ctxTable[model]) return;
    const t = window.setTimeout(() => { api.warmModel(model, effort, true).catch(() => {}); }, 700);
    return () => window.clearTimeout(t);
  }, [model, effort, page, agent, ctxTable]);

  const refreshChats = (r = root) => { if (r) codeApi.sessions(r).then(setChats).catch(() => {}); };
  const lastCtx = (ms: CMsg[]) => [...ms].reverse().find((m) => m.ctx)?.ctx ?? null;

  const openFolder = async (path: string) => {
    setBusy(true); setErr(""); setFolderMenu(false);
    try {
      const r = await codeApi.open(path);
      if (r.root !== root) {
        setPicked([]); setPreview(null);
        prefsFor.current = null;
        const [s, p] = await Promise.all([codeApi.session(r.root).catch(() => ({ id: null, messages: [] })), codeApi.prefs(r.root).catch(() => ({} as Record<string, any>))]);
        setMsgs(s.messages ?? []); setSid(s.id ?? null); setCtx(lastCtx(s.messages ?? []));
        setAgent(p.agent ?? "demon"); setCmodel(p.model ?? BEST_CODE.find((m) => models.includes(m)) ?? ""); setEffort(p.effort ?? 2); setWeb(p.web ?? !!settings.internet);
        setEdit(!!p.edit); setMdAuto(p.md_auto ?? true); setSide(p.panel ?? "chats"); setMcpOn(p.mcp ?? []); setCmds(p.cmds ?? true); setVerify(p.verify ?? true);
        setAllow({ commands: p.allow?.commands ?? [], mcp: p.allow?.mcp ?? [] });
        setText(lsGet(`ge-code-draft:${r.root}`) ?? "");   // what you had typed here last time
        prefsFor.current = r.root;
        refreshChats(r.root);
      }
      setRoot(r.root);
      codeApi.recent().then(setRecent).catch(() => {});
      setTimeout(() => ta.current?.focus(), 100);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  useEffect(() => {
    codeApi.recent().then(setRecent).catch(() => {});
    api.agents().then((r) => setAgents(r.agents.filter((a) => a.installed))).catch(() => {});
    codeApi.mcp().then(setMcpServers).catch(() => {});
    codeApi.last().then((r) => { if (r.root) openFolder(r.root); }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // keep the half-written message for this folder, even across restarts
  useEffect(() => { if (root && prefsFor.current === root) lsSet(`ge-code-draft:${root}`, text); }, [text, root]);
  // save this folder's settings whenever you change one, so they are the same next time
  useEffect(() => {
    if (!root || prefsFor.current !== root) return;
    const t = setTimeout(() => codeApi.savePrefs(root, { agent, model: cmodel, effort, web, edit, md_auto: mdAuto, panel: side, mcp: mcpOn, cmds, verify, allow }).catch(() => {}), 300);
    return () => clearTimeout(t);
  }, [root, agent, cmodel, effort, web, edit, mdAuto, side, mcpOn, cmds, verify, allow]);
  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight }); }, [msgs, running]);
  useEffect(() => {
    if (!root || running || compacting || msgs.length === 0) return;
    const t = setTimeout(() => { codeApi.saveSession(root, sid, msgs).then((r) => { setSid(r.id); refreshChats(); }).catch(() => {}); }, 400);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [msgs, running, compacting, root]);
  useEffect(() => {
    if (!root) return;
    const load = () => codeApi.procs(root).then(setProcs).catch(() => {});
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [root]);
  useEffect(() => {
    if (!folderMenu) return;
    const away = (e: MouseEvent) => { if (menu.current && !menu.current.contains(e.target as Node)) setFolderMenu(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [folderMenu]);
  useEffect(() => { const t = ta.current; if (!t) return; t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 200) + "px"; }, [text]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape" && (running || compacting)) ctrl.current?.abort(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [running, compacting]);

  const pick = async () => { setBusy(true); try { const r = await codeApi.pick(); if (r.path) await openFolder(r.path); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const toggleFile = (rel: string) => setPicked((p) => (p.includes(rel) ? p.filter((x) => x !== rel) : [...p, rel].slice(-12)));
  const patch = (id: string, fn: (m: CMsg) => CMsg) => setMsgs((ms) => ms.map((m) => (m.id === id ? fn(m) : m)));
  const newChat = () => { if (running) return; setMsgs([]); setSid(null); setCtx(null); setTimeout(() => ta.current?.focus(), 50); };
  const openChat = async (id: string) => {
    if (running || !root) return;
    const s = await codeApi.session(root, id);
    setMsgs(s.messages ?? []); setSid(s.id); setCtx(lastCtx(s.messages ?? []));
  };

  /** Everything after the last compaction, plus that compaction's summary. */
  const context = (ms: CMsg[]) => {
    let i = -1;
    ms.forEach((m, k) => { if (m.kind === "compact") i = k; });
    const summary = i >= 0 ? ms[i].text : null;
    const history = ms.slice(i + 1).filter((m) => !m.kind && m.text).map((m) => ({ role: m.role, content: m.text }));
    return { summary, history };
  };
  const openContext = async () => {
    if (!root) return;
    setCtxOpen(true); setCtxData(null);
    const { summary, history } = context(msgs);
    codeApi.context({ root, history, summary, prompt: text, edit, effort, web, mcp: mcpOn, cmds, model: agent === "demon" ? model : undefined }).then(setCtxData).catch(() => {});
  };

  const turnOnEdit = (v: boolean) => {
    if (v && !confirm(`Let ${agentName} create and change files in\n${root}\n\n${agent === "demon" ? "Replaced files are backed up first. " : "Use git or a backup so you can undo. "}`)) return;
    setEdit(v);
  };

  const compact = async (auto = false) => {
    if (!root || running || compacting) return;
    setCtxOpen(false);
    const { summary, history } = context(msgs);
    if (history.length < 2) { if (!auto) setErr("Nothing to compact yet."); return; }
    setCompacting(true); setLive({ verb: "Compacting conversation", since: Date.now(), tokens: 0 });
    try {
      const r = await codeApi.compact(root, history, summary, model || undefined, mdAuto);
      const est = Math.round(r.summary.length / 3.5) + 2500;
      setMsgs((m) => [...m, { id: uid(), role: "assistant", kind: "compact", text: r.summary, tools: [], agent: "Demon", ctx: { used: est, max: ctx?.max ?? 32768 }, md: r.md ?? undefined }]);
      setCtx({ used: est, max: ctx?.max ?? 32768 });
    } catch (e: any) { setErr("Compacting failed: " + e.message); } finally { setCompacting(false); }
  };

  const openPreview = (u: string) => { setPreview(u); setPreviewKey((k) => k + 1); if (window.innerWidth < 1400) setSide(""); };   // room for the app
  const decide = (aid: string, d: "once" | "always" | "deny") => codeApi.approve(aid, d).catch((e) => setErr(e.message));
  const undoTurn = async (m: CMsg) => {
    if (!root || !m.undo) return;
    const list = [...(m.modified ?? []).map((f) => `restore ${f}`), ...(m.created ?? []).map((f) => `delete ${f} (created by Demon)`)];
    if (!confirm(`Undo this turn's changes in ${root}?\n\n${list.join("\n")}\n\nThe current versions are backed up first, so this can be undone too.`)) return;
    try {
      const r = await codeApi.restore(root, m.undo);
      patch(m.id, (x) => ({ ...x, undone: `Undone: ${r.restored.length} restored, ${r.removed.length} removed${r.missing.length ? `, ${r.missing.length} had no backup` : ""}` }));
    } catch (e: any) { setErr("Undo failed: " + e.message); }
  };

  const send = async (prompt = text, opts?: { edit?: boolean; again?: boolean }) => {
    if (!root || !prompt.trim() || running || compacting) return;
    if (!opts?.again && prompt.trim().startsWith("/")) return runCommand(prompt.trim());
    const useEdit = opts?.edit ?? edit;
    if (agent !== "demon" && cur && !cur.enabled) {
      if (!confirm(`Allow God's Eye to send prompts to ${cur.name} (${cur.provider}) using the account already signed in on this PC?`)) return;
      await api.enableAgent(cur.id, true); setAgents((l) => l.map((a) => (a.id === cur.id ? { ...a, enabled: true } : a)));
    }
    const { summary, history } = context(msgs);
    if (opts?.again && history.length && history[history.length - 1].role === "user") history.pop();
    const aid = uid();
    const started = Date.now();
    setMsgs((m) => [...m, ...(opts?.again ? [] : [{ id: uid(), role: "user" as const, text: prompt, tools: [] }]), { id: aid, role: "assistant" as const, text: "", tools: [], agent: agentName }]);
    setText(""); setRunning(true);
    setLive({ verb: VERBS[Math.floor(Math.random() * VERBS.length)], since: started, tokens: 0 });
    const addTok = (s: string) => setLive((l) => ({ ...l, tokens: l.tokens + Math.ceil(s.length / 4) }));
    const c = new AbortController(); ctrl.current = c;
    let lastCtxSeen: Ctx | null = null;
    try {
      await streamPost("/api/code/chat", { root, prompt, agent, edit: useEdit, confirm_edit: useEdit, files: picked, history, summary, model: model || undefined, effort, web, md_auto: mdAuto, mcp: mcpOn, cmds, verify }, (e) => {
        if (e.type === "token") { patch(aid, (m) => ({ ...m, text: m.text + e.text })); addTok(e.text); setLive((l) => ({ ...l, verb: "Writing" })); }
        else if (e.type === "thinking") { patch(aid, (m) => ({ ...m, thinking: (m.thinking ?? "") + e.text })); addTok(e.text); setLive((l) => ({ ...l, verb: "Thinking" })); }
        else if (e.type === "tool") {
          if (e.live) { setLive((l) => ({ ...l, verb: e.name === "verify" ? "Verifying" : "Running command" })); return; }
          patch(aid, (m) => ({ ...m, tools: [...m.tools, { name: e.name, summary: e.summary, sources: e.sources, diff: e.diff, output: e.output }] }));
          const s: string = e.summary || "";
          setLive((l) => ({ ...l, verb: /review/.test(s) ? "Reviewing its changes" : /web/.test(s) ? "Browsing" : /search|found /.test(s) ? "Searching" : /^(edited|created)/.test(s) ? "Editing" : /^(read|listed)/.test(s) ? "Reading" : /MCP/.test(s) ? "Using MCP" : l.verb }));
        }
        else if (e.type === "todos") patch(aid, (m) => ({ ...m, todos: e.items }));
        else if (e.type === "usage") { lastCtxSeen = { used: e.used, max: e.max }; setCtx(lastCtxSeen); }
        else if (e.type === "approval") { patch(aid, (m) => ({ ...m, approvals: [...(m.approvals ?? []), { id: e.id, kind: e.kind, detail: e.detail, danger: e.danger, always: e.always, args: e.args }] })); setLive((l) => ({ ...l, verb: "Waiting for you" })); }
        else if (e.type === "approval_done") patch(aid, (m) => ({ ...m, approvals: (m.approvals ?? []).map((a) => (a.id === e.id ? { ...a, decision: e.decision } : a)) }));
        else if (e.type === "allow") { if (e.kind === "edit") setEdit(true); else setAllow((al) => ({ ...al, [e.kind]: [...((al as any)[e.kind] ?? []), e.value] })); }
        else if (e.type === "procs") { setProcs(e.items); const u = (e.items as Proc[]).find((p) => p.url && p.running)?.url; if (u && !preview) openPreview(u); }
        else if (e.type === "error") patch(aid, (m) => ({ ...m, error: e.error }));
        else if (e.type === "need_edit") patch(aid, (m) => ({ ...m, kind: "need", needPaths: e.paths ?? [], origPrompt: prompt }));
        else if (e.type === "done") {
          const ctxNow = e.used ? { used: e.used, max: e.max } : lastCtxSeen;
          patch(aid, (m) => ({ ...m, ctx: ctxNow ?? undefined, md: e.md ?? undefined, note: e.note ?? m.note, verify: e.verify ?? null, undo: e.undo ?? null,
            created: e.created ?? [], modified: e.modified ?? [], model: e.model }));
          if (ctxNow) setCtx(ctxNow);
        }
      }, c.signal);
    } catch (e: any) { patch(aid, (m) => ({ ...m, error: e.name === "AbortError" ? "Interrupted" : e.message })); }
    finally {
      patch(aid, (m) => ({ ...m, secs: Math.round((Date.now() - started) / 1000), approvals: (m.approvals ?? []).map((a) => (a.decision ? a : { ...a, decision: "deny" })) }));
      setRunning(false);
    }
  };
  useEffect(() => {
    if (!running && !compacting && ctx && ctx.max && ctx.used / ctx.max >= 0.8) compact(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running]);

  const writeDoc = async () => {
    if (!root || running) return;
    const aid = uid();
    setMsgs((m) => [...m, { id: uid(), role: "user", text: "/init", tools: [] }, { id: aid, role: "assistant", text: "", tools: [{ name: "scan", summary: "reading the folder structure and key files" }], kind: "doc", agent: "Demon" }]);
    setRunning(true); setLive({ verb: "Reading the project", since: Date.now(), tokens: 0 });
    const c = new AbortController(); ctrl.current = c;
    try {
      await streamPost("/api/code/generate-md", { root, name: "DEMON.md" }, (e) => {
        if (e.type === "token") { patch(aid, (m) => ({ ...m, text: m.text + e.text })); setLive((l) => ({ ...l, verb: "Writing DEMON.md", tokens: l.tokens + Math.ceil(e.text.length / 4) })); }
        else if (e.type === "error") patch(aid, (m) => ({ ...m, error: e.error }));
      }, c.signal);
    } catch (e: any) { patch(aid, (m) => ({ ...m, error: e.name === "AbortError" ? "Interrupted" : e.message })); } finally { setRunning(false); }
  };
  const saveDoc = async (m: CMsg, overwrite = false): Promise<void> => {
    try { const r = await codeApi.saveMd(root!, "DEMON.md", m.text, overwrite); patch(m.id, (x) => ({ ...x, saved: r.path })); }
    catch (e: any) {
      if (/already exists/i.test(e.message) && confirm("DEMON.md already exists in this folder. Replace it with this version?")) return saveDoc(m, true);
      patch(m.id, (x) => ({ ...x, error: e.message }));
    }
  };

  const runCommand = (c: string) => {
    setText("");
    const name = c.split(/\s/)[0].toLowerCase();
    if (name === "/clear") return newChat();
    if (name === "/compact") return compact();
    if (name === "/context") return openContext();
    if (name === "/init") return writeDoc();
    const help = "**Commands**\n\n" + COMMANDS.map((x) => `- \`${x.cmd}\` ${x.desc}`).join("\n") +
      "\n\n**Keys**\n\n- `Enter` send, `Shift+Enter` new line\n- `Esc` interrupt\n- Type `/` for commands\n\n**Tools**: Demon reads, searches and edits files, runs commands and starts your app (you approve each command), checks local pages, and uses MCP servers you switch on under *Tools*.";
    setMsgs((m) => [...m, { id: uid(), role: "user", text: c, tools: [], kind: "info" }, { id: uid(), role: "assistant", text: help, tools: [], kind: "info", agent: "God's Eye" }]);
  };
  const slash = useMemo(() => (text.startsWith("/") && !text.includes(" ") ? COMMANDS.filter((c) => c.cmd.startsWith(text.toLowerCase())) : []), [text]);

  const folderName = root ? root.split("\\").filter(Boolean).pop() : "";
  const lastId = msgs[msgs.length - 1]?.id;

  // ------------------------------------------------------------ no folder yet
  if (!root) {
    return (
      <div className="page-in flex h-full min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[14px]"><Code2 size={16} className="text-gold" /><span className="font-medium">Code</span></header>
        <div className="flex flex-1 items-center justify-center p-8">
          <div className="fadeup w-full max-w-md space-y-5 text-center">
            <LogoMark size={40} className="mx-auto" />
            <h2 className="text-[24px] font-semibold tracking-tight">What should we work on?</h2>
            <p className="text-[14px] text-mute">Choose a project folder. Then chat: ask questions, or have Demon change, run and test the code.</p>
            <button className="btn btn-gold mx-auto !px-5 !py-2.5" onClick={pick} disabled={busy}>{busy ? <Loader2 size={15} className="animate-spin" /> : <FolderOpen size={15} />} Choose folder</button>
            <div className="flex gap-2"><input className="field" placeholder="or paste a path, e.g. E:\Projects\MyGame" value={pathIn} onChange={(e) => setPathIn(e.target.value)} onKeyDown={(e) => e.key === "Enter" && pathIn.trim() && openFolder(pathIn)} />
              <button className="btn" onClick={() => pathIn.trim() && openFolder(pathIn)}>Open</button></div>
            {err && <div className="text-[13px] text-bad">{err}</div>}
            {recent.length > 0 && (
              <div className="stagger pt-1 text-left"><div className="label mb-1">Recent</div>
                {recent.map((r) => (
                  <div key={r} className="group flex items-center justify-between rounded-lg px-3 py-1.5 text-[13px] text-mute transition-colors hover:bg-surface">
                    <button className="min-w-0 flex-1 truncate text-left hover:text-ink" onClick={() => openFolder(r)}>{r}</button>
                    <button className="hidden text-faint hover:text-bad group-hover:block" title="Forget this folder" onClick={() => codeApi.forget(r).then(() => setRecent((x) => x.filter((y) => y !== r)))}><X size={13} /></button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  // ------------------------------------------------------------ chat
  return (
    <div className="page-in flex h-full min-w-0 flex-1">
      {side && (
        <aside className="flex w-64 shrink-0 flex-col border-r border-line">
          <div className="flex h-12 shrink-0 items-center gap-1 border-b border-line px-2">
            {(["chats", "files"] as const).map((p) => (
              <button key={p} onClick={() => setSide(p)} className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12.5px] transition-colors ${side === p ? "bg-raised text-ink" : "text-mute hover:text-ink"}`}>
                {p === "chats" ? <MessageSquare size={13} /> : <FileIcon size={13} />} {p === "chats" ? "Chats" : "Files"}
              </button>
            ))}
            {side === "files" && picked.length > 0 && <button className="ml-auto text-[12px] text-faint hover:text-ink" onClick={() => setPicked([])}>clear {picked.length}</button>}
          </div>
          {side === "chats" ? (
            <div className="min-h-0 flex-1 overflow-y-auto p-2">
              <button className="mb-1 flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-[13px] text-mute transition-colors hover:bg-surface hover:text-ink" disabled={running} onClick={newChat}><Plus size={14} /> New chat</button>
              {chats.length === 0 && <div className="px-2.5 py-1 text-[12px] text-faint">Your chats in this folder appear here.</div>}
              <div className="stagger">
                {chats.map((h) => (
                  <div key={h.id} className={`group flex items-center gap-1 rounded-lg px-2.5 py-1.5 transition-colors ${h.id === sid ? "bg-raised" : "hover:bg-surface"}`}>
                    <button className="min-w-0 flex-1 text-left" disabled={running} onClick={() => openChat(h.id)}>
                      <span className={`block truncate text-[13px] ${h.id === sid ? "text-ink" : "text-mute"}`}>{h.title}</span>
                      <span className="block text-[11px] text-faint">{ago(h.updated)}</span>
                    </button>
                    <button className="hidden text-faint hover:text-bad group-hover:block" title="Delete this chat" onClick={async () => { await codeApi.deleteSession(h.id); if (h.id === sid) newChat(); refreshChats(); }}><Trash2 size={13} /></button>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto p-2"><Dir root={root} rel="" level={0} picked={picked} toggle={toggleFile} /></div>
          )}
          <label className="flex cursor-pointer items-center justify-between gap-2 border-t border-line px-3 py-2.5 text-[12px] text-mute" title="After every change Demon adds a line to DEMON.md (and creates it on the first change)">
            Keep DEMON.md updated <Toggle on={mdAuto} onChange={setMdAuto} label="Keep DEMON.md updated" />
          </label>
        </aside>
      )}
      <section className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-4 text-[14px]">
          <button className={`btn-ghost btn !p-1.5 ${side ? "!text-gold" : ""}`} title="Show or hide the side panel" onClick={() => setSide(side ? "" : "chats")}><PanelLeft size={16} /></button>
          <span className="truncate font-mono text-[12px] text-mute" title={root}>{root}</span>
          <button className="btn-ghost btn ml-auto !px-2.5 !py-1 text-xs" disabled={running || msgs.length === 0} onClick={newChat}><Plus size={13} /> New chat</button>
        </header>

        <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
          {msgs.length === 0 ? (
            <div className="mx-auto flex min-h-full max-w-2xl flex-col justify-center px-6 py-10">
              <h2 className="fadeup text-[24px] font-semibold tracking-tight">{folderName}</h2>
              <p className="fadeup mt-2 text-[14px] text-mute" style={{ animationDelay: ".05s" }}>Ask about the code, or tell {agentName} what to change, run or test. Type <span className="font-mono text-ink">/</span> for commands.</p>
              <div className="stagger mt-6 space-y-2">
                {["Explain how this project is structured.", "Find bugs and risky code, most serious first.", "Build and run the project, then tell me if it works."].map((p) => (
                  <button key={p} className="lift flex w-full items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3 text-left hover:border-gold" onClick={() => send(p)}>
                    <Eye size={17} className="shrink-0 text-gold" /><span className="text-[14px] text-ink">{p}</span></button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6 px-6 py-6">
              {msgs.map((m) => {
                if (m.kind === "compact") return (
                  <details key={m.id} className="fadeup rounded-lg border border-dashed border-line px-4 py-2 text-[13px]">
                    <summary className="cursor-pointer list-none text-faint"><span className="text-gold">✻</span> Conversation compacted to free up context{m.md ? " · summary saved to DEMON.md" : ""} <span className="text-[11px]">(show summary)</span></summary>
                    <div className="md mt-2 text-[13px] text-mute"><ReactMarkdown remarkPlugins={[remarkGfm]}>{m.text}</ReactMarkdown></div>
                  </details>
                );
                if (m.role === "user") return (
                  <div key={m.id} className="fadeup flex justify-end"><div className={`max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-tr-md bg-raised px-4 py-2.5 text-[14px] leading-relaxed ${m.text.startsWith("/") ? "font-mono" : ""}`}>{m.text}</div></div>
                );
                const isLive = running && m.id === lastId;
                return (
                  <div key={m.id} className="fadeup flex gap-3">
                    <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface"><LogoMark size={20} /></div>
                    <div className="min-w-0 flex-1 space-y-2">
                      <div className="text-[12px] text-faint">{m.agent}</div>
                      {m.thinking && (
                        <details className="text-[12.5px]" open={isLive && !m.text}>
                          <summary className="cursor-pointer list-none text-faint hover:text-mute">✻ {isLive && !m.text ? "Thinking…" : `Thought${m.secs ? ` for ${m.secs}s` : ""}`} <ChevronDown size={12} className="inline" /></summary>
                          <div className="mt-1 max-h-60 overflow-y-auto whitespace-pre-wrap border-l-2 border-line pl-3 italic text-faint">{m.thinking}</div>
                        </details>
                      )}
                      {m.todos && m.todos.length > 0 && <TodoList items={m.todos} />}
                      {m.tools.length > 0 && <div className="space-y-1.5 rounded-lg bg-surface px-3 py-2">{m.tools.map((t, i) => <ToolLine key={i} t={t} />)}</div>}
                      {(m.approvals ?? []).map((a) => <ApprovalCard key={a.id} a={a} onDecide={decide} />)}
                      {m.text && <div className={`md text-[14px] ${isLive ? "caret" : ""}`}><ReactMarkdown remarkPlugins={[remarkGfm]}>{m.text}</ReactMarkdown></div>}
                      {isLive && <Working verb={live.verb} since={live.since} tokens={live.tokens} />}
                      {m.kind === "doc" && m.text && !running && (
                        <div className="flex items-center gap-3 pt-1">
                          {m.saved ? <span className="flex items-center gap-1.5 text-[13px] text-ok"><Check size={14} /> Saved to {m.saved}</span>
                            : <button className="btn btn-gold" onClick={() => saveDoc(m)}><FilePlus2 size={14} /> Save as DEMON.md</button>}
                        </div>
                      )}
                      {m.kind === "need" && !m.resolved && (
                        <div className="rounded-xl border border-warn/50 bg-warn/10 p-4 text-[13px] text-mute">This older request needed permission to edit. Turn on Allow editing and send it again.</div>
                      )}
                      {!isLive && <TurnResult m={m} onUndo={() => undoTurn(m)} />}
                      {!isLive && (m.secs || m.md) && <div className="text-[11.5px] text-faint">{m.secs ? `Worked for ${m.secs}s` : ""}{m.model ? ` · ${modelLabel(m.model)}` : ""}{m.md ? `${m.secs ? " · " : ""}DEMON.md updated` : ""}</div>}
                      {m.note && <div className="text-[12px] text-faint">{m.note}</div>}
                      {m.error && <div className={`text-[13px] ${m.error === "Interrupted" ? "text-faint" : "text-bad"}`}>{m.error === "Interrupted" ? "Interrupted by you." : m.error}</div>}
                    </div>
                  </div>
                );
              })}
              {compacting && <Working verb={live.verb} since={live.since} tokens={0} />}
            </div>
          )}
        </div>

        <div className="shrink-0 px-6 pb-5 pt-2">
          <div className="relative mx-auto max-w-3xl">
            {err && <div className="mb-2 flex items-start justify-between gap-3 text-[13px] text-bad"><span>{err}</span><button onClick={() => setErr("")}><X size={13} /></button></div>}
            {procsList.length > 0 && (
              <div className="slidedown mb-2 flex flex-wrap gap-2">
                {procsList.map((p) => (
                  <div key={p.name} className="flex items-center gap-2 rounded-lg border border-line bg-surface px-2.5 py-1 text-[12px]" title={p.tail}>
                    <span className={`h-2 w-2 rounded-full ${p.running ? "bg-ok breathe" : "bg-faint"}`} />
                    <span className="font-mono text-ink">{p.name}</span>
                    {p.url && <button className="text-gold hover:underline" onClick={() => openPreview(p.url!)}>preview</button>}
                    {p.running && <button className="text-faint hover:text-bad" onClick={() => codeApi.stopProc(root, p.name).then(() => codeApi.procs(root).then(setProcs))}>stop</button>}
                  </div>
                ))}
              </div>
            )}
            {slash.length > 0 && (
              <div className="pop absolute bottom-full left-0 z-30 mb-2 w-80 rounded-xl border border-line bg-panel p-1.5 shadow-2xl">
                {slash.map((c) => (
                  <button key={c.cmd} className="flex w-full items-baseline gap-3 rounded-lg px-3 py-1.5 text-left hover:bg-raised" onClick={() => runCommand(c.cmd)}>
                    <span className="font-mono text-[13px] text-gold">{c.cmd}</span><span className="text-[12px] text-mute">{c.desc}</span></button>
                ))}
              </div>
            )}
            <div className={`card rounded-2xl transition-all focus-within:!border-gold/70 ${edit ? "!border-warn/60" : ""}`}>
              {picked.length > 0 && (
                <div className="slidedown flex flex-wrap gap-1.5 px-3 pt-3">
                  {picked.map((f) => <span key={f} className="flex items-center gap-1 rounded-md bg-surface px-2 py-0.5 font-mono text-[11px] text-mute">{f}<button className="text-faint hover:text-ink" onClick={() => toggleFile(f)}><X size={11} /></button></span>)}
                </div>
              )}
              <textarea ref={ta} rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Ask ${agentName} about this project, or tell it what to change…  (/ for commands)`}
                className="block max-h-52 w-full resize-none bg-transparent px-4 pb-1 pt-3.5 text-[14.5px] outline-none placeholder:text-faint"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    if (slash.length && text !== slash[0].cmd) return runCommand(slash[0].cmd);
                    send();
                  }
                }} />
              <div className="flex flex-wrap items-center gap-2 px-3 pb-3 pt-1">
                <div ref={menu} className="relative">
                  <button className="btn !px-2.5 !py-1.5 text-[12px]" onClick={() => setFolderMenu(!folderMenu)} title={root}><FolderOpen size={13} className="text-gold" /> {folderName} <ChevronDown size={12} /></button>
                  {folderMenu && (
                    <div className="pop absolute bottom-full left-0 z-30 mb-2 w-72 rounded-xl border border-line bg-panel p-2 shadow-2xl">
                      <button className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px] hover:bg-raised" onClick={pick}><FolderOpen size={14} className="text-gold" /> Choose another folder…</button>
                      {recent.filter((r) => r !== root).slice(0, 6).map((r) => <button key={r} className="block w-full truncate rounded-lg px-3 py-1.5 text-left text-[12px] text-mute hover:bg-raised hover:text-ink" onClick={() => openFolder(r)}>{r}</button>)}
                    </div>
                  )}
                </div>
                {agent === "demon" && models.length > 0 && (
                  <select className="field !w-auto max-w-[190px] !py-1 !pl-2.5 text-[12px]" value={model} onChange={(e) => { const m = e.target.value; setCmodel(m); const b = ctxTable[m]?.recommended; if (b != null) setEffort(b); }} title="Demon model (the Thinking level moves to its best)">
                    {models.map((m) => <option key={m} value={m}>{modelLabel(m)}{BEST_CODE[0] === m ? " (best for code)" : ""}</option>)}
                  </select>
                )}
                {agent === "demon" && <EffortMenu value={effort} onChange={setEffort} ctx={ctxTable[model]?.code_ladder} source={ctxTable[model]?.source} fullRam={ctxTable[model]?.full_ram_gb}
                  best={ctxTable[model]?.recommended} bestWhy={ctxTable[model]?.recommended_why} />}
                <select className="field !w-auto !py-1 !pl-2.5 text-[12px]" value={agent} onChange={(e) => setAgent(e.target.value)} title="Who works on the project">
                  <option value="demon">Demon (local)</option>{agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
                {agent === "demon" && (
                  <div className="relative">
                    <button data-pop-trigger className={`btn !px-2.5 !py-1.5 text-[12px] ${toolsOpen ? "!border-gold" : ""}`} onClick={() => setToolsOpen(!toolsOpen)} title="Commands, MCP servers and web">
                      <Plug size={13} /> Tools{mcpOn.length ? ` · ${mcpOn.length} MCP` : ""}</button>
                    <Popover open={toolsOpen} onClose={() => setToolsOpen(false)} className="left-0 w-[23rem] p-4">
                      <div className="space-y-3 text-[13px]">
                        <label className="flex cursor-pointer items-center justify-between gap-3"><span><span className="block text-ink">Run commands</span><span className="block text-[12px] text-faint">Build, test and start your app. Demon asks before each command.</span></span><Toggle on={cmds} onChange={setCmds} label="Run commands" /></label>
                        <label className="flex cursor-pointer items-center justify-between gap-3"><span><span className="block text-ink">Verify after changes</span><span className="block text-[12px] text-faint">{repo?.verify ? <>Runs <span className="font-mono">{repo.verify === "unity-compile" ? "the Unity C# compile check" : repo.verify}</span> after edits and fixes failures (up to 3 runs).</> : "No build or test command found in this project; per-file syntax checks still run."}</span></span><Toggle on={verify} onChange={setVerify} label="Verify after changes" /></label>
                        <label className="flex cursor-pointer items-center justify-between gap-3"><span><span className="block text-ink">Web</span><span className="block text-[12px] text-faint">Search the web and read pages for docs and errors.</span></span><Toggle on={web} onChange={setWeb} label="Web search" /></label>
                        {repo && <div className="rounded-lg bg-surface px-3 py-2 text-[12px] text-mute"><div className="label mb-1">This project</div>
                          {[repo.languages.map((l: any) => l[0]).slice(0, 4).join(", "), ...repo.frameworks.slice(0, 3)].filter(Boolean).join(" · ") || "no code found"}
                          {repo.git ? <div className="text-faint">git: {repo.git.branch}, {repo.git.dirty} changed files</div> : <div className="text-faint">not a git repository: undo uses Demon's own backups</div>}</div>}
                        {allow.commands.length > 0 && (
                          <div><div className="label mb-1">Always allowed commands</div><div className="flex flex-wrap gap-1.5">{allow.commands.map((c) => (
                            <span key={c} className="flex items-center gap-1 rounded-md bg-surface px-2 py-0.5 font-mono text-[11.5px] text-mute">{c}<button className="hover:text-bad" onClick={() => setAllow((a) => ({ ...a, commands: a.commands.filter((x) => x !== c) }))}><X size={11} /></button></span>))}</div></div>
                        )}
                        <div className="border-t border-line pt-3">
                          <div className="label mb-1.5">MCP servers on this PC</div>
                          {mcpServers.length === 0 && <div className="text-[12px] text-faint">No MCP servers are configured in Claude Code, Claude Desktop or OpenCode.</div>}
                          <div className="space-y-2">
                            {mcpServers.map((s) => (
                              <div key={s.id} className="flex items-center justify-between gap-3">
                                <span className="min-w-0"><span className="block truncate text-ink">{s.name}</span>
                                  <span className="block truncate text-[11.5px] text-faint">{mcpInfo[s.id] ?? `${s.source} · ${s.transport}`}</span></span>
                                <span className="flex shrink-0 items-center gap-2">
                                  <button className="text-[12px] text-faint hover:text-ink" onClick={async () => { setMcpInfo((i) => ({ ...i, [s.id]: "connecting…" })); try { const r = await codeApi.mcpTest(s.id); setMcpInfo((i) => ({ ...i, [s.id]: `connected · ${r.tools.length} tools` })); } catch (e: any) { setMcpInfo((i) => ({ ...i, [s.id]: "failed: " + e.message.slice(0, 80) })); } }}>test</button>
                                  <Toggle on={mcpOn.includes(s.id)} onChange={(v) => setMcpOn((l) => (v ? [...l, s.id] : l.filter((x) => x !== s.id)))} label={`Use ${s.name}`} />
                                </span>
                              </div>
                            ))}
                          </div>
                          <div className="mt-2 text-[11.5px] text-faint">Each MCP tool call asks for your approval. Fewer tools keep Demon more accurate.</div>
                        </div>
                        {allow.mcp.length > 0 && (
                          <div><div className="label mb-1">Always allowed MCP tools</div><div className="flex flex-wrap gap-1.5">{allow.mcp.map((c) => (
                            <span key={c} className="flex items-center gap-1 rounded-md bg-surface px-2 py-0.5 font-mono text-[11.5px] text-mute">{c}<button className="hover:text-bad" onClick={() => setAllow((a) => ({ ...a, mcp: a.mcp.filter((x) => x !== c) }))}><X size={11} /></button></span>))}</div></div>
                        )}
                      </div>
                    </Popover>
                  </div>
                )}
                <label className={`flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-[12px] transition-colors hover:bg-raised ${edit ? "text-warn" : "text-mute"}`}>Allow editing
                  <Toggle on={edit} onChange={turnOnEdit} label="Allow editing" /></label>
                <button className="btn-ghost btn !px-2 !py-1 text-[12px]" disabled={running} onClick={writeDoc} title="Optional: Demon reads the project and writes DEMON.md (/init)"><FileText size={13} /> DEMON.md</button>
                <div className="ml-auto flex items-center gap-1.5">
                  {agent === "demon" && (
                    <div className="relative">
                      <button data-pop-trigger className="flex items-center gap-1.5 rounded-lg px-1.5 py-1 text-[11px] text-faint transition-colors hover:bg-raised hover:text-ink" onClick={() => (ctxOpen ? setCtxOpen(false) : openContext())}
                        title="Context window: what is in it and how much is left">
                        <Ring pct={ctx?.max ? Math.min(100, Math.round((ctx.used / ctx.max) * 100)) : 0} />{ctx?.max ? `${Math.min(100, Math.round((ctx.used / ctx.max) * 100))}%` : "0%"}
                      </button>
                      <Popover open={ctxOpen} onClose={() => setCtxOpen(false)} className="right-0 w-80"><ContextPanel data={ctxData} measured={ctx} onCompact={() => compact()} busy={running || compacting} /></Popover>
                    </div>
                  )}
                  {running || compacting ? (
                    <button className="flex h-9 w-9 items-center justify-center rounded-lg bg-ink text-bg transition-transform hover:scale-105" onClick={() => ctrl.current?.abort()} title="Interrupt (Esc)"><Square size={14} fill="currentColor" /></button>
                  ) : (
                    <button className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand transition-all hover:scale-105 disabled:scale-100 disabled:opacity-30" disabled={!text.trim()} onClick={() => send()} title="Send (Enter)"><ArrowUp size={18} /></button>
                  )}
                </div>
              </div>
            </div>
            <p className="mt-2 px-1 text-[12px] text-faint">
              {agent === "demon" ? `Demon · ${modelLabel(model)} · ${EFFORTS[effort]?.name} thinking${web ? " · web" : ""}${cmds ? " · commands (ask first)" : ""}${mcpOn.length ? ` · MCP: ${mcpOn.join(", ")}` : ""}` : `Your prompt and the files ${agentName} reads go to ${cur?.provider} under your own signed-in account.`}
              {edit ? <span className="text-warn"> · Editing on (backups kept)</span> : " · Read-only until you allow edits"}
            </p>
          </div>
        </div>
      </section>
      {preview && (
        <aside className="flex w-[44%] min-w-[340px] shrink-0 flex-col border-l border-line">
          <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3 text-[12px]">
            <Play size={13} className="text-ok" /><span className="min-w-0 flex-1 truncate font-mono text-mute">{preview}</span>
            <button className="btn-ghost btn !p-1.5" title="Reload" onClick={() => setPreviewKey((k) => k + 1)}><RotateCw size={14} /></button>
            <a className="btn-ghost btn !p-1.5" title="Open in your browser" href={preview} target="_blank" rel="noreferrer"><ExternalLink size={14} /></a>
            <button className="btn-ghost btn !p-1.5" title="Close preview" onClick={() => setPreview(null)}><X size={14} /></button>
          </div>
          <iframe key={previewKey} src={preview} title="App preview" className="min-h-0 flex-1 bg-white" />
        </aside>
      )}
    </div>
  );
}
