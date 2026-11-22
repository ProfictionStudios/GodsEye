import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Cloud, Download, HardDrive, KeyRound, Loader2, Play, Plug, RefreshCw, Save, Star, Trash2, Unplug } from "lucide-react";
import { aim, type AgentsState, type Provider, type ProviderCfg } from "../../aimApi";
import { useApp } from "../../store";
import { modelLabel } from "../../models";
import { SwitchRow, Toggle } from "../ui";
import { Card, Fact, Pill, ago } from "./parts";

const where = (p: Provider) => (p.cloud === false ? <Pill tone="ok"><HardDrive size={10} className="mr-1 inline" />local</Pill>
  : p.cloud === null ? <Pill tone="warn" title={p.cloud_note ?? ""}><Cloud size={10} className="mr-1 inline" />local or cloud</Pill>
    : <Pill tone="gold"><Cloud size={10} className="mr-1 inline" />cloud</Pill>);

const authTone = (s: string) => (s === "signed in" || s === "key saved" || s === "not needed" || s === "no key needed" ? "ok" : s === "unknown" ? "warn" : "bad");

function usable(p: Provider) {
  if (p.blocked) return "local-only mode";
  if (p.type === "cli" && !p.installed) return "not installed";
  if (p.type === "openai" && p.needs_key && !p.key_set) return "no API key";
  if (p.type === "openai" && !p.config.model) return "no model chosen";
  return "";
}

export default function AgentManager() {
  const [st, setSt] = useState<AgentsState | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const load = () => aim.agents().then((s) => { setSt(s); setErr(""); }).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const run = async (tag: string, fn: () => Promise<any>) => {
    setBusy(tag); setErr("");
    try { const r = await fn(); if (r && (r as AgentsState).providers) setSt(r as AgentsState); else await load(); return r; }
    catch (e: any) { setErr(e.message); } finally { setBusy(""); }
  };
  if (!st) return <Card title="AI Agent Manager">{err ? <div className="text-sm text-bad">{err}</div> : <Loader2 size={16} className="animate-spin text-faint" />}</Card>;
  const s = st.settings;
  const byId = Object.fromEntries(st.providers.map((p) => [p.id, p]));
  const active = byId[s.active];

  const choose = async (id: string, asDefault = false) => {
    const p = byId[id];
    if (p.type === "cli" && !p.enabled) {
      if (!confirm(`Use ${p.name} (${p.vendor})?\n\nYour chat requests will be sent to ${p.vendor} with the account already signed in on this PC. Pictures stay with local Demon. Your project memory, chats and files stay on this PC and are not uploaded.`)) return;
      await aim.enable(id, true);
    } else if (p.cloud !== false && !asDefault && !confirm(`Switch the active agent to ${p.name}?\n\nChat requests will go to ${p.vendor} (a cloud service). Nothing else changes: chats, project memory, pictures and 3D models stay where they are.`)) return;
    await run("choose", () => aim.active(id, asDefault));
  };

  return (
    <>
      <Card title="Active AI agent" right={active && where(active)}>
        <p className="mb-3 text-[12px] leading-relaxed text-faint">The active agent answers chat requests (unless a message names another one with @claude, @codex, @gemini, @kimi, @opencode or @openai) and is the Code tab's default.
          Pictures, image / video / 3D generation and Blender work always stay local. Switching never deletes or resets anything: chats, project memory, reference pictures, meshes, approvals, the queue and settings live in God's Eye's own database and folders.</p>
        <div className="row">
          <div className="text-[13.5px] text-ink">Active agent</div>
          <select className="field !w-64" value={s.active} disabled={!!busy} onChange={(e) => choose(e.target.value)}>
            {st.providers.map((p) => { const why = usable(p); return <option key={p.id} value={p.id} disabled={!!why}>{p.name}{why ? ` (${why})` : ""}</option>; })}
          </select>
        </div>
        <div className="row">
          <div className="text-[13px] text-mute">Default <span className="text-faint">(what God's Eye starts with)</span>: <b className="text-ink">{byId[s.default]?.name ?? s.default}</b></div>
          <button className="btn !py-1 text-xs" disabled={s.active === s.default || !!busy} onClick={() => choose(s.active, true)}><Star size={13} /> Make the active agent the default</button>
        </div>
        <SwitchRow title="Local-only mode" hint="Blocks every cloud provider before anything is sent; the active agent goes back to local Demon. God's Eye's own generation is always local."
          on={s.local_only} disabled={!!busy} onChange={(v) => run("lo", () => aim.settings({ local_only: v }))} />
        {err && <div className="mt-2 rounded-lg bg-bad/10 p-2 text-[12px] text-bad">{err}</div>}
      </Card>

      <Card title="Providers" right={<button className="btn !py-1 text-xs" onClick={load}><RefreshCw size={13} /> Refresh</button>}>
        <div className="space-y-2">
          {st.providers.map((p) => <Row key={p.id} p={p} open={open === p.id} toggle={() => setOpen(open === p.id ? null : p.id)} reload={load} onChoose={choose} setSt={setSt} />)}
        </div>
      </Card>
      <AddCustom onAdded={setSt} />
    </>
  );
}

function Row({ p, open, toggle, reload, onChoose, setSt }: { p: Provider; open: boolean; toggle: () => void; reload: () => void; onChoose: (id: string, d?: boolean) => void; setSt: (s: AgentsState) => void }) {
  const { settings, saveSettings, models } = useApp();
  const [cfg, setCfg] = useState<ProviderCfg>(p.config);
  const [list, setList] = useState<string[]>(p.models);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => { setCfg(p.config); setList(p.models); }, [p]);
  const act = async (tag: string, fn: () => Promise<any>, ok?: (r: any) => string) => {
    setBusy(tag); setMsg(null);
    try { const r = await fn(); if (ok) setMsg({ ok: true, text: ok(r) }); if (r?.providers) setSt(r); else reload(); }
    catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  const set = (k: keyof ProviderCfg, v: any) => setCfg((c) => ({ ...c, [k]: v }));
  const why = usable(p);
  return (
    <div className="rounded-lg bg-surface">
      <button className="flex w-full items-center justify-between gap-3 p-3 text-left" onClick={toggle}>
        <span className="flex min-w-0 items-center gap-2">
          {open ? <ChevronDown size={13} className="shrink-0 text-faint" /> : <ChevronRight size={13} className="shrink-0 text-faint" />}
          <span className="truncate text-[13px] font-medium">{p.name}</span><span className="truncate text-[11px] text-faint">· {p.vendor}</span>
        </span>
        <span className="flex shrink-0 flex-wrap items-center justify-end gap-1">
          {p.active && <Pill tone="gold">active</Pill>}{p.default && <Pill>default</Pill>}{where(p)}
          <Pill tone={authTone(p.auth.state)}>{p.auth.state}</Pill>
          {p.type === "cli" && p.installed && <Pill tone={p.enabled ? "ok" : "mute"}>{p.enabled ? "enabled" : "disabled"}</Pill>}
          {p.blocked && <Pill tone="bad">blocked: local-only</Pill>}
        </span>
      </button>
      {open && (
        <div className="space-y-3 border-t border-line px-4 pb-4 pt-3">
          <div>
            <Fact k="Connection" v={p.type === "ollama" ? (p.connected ? `connected · Ollama v${p.version} · ${p.models.length} models` : p.error || "not connected")
              : p.type === "cli" ? (p.installed ? `${p.version} · ${p.path}` : `not installed${p.install ? ` · install: ${p.install}` : ""}`)
                : `${p.config.endpoint || p.endpoint || "no endpoint"}${p.last_test ? ` · last test ${p.last_test.ok ? "passed" : "failed"} ${ago(p.last_test.time)}` : " · not tested yet"}`} />
            <Fact k="Authentication" v={<>{p.auth.state}{p.auth.detail ? <span className="text-faint"> · {p.auth.detail}</span> : null}</>} />
            {p.type === "cli" && <Fact k="How it is used" v="Through its own CLI with its own sign-in. God's Eye never reads its credentials. Read-only unless the Code tab's Edit switch allows file edits; shell commands are never allowed." />}
            {p.cloud_note && <Fact k="Where it runs" v={p.cloud_note} />}
            {p.usage && <Fact k="Usage (sent from God's Eye)" v={`${p.usage.runs} requests · ${p.usage.ok} ok · ${p.usage.failed} failed · ${Math.round(p.usage.seconds)} s${p.usage.tokens_in || p.usage.tokens_out ? ` · ${p.usage.tokens_in.toLocaleString()} in / ${p.usage.tokens_out.toLocaleString()} out tokens` : ""}${p.usage.last?.error ? ` · last error: ${p.usage.last.error}` : ""}`} />}
            {!p.usage && p.type !== "ollama" && <Fact k="Usage" v="nothing sent yet. Billing and quota live in the vendor's own dashboard; God's Eye cannot read them." />}
          </div>

          {p.type === "cli" && !p.installed && p.install && (
            <button className="btn btn-gold text-xs" disabled={!!busy} onClick={() => { if (confirm(`Install ${p.name}?\n\nThis runs: ${p.install}\n(downloads the CLI from the npm registry). After that, sign in once in a terminal with \`${p.id}\`.`)) act("install", () => aim.install(p.id), (r) => r.ok ? `Installed. ${r.next ?? ""}` : `Install failed: ${r.output?.slice(-300)}`); }}>
              {busy === "install" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Install</button>)}
          {p.type === "cli" && p.installed && (
            <div className="row"><div className="text-[13px]">Enabled <span className="text-faint">(your consent to send the requests you choose to {p.vendor})</span></div>
              <Toggle on={p.enabled} label={p.name} onChange={(v) => { if (v && !confirm(`Allow God's Eye to send requests you choose to ${p.name} (${p.vendor}) using the account signed in on this PC?`)) return; act("en", () => aim.enable(p.id, v)); }} /></div>)}

          {p.type === "openai" && (
            <div className="row"><div className="text-[13px]">API key <span className="text-faint">{p.key_set ? "· saved, encrypted with Windows DPAPI" : p.needs_key ? "· required" : "· optional"}</span></div>
              <div className="flex gap-2"><input className="field !w-56" type="password" autoComplete="off" placeholder={p.key_set ? "saved (enter a new one to replace)" : "paste the key"} value={key} onChange={(e) => setKey(e.target.value)} />
                <button className="btn !py-1 text-xs" disabled={!key.trim() || !!busy} onClick={() => act("key", async () => { await aim.key(p.id, key); setKey(""); }, () => "Key saved (encrypted). It is never shown again.")}><KeyRound size={13} /> Save key</button></div></div>)}

          <div className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
            {p.type === "ollama" ? (
              <>
                <label className="text-[12px] text-faint">Model (chat)<select className="field mt-1" value={settings.preferred_model || ""} onChange={(e) => saveSettings({ preferred_model: e.target.value })}>
                  <option value="">Automatic</option>{models.map((m) => <option key={m} value={m}>{modelLabel(m)}</option>)}</select></label>
                <label className="text-[12px] text-faint">Context window<select className="field mt-1" value={settings.num_ctx} onChange={(e) => saveSettings({ num_ctx: +e.target.value })}>
                  {[4096, 8192, 16384, 32768, 65536, 131072, 200000, 262144].map((n) => <option key={n} value={n}>{n.toLocaleString()} tokens</option>)}</select>
                  <span className="mt-1 block text-[11px]">GPU / RAM split for each length: Settings &gt; Context and Memory</span></label>
                <label className="text-[12px] text-faint">Temperature ({settings.temperature ?? 0.7})<input type="range" min={0} max={1.5} step={0.05} className="mt-2 w-full accent-gold" value={settings.temperature ?? 0.7} onChange={(e) => saveSettings({ temperature: +e.target.value })} /></label>
                <div className="text-[12px] text-faint">Tools, per-task models (code, vision, prompts) and GPU fit are managed by God's Eye's model routing; nothing leaves the PC.</div>
              </>
            ) : (
              <>
                {p.type === "openai" && p.custom && <label className="text-[12px] text-faint">Endpoint<input className="field mt-1" value={cfg.endpoint || p.endpoint || ""} onChange={(e) => set("endpoint", e.target.value)} placeholder="http://127.0.0.1:1234/v1" /></label>}
                <label className="text-[12px] text-faint">Model{p.model_note ? <span> · {p.model_note}</span> : null}
                  <input className="field mt-1" list={`models-${p.id}`} disabled={!!p.model_note} value={cfg.model || ""} onChange={(e) => set("model", e.target.value)}
                    placeholder={p.type === "cli" ? (p.cli_default_model ? `CLI default (${p.cli_default_model})` : "CLI default") : "Refresh models, then pick one"} />
                  <datalist id={`models-${p.id}`}>{list.map((m) => <option key={m} value={m} />)}</datalist></label>
                {p.type === "openai" && <>
                  <label className="text-[12px] text-faint">Max output tokens<input className="field mt-1" type="number" min={16} value={cfg.max_tokens ?? ""} onChange={(e) => set("max_tokens", e.target.value)} /></label>
                  <label className="text-[12px] text-faint">Temperature (empty = server default)<input className="field mt-1" type="number" min={0} max={2} step={0.1} value={cfg.temperature ?? ""} onChange={(e) => set("temperature", e.target.value === "" ? null : e.target.value)} /></label>
                  <label className="text-[12px] text-faint">Context window (for your reference; the server enforces it)<input className="field mt-1" type="number" value={cfg.context ?? ""} onChange={(e) => set("context", e.target.value)} /></label>
                </>}
                {p.type === "cli" && <label className="text-[12px] text-faint">Tool permissions<select className="field mt-1" value={cfg.permissions} onChange={(e) => set("permissions", e.target.value)}>
                  <option value="per_request">Read-only; file edits only when the Code tab's Edit switch is on</option><option value="read_only">Always read-only</option></select></label>}
                <label className="text-[12px] text-faint">Timeout (seconds)<input className="field mt-1" type="number" min={30} max={3600} value={cfg.timeout} onChange={(e) => set("timeout", e.target.value)} /></label>
                <label className="text-[12px] text-faint">Retries after a timeout / rate limit / server error<input className="field mt-1" type="number" min={0} max={3} value={cfg.retries} onChange={(e) => set("retries", e.target.value)} /></label>
              </>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            <button className="btn !py-1 text-xs" disabled={!!busy || (p.type === "cli" && (!p.installed || !p.enabled)) || p.blocked} title={p.type === "cli" && !p.enabled ? "enable it first" : p.cloud ? `sends one tiny prompt to ${p.vendor}` : ""}
              onClick={() => act("test", () => aim.test(p.id), (r) => r.ok ? `Connected${r.reply ? ` · replied “${r.reply}”` : ""}${r.models != null ? ` · ${r.models} models listed` : ""}${r.model ? ` · ${r.model}` : ""} · ${r.seconds}s` : `Failed: ${r.error}`)}>
              {busy === "test" ? <Loader2 size={13} className="animate-spin" /> : <Plug size={13} />} Test connection</button>
            {(p.type === "openai" || p.type === "ollama") && <button className="btn !py-1 text-xs" disabled={!!busy || p.blocked} onClick={() => act("models", async () => { const r = await aim.models(p.id); setList(r.models); return r; }, (r) => `${r.models.length} models`)}>
              {busy === "models" ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} Refresh models</button>}
            {p.type !== "ollama" && <button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => act("save", () => aim.config(p.id, cfg), () => "Configuration saved")}><Save size={13} /> Save configuration</button>}
            <button className="btn !py-1 text-xs" disabled={!!busy || p.default || !!why} title={why} onClick={() => onChoose(p.id, true)}><Star size={13} /> Set as default</button>
            {!p.active && <button className="btn !py-1 text-xs" disabled={!!busy || !!why} title={why} onClick={() => onChoose(p.id)}><Play size={13} /> Use now</button>}
            {p.type !== "ollama" && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" disabled={!!busy}
              onClick={() => { if (confirm(p.type === "cli" ? `Disable ${p.name} in God's Eye? Its own sign-in is not touched.` : `Delete the saved ${p.name} key from this PC?`)) act("disc", () => aim.disconnect(p.id), (r) => r.note); }}><Unplug size={13} /> Disconnect</button>}
            {p.custom && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" disabled={!!busy} onClick={() => { if (confirm(`Remove ${p.name} and its key?`)) act("rm", () => aim.removeCustom(p.id)); }}><Trash2 size={13} /> Remove</button>}
          </div>
          {msg && <div className={`text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
        </div>
      )}
    </div>
  );
}

function AddCustom({ onAdded }: { onAdded: (s: AgentsState) => void }) {
  const [name, setName] = useState("");
  const [ep, setEp] = useState("");
  const [needsKey, setNeedsKey] = useState(false);
  const [err, setErr] = useState("");
  return (
    <Card title="Add a provider">
      <p className="mb-3 text-[12px] text-faint">Any server with an OpenAI-compatible API: LM Studio, vLLM, llama.cpp server, OpenRouter and others. A localhost or LAN address counts as local; anything else as cloud (blocked in local-only mode).</p>
      <div className="grid gap-2 sm:grid-cols-[1fr_1.4fr_auto_auto]">
        <input className="field" placeholder="Name (e.g. LM Studio)" value={name} onChange={(e) => setName(e.target.value)} />
        <input className="field" placeholder="http://127.0.0.1:1234/v1" value={ep} onChange={(e) => setEp(e.target.value)} />
        <label className="flex items-center gap-2 text-[12px] text-mute"><input type="checkbox" checked={needsKey} onChange={(e) => setNeedsKey(e.target.checked)} /> needs a key</label>
        <button className="btn text-xs" disabled={!name.trim() || !ep.trim()} onClick={async () => { setErr(""); try { onAdded(await aim.addCustom(name.trim(), ep.trim(), needsKey)); setName(""); setEp(""); } catch (e: any) { setErr(e.message); } }}>Add</button>
      </div>
      {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
    </Card>
  );
}
