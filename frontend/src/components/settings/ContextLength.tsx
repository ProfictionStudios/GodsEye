import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { useApp } from "../../store";
import { SwitchRow } from "../ui";
import { Card, Pill } from "./parts";

// Memory length (context window) of local Demon, with where it would live: GPU only, or GPU + system RAM. Numbers come from
// /api/aim/context-plan, which measures free VRAM and RAM now and uses each model's exact KV-cache size per token.
const fmt = (n: number) => (n >= 1000 ? (n === 200000 ? "200,000 (2 lakh)" : n.toLocaleString()) : String(n));

export default function ContextLength({ compact = false }: { compact?: boolean }) {
  const { settings, saveSettings } = useApp();
  const [plan, setPlan] = useState<any>(null);
  const [err, setErr] = useState("");
  const load = () => fetch(`/api/aim/context-plan${settings.preferred_model ? `?model=${encodeURIComponent(settings.preferred_model)}` : ""}`)
    .then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText); setPlan(j); setErr(""); }).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [settings.num_ctx, settings.ram_context, settings.combined, settings.preferred_model]);
  const cur = plan?.options.find((o: any) => o.tokens === Number(settings.num_ctx));
  const select = (
    <select className="field !w-56" value={settings.num_ctx} onChange={(e) => saveSettings({ num_ctx: +e.target.value })}>
      {(plan?.options ?? [4096, 8192, 16384, 32768].map((t: number) => ({ tokens: t, possible: true }))).map((o: any) => (
        <option key={o.tokens} value={o.tokens} disabled={o.possible === false && o.why}>{fmt(o.tokens)} tokens{o.ram_gb > 0 ? ` · ${o.ram_gb} GB in RAM` : ""}{o.why ? " · too long for this model" : ""}</option>))}
      {plan && !plan.options.some((o: any) => o.tokens === Number(settings.num_ctx)) && <option value={settings.num_ctx}>{Number(settings.num_ctx).toLocaleString()} tokens</option>}
    </select>);
  const status = plan && (
    <div className="mt-1 text-[12px] text-faint">
      {plan.model}: {Number(settings.num_ctx).toLocaleString()} tokens{cur?.need_gb ? ` need about ${cur.need_gb} GB` : ""}
      {cur && (cur.fits_gpu ? " · all on the GPU" : ` · ${cur.gpu_gb} GB on the GPU + ${cur.ram_gb} GB in system RAM`)}
      {plan.would_use !== Number(settings.num_ctx) && <span className="text-warn"> · used now: {plan.would_use.toLocaleString()} tokens</span>}
      {plan.note && <span className={plan.would_use < Number(settings.num_ctx) ? "text-warn" : ""}> · {plan.note}</span>}
    </div>);
  const ramSwitch = (
    <SwitchRow title="Use RAM when the GPU is full" hint={`Keep the full memory length even when it does not fit in the GPU's ${plan?.gpu_budget_gb ?? "?"} GB: Demon AI holds the rest in system RAM (${plan?.ram_free_gb ?? "?"} GB free, ${plan?.ram_reserve_gb ?? 6} GB always kept for the system). Replies get slower the more sits in RAM.`}
      on={!!settings.ram_context} onChange={(v) => saveSettings({ ram_context: v })} />);
  if (compact) return (<><div className="row"><div className="min-w-0"><div className="text-[13.5px] text-ink">Memory length</div><div className="text-[12px] text-faint">Default for helper tasks and loading a model. In chats and the Code tab the Thinking slider sets the length instead: King uses the model's best context on this GPU (your RTX 3090 guide, or the model's own setting in Settings › Models), lower levels a part of it.</div></div>{select}</div>{status}{ramSwitch}</>);
  return (
    <Card title="Memory length (context window)" right={plan && <Pill>{plan.model}</Pill>}>
      <p className="mb-3 text-[12px] leading-relaxed text-faint">How much of a conversation Demon keeps in mind at once. This is the default for helper tasks and loading a model. In chats and the Code tab the Thinking slider sets the length instead: King uses the model's best context on this GPU (your RTX 3090 guide, or the model's own setting in Settings › Models), lower levels a part of it. The installed models go up to {plan?.max_ctx ? Number(plan.max_ctx).toLocaleString() : "262,144"} tokens.
        On the GPU alone this model fits up to {plan ? plan.gpu_only_max.toLocaleString() : "…"} tokens; with system RAM up to {plan ? plan.with_ram_max.toLocaleString() : "…"}.
        The cache per token is {plan?.kv_per_token ? `${Math.round(plan.kv_per_token / 1024)} KB (${plan.kv_type})` : "…"}, measured from the model itself. A long window costs memory as soon as the model loads, and a reply has to read the whole conversation, so very long chats answer more slowly.</p>
      <div className="row"><div className="text-[13.5px] text-ink">Memory length</div>{select}</div>
      {status}
      {ramSwitch}
      {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
      {!plan && !err && <Loader2 size={14} className="animate-spin text-faint" />}
      {plan && (
        <table className="mt-3 w-full text-[12px]"><thead><tr className="text-left text-faint"><th className="py-1 font-normal">Tokens</th><th className="font-normal">Needs</th><th className="font-normal">GPU</th><th className="font-normal">System RAM</th><th className="font-normal" /></tr></thead>
          <tbody>{plan.options.map((o: any) => (
            <tr key={o.tokens} className={`border-t border-line ${o.tokens === Number(settings.num_ctx) ? "text-ink" : "text-mute"}`}>
              <td className="py-1.5">{fmt(o.tokens)}</td><td>{o.need_gb != null ? `${o.need_gb} GB` : "–"}</td><td>{o.gpu_gb != null ? `${o.gpu_gb} GB` : "–"}</td>
              <td>{o.ram_gb ? `${o.ram_gb} GB` : o.why ? "–" : "0"}</td>
              <td className="text-right">{o.why ? <span className="text-faint">{o.why}</span> : o.fits_gpu ? <Pill tone="ok">GPU only</Pill> : o.fits_ram ? <Pill tone={settings.ram_context || settings.combined ? "warn" : "mute"}>{settings.ram_context || settings.combined ? "GPU + RAM" : "needs the RAM switch"}</Pill> : <Pill tone="bad">not enough RAM</Pill>}</td>
            </tr>))}</tbody></table>)}
    </Card>
  );
}
