import { useEffect, useState } from "react";
import { Brain, Cpu, FolderOpen, HardDrive, Loader2, Trash2 } from "lucide-react";
import { api, type Storage } from "../api";
import { useApp } from "../store";
import { More, SwitchRow } from "./ui";

const Card = ({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) => (
  <section className="card fadeup p-5"><div className="mb-2 flex items-center justify-between gap-3"><div className="text-[15px] font-medium">{title}</div>{right}</div>{children}</section>
);
const gb = (b: number) => (b / 2 ** 30 >= 10 ? (b / 2 ** 30).toFixed(0) : (b / 2 ** 30).toFixed(1)) + " GB";
const mb = (b: number) => (b >= 2 ** 30 ? gb(b) : (b / 2 ** 20).toFixed(0) + " MB");

/* ------------------------------------------------------------------ storage */
export function StorageCard() {
  const [s, setS] = useState<Storage | null>(null);
  const [root, setRoot] = useState("");
  const [limit, setLimit] = useState("");
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState("");
  const load = () => api.storage().then((x) => { setS(x); setRoot((r) => r || x.root); setLimit((l) => (l === "" ? String(x.limit_gb || "") : l)); }).catch(() => {});
  useEffect(() => {
    load();
    const f = () => load();
    window.addEventListener("ge-storage", f);
    const t = setInterval(load, 15000);
    return () => { window.removeEventListener("ge-storage", f); clearInterval(t); };
  }, []);
  if (!s) return <Card title="Storage"><div className="text-xs text-faint">Loading…</div></Card>;

  const labels: Record<string, string> = { images: "Images", videos: "Videos", models3d: "3D models", uploads: "Uploads", database: "Chats & memory", cache: "Cache", exports: "Exports" };
  const total = Math.max(s.total, 1);
  const limitB = s.limit_bytes || 0;
  const pct = limitB ? Math.min(100, (s.total / limitB) * 100) : null;
  const saveLimit = async () => {
    setBusy("limit");
    try { await api.setStorage({ limit_gb: Number(limit) || 0 }); setNote({ ok: true, text: Number(limit) > 0 ? `Limit saved: ${limit} GB. New images, videos and 3D models are blocked once it is reached.` : "No limit." }); await load(); }
    catch (e: any) { setNote({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  const browse = async () => { setBusy("pick"); try { const r = await api.pickFolder(); if (r.path) setRoot(r.path); } catch (e: any) { setNote({ ok: false, text: e.message }); } finally { setBusy(""); } };
  const move = async () => {
    if (!confirm(`Move ALL God's Eye data (chats, images, videos, 3D models, uploads) from\n${s.root}\nto\n${root}\n\nThe target folder must be empty. God's Eye restarts itself afterwards (about 10 seconds).`)) return;
    setBusy("move");
    try {
      await api.setStorage({ data_root: root });
      setNote({ ok: true, text: "Moved. God's Eye is restarting… this page reloads in a few seconds." });
      setTimeout(() => location.reload(), 9000);
    } catch (e: any) { setNote({ ok: false, text: e.message }); setBusy(""); }
  };
  return (
    <Card title="Storage" right={<HardDrive size={16} className="text-faint" />}>
      <div className="label mb-1.5">Everything is saved in this folder</div>
      <div className="flex flex-wrap gap-2">
        <input className="field min-w-[12rem] flex-1 font-mono text-xs" value={root} onChange={(e) => setRoot(e.target.value)} />
        <button className="btn shrink-0" disabled={!!busy} onClick={browse}>{busy === "pick" ? <Loader2 size={13} className="animate-spin" /> : <FolderOpen size={14} />} Browse…</button>
        <button className="btn btn-gold shrink-0" disabled={!!busy || root.trim() === s.root} onClick={move}>{busy === "move" ? <Loader2 size={13} className="animate-spin" /> : null} Move here</button>
      </div>

      <div className="mt-5 flex items-baseline justify-between text-[13px]">
        <span className="text-ink">{gb(s.total)} used{s.limit_gb ? ` of ${s.limit_gb} GB` : ""}</span>
        <span className={s.over ? "text-bad" : "text-faint"}>{gb(s.disk.free)} free on the drive</span>
      </div>
      <div className="mt-1.5 flex h-2 overflow-hidden rounded-full bg-raised">
        {Object.entries(s.parts).filter(([, v]) => v > 0).map(([k, v], i) => (
          <div key={k} title={`${labels[k]}: ${mb(v)}`} style={{ width: `${(v / (limitB || total)) * 100}%`, opacity: 1 - i * 0.11 }} className={`transition-all duration-500 ${s.over ? "bg-bad" : "bg-gold"}`} />
        ))}
      </div>
      {pct !== null && <div className="mt-1 text-[10px] text-faint">{pct.toFixed(0)}% of your limit</div>}
      <div className="mt-3 grid gap-x-8 gap-y-1 text-[13px] sm:grid-cols-2">
        {Object.entries(s.parts).map(([k, v]) => <div key={k} className="flex justify-between"><span className="text-faint">{labels[k]}</span><span>{mb(v)}</span></div>)}
      </div>

      <div className="mt-5 flex flex-wrap items-end gap-3">
        <div><div className="label mb-1.5">Limit in GB (0 = none)</div><input className="field !w-32" type="number" min={0} value={limit} onChange={(e) => setLimit(e.target.value)} /></div>
        <button className="btn" disabled={!!busy} onClick={saveLimit}>Save limit</button>
        <button className="btn" disabled={!!busy} title="Removes temporary files older than 24 hours (including inputs God's Eye copied into Davency)"
          onClick={async () => { setBusy("cache"); try { const r = await api.cleanCache(); setNote({ ok: true, text: `Cache cleaned: ${r.files} files, ${mb(r.freed)} freed.` }); load(); } finally { setBusy(""); } }}>
          {busy === "cache" ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />} Clean cache
        </button>
      </div>
      {s.over && <div className="mt-3 rounded-lg border border-bad/40 bg-bad/10 p-2.5 text-[12px] text-bad">Over the limit: new images, videos and 3D models are paused. Delete some items or raise the limit.</div>}
      {note && <div className={`mt-3 text-xs ${note.ok ? "text-ok" : "text-bad"}`}>{note.text}</div>}
    </Card>
  );
}

/* ------------------------------------------------------------------ hardware mode: GPU only / combined */
export function PerformanceCard() {
  const { settings, saveSettings } = useApp();
  const [sys, setSys] = useState<{ cpu_threads: number; ram_total: number; ram_free: number } | null>(null);
  useEffect(() => { api.system().then(setSys).catch(() => {}); const t = setInterval(() => api.system().then(setSys).catch(() => {}), 5000); return () => clearInterval(t); }, []);
  const combined = !!settings.combined;
  const share = (settings.gpu_share ?? 100) < 100 ? settings.gpu_share : 75;
  return (
    <Card title="Hardware" right={<Cpu size={16} className="text-faint" />}>
      <SwitchRow title="GPU" hint="Runs the models. Always on." on onChange={() => {}} disabled />
      <SwitchRow title="CPU, RAM and SSD" hint={combined ? "Combined mode: more headroom, slower chat." : "Off: GPU only, the fastest chat."} on={combined} onChange={(v) => saveSettings({ combined: v })} />
      {sys && <div className="mt-1 text-[12px] text-faint">This PC: {sys.cpu_threads} CPU threads · {gb(sys.ram_total)} RAM ({gb(sys.ram_free)} free)</div>}
      {combined && (
        <div className="slidedown mt-4 grid gap-4 sm:grid-cols-3">
          <div><div className="label mb-1.5">Kept on GPU</div>
            <select className="field" value={share} onChange={(e) => saveSettings({ gpu_share: +e.target.value })}>
              <option value={75}>75%</option><option value={50}>50%</option><option value={25}>25%</option></select></div>
          <div><div className="label mb-1.5">CPU threads</div>
            <select className="field" value={settings.cpu_threads ?? 0} onChange={(e) => saveSettings({ cpu_threads: +e.target.value })}>
              <option value={0}>Automatic</option>{[8, 16, 24, sys?.cpu_threads ?? 32].filter((v, i, a) => a.indexOf(v) === i).map((n) => <option key={n} value={n}>{n}</option>)}</select></div>
          <div><div className="label mb-1.5">Batch size</div>
            <select className="field" value={settings.num_batch ?? 0} onChange={(e) => saveSettings({ num_batch: +e.target.value })}>
              <option value={0}>Automatic</option>{[512, 1024, 2048].map((n) => <option key={n} value={n}>{n}</option>)}</select></div>
        </div>
      )}
      <More label="What does Combined mode do?">
        <p>Part of Demon runs from system RAM on CPU threads. The model stays loaded for 30 minutes, so the SSD is read only once. That frees graphics memory for images, video and 3D, and allows bigger models.</p>
        <p>CPU memory is much slower than GPU memory, so chat is slower. Measured here with the 9B model: GPU only about 75 tokens/s, 75% on GPU about 19, 50% about 12. Applies from your next message.</p>
      </More>
    </Card>
  );
}

/* ------------------------------------------------------------------ learning */
export function LearningCard() {
  const [d, setD] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const load = () => api.learning().then(setD).catch(() => {});
  useEffect(() => { load(); const t = setInterval(load, 10000); return () => clearInterval(t); }, []);
  const act = d?.activity ?? {};
  return (
    <Card title="What Demon has learned" right={<Brain size={16} className="text-faint" />}>
      {d && (
        <div className="grid gap-x-8 gap-y-1 text-[13px] sm:grid-cols-2">
          <div className="flex justify-between"><span className="text-faint">Facts remembered</span><span>{d.memories}</span></div>
          <div className="flex justify-between"><span className="text-faint">Learned automatically</span><span>{d.auto_memories}</span></div>
          <div className="flex justify-between"><span className="text-faint">Answers you liked</span><span>{d.liked}</span></div>
          <div className="flex justify-between"><span className="text-faint">Requests logged</span><span>{(act.chat ?? 0) + (act.image ?? 0) + (act.video ?? 0) + (act.model3d ?? 0)}</span></div>
        </div>
      )}
      {d?.recent?.length > 0 && (
        <ul className="mt-3 space-y-1">{d.recent.slice(0, 4).map((r: any) => <li key={r.id} className="rounded-lg bg-surface px-3 py-1.5 text-[12px] text-mute">{r.text}</li>)}</ul>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className="btn text-xs" onClick={async () => { const r = await api.exportLearning(); setMsg(`${r.rows} liked answers saved to ${r.path}`); }}>Export liked answers</button>
        {msg && <span className="text-[12px] text-ok">{msg}</span>}
      </div>
      <More label="How does it learn?">
        <p>After each chat Demon writes down lasting facts about you and your projects, recalls the relevant ones next time, and uses answers you rated with a thumbs-up as style examples. The model itself is not retrained; this is a local memory you can read and delete.</p>
      </More>
    </Card>
  );
}
