import { Children, isValidElement, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUp, Box, Brain, Check, Copy, Film, FolderOpen, Loader2, SlidersHorizontal, Image as ImageIcon, MessageSquare, Paperclip, Pencil, RefreshCw, Square, ThumbsDown, ThumbsUp, Workflow, X } from "lucide-react";
import { Bot, Cloud, Code2, Download, GitBranch, Globe, Zap } from "lucide-react";
import { core } from "../coreApi";
import { api, streamChat, watchJob, type AgentInfo, type Deliver, type Job, type Media, type Msg, type ToolRec } from "../api";
import { useApp } from "../store";
import { EFFORTS, kTok, modelLabel } from "../models";
import { LogoMark } from "./Logo";
import { JobProgress, MediaList } from "./Media";
import { Toggle } from "./ui";
import ProjectMemory, { ContextMeter } from "./ProjectMemory";
import type { CtxReport } from "../memoryApi";
import hljs from "highlight.js/lib/core";
import hlBash from "highlight.js/lib/languages/bash";
import hlC from "highlight.js/lib/languages/c";
import hlCpp from "highlight.js/lib/languages/cpp";
import hlCs from "highlight.js/lib/languages/csharp";
import hlCss from "highlight.js/lib/languages/css";
import hlDiff from "highlight.js/lib/languages/diff";
import hlGlsl from "highlight.js/lib/languages/glsl";
import hlIni from "highlight.js/lib/languages/ini";
import hlJava from "highlight.js/lib/languages/java";
import hlJs from "highlight.js/lib/languages/javascript";
import hlJson from "highlight.js/lib/languages/json";
import hlLua from "highlight.js/lib/languages/lua";
import hlMd from "highlight.js/lib/languages/markdown";
import hlPs from "highlight.js/lib/languages/powershell";
import hlPy from "highlight.js/lib/languages/python";
import hlRust from "highlight.js/lib/languages/rust";
import hlSql from "highlight.js/lib/languages/sql";
import hlTs from "highlight.js/lib/languages/typescript";
import hlXml from "highlight.js/lib/languages/xml";
import hlYaml from "highlight.js/lib/languages/yaml";

for (const [n, l] of Object.entries({ bash: hlBash, c: hlC, cpp: hlCpp, csharp: hlCs, css: hlCss, diff: hlDiff, glsl: hlGlsl, ini: hlIni, java: hlJava, javascript: hlJs,
  json: hlJson, lua: hlLua, markdown: hlMd, powershell: hlPs, python: hlPy, rust: hlRust, sql: hlSql, typescript: hlTs, xml: hlXml, yaml: hlYaml })) hljs.registerLanguage(n, l);
// fence names people (and models) use -> registered language; HLSL/shader code is C-like, so it is coloured as C++
const LANG_ALIAS: Record<string, string> = { cs: "csharp", "c#": "csharp", ts: "typescript", tsx: "typescript", js: "javascript", jsx: "javascript", mjs: "javascript",
  py: "python", sh: "bash", shell: "bash", zsh: "bash", console: "bash", ps1: "powershell", pwsh: "powershell", ps: "powershell", html: "xml", svg: "xml", xaml: "xml",
  hlsl: "cpp", shader: "cpp", compute: "cpp", cginc: "cpp", h: "cpp", hpp: "cpp", "c++": "cpp", toml: "ini", cfg: "ini", yml: "yaml", md: "markdown", rs: "rust", uxml: "xml", uss: "css" };

type Mode = "auto" | "chat" | "image" | "video" | "3d";
interface Att { id: string; url: string; name: string }
interface Live {
  content: string; thinking: string; intent?: string; reason?: string; job?: Job; gpu?: any; msgId?: string; tools?: ToolRec[]; running?: string; status?: string;
  agents?: { id: string; name: string; provider: string }[]; agentText?: Record<string, string>; agentDone?: Record<string, { ok: boolean; seconds: number; error?: string }>;
}

function AgentBadge({ a }: { a: NonNullable<Msg["meta"]["agents"]>[number] }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] ${a.ok ? "border-gold-dim/50 text-gold" : "border-bad/40 text-bad"}`}>
      <Cloud size={11} /> {a.name} · {a.provider} · {a.seconds}s
    </span>
  );
}

function LiveAgents({ live }: { live: Live }) {
  return (
    <div className="space-y-4">
      {live.agents?.map((a) => {
        const d = live.agentDone?.[a.id];
        return (
          <div key={a.id}>
            <div className="mb-1 flex items-center gap-2 text-[12px] text-mute"><Cloud size={12} className="text-gold" /> {a.name} <span className="text-faint">via your {a.provider} account</span>
              {!d && <span className="flex items-center gap-1 text-faint"><span className="h-1.5 w-1.5 animate-pulse rounded-full bg-gold" /> working…</span>}
              {d && <span className={d.ok ? "text-ok" : "text-bad"}>{d.ok ? `done · ${d.seconds}s` : "failed"}</span>}</div>
            {live.agentText?.[a.id] ? <Markdown text={live.agentText[a.id]} streaming={!d} /> : d?.error ? <div className="text-[13px] text-bad">{d.error}</div> : <div className="text-xs text-faint">Waiting for the first output…</div>}
          </div>
        );
      })}
    </div>
  );
}

function toolLabel(t: ToolRec) {
  if (t.name === "web_search") return `Searched the web: “${t.args?.query ?? ""}”`;
  if (t.name === "fetch_url") { try { return `Read ${new URL(t.args?.url).hostname}`; } catch { return "Read a web page"; } }
  if (t.name === "remember") return "Saved to local memory";
  return t.name;
}

function Tools({ tools, running }: { tools?: ToolRec[]; running?: string }) {
  if (!tools?.length && !running) return null;
  const sources = Array.from(new Map((tools ?? []).flatMap((t) => (t.name === "fetch_url" ? t.sources ?? [] : [])).map((s) => [s.url, s])).values());
  return (
    <div className="mb-2 space-y-1.5">
      {tools?.map((t, i) => (
        <details key={i} className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-mute">
          <summary className="flex cursor-pointer items-center gap-2">
            {t.name === "remember" ? <Check size={12} className="text-gold" /> : <Globe size={12} className="text-gold" />}
            <span className="min-w-0 flex-1 truncate">{toolLabel(t)}</span><span className="text-faint">{t.summary}</span>
          </summary>
          {t.sources && t.sources.length > 0 && (
            <ul className="mt-1.5 space-y-0.5 border-t border-line pt-1.5">
              {t.sources.map((s) => <li key={s.url} className="truncate"><a className="text-gold hover:underline" href={s.url} target="_blank" rel="noreferrer">{s.title || s.url}</a> <span className="text-faint">{s.url}</span></li>)}
            </ul>
          )}
        </details>
      ))}
      {running && <div className="flex items-center gap-2 text-xs text-faint"><Globe size={12} className="animate-pulse text-gold" /> {running}…</div>}
      {sources.length > 0 && false && <div />}
    </div>
  );
}

const MODES: { id: Mode; label: string; icon: any; hint: string }[] = [
  { id: "auto", label: "Auto", icon: MessageSquare, hint: "Detects chat, image, video or 3D from your message" },
  { id: "chat", label: "AI Chat", icon: MessageSquare, hint: "Always answered by local Demon" },
  { id: "image", label: "Image", icon: ImageIcon, hint: "Generate or edit an image with Davency" },
  { id: "video", label: "Video", icon: Film, hint: "Video generation: text or a start image → video (with sound on MiniMax H3)" },
  { id: "3d", label: "3D", icon: Box, hint: "Image → textured 3D model" },
];

function CodeBlock({ children }: { children?: ReactNode }) {
  const [ok, setOk] = useState(false);
  let lang = "", text = "";
  Children.forEach(children, (c) => {
    if (isValidElement(c)) {
      const p: any = c.props;
      lang = /language-([\w#+-]+)/.exec(p.className ?? "")?.[1] ?? "";
      text = String(p.children ?? "").replace(/\n$/, "");
    }
  });
  const html = useMemo(() => {   // highlight.js escapes the code itself, so the result is safe to insert
    const id = LANG_ALIAS[lang.toLowerCase()] ?? lang.toLowerCase();
    if (!id || !hljs.getLanguage(id) || text.length > 200_000) return null;
    try { return hljs.highlight(text, { language: id, ignoreIllegals: true }).value; } catch { return null; }
  }, [lang, text]);
  return (
    <div className="my-3 overflow-hidden rounded-xl border border-line bg-[var(--code-bg)]">
      <div className="flex items-center justify-between border-b border-line bg-surface px-3 py-1.5 text-[11px] text-faint">
        <span className="font-mono uppercase tracking-wider">{lang || "code"}</span>
        <button className="flex items-center gap-1 hover:text-ink" onClick={() => { navigator.clipboard.writeText(text); setOk(true); setTimeout(() => setOk(false), 1200); }}>
          {ok ? <Check size={12} className="text-ok" /> : <Copy size={12} />} {ok ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-[12.5px] leading-relaxed text-[var(--code-fg)]">
        {html != null ? <code className="hljs" dangerouslySetInnerHTML={{ __html: html }} /> : children}
      </pre>
    </div>
  );
}

export function Markdown({ text, streaming }: { text: string; streaming?: boolean }) {
  return (
    <div className={`md ${streaming ? "caret" : ""}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ pre: ({ children }) => <CodeBlock>{children}</CodeBlock>, a: (p) => <a {...p} target="_blank" rel="noreferrer" /> }}>{text}</ReactMarkdown>
    </div>
  );
}

function Avatar() {
  return <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface"><LogoMark size={20} /></div>;
}

/** The "build it" card of a 3D offer, with the hand-off steps the request asked for (they can be switched off before starting). */
function OfferCard({ m, onRun }: { m: Msg; onRun: (d: Deliver) => void }) {
  const o = m.meta.offer!;
  const [unity, setUnity] = useState(!!o.deliver?.unity);
  const [blender, setBlender] = useState(!!o.deliver?.blender);
  const pipe = o.deliver?.unity && o.deliver.unity !== "auto" ? o.deliver.unity.toUpperCase() : "";
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button className="btn btn-gold" onClick={() => onRun({ ...(unity ? { unity: o.deliver?.unity ?? "auto" } : {}), ...(blender ? { blender: true } : {}) })}>
        <Box size={15} /> {o.type === "prompt3d" ? "Generate image + 3D model" : "Run 3D generation pipeline"}</button>
      <label className="flex items-center gap-1.5 text-[12px] text-mute"><input type="checkbox" className="accent-gold" checked={unity} onChange={(e) => setUnity(e.target.checked)} />
        Unity {pipe || "package"} + import check</label>
      <label className="flex items-center gap-1.5 text-[12px] text-mute"><input type="checkbox" className="accent-gold" checked={blender} onChange={(e) => setBlender(e.target.checked)} />
        Open in Blender</label>
    </div>
  );
}

function Bubble({ m, last, busy, onEdit, onRegen, onUse, onMake3D, onRun3D, job, gpu }: {
  m: Msg; last: boolean; busy: boolean; onEdit: (m: Msg, text: string) => void; onRegen: () => void; onUse: (x: Media) => void;
  onMake3D: (m: Msg, x: Media) => void; onRun3D: (m: Msg, d: Deliver) => void; job?: Job; gpu?: any;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(m.content);
  const [copied, setCopied] = useState(false);
  const { activeId, setActiveId, refreshConversations } = useApp();
  const [fb, setFb] = useState<number>(m.meta.feedback ?? 0);
  const rate = (r: number) => { const n = fb === r ? 0 : r; setFb(n); api.feedback(m.id, n).catch(() => setFb(fb)); };
  const media = m.meta.media ?? [];

  if (m.role === "user") {
    return (
      <div className="fadeup group flex justify-end">
        <div className="max-w-[80%]">
          {(m.meta.attachments?.length ?? 0) > 0 && (
            <div className="mb-1.5 flex flex-wrap justify-end gap-2">{m.meta.attachments!.map((a) => <img key={a} src={`/api/assets/${a}/file`} className="h-28 rounded-xl border border-line object-cover" />)}</div>
          )}
          {editing ? (
            <div className="w-[min(560px,80vw)] space-y-2">
              <textarea className="field min-h-24" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
              <div className="flex justify-end gap-2"><button className="btn" onClick={() => setEditing(false)}>Cancel</button><button className="btn btn-gold" onClick={() => { setEditing(false); onEdit(m, draft); }}>Save & resend</button></div>
            </div>
          ) : (
            <>
              {m.content && <div className="whitespace-pre-wrap rounded-2xl rounded-tr-md bg-raised px-4 py-2.5 leading-relaxed">{m.content}</div>}
              <div className="mt-1 flex justify-end opacity-0 transition-opacity group-hover:opacity-100">
                <button className="btn-ghost btn !p-1.5" title="Edit and resend" disabled={busy} onClick={() => { setDraft(m.content); setEditing(true); }}><Pencil size={13} /></button>
              </div>
            </>
          )}
        </div>
      </div>
    );
  }

  const err = m.meta.error;
  return (
    <div className="fadeup group flex gap-3">
      <Avatar />
      <div className="min-w-0 flex-1">
        {m.meta.thinking && (
          <details className="mb-2 text-xs text-faint"><summary className="cursor-pointer hover:text-mute">Reasoning</summary><div className="mt-1 whitespace-pre-wrap border-l border-line pl-3">{m.meta.thinking}</div></details>
        )}
        <Tools tools={m.meta.tools} />
        {m.meta.agents && <div className="mb-2 flex flex-wrap gap-1.5">{m.meta.agents.map((a) => <AgentBadge key={a.id} a={a} />)}</div>}
        {m.content && <Markdown text={m.content} />}
        {m.meta.stopped && <div className="mt-1 text-[11px] text-faint">Generation stopped.</div>}
        {err && <div className="mt-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-[13px] text-bad">{err}</div>}
        {job && <div className="mt-3"><JobProgress job={job} gpu={gpu} onCancel={() => api.cancelJob(job.id)} /></div>}
        {m.meta.job?.status === "error" && !job && !err && <div className="mt-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-[13px] text-bad">{m.meta.job.error}</div>}
        {m.meta.missing && m.meta.missing.length > 0 && m.meta.job && (
          <div className="mt-2 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-[12px] text-warn">Missing model files: {m.meta.missing.map((x: any) => x.file).join(", ")}</div>
        )}
        {media.length > 0 && <MediaList items={media} onUse={onUse} onMake3D={(x) => onMake3D(m, x)} />}
        {m.meta.offer && !job && <OfferCard m={m} onRun={(d) => onRun3D(m, d)} />}
        <div className="mt-2 flex items-center gap-1 text-faint opacity-0 transition-opacity group-hover:opacity-100">
          {m.content && <button className="btn-ghost btn !p-1.5" title="Copy response" onClick={() => { navigator.clipboard.writeText(m.content); setCopied(true); setTimeout(() => setCopied(false), 1200); }}>{copied ? <Check size={14} className="text-ok" /> : <Copy size={14} />}</button>}
          {last && !busy && <button className="btn-ghost btn !p-1.5" title="Regenerate" onClick={onRegen}><RefreshCw size={14} /></button>}
          {m.content && !m.id.startsWith("tmp") && activeId && <button className="btn-ghost btn !p-1.5" title="Branch: continue in a new chat from this answer (this chat stays as it is)" disabled={busy}
            onClick={async () => { try { const r = await core.branch(activeId, m.id); await refreshConversations(); setActiveId(r.id); } catch (e: any) { alert(e.message); } }}><GitBranch size={14} /></button>}
          {last && activeId && <a className="btn-ghost btn !p-1.5" title="Export this chat as Markdown" href={`/api/core/conversations/${activeId}/export.md`}><Download size={14} /></a>}
          {m.content && !m.id.startsWith("tmp") && (
            <>
              <button className={`btn-ghost btn !p-1.5 ${fb === 1 ? "!text-ok" : ""}`} title="Good answer - Demon learns your style from these" onClick={() => rate(1)}><ThumbsUp size={14} /></button>
              <button className={`btn-ghost btn !p-1.5 ${fb === -1 ? "!text-bad" : ""}`} title="Bad answer" onClick={() => rate(-1)}><ThumbsDown size={14} /></button>
            </>
          )}
          <span className="ml-2 text-[11px]">
            {m.meta.model ? `Local · ${modelLabel(m.meta.model)}${m.meta.stats?.tokens_per_s ? ` · ${m.meta.stats.tokens_per_s} tok/s` : ""}${(m.meta.effort ?? 1) >= 2 ? ` · ${EFFORTS[m.meta.effort!]?.name}` : ""}` : m.meta.intent && m.meta.intent !== "chat" ? `Davency · ${m.meta.intent}` : ""}
          </span>
        </div>
      </div>
    </div>
  );
}

const MODE_HELP: Record<Mode, string> = {
  auto: "Just type. God's Eye decides whether to chat, make an image, a video or a 3D model.",
  chat: "Demon answers. Turn Web on to let it look things up online.",
  image: "Describe a picture, or attach one to edit it.",
  video: "Describe a clip, or attach a start image to animate it.",
  "3d": "Describe an object. Demon writes the prompt, an image is drawn, then built into a textured 3D model (about 10 minutes).",
};

// Context per Thinking level for every installed model (King = the model's best context on this GPU). Loaded once, shared.
type CtxRow = { best: number; source: string; ladder: number[]; code_ladder: number[]; full?: number; full_ram_gb?: number | null;
  recommended?: number; recommended_why?: string; ladders?: { new: number[]; legacy: number[] } };
/** The chat's context per level for this model, in the chosen slider mode (both are sent up front: switching is instant). */
export const chatLadder = (row: CtxRow | undefined, legacy: boolean) => row?.ladders?.[legacy ? "legacy" : "new"] ?? row?.ladder;
let ctxCache: Promise<Record<string, CtxRow>> | null = null;
export function useCtxTable() {
  const [t, setT] = useState<Record<string, CtxRow>>({});
  useEffect(() => {
    const load = () => {
      if (!ctxCache) ctxCache = api.modelsContext().then((r) => r.models).catch(() => { ctxCache = null; return {}; });
      ctxCache.then(setT);
    };
    load();
    window.addEventListener("ge-ctx-reload", load);   // e.g. after the Legacy slider checkbox changes the steps
    return () => window.removeEventListener("ge-ctx-reload", load);
  }, []);
  return t;
}
export function reloadCtxTable() { ctxCache = null; window.dispatchEvent(new Event("ge-ctx-reload")); }

export function EffortMenu({ value, onChange, ctx, source, fullRam, best, bestWhy, newLadder, legacyLadder }: {
  value: number; onChange: (v: number) => void; ctx?: number[]; source?: string; fullRam?: number | null; best?: number; bestWhy?: string;
  newLadder?: number[]; legacyLadder?: number[];   // chat only: both slider modes, so the checkbox switches the sizes at once
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const { settings, saveSettings } = useApp();
  const [legacy, setLegacy] = useState(!!settings.legacy_ladder);
  useEffect(() => setLegacy(!!settings.legacy_ladder), [settings.legacy_ladder]);
  ctx = legacyLadder && newLadder ? (legacy ? legacyLadder : newLadder) : ctx;
  const last = EFFORTS.length - 1;
  const king = last - 1;
  const hasCtx = !!ctx && ctx.length === EFFORTS.length;
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <div ref={box} className="relative">
      <button className={`btn !px-2.5 !py-1.5 text-[12px] ${open ? "!border-gold" : ""}`} onClick={() => setOpen(!open)} title="Thinking effort">
        <Brain size={14} className={value >= 2 ? "text-gold" : ""} /> {EFFORTS[value].name}{hasCtx ? <span className="text-faint"> · {kTok(ctx![value])}</span> : null}
      </button>
      {open && (
        <div className="pop absolute bottom-full right-0 z-30 mb-2 w-[23rem] rounded-xl border border-line bg-panel p-4 shadow-2xl">
          <div className="mb-1 flex items-baseline justify-between"><span className="text-[13px] font-medium text-ink">Thinking</span><span key={value} className="fadeup text-[13px] text-gold">{EFFORTS[value].name}</span></div>
          <input type="range" className="effort" min={0} max={last} step={1} value={value} aria-label="Thinking effort" aria-valuetext={EFFORTS[value].name}
            style={{ ["--fill" as any]: `${(value / last) * 100}%` }} onChange={(e) => onChange(+e.target.value)} />
          <div className="flex justify-between text-[10px] text-faint">{EFFORTS.map((e, i) => (
            <button key={e.name} onClick={() => onChange(i)} title={hasCtx ? `${e.name}: ${kTok(ctx![i])} context` : e.name}
              className={`flex w-9 flex-col items-center leading-tight transition-colors ${i === value ? "font-medium text-gold" : "hover:text-mute"}`}>
              <span className={`mb-0.5 h-1.5 w-1.5 rounded-full ${i === best ? "bg-sky-400 shadow-[0_0_6px_rgba(56,189,248,0.8)]" : "bg-transparent"}`} />
              <span>{e.short}</span>{hasCtx && <span className="tabular-nums text-[9.5px] opacity-80">{kTok(ctx![i])}</span>}</button>))}</div>
          <p key={"d" + value} className="fadeup mt-3 text-[12px] leading-snug text-mute">{EFFORTS[value].desc}</p>
          {hasCtx && <p className="mt-2 text-[11.5px] text-faint" title={source ? `King = this model's best context, from ${source}` : undefined}>
            Context: <span className="text-ink">{kTok(ctx![value])} tokens</span>
            {value === last ? (fullRam ? ` (this model's full window; about ${fullRam} GB of it runs from system RAM, slower)` : " (this model's full window; fits on the GPU)")
              : value === king ? " (this model's best: all on the GPU)" : ` · King ${kTok(ctx![king])} · Max ${kTok(ctx![last])}`}</p>}
          <label className="mt-2.5 flex cursor-pointer items-start gap-2 text-[11px] text-faint" title="King is this model's best context either way; the Code tab always starts at 32K.">
            <input type="checkbox" className="mt-0.5 accent-[var(--color-gold)]" checked={legacy}
              onChange={(e) => { const v = e.target.checked; setLegacy(v); saveSettings({ legacy_ladder: v }).then(reloadCtxTable).catch(() => setLegacy(!v)); }} />
            <span>Legacy steps: {legacy ? <span className="text-mute">on. Low starts at a quarter of King{hasCtx ? ` (${kTok(ctx![0])})` : ""}. Untick for Low 4K, Medium 8K, High 16K, Extra 32K.</span>
              : <span className="text-mute">off. Low 4K, Medium 8K, High 16K, Extra 32K, then up to King. Tick to start at a quarter of King instead.</span>}</span></label>
          {best != null && bestWhy && (
            <div className="mt-2.5 flex gap-2 rounded-lg border border-sky-400/30 bg-sky-400/5 px-2.5 py-2 text-[11px] leading-snug text-mute">
              <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-sky-400" />
              <span><span className="text-sky-300">Best for this model: {EFFORTS[best]?.name}</span>{value === best ? " (selected)" : <> · <button className="text-sky-300 underline-offset-2 hover:underline" onClick={() => onChange(best)}>use it</button></>}. {bestWhy.replace(/^Best results for .+?: King\. /, "")}</span>
            </div>)}
        </div>
      )}
    </div>
  );
}

function ModePills({ mode, onPick }: { mode: Mode; onPick: (m: Mode) => void }) {
  const items: [Mode, string][] = [["auto", "Auto"], ["chat", "Chat"], ["image", "Image"], ["video", "Video"], ["3d", "3D"]];
  return (
    <div className="flex rounded-lg bg-surface p-0.5" role="tablist">
      {items.map(([id, label]) => (
        <button key={id} role="tab" aria-selected={mode === id} title={MODES.find((m) => m.id === id)?.hint} onClick={() => onPick(id)}
          className={`rounded-md px-2.5 py-1 text-[12px] transition-all duration-200 ${mode === id ? "bg-gold font-medium text-[color:var(--on-accent)]" : "text-mute hover:text-ink"}`}>{label}</button>
      ))}
    </div>
  );
}

/** Empty chat, Claude-style: a greeting above the centred composer. */
function Greeting() {
  const h = new Date().getHours();
  const part = h < 5 ? "Working late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  return (
    <div className="fadeup mb-7 flex items-center justify-center gap-3">
      <LogoMark size={30} />
      <h1 className="font-serif-head text-[34px] text-ink">{part}</h1>
    </div>
  );
}

/** Quick starts under the composer: every God's Eye tool is one click away (chat, image, video, 3D, code, agents). */
function ToolChips({ onPick }: { onPick: (t: string, mode?: Mode) => void }) {
  const { setPage } = useApp();
  const chips: { label: string; icon: any; run: () => void }[] = [
    { label: "Ask", icon: MessageSquare, run: () => onPick("", "chat") },
    { label: "Image", icon: ImageIcon, run: () => onPick("", "image") },
    { label: "Video", icon: Film, run: () => onPick("", "video") },
    { label: "3D model", icon: Box, run: () => onPick("", "3d") },
    { label: "Code", icon: Code2, run: () => setPage("code") },
    { label: "Agents", icon: Bot, run: () => setPage("agents") },
  ];
  return (
    <div className="stagger mt-4 flex flex-wrap justify-center gap-2">
      {chips.map((c) => (
        <button key={c.label} onClick={c.run} className="flex items-center gap-1.5 rounded-lg border border-line bg-transparent px-3 py-1.5 text-[13px] text-mute transition-colors hover:bg-surface hover:text-ink">
          <c.icon size={14} /> {c.label}</button>
      ))}
    </div>
  );
}

export function Welcome({ onPick }: { onPick: (t: string, mode?: Mode) => void }) {
  const starters: [string, string, Mode, any][] = [
    ["Ask a question", "Explain ray tracing and how it differs from rasterization.", "chat", MessageSquare],
    ["Make an image", "A realistic red boxing glove.", "image", ImageIcon],
    ["Build a 3D model", "A vintage brass pocket watch with an engraved lid.", "3d", Box],
  ];
  return (
    <div className="mx-auto flex min-h-full w-full max-w-2xl flex-col justify-center px-6 py-10">
      <h1 className="fadeup text-[28px] font-semibold tracking-tight text-ink">What would you like to make?</h1>
      <p className="fadeup mt-2 text-[15px] text-mute" style={{ animationDelay: ".06s" }}>Ask a question, or describe an image, a video or a 3D model.</p>
      <div className="stagger mt-8 space-y-2">
        {starters.map(([t, p, m, Icon]) => (
          <button key={t} className="lift flex w-full items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3 text-left hover:border-gold" onClick={() => onPick(p, m)}>
            <Icon size={18} className="shrink-0 text-gold" />
            <span><span className="block text-[14px] text-ink">{t}</span><span className="block text-[12.5px] text-faint">{p}</span></span>
          </button>
        ))}
      </div>
    </div>
  );
}

function OptionsMenu({ models, model, setModel, agentList, target, pickTarget, agentCtx, setAgentCtx }: {
  models: string[]; model: string; setModel: (m: string) => void; agentList: AgentInfo[]; target: string; pickTarget: (v: string) => void; agentCtx: boolean; setAgentCtx: (b: boolean) => void;
}) {
  const { settings, saveSettings } = useApp();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const toggleMax = async (v: boolean) => { setBusy(true); try { await api.setMax(v); await saveSettings({}); } finally { setBusy(false); } };
  return (
    <div ref={box} className="relative">
      <button className={`btn !px-2.5 !py-1.5 text-[12px] ${open ? "!border-gold" : ""}`} onClick={() => setOpen(!open)} title="Model and options">
        <SlidersHorizontal size={14} /> {models.length ? modelLabel(model) : "no model"}
      </button>
      {open && (
        <div className="pop absolute bottom-full right-0 z-30 mb-2 w-72 space-y-3 rounded-xl border border-line bg-panel p-4 shadow-2xl">
          <div><div className="label mb-1.5">Model</div>
            <select className="field" value={model} onChange={(e) => setModel(e.target.value)} disabled={!models.length}>
              {models.length === 0 && <option>no models</option>}{models.map((m) => <option key={m} value={m}>{modelLabel(m)}</option>)}
            </select></div>
          {agentList.length > 0 && (
            <div><div className="label mb-1.5">Who answers</div>
              <select className="field" value={target} onChange={(e) => pickTarget(e.target.value)}>
                <option value="local">Demon (on this PC)</option>
                {agentList.map((a) => <option key={a.id} value={a.id}>{a.name}{a.enabled ? "" : " (enable)"}</option>)}
                <option value="all">All enabled agents</option>
              </select>
              {target !== "local" && <label className="mt-2 flex items-center justify-between text-[12px] text-mute">Include this chat<Toggle on={agentCtx} onChange={setAgentCtx} label="Include chat" /></label>}
            </div>
          )}
          <div className="flex items-center justify-between text-[13px]">Max Power<Toggle on={!!settings.max_mode} onChange={toggleMax} disabled={busy} label="Max Power" /></div>
          <div className="flex items-center justify-between text-[13px]">Use CPU, RAM and SSD too<Toggle on={!!settings.combined} onChange={(v) => saveSettings({ combined: v })} label="Combined mode" /></div>
        </div>
      )}
    </div>
  );
}

export default function ChatView() {
  const { activeId, setActiveId, models, model, setModel, status, conversations, refreshConversations, newChat, setPage, settings, saveSettings, folderId, folders, refreshFolders, taskCount, page, setCtx } = useApp();
  const ctxTable = useCtxTable();
  const [agentList, setAgentList] = useState<AgentInfo[]>([]);
  const [target, setTarget] = useState("local");
  const [agentCtx, setAgentCtx] = useState(false);
  const poolWas = useRef(false);
  useEffect(() => {
    const load = () => api.agents().then((r) => {
      const list = r.agents.filter((a) => a.installed);
      setAgentList(list);
      const pool = list.some((a) => a.id === "pool");
      if (pool && !poolWas.current) setTarget((t) => (t === "local" ? "pool" : t));   // multi-GPU just started: the chat uses it
      if (!pool && poolWas.current) setTarget((t) => (t === "pool" ? "local" : t));   // stopped: back to Demon on this PC
      poolWas.current = pool;
    }).catch(() => {});
    load();
    window.addEventListener("ge-pool-changed", load);   // a model across the GPU pool appears as "GPU pool" while it runs
    return () => window.removeEventListener("ge-pool-changed", load);
  }, []);
  const pickTarget = async (v: string) => {
    if (v !== "local" && v !== "all") {
      const a = agentList.find((x) => x.id === v);
      if (a && !a.enabled) {
        if (!confirm(`Send your prompts to ${a.name} (${a.provider}) using the account you are signed in with on this PC?\n\nOnly messages you send while "${a.name}" is selected leave this PC. It runs read-only in an empty scratch folder. You can turn this off in Settings > AI Agent Manager.`)) return;
        await api.enableAgent(a.id, true);
        setAgentList((l) => l.map((x) => (x.id === v ? { ...x, enabled: true } : x)));
      }
    }
    if (v === "all" && !agentList.some((a) => a.enabled)) { setErr("Enable at least one agent first (pick it once, or Settings > AI Agent Manager)."); return; }
    setTarget(v);
  };
  const [maxNote, setMaxNote] = useState<{ ok: boolean; text: string; admin?: boolean } | null>(null);
  const [maxBusy, setMaxBusy] = useState(false);
  const toggleMax = async () => {
    setMaxBusy(true);
    try {
      const r = await api.setMax(!settings.max_mode);
      await saveSettings({});
      const p = r.power ?? {};
      setMaxNote({ ok: !!p.applied || !r.enabled, admin: !!p.needs_admin, text: r.enabled
        ? `Max Power on · ${r.effective.num_ctx.toLocaleString()} ctx, models kept loaded ${r.effective.keep_alive}, deeper web research. ${p.note ?? ""}`
        : `Max Power off · standard profile. ${p.note ?? ""}` });
    } catch (e: any) { setMaxNote({ ok: false, text: e.message }); } finally { setMaxBusy(false); }
  };
  const [messages, setMessages] = useState<Msg[]>([]);
  const [lives, setLives] = useState<Record<string, Live>>({});
  const ctrls = useRef<Record<string, AbortController>>({});
  const activeRef = useRef<string | null>(activeId);
  activeRef.current = activeId;
  const live: Live | null = lives[activeId ?? "new"] ?? null;
  const [localJobs, setLocalJobs] = useState<Record<string, { job: Job; gpu?: any }>>({});
  const ui0 = (() => { try { return JSON.parse(localStorage.getItem("ge-chat-ui") || "{}"); } catch { return {}; } })();   // last settings you used
  const [text, setText] = useState(() => { try { return localStorage.getItem(`ge-chat-draft:${activeId ?? "new"}`) ?? ""; } catch { return ""; } });
  const [mode, setMode] = useState<Mode>(ui0.mode ?? "auto");
  const [effort, setEffort] = useState(1);   // thinking effort, remembered per chat
  const changeEffort = (v: number) => { setEffort(v); if (activeId) api.setEffort(activeId, v).catch(() => {}); };
  // A new chat starts on the chosen model's best level (the slider's blue marker), and picking another model moves there too.
  // A saved chat keeps its own level; once you move the slider yourself, that choice stays until you pick another model.
  const effortTouched = useRef(false);
  const bestLevel = (m: string) => ctxTable[m]?.recommended;
  const pickEffort = (v: number) => { effortTouched.current = true; changeEffort(v); };
  const pickModel = (m: string) => { setModel(m); const b = bestLevel(m); if (b != null) { effortTouched.current = false; changeEffort(b); } };
  useEffect(() => {
    if (activeId || effortTouched.current) return;
    const b = bestLevel(model);
    if (b != null) setEffort(b);
  }, [activeId, model, ctxTable]);
  // Warm-up: load the model at the context the next message will use while you type (Ollama reloads on every context change)
  useEffect(() => {
    if (!model || page !== "chat" || !(mode === "auto" || mode === "chat") || !ctxTable[model]) return;
    const t = window.setTimeout(() => { api.warmModel(model, effort).catch(() => {}); }, 700);
    return () => window.clearTimeout(t);
  }, [model, effort, page, mode, ctxTable]);
  const [atts, setAtts] = useState<Att[]>([]);
  const [aspect, setAspect] = useState<string>(ui0.aspect ?? "1:1");
  const [count, setCount] = useState<number>(ui0.count ?? 1);
  useEffect(() => { try { localStorage.setItem("ge-chat-ui", JSON.stringify({ mode, aspect, count })); } catch { /* ignore */ } }, [mode, aspect, count]);
  // keep what you were typing in each chat, even when you switch away or restart
  const draftKey = `ge-chat-draft:${activeId ?? "new"}`;
  const draftFor = useRef(draftKey);
  useEffect(() => {
    if (draftFor.current === draftKey) return;
    draftFor.current = draftKey;
    try { setText(localStorage.getItem(draftKey) ?? ""); } catch { /* ignore */ }
  }, [draftKey]);
  useEffect(() => { try { if (text) localStorage.setItem(draftFor.current, text); else localStorage.removeItem(draftFor.current); } catch { /* ignore */ } }, [text]);
  const [seed, setSeed] = useState("");
  const [uploading, setUploading] = useState(false);
  const [drag, setDrag] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [showMem, setShowMem] = useState(false);
  const skipLoad = useRef(false);
  const scroller = useRef<HTMLDivElement>(null);
  const ta = useRef<HTMLTextAreaElement>(null);
  const fileIn = useRef<HTMLInputElement>(null);
  const stick = useRef(true);
  const busy = !!live;

  const load = useCallback(async (id: string) => {
    try { const c = await api.conversation(id); setMessages(c.messages); setEffort(c.effort ?? bestLevel(model) ?? 1); } catch { setMessages([]); }
  }, []);

  useEffect(() => {
    if (skipLoad.current) { skipLoad.current = false; return; }
    setErr(null);
    effortTouched.current = false;
    if (activeId) load(activeId); else { setMessages([]); setEffort(bestLevel(model) ?? 1); }
  }, [activeId, load]);
  useEffect(() => { if (stick.current) scroller.current?.scrollTo({ top: scroller.current.scrollHeight }); }, [messages, live]);
  useEffect(() => {
    const t = ta.current; if (!t) return;
    if (!text) { t.style.height = ""; return; }
    t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 220) + "px";
  }, [text]);

  const addFiles = async (files: FileList | File[]) => {
    setUploading(true); setErr(null);
    try {
      for (const f of Array.from(files)) {
        if (!f.type.startsWith("image/")) { setErr("Only image attachments are supported."); continue; }
        const a = await api.upload(f);
        setAtts((x) => [...x, { id: a.id, url: a.url, name: a.name }]);
      }
    } catch (e: any) { setErr(e.message); } finally { setUploading(false); }
  };

  const send = async (opts: { text?: string; editId?: string; regenerate?: boolean } = {}) => {
    const body = (opts.text ?? text).trim();
    if (busy || (!opts.regenerate && !body && !atts.length)) return;
    setErr(null);
    const sentAtts = opts.regenerate || opts.editId ? [] : atts;
    const tmp: Msg = { id: "tmp-user", role: "user", content: body, meta: { attachments: sentAtts.map((a) => a.id) } };
    if (opts.regenerate) setMessages((m) => { const i = [...m].reverse().findIndex((x) => x.role === "user"); return i < 0 ? m : m.slice(0, m.length - i); });
    else if (opts.editId) setMessages((m) => { const i = m.findIndex((x) => x.id === opts.editId); return [...m.slice(0, i), tmp]; });
    else setMessages((m) => [...m, tmp]);
    if (!opts.regenerate && !opts.editId) { setText(""); setAtts([]); }
    stick.current = true;

    // Each chat has its own live state, so a running answer/job survives switching chats or pages.
    let key = activeId ?? "new";
    const isActive = () => (activeRef.current ?? "new") === key;
    const upd = (fn: (l: Live) => Live) => setLives((m) => (m[key] ? { ...m, [key]: fn(m[key]) } : m));
    setLives((m) => ({ ...m, [key]: { content: "", thinking: "" } }));
    const c = new AbortController(); ctrls.current[key] = c;
    let cid = activeId;
    try {
      await streamChat({
        conversation_id: activeId, effort, folder_id: activeId ? undefined : folderId ?? undefined, message: body, model, mode, attachments: sentAtts.map((a) => a.id), edit_message_id: opts.editId, regenerate: !!opts.regenerate,
        agents: target === "local" ? [] : target === "all" ? agentList.filter((a) => a.enabled).map((a) => a.id) : [target], agent_context: agentCtx,
        options: { aspect: mode === "image" ? aspect : undefined, count: mode === "image" ? count : undefined, seed: seed ? Number(seed) : undefined },
      }, (e) => {
        if (e.type === "meta") {
          cid = e.conversation_id;
          if (key === "new") {
            const wasViewing = activeRef.current === null;
            const old = key; key = cid!;
            setLives((m) => { const { [old]: cur, ...rest } = m; return { ...rest, [key]: cur ?? { content: "", thinking: "" } }; });
            ctrls.current[key] = ctrls.current[old]; delete ctrls.current[old];
            if (wasViewing) { skipLoad.current = true; setActiveId(cid); }
          }
          if (!opts.regenerate && isActive()) setMessages((m) => m.map((x) => (x.id === "tmp-user" ? e.user_message : x)));
          upd((l) => ({ ...l, intent: e.intent, reason: e.reason }));
          refreshConversations(); refreshFolders();
        } else if (e.type === "token") upd((l) => ({ ...l, content: l.content + e.text }));
        else if (e.type === "thinking") upd((l) => ({ ...l, thinking: l.thinking + e.text }));
        else if (e.type === "status") upd((l) => ({ ...l, status: e.text }));
        else if (e.type === "replace") upd((l) => ({ ...l, content: e.text }));
        else if (e.type === "agent_start") upd((l) => ({ ...l, agents: e.agents, agentText: {}, agentDone: {} }));
        else if (e.type === "agent_chunk") upd((l) => ({ ...l, agentText: { ...l.agentText, [e.agent]: (l.agentText?.[e.agent] ?? "") + e.text } }));
        else if (e.type === "agent_done") upd((l) => ({ ...l, agentDone: { ...l.agentDone, [e.agent]: { ok: e.ok, seconds: e.seconds, error: e.error } } }));
        else if (e.type === "tool_start") upd((l) => ({ ...l, running: e.name === "web_search" ? `Searching “${e.args?.query ?? ""}”` : e.name === "fetch_url" ? "Reading a page" : "Working" }));
        else if (e.type === "tool") upd((l) => ({ ...l, running: undefined, tools: [...(l.tools ?? []), e], content: "" }));
        else if (e.type === "assistant_message") { if (isActive()) setMessages((m) => [...m, e.message]); upd((l) => ({ ...l, msgId: e.message.id })); }
        else if (e.type === "job") upd((l) => ({ ...l, job: e.job, gpu: e.gpu }));
        else if (e.type === "error") { if (isActive()) setErr(e.error); }
      }, c.signal);
    } catch (e: any) { if (e.name !== "AbortError" && isActive()) setErr(e.message); }
    finally {
      delete ctrls.current[key];
      setLives((m) => { const { [key]: _gone, ...rest } = m; return rest; });
      if (cid && isActive()) { await new Promise((r) => setTimeout(r, 250)); await load(cid); }
      refreshConversations();
    }
  };

  /** Stop = close the stream AND cancel the real job on the server, so the queue is freed for the next task. */
  const stop = () => {
    const key = activeId ?? "new";
    const l = lives[key];
    ctrls.current[key]?.abort();
    if (l?.job && (l.job.status === "running" || l.job.status === "queued")) api.cancelJob(l.job.id).catch(() => {});
  };
  const runJob3D = async (m: Msg, assetId: string, deliver: Deliver = {}) => {
    try {
      const job = await api.model3dJob({ asset_id: assetId, message_id: m.id, deliver });
      setLocalJobs((x) => ({ ...x, [m.id]: { job } }));
      await watchJob(job.id, (e) => setLocalJobs((x) => ({ ...x, [m.id]: { job: e.job, gpu: e.gpu } })));
    } catch (e: any) { setErr(e.message); }
    finally { if (activeId) await load(activeId); setLocalJobs((x) => { const { [m.id]: _, ...r } = x; return r; }); }
  };

  const runPrompt3D = async (m: Msg, prompt: string, deliver: Deliver = {}) => {
    try {
      const job = await api.prompt3dJob({ prompt, message_id: m.id, deliver });
      setLocalJobs((x) => ({ ...x, [m.id]: { job } }));
      await watchJob(job.id, (e) => setLocalJobs((x) => ({ ...x, [m.id]: { job: e.job, gpu: e.gpu } })));
    } catch (e: any) { setErr(e.message); }
    finally { if (activeId) await load(activeId); setLocalJobs((x) => { const { [m.id]: _, ...r } = x; return r; }); }
  };

  const attachExisting = (x: Media) => {
    if (!x.asset_id) return;
    setAtts([{ id: x.asset_id, url: x.url, name: "previous image" }]); setMode("image"); ta.current?.focus();
    setText((t) => t || "Make it ");
  };

  // context window use for the right panel: this chat's text at ~3.6 characters per token, plus the system prompt
  const ctxChars = messages.reduce((n, m) => n + (m.content?.length ?? 0), 0) + (live?.content.length ?? 0) + (live?.thinking.length ?? 0);
  const ctxMax = Number(settings.num_ctx) || 16384;
  useEffect(() => {
    if (page !== "chat") return;
    setCtx({ used: Math.round(ctxChars / 3.6) + 600, max: ctxMax, label: activeId ? "This chat" : "New chat" });
  }, [page, ctxChars, ctxMax, activeId, setCtx]);
  useEffect(() => () => setCtx(null), [setCtx]);
  useEffect(() => { if (page !== "chat" && page !== "code") setCtx(null); }, [page, setCtx]);

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  const showWelcome = messages.length === 0 && !live;
  const ollamaDown = status && status.ollama.state !== "connected";
  const modeInfo = useMemo(() => MODES.find((m) => m.id === mode)!, [mode]);

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files); }}>
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-line px-5">
        <div className="flex min-w-0 items-center gap-2 text-[13px]">
          <span className="truncate text-ink">{activeId ? conversations.find((c) => c.id === activeId)?.title ?? "Chat" : "New chat"}</span>
          {(() => {
            const fid = activeId ? conversations.find((c) => c.id === activeId)?.folder_id : folderId;
            const f = fid ? folders.find((x) => x.id === fid) : null;
            return f ? <span className="flex shrink-0 items-center gap-1 rounded-md bg-surface px-2 py-0.5 text-[11px] text-mute" title="This chat uses the folder's instructions and memory"><FolderOpen size={11} className="text-gold" /> {f.name}</span> : null;
          })()}
        </div>
        <div className="flex shrink-0 items-center gap-3">
          {taskCount > 0 && <button className="slidedown flex items-center gap-1.5 rounded-md bg-surface px-2.5 py-1 text-[12px] text-ink transition-colors hover:bg-raised" onClick={() => setPage("tasks")}><Loader2 size={12} className="animate-spin text-gold" /> {taskCount} running</button>}
          {activeId && <ContextMeter r={([...messages].reverse().find((x) => x.role === "assistant" && (x.meta as any)?.context?.budget)?.meta as any)?.context as CtxReport | undefined} />}
          {activeId && <button className={`btn-ghost btn !px-2 !py-1 text-xs ${showMem ? "!text-gold" : ""}`} onClick={() => setShowMem((v) => !v)} title="What this chat remembers: original pictures, accepted pictures, pinned instructions, context"><Brain size={13} /> Memory</button>}
        </div>
      </header>
      {showMem && activeId && <ProjectMemory cid={activeId} model={conversations.find((c) => c.id === activeId)?.model || model} refresh={messages.length}
        onClose={() => setShowMem(false)} onDeleted={() => { setShowMem(false); newChat(); refreshConversations(); }} />}

      <div ref={scroller} className={showWelcome ? "hidden" : "min-h-0 flex-1 overflow-y-auto"} onScroll={(e) => { const t = e.currentTarget; stick.current = t.scrollHeight - t.scrollTop - t.clientHeight < 120; }}>
        {showWelcome ? null : (
          <div className="mx-auto max-w-3xl space-y-7 px-6 py-8">
            {messages.map((m, i) => {
              const lj = localJobs[m.id];
              const isLiveMsg = live?.msgId === m.id;
              return <Bubble key={m.id} m={m} last={m === lastAssistant && i === messages.length - 1} busy={busy}
                job={isLiveMsg ? live!.job : lj?.job} gpu={isLiveMsg ? live!.gpu : lj?.gpu}
                onEdit={(x, t) => send({ text: t, editId: x.id })} onRegen={() => send({ regenerate: true })} onUse={attachExisting}
                onMake3D={(mm, x) => x.asset_id && runJob3D(mm, x.asset_id)} onRun3D={(mm, d) => mm.meta.offer && (mm.meta.offer.type === "prompt3d" ? runPrompt3D(mm, mm.meta.offer.prompt ?? "", d) : runJob3D(mm, mm.meta.offer.asset_id!, d))} />;
            })}
            {live && !live.msgId && (
              <div className="flex gap-3"><Avatar /><div className="min-w-0 flex-1">
                {live.thinking && <details className="mb-2 text-xs text-faint" open><summary className="cursor-pointer">Reasoning…</summary><div className="mt-1 whitespace-pre-wrap border-l border-line pl-3">{live.thinking}</div></details>}
                <Tools tools={live.tools} running={live.running} />
                {live.agents ? <LiveAgents live={live} /> : live.content ? <Markdown text={live.content} streaming /> : (
                  <div className="flex items-center gap-2 pt-1.5 text-[13px] text-faint"><span className="flex gap-1"><i className="h-1.5 w-1.5 animate-bounce rounded-full bg-gold" /><i className="h-1.5 w-1.5 animate-bounce rounded-full bg-gold [animation-delay:.15s]" /><i className="h-1.5 w-1.5 animate-bounce rounded-full bg-gold [animation-delay:.3s]" /></span>
                    {live.status ? live.status : live.intent && live.intent !== "chat" ? `Routing to Davency (${live.intent})…` : live.intent === "chat" ? "Demon is thinking…" : "Working…"}</div>
                )}
              </div></div>
            )}
          </div>
        )}
      </div>

      <div className={showWelcome ? "flex min-h-0 flex-1 flex-col justify-center overflow-y-auto px-6 pb-[14vh]" : "shrink-0 px-6 pb-5 pt-2"}>
        <div className="mx-auto w-full max-w-3xl">
          {showWelcome && <Greeting />}
          {err &&<div className="mb-2 flex items-start justify-between gap-3 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-[13px] text-bad"><span>{err}</span><button onClick={() => setErr(null)}><X size={14} /></button></div>}
          {ollamaDown && mode !== "image" && <div className="mb-2 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-[13px] text-warn">Demon AI is not connected, so chat answers are unavailable. {status?.ollama.error}</div>}
          {maxNote && <div className={`mb-2 flex items-start justify-between gap-3 rounded-lg border px-3 py-2 text-[12px] ${maxNote.ok ? "border-gold-dim/50 bg-gold/5 text-mute" : "border-warn/30 bg-warn/10 text-warn"}`}><span>{maxNote.text}
            {maxNote.admin && <button className="btn btn-gold ml-2 !py-0.5 text-[11px]" onClick={async () => { const r = await api.maxElevate(); setMaxNote({ ok: r.applied, text: r.note }); }}>Apply now</button>}</span>
            <button onClick={() => setMaxNote(null)}><X size={13} /></button></div>}
          <div className={`composer transition-all ${drag ? "!border-gold" : ""}`}>
            {atts.length > 0 && (
              <div className="flex flex-wrap gap-2 px-3 pt-3">
                {atts.map((a) => (
                  <div key={a.id} className="group relative"><img src={a.url} className="h-16 w-16 rounded-lg border border-line object-cover" />
                    <button className="absolute -right-1.5 -top-1.5 hidden rounded-full bg-black p-0.5 text-ink group-hover:block" onClick={() => setAtts((x) => x.filter((y) => y.id !== a.id))}><X size={12} /></button></div>
                ))}
              </div>
            )}
            <textarea ref={ta} rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={mode === "image" ? "Describe the image you want (or attach one to edit)…" : mode === "3d" ? "Describe the object to build, e.g. a vintage brass pocket watch…" : mode === "video" ? "Describe the video you want…" : "Ask anything, or describe what to create…"}
              className="block max-h-56 w-full resize-none bg-transparent px-4 pb-1 pt-3.5 text-[14.5px] outline-none placeholder:text-faint"
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
              onPaste={(e) => { const f = Array.from(e.clipboardData.files).filter((x) => x.type.startsWith("image/")); if (f.length) { e.preventDefault(); addFiles(f); } }} />
            <div className="flex flex-wrap items-center gap-2 px-3 pb-3 pt-1">
              <input ref={fileIn} type="file" accept="image/*" multiple hidden onChange={(e) => e.target.files && addFiles(e.target.files)} />
              <button className="btn-ghost btn !p-2" title="Attach image" onClick={() => fileIn.current?.click()}><Paperclip size={16} /></button>
              <ModePills mode={mode} onPick={(m) => { setMode(m); ta.current?.focus(); }} />
              <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-[12px] text-mute transition-colors hover:bg-raised"><Globe size={13} /> Web
                <Toggle on={!!settings.internet} onChange={(v) => saveSettings({ internet: v })} label="Web search" /></label>
              {mode === "image" && (
                <div className="slidedown flex items-center gap-1.5">
                  <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={aspect} onChange={(e) => setAspect(e.target.value)} title="Aspect ratio">
                    {["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"].map((a) => <option key={a}>{a}</option>)}
                  </select>
                  <select className="field !w-auto !py-1 !pl-2.5 text-xs" value={count} onChange={(e) => setCount(+e.target.value)} title="Variations">
                    {[1, 2, 3, 4, 6, 8].map((n) => <option key={n} value={n}>{n}×</option>)}
                  </select>
                  <input className="field !w-20 !py-1 text-xs" placeholder="seed" value={seed} onChange={(e) => setSeed(e.target.value.replace(/\D/g, ""))} title="Seed (blank = random)" />
                </div>
              )}
              <div className="ml-auto flex items-center gap-2">
                {uploading && <span className="text-[11px] text-faint">uploading…</span>}
                {(mode === "auto" || mode === "chat") && <EffortMenu value={effort} onChange={pickEffort} ctx={chatLadder(ctxTable[model], !!settings.legacy_ladder)} source={ctxTable[model]?.source} fullRam={ctxTable[model]?.full_ram_gb}
                  newLadder={ctxTable[model]?.ladders?.new} legacyLadder={ctxTable[model]?.ladders?.legacy}
                  best={ctxTable[model]?.recommended} bestWhy={ctxTable[model]?.recommended_why} />}
                <OptionsMenu models={models} model={model} setModel={pickModel} agentList={agentList} target={target} pickTarget={pickTarget} agentCtx={agentCtx} setAgentCtx={setAgentCtx} />
                {busy ? (
                  <button className="flex h-9 w-9 items-center justify-center rounded-lg bg-ink text-bg transition-transform hover:scale-105" onClick={stop} title="Stop generating"><Square size={14} fill="currentColor" /></button>
                ) : (
                  <button className="flex h-8 w-8 items-center justify-center rounded-lg bg-gold text-[color:var(--on-accent)] transition-all hover:brightness-110 disabled:opacity-30" disabled={!text.trim() && !atts.length} onClick={() => send()} title="Send (Enter)"><ArrowUp size={17} strokeWidth={2.4} /></button>
                )}
              </div>
            </div>
          </div>
          {mode !== "auto" && <p key={mode} className="slidedown mt-2 px-1 text-[12px] text-faint">{MODE_HELP[mode]}</p>}
          {showWelcome && <ToolChips onPick={(t, m) => { setText(t); if (m) setMode(m); ta.current?.focus(); }} />}
          {target !== "local" && <p className="mt-2 px-1 text-[12px] text-gold">Your message goes to that provider using your signed-in account.</p>}
        </div>
      </div>
      {drag && <div className="pointer-events-none fixed inset-0 z-40 flex items-center justify-center bg-black/60 text-lg text-gold backdrop-blur-sm">Drop image to attach</div>}
    </div>
  );
}
