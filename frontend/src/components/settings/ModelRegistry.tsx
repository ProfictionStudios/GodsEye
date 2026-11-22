import { useCallback, useEffect, useState } from "react";
import { Gauge, Loader2, Play, Plus, Power, RefreshCw, Trash2 } from "lucide-react";
import { core, type RegModel, type RoleRow } from "../../coreApi";
import { Card, Fact, Pill, ago } from "./parts";
import { Toggle } from "../ui";

const DIMS = ["coding", "reasoning", "instruction", "tools", "context", "vision", "speed", "reliability"];
const CAPS = ["tools", "vision", "thinking", "embedding"];
const gb = (x?: number | null) => (x == null ? "?" : `${x.toFixed(1)} GB`);

function Score({ v }: { v?: number | null }) {
  if (v == null) return <span className="text-faint">-</span>;
  const tone = v >= 80 ? "text-ok" : v >= 50 ? "text-warn" : "text-bad";
  return <span className={`tabular-nums ${tone}`}>{Math.round(v)}</span>;
}

export default function ModelRegistry() {
  const [reg, setReg] = useState<{ models: RegModel[]; providers: Record<string, any>; errors: Record<string, string>; server: any } | null>(null);
  const [roles, setRoles] = useState<RoleRow[]>([]);
  const [bench, setBench] = useState<{ latest: Record<string, any>; runs: any[] } | null>(null);
  const [prov, setProv] = useState<{ providers: any[]; detected: any[]; local_only: boolean } | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [add, setAdd] = useState({ name: "", url: "", kind: "openai" as "openai" | "ollama" });
  const load = useCallback(async (refresh = false) => {
    try {
      const [r, ro, b, p] = await Promise.all([core.models(refresh), core.roles(), core.benchmarks(), core.providers()]);
      setReg(r); setRoles(ro.roles); setBench(b); setProv(p);
    } catch (e: any) { setMsg({ ok: false, text: e.message }); }
  }, []);
  useEffect(() => { load(); const i = window.setInterval(() => core.models().then(setReg).catch(() => {}), 8000); return () => window.clearInterval(i); }, [load]);
  const run = async (key: string, fn: () => Promise<any>, ok: (r: any) => string) => {
    setBusy(key); setMsg(null);
    try { const r = await fn(); setMsg({ ok: true, text: ok(r) }); await load(true); } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  if (!reg) return <Card title="Model Registry"><Loader2 size={16} className="animate-spin text-faint" /></Card>;
  const chat = reg.models.filter((m) => !m.embedding);
  const lastRun = bench?.runs?.[0];
  return (
    <>
      <Card title="Model Registry" right={<button className="btn-ghost btn !p-1.5" title="Refresh from every provider" onClick={() => load(true)}><RefreshCw size={14} /></button>}>
        <p className="mb-3 text-[12px] text-faint">Every model of every provider, read from the providers themselves (nothing is assumed installed). VRAM is the RTX 3090's
          memory; a model that does not fit there puts the rest in system RAM and runs that part on the CPU (slower). Agents choose models by role below.</p>
        <div className="overflow-x-auto">
          <table className="w-full text-[12px]">
            <thead className="text-left text-faint"><tr><th className="py-1 pr-2">Model</th><th className="pr-2">Size</th><th className="pr-2">Capabilities</th><th className="pr-2">Context</th>
              <th className="pr-2" title="GPU memory needed at 8k / 32k / 128k tokens">VRAM 8k · 32k · 128k</th><th className="pr-2" title="Longest context that stays fully on the GPU right now">On GPU up to</th><th className="pr-2">Loaded</th><th className="pr-2">On</th><th /></tr></thead>
            <tbody>
              {reg.models.map((m) => (
                <tr key={m.key} className="border-t border-line align-top">
                  <td className="py-1.5 pr-2"><div className="font-medium text-ink">{m.id}</div><div className="text-[10.5px] text-faint">{m.provider}{m.family ? ` · ${m.family}` : ""}{m.moe ? ` · MoE ${m.experts?.[0] ?? "?"}/${m.experts?.[1] ?? "?"} experts` : ""}</div></td>
                  <td className="pr-2 text-mute">{m.params ?? "?"} {m.quant ?? ""}<div className="text-[10.5px] text-faint">{m.size_gb != null ? gb(m.size_gb) : ""}</div></td>
                  <td className="pr-2"><div className="flex flex-wrap gap-1">{CAPS.map((c) => {
                    const on = m.caps.includes(c), reported = m.caps_reported.includes(c);
                    return <button key={c} title={reported ? "reported by the provider" : on ? "set by you" : "click to mark the model as able to do this"}
                      onClick={() => run(m.key + c, () => core.patchModel(on ? { key: m.key, caps_remove: [c] } : { key: m.key, caps_add: [c] }), () => `${m.id}: ${c} ${on ? "removed" : "added"}`)}
                      className={`rounded border px-1.5 text-[10.5px] ${on ? (reported ? "border-ok/40 text-ok" : "border-gold/40 text-gold") : "border-line text-faint"}`}>{c}</button>;
                  })}</div></td>
                  <td className="pr-2 tabular-nums text-mute">{m.max_ctx ? m.max_ctx.toLocaleString() : "?"}</td>
                  <td className="pr-2 tabular-nums text-mute">{m.vram_need_gb ? ["8192", "32768", "131072"].map((k) => m.vram_need_gb?.[k] != null ? m.vram_need_gb[k].toFixed(1) : "-").join(" · ") : "-"}</td>
                  <td className="pr-2 tabular-nums text-mute">{m.gpu_ctx_max != null ? (m.gpu_ctx_max ? m.gpu_ctx_max.toLocaleString() : "does not fit") : "-"}</td>
                  <td className="pr-2">{m.loaded ? <Pill tone={m.loaded.gpu_share >= 100 ? "ok" : "warn"} title={`context ${m.loaded.context?.toLocaleString()}`}>{m.loaded.gpu_share >= 100 ? "GPU" : `${m.loaded.gpu_share}% GPU`} · {gb(m.loaded.vram_gb)}</Pill> : <span className="text-faint">no</span>}</td>
                  <td className="pr-2"><Toggle on={m.enabled} onChange={(v) => run(m.key, () => core.patchModel({ key: m.key, enabled: v }), () => `${m.id} ${v ? "enabled" : "disabled"} for automatic routing`)} label="Enabled" /></td>
                  <td className="whitespace-nowrap">{m.provider === "ollama" || reg.providers[m.provider]?.kind === "ollama" ? (m.loaded
                    ? <button className="btn !px-2 !py-0.5 text-[11px]" disabled={!!busy} onClick={() => run(m.key, () => core.unload(m.key), () => `${m.id} unloaded`)}><Power size={11} /> Unload</button>
                    : <button className="btn !px-2 !py-0.5 text-[11px]" disabled={!!busy} onClick={() => run(m.key, () => core.load(m.key, 8192), (r) => `${m.id} loaded in ${r.seconds}s · ${r.diagnose?.summary ?? ""}${r.note ? " · " + r.note : ""}`)}>{busy === m.key ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />} Load</button>) : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {Object.entries(reg.errors).map(([p, e]) => <div key={p} className="mt-2 text-[12px] text-warn">{p}: {e}</div>)}
        {msg && <div className={`mt-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
      </Card>

      <Card title="Agent roles: which model does what">
        <p className="mb-2 text-[12px] text-faint">Automatic uses the measured benchmark scores for each role once a model has been benchmarked, otherwise a stated rule. A model you pick is
          never swapped for another: if it cannot be used, the task stops and says why. The quality check always prefers a different model from the one that did the work.</p>
        <div className="overflow-x-auto"><table className="w-full text-[12px]">
          <thead className="text-left text-faint"><tr><th className="py-1 pr-2">Role</th><th className="pr-2">Needs</th><th className="pr-2">Model</th><th className="pr-2">Why</th><th>Choose</th></tr></thead>
          <tbody>{roles.map((r) => (
            <tr key={r.role} className="border-t border-line align-top">
              <td className="py-1.5 pr-2 text-ink">{r.name}<div className="text-[10.5px] text-faint">{r.ctx.toLocaleString()} tokens</div></td>
              <td className="pr-2 text-faint">{r.needs.join(", ") || "-"}</td>
              <td className="pr-2">{r.key ? <span className="text-ink">{r.key}</span> : <span className="text-bad">none</span>}{r.score != null && <div className="text-[10.5px] text-faint">score {r.score} ({r.evidence})</div>}</td>
              <td className="pr-2 text-mute">{r.error ? <span className="text-warn">{r.error}</span> : r.reason}</td>
              <td><select className="input !py-0.5 !text-[11.5px]" value={r.pinned ?? ""} onChange={(e) => run("role" + r.role, () => core.pin(r.role, e.target.value || null), (x) => x.error ? x.error : `${r.name}: ${x.key}`)}>
                <option value="">Automatic</option>{(r.role === "embedding" ? reg.models.filter((m) => m.embedding) : chat).map((m) => <option key={m.key} value={m.key}>{m.key}</option>)}</select></td>
            </tr>))}</tbody>
        </table></div>
      </Card>

      <Card title="Benchmark of the language models" right={<button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => run("bench", () => core.benchStart(chat.filter((m) => m.enabled).map((m) => m.key)), (r) => `Benchmark queued (task ${r.job_id}); it runs on the GPU queue, one model at a time, and shows in Tasks.`)}><Gauge size={13} /> Run benchmark</button>}>
        <p className="mb-2 text-[12px] text-faint">Real tasks checked by code: generated functions run against hidden unit tests, exact-answer reasoning problems, machine-checked
          instructions, tool calls, a fact hidden in 16k and 40k tokens, a picture drawn with known content, speed and JSON reliability. Scores are 0-100.</p>
        <div className="overflow-x-auto"><table className="w-full text-[12px]">
          <thead className="text-left text-faint"><tr><th className="py-1 pr-2">Model</th>{DIMS.map((d) => <th key={d} className="pr-2 capitalize">{d}</th>)}<th className="pr-2">tok/s</th><th className="pr-2">VRAM 8k</th><th>When</th></tr></thead>
          <tbody>{Object.values(bench?.latest ?? {}).map((b: any) => (
            <tr key={b.key} className="border-t border-line"><td className="py-1.5 pr-2 text-ink">{b.model}</td>{DIMS.map((d) => <td key={d} className="pr-2"><Score v={b.scores?.[d]} /></td>)}
              <td className="pr-2 tabular-nums text-mute">{b.speed?.tokens_per_s ?? "-"}</td><td className="pr-2 tabular-nums text-mute">{b.load?.vram_gb_at_8k != null ? `${b.load.vram_gb_at_8k} GB` : "-"}</td><td className="text-faint">{ago(b.finished)}</td></tr>))}</tbody>
        </table></div>
        {!Object.keys(bench?.latest ?? {}).length && <div className="text-[12px] text-faint">No benchmark yet.</div>}
        {lastRun && <div className="mt-2 text-[11.5px] text-faint">Latest run {lastRun.id}{lastRun.finished ? "" : " (running or stopped early)"} · details in E:\GodsEye\benchmarks\llm\{lastRun.id}\result.json</div>}
      </Card>

      <Card title="Inference providers">
        {prov?.providers.map((p) => (
          <Fact key={p.id} k={p.name} v={<span className="flex flex-wrap items-center gap-2"><Pill tone={p.health?.ok ? "ok" : "warn"}>{p.health?.ok ? "ready" : "not ready"}</Pill><span>{p.kind === "ollama" ? "Ollama" : "OpenAI-compatible"} · {p.url}</span>
            {!p.local && <Pill tone="gold">cloud</Pill>}<span className="text-faint">{p.health?.detail}</span>
            {(p.id.startsWith("custom_") || p.id === "openai" || p.id === "ollama") ? null : <button className="btn-ghost btn !p-1" title="Remove" onClick={() => run("rm" + p.id, () => core.removeProvider(p.id), () => `${p.name} removed`)}><Trash2 size={12} /></button>}</span>} />
        ))}
        <div className="mt-2 text-[12px] text-faint">Found on this PC: {prov?.detected.map((d) => `${d.name} ${d.running ? "running" : "not running"}`).join(" · ")}</div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input className="input !py-1 !text-[12px]" placeholder="Name (e.g. llama.cpp, RTX 3080 laptop)" value={add.name} onChange={(e) => setAdd({ ...add, name: e.target.value })} />
          <input className="input w-64 !py-1 !text-[12px]" placeholder="http://127.0.0.1:8080/v1 or http://192.168.1.20:11434" value={add.url} onChange={(e) => setAdd({ ...add, url: e.target.value })} />
          <select className="input !py-1 !text-[12px]" value={add.kind} onChange={(e) => setAdd({ ...add, kind: e.target.value as any })}><option value="openai">OpenAI-compatible (llama.cpp, LM Studio, vLLM)</option><option value="ollama">Ollama on another machine</option></select>
          <button className="btn !py-1 text-xs" disabled={!add.name || !add.url} onClick={() => run("add", () => core.addProvider(add.name, add.url, add.kind), () => `${add.name} added`).then(() => setAdd({ name: "", url: "", kind: "openai" }))}><Plus size={13} /> Add</button>
        </div>
        <p className="mt-2 text-[11.5px] text-faint">Cloud APIs with keys are added in AI Agent Manager (keys stay encrypted on this PC); local-only mode blocks them before anything is sent.</p>
      </Card>

      {reg.server && (
        <Card title="Ollama memory settings">
          <Fact k="Flash attention" v={reg.server.flash_attention ? "on" : "off"} />
          <Fact k="KV cache" v={reg.server.kv_cache_type} />
          <Fact k="Parallel requests" v={reg.server.num_parallel ?? "?"} />
          <Fact k="Models folder" v={reg.server.models_dir ?? "?"} />
          {reg.server.tips?.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-[12px] text-mute">{reg.server.tips.map((t: string) => <li key={t}>{t}</li>)}</ul>}
          <p className="mt-2 text-[11.5px] text-faint">These are Ollama's own server settings (environment variables); God's Eye does not change them on its own.</p>
        </Card>
      )}
    </>
  );
}
