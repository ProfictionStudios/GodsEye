import { useEffect, useState } from "react";
import { ArrowLeft, Brain, FileText, FolderOpen, MessageSquare, MessageSquarePlus, Settings as Cog, Trash2, X } from "lucide-react";
import { api, type Conversation, type Folder, type Memory } from "../api";
import { useApp } from "../store";
import { Toggle } from "./ui";

type Full = Folder & { chats: Conversation[]; memories: Memory[] };

const ago = (t: number) => {
  const s = Date.now() / 1000 - (t > 1e12 ? t / 1000 : t);
  return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} days ago`;
};

// A project folder. Opening it shows its chats; the gear button shows its settings (instructions, memory, delete).
export default function FolderPage() {
  const { folderId, folders, refreshFolders, refreshConversations, newChat, setActiveId, setPage } = useApp();
  const [f, setF] = useState<Full | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [name, setName] = useState("");
  const [instr, setInstr] = useState("");
  const [mem, setMem] = useState("");
  const [saved, setSaved] = useState(false);
  const [md, setMd] = useState<{ path: string; text: string } | null>(null);
  const [mdSaved, setMdSaved] = useState(false);

  const load = async () => {
    if (!folderId) return;
    try {
      const x = await api.folder(folderId); setF(x); setName(x.name); setInstr(x.instructions ?? "");
      if (x.project_memory) setMd(await api.folderMd(folderId).catch(() => null)); else setMd(null);
    } catch { setF(null); }
  };
  useEffect(() => { setF(null); setShowSettings(false); load(); /* eslint-disable-next-line */ }, [folderId]);
  useEffect(() => { if (folderId && f && !folders.find((x) => x.id === folderId)) setF(null); }, [folders, folderId, f]);

  if (!folderId || !f) return <div className="flex flex-1 items-center justify-center text-sm text-faint">Folder not found.</div>;
  const save = async () => { await api.updateFolder(f.id, { name, instructions: instr }); await refreshFolders(); setSaved(true); setTimeout(() => setSaved(false), 1400); load(); };
  const addFact = async () => { if (mem.trim()) { await api.addMemory(mem, f.id); setMem(""); load(); refreshFolders(); } };
  const openChat = (id: string) => { setActiveId(id); setPage("chat"); };

  return (
    <div className="page-in flex h-full min-w-0 flex-1 flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-line px-5 text-[13px]">
        <span className="flex min-w-0 items-center gap-2">
          {showSettings && <button className="btn-ghost btn !p-1" title="Back to chats" onClick={() => setShowSettings(false)}><ArrowLeft size={15} /></button>}
          <FolderOpen size={16} className="shrink-0 text-gold" /><span className="truncate font-medium">{f.name}</span>
          {showSettings && <span className="text-faint">· settings</span>}
        </span>
        <span className="flex shrink-0 items-center gap-2">
          <button className="btn btn-gold !py-1 text-xs" onClick={() => newChat(f.id)}><MessageSquarePlus size={14} /> New chat</button>
          <button className={`btn !p-1.5 ${showSettings ? "!border-gold !text-gold" : ""}`} title="Folder settings" onClick={() => setShowSettings(!showSettings)}><Cog size={15} /></button>
        </span>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        {!showSettings ? (
          <div className="mx-auto max-w-3xl">
            {f.instructions?.trim() && (
              <div className="mb-5 rounded-lg border border-line bg-surface px-4 py-3 text-[13px] text-mute">
                <span className="text-faint">Demon remembers for this folder: </span>
                <span className="line-clamp-2">{f.instructions}</span>
              </div>
            )}
            <div className="mb-2 text-[13px] font-medium">Chats <span className="text-faint">({f.chats.length})</span></div>
            {f.chats.length === 0 ? (
              <div className="card flex flex-col items-center gap-3 p-10 text-center">
                <MessageSquare size={22} className="text-faint" />
                <div className="text-sm text-mute">No chats in this folder yet.</div>
                <button className="btn btn-gold" onClick={() => newChat(f.id)}><MessageSquarePlus size={14} /> Start a chat</button>
              </div>
            ) : (
              <ul className="card divide-y divide-line overflow-hidden">
                {f.chats.map((c) => (
                  <li key={c.id} className="group flex items-center gap-3 px-4 py-3 hover:bg-surface">
                    <button className="flex min-w-0 flex-1 items-center gap-3 text-left" onClick={() => openChat(c.id)}>
                      <MessageSquare size={15} className="shrink-0 text-gold" />
                      <span className="min-w-0 flex-1 truncate text-[14px]">{c.title}</span>
                      <span className="shrink-0 text-[12px] text-faint">{ago(c.updated)}</span>
                    </button>
                    <button className="hidden text-[12px] text-faint hover:text-ink group-hover:block" title="Take this chat out of the folder"
                      onClick={async () => { await api.moveChat(c.id, ""); load(); refreshFolders(); refreshConversations(); }}>Move out</button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <div className="mx-auto max-w-3xl space-y-5">
            <section className="card p-5">
              <div className="mb-3 flex items-center justify-between"><div className="font-medium">Name and instructions</div>{saved && <span className="text-xs text-ok">Saved</span>}</div>
              <div className="label mb-1.5">Name</div>
              <input className="field" value={name} onChange={(e) => setName(e.target.value)} />
              <div className="label mb-1.5 mt-4">Instructions for Demon in this folder</div>
              <textarea className="field min-h-28" placeholder="e.g. This is my retro boxing game. Use C# for Unity 6. Keep answers short." value={instr} onChange={(e) => setInstr(e.target.value)} />
              <button className="btn mt-2" onClick={save}>Save</button>
            </section>

            <section className="card p-5">
              <div className="mb-1 flex items-center gap-2 font-medium"><Brain size={15} className="text-gold" /> Things to remember</div>
              <p className="mb-3 text-xs text-mute">Used only in this folder's chats. Demon also adds things it learns here.</p>
              <div className="flex gap-2">
                <input className="field" placeholder="Add something to remember…" value={mem} onChange={(e) => setMem(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addFact(); }} />
                <button className="btn" onClick={addFact}>Add</button>
              </div>
              <ul className="mt-3 space-y-1">
                {f.memories.length === 0 && <li className="text-xs text-faint">Nothing yet.</li>}
                {f.memories.map((m) => (
                  <li key={m.id} className="flex items-center justify-between gap-3 rounded bg-surface px-3 py-2 text-[13px]"><span>{m.text}{m.source === "auto" && <span className="text-faint"> · learned</span>}</span>
                    <button className="text-faint hover:text-bad" title="Forget this" onClick={async () => { await api.delMemory(m.id); load(); refreshFolders(); }}><X size={13} /></button></li>
                ))}
              </ul>
            </section>

            <section className="card p-5">
              <div className="mb-1 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 font-medium"><FileText size={15} className="text-gold" /> Save memory as a file</div>
                <Toggle on={!!f.project_memory} label="Memory file" onChange={async (v) => { await api.updateFolder(f.id, { project_memory: v }); await refreshFolders(); load(); }} />
              </div>
              {f.project_memory && md ? (
                <>
                  <p className="mb-2 text-xs text-mute">Kept in a MEMORY.md file you can also edit in any editor.</p>
                  <div className="mb-2 flex flex-wrap items-center gap-2"><span className="break-all font-mono text-[11px] text-faint">{md.path}</span>
                    <button className="btn !py-0.5 text-[11px]" onClick={() => api.revealFolderMd(f.id)}>Show in Explorer</button></div>
                  <textarea className="field min-h-40 font-mono text-xs" value={md.text} onChange={(e) => setMd({ ...md, text: e.target.value })} />
                  <div className="mt-2 flex items-center gap-3"><button className="btn" onClick={async () => { await api.saveFolderMd(f.id, md.text); setMdSaved(true); setTimeout(() => setMdSaved(false), 1400); load(); refreshFolders(); }}>Save file</button>{mdSaved && <span className="text-xs text-ok">Saved</span>}</div>
                </>
              ) : <p className="text-xs text-mute">Off: memory is kept only inside God's Eye.</p>}
            </section>

            <section className="card border-bad/40 p-5">
              <div className="mb-2 font-medium text-bad">Delete folder</div>
              <p className="mb-3 text-xs text-mute">Its chats are kept and moved out, unless you delete them too.</p>
              <div className="flex flex-wrap gap-2">
                <button className="btn text-xs hover:!border-bad hover:!text-bad" onClick={async () => {
                  if (!confirm(`Delete folder "${f.name}" and its memory? Its ${f.chats.length} chats are kept.`)) return;
                  await api.deleteFolder(f.id, false); await refreshFolders(); await refreshConversations(); setPage("chat");
                }}><Trash2 size={13} /> Delete folder, keep chats</button>
                {f.chats.length > 0 && <button className="btn text-xs hover:!border-bad hover:!text-bad" onClick={async () => {
                  if (!confirm(`Delete folder "${f.name}", its memory AND its ${f.chats.length} chats? This cannot be undone.`)) return;
                  await api.deleteFolder(f.id, true); await refreshFolders(); await refreshConversations(); setPage("chat");
                }}><Trash2 size={13} /> Delete folder and chats</button>}
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
