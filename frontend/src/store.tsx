import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type Conversation, type Folder, type Status, type Tasks } from "./api";
import { applyMotion, applyTheme, savedMotion, savedTheme, type ThemeId } from "./themes";

export type Page = "agents" | "noca" | "cad" | "m2m" | "mocap" | "code" | "chat" | "image" | "video" | "3d" | "models" | "settings" | "folder" | "tasks" | "integrations" | "refstudio";

interface Ctx {
  page: Page; setPage: (p: Page) => void;
  collapsed: boolean; setCollapsed: (b: boolean) => void;
  status: Status | null; refreshStatus: () => Promise<void>;
  conversations: Conversation[]; refreshConversations: (q?: string) => Promise<void>;
  activeId: string | null; setActiveId: (id: string | null) => void;
  models: string[]; model: string; setModel: (m: string) => void;
  settings: any; saveSettings: (p: object) => Promise<void>;
  openModel3d: string | null; openIn3D: (name: string) => void;
  newChat: (folderId?: string) => void;
  tasks: Tasks; taskCount: number;
  folders: Folder[]; refreshFolders: () => Promise<void>;
  folderId: string | null; openFolder: (id: string) => void;   // folderId = folder shown in the folder page / used for the next new chat
  theme: ThemeId; setTheme: (t: ThemeId) => void;
  motion: boolean; setMotion: (on: boolean) => void;   // UI animations on/off
  ctx: CtxUse | null; setCtx: (c: CtxUse | null) => void;   // context window use of the chat on screen (shown in the right panel)
  rightOpen: boolean; setRightOpen: (b: boolean) => void;   // right-hand context panel
  codeRoot: string | null; setCodeRoot: (r: string | null) => void;   // folder open in the Code tab
}
export interface CtxUse { used: number; max: number; label: string; model?: string }   // model: when the page uses another model than the chat's
const C = createContext<Ctx>(null as any);
export const useApp = () => useContext(C);

export function AppProvider({ children }: { children: ReactNode }) {
  const [page, setPage] = useState<Page>("chat");
  const [collapsed, setCollapsed] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [model, setModel] = useState("");
  const [settings, setSettings] = useState<any>({});
  const [openModel3d, setOpen3d] = useState<string | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [tasks, setTasks] = useState<Tasks>({ running: [], queued: [], chats: [], recent: [] });
  const [folderId, setFolderId] = useState<string | null>(null);
  const modelChosen = useRef(false);
  const [theme, setThemeState] = useState<ThemeId>(savedTheme());
  const [motion, setMotionState] = useState<boolean>(savedMotion());
  const [ctx, setCtx] = useState<CtxUse | null>(null);
  const [codeRoot, setCodeRoot] = useState<string | null>(null);
  const [rightOpen, setRightOpenState] = useState<boolean>(() => {
    try { const v = localStorage.getItem("ge-right-panel"); if (v) return v === "open"; } catch { /* ignore */ }
    return window.innerWidth >= 1360;   // open by default only where there is room for it
  });
  const setRightOpen = useCallback((b: boolean) => { setRightOpenState(b); try { localStorage.setItem("ge-right-panel", b ? "open" : "closed"); } catch { /* ignore */ } }, []);
  const setMotion = useCallback((on: boolean) => { setMotionState(on); applyMotion(on); }, []);
  const setTheme = useCallback((t: ThemeId) => {
    setThemeState(t); applyTheme(t);
    api.saveSettings({ theme: t }).catch(() => {});
  }, []);

  const refreshStatus = useCallback(async () => {
    try { setStatus(await api.status()); }
    catch (e: any) {
      const err = { state: "error" as const, error: "God's Eye backend unreachable: " + e.message };
      setStatus({ ollama: err, comfyui: err, blender: err, gpu: null });
    }
  }, []);
  const refreshConversations = useCallback(async (q = "") => {
    try { setConversations(await api.conversations(q)); } catch { /* backend down */ }
  }, []);

  useEffect(() => {
    let alive = true;
    const load = () => api.tasks().then((t) => alive && setTasks(t)).catch(() => {});
    load();
    const t = setInterval(load, 1500);
    return () => { alive = false; clearInterval(t); };
  }, []);
  const taskCount = tasks.running.length + tasks.queued.length + tasks.chats.length;
  const refreshFolders = useCallback(async () => { try { setFolders(await api.folders()); } catch { /* backend down */ } }, []);
  useEffect(() => {
    refreshStatus(); refreshConversations(); refreshFolders(); api.settings().then(setSettings).catch(() => {});
    const t = setInterval(refreshStatus, 6000);
    return () => clearInterval(t);
  }, [refreshStatus, refreshConversations, refreshFolders]);

  const models = useMemo(() => (status?.ollama.state === "connected" ? (status.ollama.models as any[]).map((m) => m.name) : []), [status]);
  useEffect(() => {
    if (!models.length || modelChosen.current) return;
    const last = (() => { try { return localStorage.getItem("ge-chat-model"); } catch { return null; } })();
    if (last && models.includes(last)) { setModel(last); modelChosen.current = true; return; }   // the model you picked last time
    api.ollama().then((o) => { setModel(o.default_model || models[0]); modelChosen.current = true; }).catch(() => {});
  }, [models]);

  const saveSettings = useCallback(async (p: object) => { setSettings(await api.saveSettings(p)); }, []);
  const openIn3D = useCallback((name: string) => { setOpen3d(name); setPage("3d"); }, []);
  const newChat = useCallback((fid?: string) => { setActiveId(null); setFolderId(fid ?? null); setPage("chat"); }, []);
  const openFolder = useCallback((id: string) => { setFolderId(id); setPage("folder"); }, []);

  return (
    <C.Provider value={{ page, setPage, collapsed, setCollapsed, status, refreshStatus, conversations, refreshConversations, activeId, setActiveId,
      models, model, setModel: (m) => { modelChosen.current = true; setModel(m); try { localStorage.setItem("ge-chat-model", m); } catch { /* ignore */ } }, settings, saveSettings, openModel3d, openIn3D, newChat, theme, setTheme, motion, setMotion, folders, refreshFolders, folderId, openFolder, tasks, taskCount,
      ctx, setCtx, rightOpen, setRightOpen, codeRoot, setCodeRoot }}>
      {children}
    </C.Provider>
  );
}
