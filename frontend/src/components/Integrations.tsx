import { useEffect, useState } from "react";
import { Loader2, Plug, Plus, RefreshCw, Trash2, Wrench } from "lucide-react";
import { api, type Integration, type McpServerInfo } from "../api";

const DOT: Record<string, string> = { connected: "bg-ok", ready: "bg-gold", error: "bg-warn", disconnected: "bg-bad" };
const STATE: Record<string, string> = { connected: "Connected", ready: "Ready (starts when needed)", error: "Error", disconnected: "Not available" };

function Facts({ it }: { it: Integration }) {
  const f = it.facts ?? {};
  if (it.id === "unity" && Array.isArray(f.projects)) {
    return (
      <div className="mt-2 space-y-0.5">
        {f.projects.slice(0, 6).map((p: any) => (
          <div key={p.path} className="flex items-center gap-2 text-[11px] text-mute" title={p.path}>
            <span className="truncate">{p.title}</span><span className="text-faint">{p.version} · {String(p.pipeline).toUpperCase()}</span>
            {p.open && <span className="text-ok">open in Unity</span>}{p.unity_mcp && <span className="text-gold">MCP for Unity</span>}
          </div>
        ))}
        <div className="text-[11px] text-faint">Headless import check: {(f.check_pipelines ?? []).map((x: string) => x.toUpperCase()).join(", ") || "none"}
          {f.mcp_server && <> · MCP server {f.mcp_server} ({f.mcp_reachable ? "a Unity editor is answering" : "no Unity editor answering: open the project in Unity and start MCP for Unity"})</>}
          {f.bridges?.length > 0 && <> · MCP bridge open in: {f.bridges.map((b: any) => b.name).join(", ")}</>}</div>
      </div>
    );
  }
  if (it.id === "blender" && f.addon) {
    return <div className="mt-2 text-[11px] text-faint">Add-on: {f.addon.installed ? (f.addon.enabled ? "installed and enabled" : "installed, not enabled") : "not installed"} (Blender {f.addon.blender}) · MCP server: {f.mcp_server ?? "none configured"}{f.open_windows ? ` · ${f.open_windows} window(s) opened by God's Eye` : ""}</div>;
  }
  if (it.id === "ollama") return <div className="mt-2 text-[11px] text-faint">{f.models} models installed · loaded: {(f.loaded ?? []).join(", ") || "none"}</div>;
  if (it.id === "files" && f.code_projects?.length) return <div className="mt-2 truncate text-[11px] text-faint" title={f.code_projects.join("\n")}>Code projects: {f.code_projects.map((p: string) => p.split(/[\\/]/).pop()).join(", ")}</div>;
  return null;
}

function Server({ s, onChanged }: { s: McpServerInfo; onChanged: (l: McpServerInfo[]) => void }) {
  const [busy, setBusy] = useState(false);
  const [tools, setTools] = useState(s.tool_list ?? null);
  const [err, setErr] = useState(s.tools_error ?? null);
  const [open, setOpen] = useState(false);
  const list = async () => {
    setBusy(true); setErr(null);
    try { const r = await api.mcpTools(s.id); setTools(r.tools); setErr(r.error ?? null); setOpen(true); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="card p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 text-[13px] font-bold">
            <span className={`h-2 w-2 rounded-full ${s.running ? "bg-ok" : "bg-faint"}`} />{s.name}
            {s.kind && <span className="rounded bg-raised px-1.5 py-0.5 text-[10px] font-normal uppercase tracking-wide text-gold">{s.kind}</span>}
            <span className="text-[11px] font-normal text-faint">{s.source} · {s.transport}{s.running ? " · running" : ""}</span>
          </div>
          <div className="mt-1 truncate font-mono text-[11px] text-faint" title={s.command ?? s.url ?? ""}>{s.command ?? s.url}</div>
        </div>
        <div className="flex shrink-0 gap-1">
          <button className="btn !py-1 text-xs" disabled={busy} onClick={list}>{busy ? <Loader2 size={13} className="animate-spin" /> : <Wrench size={13} />} List tools</button>
          {s.own && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" title="Remove from God's Eye's list" onClick={async () => onChanged(await api.removeMcp(s.name))}><Trash2 size={13} /></button>}
        </div>
      </div>
      {err && <div className="mt-2 text-[11px] text-bad">{err}</div>}
      {tools && (
        <div className="mt-2">
          <button className="text-[11px] text-gold hover:underline" onClick={() => setOpen((o) => !o)}>{tools.length} tools {open ? "▾" : "▸"}</button>
          {open && (
            <div className="mt-1 grid gap-x-4 gap-y-0.5 sm:grid-cols-2">
              {tools.map((t) => <div key={t.name} className="truncate text-[11px]" title={t.description}><span className="font-mono text-ink">{t.name}</span> <span className="text-faint">{t.description}</span></div>)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function Integrations() {
  const [data, setData] = useState<{ builtin: Integration[]; mcp: McpServerInfo[]; own_file: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", cmd: "" });
  const load = async () => {
    setLoading(true); setErr(null);
    try { setData(await api.integrations()); } catch (e: any) { setErr(e.message); } finally { setLoading(false); }
  };
  useEffect(() => { load(); }, []);
  const add = async () => {
    const c = form.cmd.trim();
    const isUrl = /^https?:\/\//.test(c);
    const parts = c.match(/"[^"]*"|\S+/g)?.map((x) => x.replace(/^"|"$/g, "")) ?? [];
    try {
      const mcp = await api.addMcp(isUrl ? { name: form.name.trim(), url: c } : { name: form.name.trim(), command: parts[0], args: parts.slice(1) });
      setData((d) => d && { ...d, mcp }); setForm({ name: "", cmd: "" });
    } catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-5 text-[13px]">
        <Plug size={16} className="text-gold" /><span className="font-medium">Integrations</span>
        <button className="btn-ghost btn ml-auto !py-1 text-xs" onClick={load} disabled={loading}>{loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Refresh</button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        <div className="mx-auto max-w-4xl space-y-6">
          <p className="text-xs leading-relaxed text-mute">Every tool God's Eye works with, checked live. Built-in integrations are used directly; MCP servers are found in the
            configurations of Claude Code, Claude Desktop and OpenCode (only read, never changed) and in God's Eye's own list. A server starts only when you list its
            tools, switch it on for a Code project, or a step you started needs it (Open in Blender, Install into Unity).</p>
          {err && <div className="card border-bad p-3 text-xs text-bad">{err}</div>}
          {!data && loading && <div className="text-xs text-faint"><Loader2 size={13} className="mr-1 inline animate-spin" /> Checking every integration…</div>}
          {data && (
            <>
              <section>
                <div className="label mb-2">Built in</div>
                <div className="grid gap-2 md:grid-cols-2">
                  {data.builtin.map((it) => (
                    <div key={it.id} className="card p-3">
                      <div className="flex items-center gap-2 text-[13px] font-bold"><span className={`h-2 w-2 rounded-full ${DOT[it.state] ?? "bg-faint"}`} />{it.name}
                        <span className="ml-auto text-[11px] font-normal text-faint">{STATE[it.state] ?? it.state}</span></div>
                      {it.detail && <div className="mt-1 text-xs text-mute">{it.detail}</div>}
                      {it.used_for && <div className="mt-1 text-[11px] text-faint">Used for: {it.used_for}</div>}
                      <Facts it={it} />
                    </div>
                  ))}
                </div>
              </section>
              <section>
                <div className="label mb-2">MCP servers ({data.mcp.length})</div>
                <div className="space-y-2">
                  {data.mcp.map((s) => <Server key={s.id} s={s} onChanged={(mcp) => setData((d) => d && { ...d, mcp })} />)}
                  {data.mcp.length === 0 && <div className="card p-4 text-xs text-faint">No MCP servers are configured on this PC.</div>}
                </div>
                <div className="card mt-3 p-3">
                  <div className="text-[12px] font-bold">Add a server to God's Eye's list</div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <input className="field w-44 text-xs" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                    <input className="field min-w-0 flex-1 font-mono text-xs" placeholder="command and arguments, or http://127.0.0.1:PORT/mcp" value={form.cmd}
                      onChange={(e) => setForm({ ...form, cmd: e.target.value })} />
                    <button className="btn text-xs" disabled={!form.name.trim() || !form.cmd.trim()} onClick={add}><Plus size={13} /> Add</button>
                  </div>
                  <div className="mt-1 text-[11px] text-faint">Saved in {data.own_file}. Local servers only.</div>
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
