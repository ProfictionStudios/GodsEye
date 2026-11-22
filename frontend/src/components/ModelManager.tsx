import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Cpu, Eye, Loader2, Power, PowerOff, RefreshCw, Trash2, Wrench, Brain } from "lucide-react";
import { api, type CatalogModel, type RoutingTable } from "../api";
import { useApp } from "../store";
import { ALIASES, modelLabel } from "../models";

/** Settings > Models: which Demon model does each job, what is installed, how much of the GPU it needs, and Ollama's own settings. */

const CAP = { vision: { icon: Eye, label: "vision" }, tools: { icon: Wrench, label: "tools" }, thinking: { icon: Brain, label: "thinking" } } as Record<string, { icon: any; label: string }>;
const k = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)}k` : String(n));
const CTX_CHOICES = [8192, 16384, 32768, 49152, 65536, 98304, 131072];

const Card = ({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) => (
  <section className="card fadeup p-5"><div className="mb-3 flex items-center justify-between gap-3"><div className="text-[15px] font-medium">{title}</div>{right}</div>{children}</section>
);

function Caps({ m }: { m: CatalogModel }) {
  return (
    <span className="flex flex-wrap gap-1">
      {["vision", "tools", "thinking"].filter((c) => m.caps.includes(c)).map((c) => {
        const C = CAP[c];
        return <span key={c} className="inline-flex items-center gap-1 rounded border border-line px-1.5 py-px text-[10.5px] text-mute"><C.icon size={10} />{C.label}</span>;
      })}
      {m.moe && <span className="rounded border border-line px-1.5 py-px text-[10.5px] text-faint" title="Mixture of experts: many parameters, few active per token">MoE</span>}
    </span>
  );
}

export function ModelManager() {
  const { saveSettings, settings, setModel, refreshStatus } = useApp();
  const [t, setT] = useState<RoutingTable | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try { setT(await api.modelsRouting()); setErr(""); } catch (e: any) { setErr(e.message); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const setRoute = async (task: string, model: string) => {
    if (task === "chat") { await saveSettings({ preferred_model: model }); if (model) setModel(model); }
    else await saveSettings({ routing: { ...(settings.routing ?? {}), [task]: model } });
    await load();
  };
  const setCtx = async (model: string, v: number) => {
    const cur = { ...(settings.model_ctx ?? {}) };
    if (v) cur[model] = v; else delete cur[model];
    await saveSettings({ model_ctx: cur });
    await load();
  };
  const loadModel = async (m: CatalogModel) => {
    setBusy(m.name); setNote((n) => ({ ...n, [m.name]: "" }));
    try {
      const r = await api.ollamaLoad(m.name, m.ctx_setting || undefined);
      setNote((n) => ({ ...n, [m.name]: `${r.on_gpu ? "Fully on the GPU" : `${r.cpu_gb} GB on the CPU (slower)`} · ${k(r.context)} context · loaded in ${r.seconds}s${r.note ? ` · ${r.note}` : ""}` }));
    } catch (e: any) { setNote((n) => ({ ...n, [m.name]: e.message })); }
    finally { setBusy(null); load(); refreshStatus(); }
  };
  const unloadModel = async (m: CatalogModel) => {
    setBusy(m.name);
    try { await api.ollamaUnload(m.name); setNote((n) => ({ ...n, [m.name]: "Unloaded" })); } finally { setBusy(null); load(); refreshStatus(); }
  };
  const remove = async (m: CatalogModel) => {
    const typed = prompt(`Delete ${modelLabel(m.name)} (${m.size_gb} GB) from Demon AI?\n\nIt is removed from disk and must be downloaded again to use it. Type the exact model name to confirm:\n${m.name}`);
    if (typed === null) return;
    if (typed.trim() !== m.name) { alert("Name did not match, nothing deleted."); return; }
    try { await api.deleteOllamaModel(m.name); await refreshStatus(); window.dispatchEvent(new Event("ge-storage")); load(); } catch (e: any) { alert("Could not delete: " + e.message); }
  };

  if (err) return <Card title="Demon models"><div className="flex gap-2 text-[13px] text-bad"><AlertTriangle size={15} className="mt-0.5 shrink-0" />{err}</div></Card>;
  if (!t) return <Card title="Demon models"><div className="flex items-center gap-2 text-[13px] text-faint"><Loader2 size={14} className="animate-spin" /> Reading the installed models…</div></Card>;
  const byName = Object.fromEntries(t.models.map((m) => [m.name, m]));
  const s = t.server;

  return (
    <>
      <Card title="Which model does each job" right={<button className="btn-ghost btn !p-1.5" title="Refresh" onClick={load}><RefreshCw size={14} /></button>}>
        <p className="mb-2 text-[12px] text-faint">Automatic picks the best installed model that can do the job and fits on the GPU. A model you pick is always used; if it is removed or cannot do the job, the task stops with a message instead of quietly using another model.</p>
        {t.routing.map((r) => (
          <div key={r.task} className="row !items-start">
            <div className="min-w-0">
              <div className="text-[13.5px] text-ink">{r.name}{r.needs.length > 0 && <span className="ml-2 text-[11px] text-faint">needs {r.needs.map((n) => CAP[n]?.label ?? n).join(", ")}</span>}</div>
              <div className="text-[12px] text-faint">{r.desc}</div>
              {r.error ? <div className="mt-1 flex gap-1.5 text-[12px] text-bad"><AlertTriangle size={13} className="mt-0.5 shrink-0" />{r.error}</div>
                : <div className="mt-1 text-[12px] text-mute">{r.model ? <>Now: <span className="text-ink">{modelLabel(r.model)}</span> <span className="text-faint">({r.model})</span> · </> : null}{r.why}</div>}
            </div>
            <select className="field !w-56 shrink-0" value={r.pinned} onChange={(e) => setRoute(r.task, e.target.value)}>
              <option value="">Automatic</option>
              {r.pinned && !byName[r.pinned] && <option value={r.pinned}>{r.pinned} (not installed)</option>}
              {t.models.map((m) => <option key={m.name} value={m.name} disabled={!r.eligible.includes(m.name)}>{modelLabel(m.name)}{r.eligible.includes(m.name) ? "" : " (cannot do this)"}</option>)}
            </select>
          </div>
        ))}
      </Card>

      <Card title="Demon models on this PC" right={t.gpu.available ? <span className="text-[12px] text-faint">GPU room for one model: <span className="text-ink">{t.gpu.budget_gb} GB</span> of {t.gpu.total_gb} GB</span> : null}>
        <div className="space-y-2.5">
          {t.models.map((m) => {
            const fitsAll = m.fit_ctx > 0;
            const ctxNow = m.ctx_setting || Number(settings.num_ctx) || 16384;
            return (
              <div key={m.name} className="rounded-lg bg-surface p-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2"><span className="text-[13.5px] font-medium">{modelLabel(m.name)}</span><span className="font-mono text-[11px] text-faint">{m.name}</span>
                      {(settings.preferred_model || "") === m.name && <span className="rounded bg-gold/15 px-1.5 text-[10.5px] text-gold">chat default</span>}</div>
                    <div className="mt-0.5 text-[12px] text-mute">{[m.params, m.quant, `${m.size_gb} GB`, m.max_ctx ? `up to ${k(m.max_ctx)} context` : null].filter(Boolean).join(" · ")}</div>
                    <div className="mt-1.5"><Caps m={m} /></div>
                    {ALIASES[m.name]?.blurb && <div className="mt-1.5 max-w-md text-[11.5px] text-faint">{ALIASES[m.name].blurb}</div>}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {m.loaded ? <button className="btn !py-1 text-xs" disabled={busy !== null} onClick={() => unloadModel(m)}>{busy === m.name ? <Loader2 size={13} className="animate-spin" /> : <PowerOff size={13} />} Unload</button>
                      : <button className="btn !py-1 text-xs" disabled={busy !== null} onClick={() => loadModel(m)} title="Loads it now (other Demon models are unloaded first)">{busy === m.name ? <Loader2 size={13} className="animate-spin" /> : <Power size={13} />} Load</button>}
                    <button className="btn !p-1.5 hover:!border-bad hover:!text-bad" title="Delete this model from disk" onClick={() => remove(m)}><Trash2 size={13} /></button>
                  </div>
                </div>
                <div className="mt-2.5 grid gap-2 border-t border-line pt-2.5 text-[12px] sm:grid-cols-2">
                  <div className="flex items-center gap-2 text-mute"><Cpu size={12} className="text-faint" />
                    {m.loaded ? <span className="text-ok">Loaded{m.loaded.context ? ` · ${k(m.loaded.context)} context` : ""}{m.loaded.vram_gb < m.loaded.size_gb - 0.05 ? " · partly on the CPU" : " · on the GPU"}</span>
                      : fitsAll ? <span>Fits on the GPU with up to <span className="text-ink">{k(m.fit_ctx)}</span> context</span>
                      : <span className="text-warn">Too big to run fully on the GPU; part runs on the CPU (slower)</span>}
                  </div>
                  <label className="flex items-center justify-end gap-2 text-mute">Context
                    <select className="field !w-auto !py-1 text-[12px]" value={m.ctx_setting} onChange={(e) => setCtx(m.name, Number(e.target.value))}>
                      <option value={0}>Automatic ({k(Math.min(Number(settings.num_ctx) || 16384, m.fit_ctx || Infinity))})</option>
                      {CTX_CHOICES.filter((c) => !m.max_ctx || c <= m.max_ctx).map((c) => <option key={c} value={c}>{k(c)}{fitsAll && c > m.fit_ctx ? " (capped to fit)" : ""}</option>)}
                    </select>
                  </label>
                </div>
                {m.kv_per_token ? <div className="mt-1 text-[11px] text-faint">KV cache: {(m.kv_per_token / 1024).toFixed(0)} KiB per token ({m.kv_type}) · {k(ctxNow)} context ≈ {((m.kv_per_token * ctxNow) / 2 ** 30).toFixed(1)} GB</div> : null}
                {note[m.name] && <div className="mt-1.5 text-[12px] text-mute">{note[m.name]}</div>}
              </div>
            );
          })}
        </div>
        <p className="mt-3 text-[11.5px] text-faint">When a model loads, every other Demon model is unloaded first, so two large models never share the 24 GB. Context is capped to what stays on the GPU unless Combined mode is on.</p>
      </Card>

      <Card title="Demon AI server settings">
        <div className="grid gap-x-6 gap-y-1.5 text-[12.5px] sm:grid-cols-2">
          {([["Flash attention", s.flash_attention === "true" || s.flash_attention === "1" ? "on" : s.flash_attention === "false" || !s.flash_attention ? "off (server default; the engine may still enable it per model)" : s.flash_attention],
             ["KV cache type", s.kv_cache_type || "f16"], ["Default context", s.context_length ? `${k(Number(s.context_length))} tokens` : "—"],
             ["Parallel requests", s.num_parallel ?? "—"], ["Max loaded models", s.max_loaded_models === "0" ? "automatic" : s.max_loaded_models ?? "—"],
             ["Keep loaded for", s.keep_alive ?? "—"], ["Models folder", (s.models_dir ?? "—").replace(/\\\\/g, "\\")]] as [string, string][]).map(([a, b]) => (
            <div key={a} className="flex justify-between gap-3 border-b border-line/60 py-1"><span className="text-faint">{a}</span><span className="text-right text-ink">{b}</span></div>
          ))}
        </div>
        <p className="mt-3 text-[11.5px] leading-relaxed text-faint">Read from the running server's log; these are set when Ollama starts. Flash attention with an 8-bit KV cache (OLLAMA_FLASH_ATTENTION=1, OLLAMA_KV_CACHE_TYPE=q8_0) halves the KV cache, e.g. 32k context on a 27B model from 2.0 GB to about 1.1 GB, so longer contexts fit on the GPU. God's Eye does not change Windows environment variables or restart Ollama; set them yourself and restart Ollama if you want this.</p>
      </Card>
    </>
  );
}
