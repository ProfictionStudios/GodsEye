// Thin client for the God's Eye backend. The browser only ever talks to the local backend (same origin).

export type ServiceState = "connected" | "disconnected" | "error";
export interface Service { state: ServiceState; error?: string; [k: string]: any }
export interface Status { ollama: Service; comfyui: Service; blender: Service; gpu: any }

export interface Media {
  type: "image" | "video" | "model3d";
  asset_id?: string; url: string; path?: string; seed?: number; width?: number; height?: number;
  prompt?: string; name?: string; dir?: string; triangles?: number; textures?: number; job_id?: string;
}
export interface Msg {
  id: string; conversation_id?: string; role: "user" | "assistant"; content: string; created?: number;
  meta: {
    attachments?: string[]; media?: Media[]; model?: string; intent?: string; error?: string; stopped?: boolean;
    thinking?: string; pending?: boolean; offer?: { type: "model3d" | "prompt3d"; asset_id?: string; prompt?: string; deliver?: Deliver }; missing?: any[];
    job?: { id: string; kind: string; status: string; error?: string }; stats?: any; seconds?: number;
    tools?: ToolRec[]; max_mode?: boolean; feedback?: number; effort?: number;
    agents?: { id: string; name: string; provider: string; ok: boolean; seconds: number; error?: string }[];
  };
}
export interface Conversation { id: string; title: string; model: string; updated: number; created: number; folder_id?: string | null; effort?: number | null }
export interface Folder { id: string; name: string; instructions: string; chats: number; memories: number; created: number; updated: number; project_memory?: number; md_path?: string | null }
export interface Deliver { unity?: "auto" | "urp" | "hdrp"; blender?: boolean; project?: string }
export interface Task {
  id: string; kind: string; status: string; stage: number; stages: string[]; progress: number; message: string; error?: string | null;
  created: number; started?: number | null; finished?: number | null; prompt: string; conversation_id: string | null; chat: string | null; position: number | null;
  models?: string[]; outputs?: { type: string; url: string | null; name: string }[]; gpu?: any; retry_of?: string | null;
  log_tail?: { time: string; stage: string; message: string }[] | null; deliver?: Deliver | null;
  phase?: string; model_name?: string; model_deleted?: boolean; can_recover?: boolean;
}
export interface Build3D {
  job: string; kind: string; status: string; phase?: string; name: string; rebuild_of?: string | null; stage?: string | null; stage_index?: number;
  stages?: string[]; progress?: number | null; message?: string; created?: number; started?: number | null; heartbeat?: number | null;
  elapsed?: number; recover_of?: string | null;
}
export interface FailedBuild3D { job: string | null; kind: string; name: string; error?: string | null; finished?: number | null; kept_in?: string | null; can_recover: boolean }
export interface TaskDetail extends Task { log: { time: string; stage: string; message: string }[]; params: Record<string, any>; can_retry: boolean }
export interface Integration { id: string; name: string; state: string; detail?: string | null; facts?: Record<string, any>; used_for?: string }
export interface McpServerInfo {
  id: string; name: string; source: string; transport: string; url: string | null; command: string | null; running: boolean; kind: string | null;
  tools: number | null; tool_list?: { name: string; description: string }[] | null; tools_error?: string | null; tools_time?: number; own?: boolean;
}
export interface UnityProject { path: string; title: string; version: string; editor_installed: boolean; pipeline: string; pipeline_version: string | null; last: number; open: boolean; unity_mcp: boolean }
export interface ChatTask { id: string; conversation_id: string; chat: string | null; model: string; prompt: string; started: number; tool: string | null }
export interface Tasks { running: Task[]; queued: Task[]; chats: ChatTask[]; recent: Task[] }
export interface Memory { id: string; text: string; source: string; created: number; folder_id?: string | null; folder?: string | null }
export interface Storage {
  root: string; parts: Record<string, number>; total: number; limit_gb: number; limit_bytes: number; over: boolean; disk: { free: number; total: number };
}
export interface Job {
  id: string; kind: string; status: "queued" | "running" | "done" | "error" | "cancelled"; stage: number; stages: string[];
  progress: number; message: string; result: any; error: string | null; params: any;
}
export interface JobEvent { type: "job" | "ping"; job: Job; gpu?: any }

async function j<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  if (!r.ok) {
    let d = r.statusText;
    try { d = (await r.json()).detail ?? d; } catch { /* ignore */ }
    throw new Error(typeof d === "string" ? d : JSON.stringify(d));
  }
  return r.json();
}
const post = <T,>(url: string, body?: unknown) =>
  j<T>(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

export interface LiveSystem {
  time: number;
  cpu: { percent: number | null; threads: number };
  ram: { total_gb: number; used_gb: number; percent: number };
  gpu: { available: boolean; name?: string; used_mb?: number; total_mb?: number; util?: number; temp?: number; error?: string };
  ollama: { connected: boolean; loaded: { name: string; size_gb: number; vram_gb: number; params?: string; quant?: string; context?: number; expires?: string }[] };
  comfy: { connected: boolean; torch_vram_gb?: number };
  mcp: { id: string; name: string; running: boolean; transport: string }[];
  jobs: { running: number; queued: number; active?: { id: string; kind: string; stage: string | null; message: string; progress: number; heartbeat: number | null; started?: number | null; stages?: string[]; stage_index?: number; label?: string; phase?: string }[] };
  orphans?: { davency_prompts: { prompt_id: string; state: string; job: string; job_status: string }[]; foreign_prompts: { prompt_id: string; state: string }[];
    blender_workers: { pid: number; mode: string | null }[]; errors: string[]; checked?: number } | null;
  gpu_processes?: { time: number; error: string | null; processes: { pid: number; name: string; util: number; mem_mb: number; role: string }[] };
}

export interface CatalogModel {
  name: string; size_gb: number; params?: string; param_b?: number; quant?: string; arch: string; moe: boolean; caps: string[]; max_ctx?: number;
  kv_per_token?: number; kv_type: string; version: number; fit_ctx: number; ctx_setting: number; best_ctx: number; best_source: string; ladder: number[];
  loaded: { vram_gb: number; size_gb: number; context?: number; expires?: string } | null;
}
export interface RouteRow { task: string; name: string; desc: string; needs: string[]; pinned: string; auto_rule: string; eligible: string[]; model?: string | null; why?: string; auto?: boolean; error?: string }
export interface RoutingTable {
  routing: RouteRow[]; models: CatalogModel[];
  gpu: { available: boolean; total_gb?: number; other_gb?: number; budget_gb: number };
  server: Record<string, string | undefined>;
}

export const api = {
  status: () => j<Status>("/api/status"),
  systemLive: () => j<LiveSystem>("/api/system/live"),
  modelsRouting: () => j<RoutingTable>("/api/models/routing"),
  // load the model now at the context the next message will use (background; never while an answer is being generated)
  warmModel: (model: string, effort: number, code = false) => post<{ warmed: boolean; ctx?: number; why?: string }>("/api/models/warm", { model, effort, code }),
  modelsContext: () => j<{ levels: string[]; models: Record<string, { best: number; source: string; ladder: number[]; code_ladder: number[]; max_ctx?: number; full?: number; full_ram_gb?: number | null; recommended?: number; recommended_why?: string; ladders?: { new: number[]; legacy: number[] } }> }>("/api/models/context"),
  ollamaLoad: (model: string, num_ctx?: number) => post<any>("/api/ollama/load", { model, num_ctx }),
  ollamaUnload: (model: string) => post<any>("/api/ollama/unload", { model }),
  comfyDeep: () => j<Service>("/api/services/comfyui"),
  comfyStart: () => post<{ started: boolean }>("/api/services/comfyui/start"),
  heal: (name: string) => post<{ name: string; ok: boolean; state: string; actions: string[]; message: string }>(`/api/services/${name}/heal`),
  blender: (force = false) => j<Service>(`/api/services/blender?force=${force}`),
  ollama: () => j<Service>("/api/services/ollama"),
  settings: () => j<any>("/api/settings"),
  saveSettings: (p: object) => j<any>("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) }),
  capabilities: () => j<Record<string, any>>("/api/capabilities"),
  workflows: () => j<any>("/api/comfy/workflows"),
  conversations: (q = "") => j<Conversation[]>(`/api/conversations?q=${encodeURIComponent(q)}`),
  conversation: (id: string) => j<Conversation & { messages: Msg[] }>(`/api/conversations/${id}`),
  rename: (id: string, title: string) => j<Conversation>(`/api/conversations/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) }),
  remove: (id: string) => j<{ ok: boolean }>(`/api/conversations/${id}`, { method: "DELETE" }),
  upload: async (file: File) => {
    const fd = new FormData(); fd.append("file", file);
    return j<{ id: string; url: string; name: string; width: number; height: number }>("/api/uploads", { method: "POST", body: fd });
  },
  imageJob: (b: object) => post<Job>("/api/jobs/image", b),
  model3dJob: (b: object) => post<Job>("/api/jobs/3d", b),
  cancelJob: (id: string) => post<Job>(`/api/jobs/${id}/cancel`),
  activeJobs: () => j<Job[]>("/api/jobs/active"),
  assets: (kind: string) => j<any[]>(`/api/assets?kind=${kind}`),
  models3d: () => j<any[]>("/api/3d/models"),
  model3d: (name: string) => j<any>(`/api/3d/${name}`),
  rebuild3d: (name: string, opts: { budget: string; tex: number; smooth: number; normal: boolean; colors: string; parts?: string }) => post<Job>(`/api/3d/${name}/rebuild`, opts),
  edit3d: (name: string, edits: object) => post<Job>(`/api/3d/${name}/edit`, edits),
  undo3d: (name: string) => post<Job>(`/api/3d/${name}/undo`),
  unityCheck3d: (name: string, pipeline: "urp" | "hdrp") => post<{ state: string }>(`/api/3d/${name}/unity-check`, { pipeline }),
  prompt3dJob: (b: object) => post<Job>("/api/jobs/prompt3d", b),
  job3d: (b: object) => post<Job>("/api/jobs/3d", b),
  retryJob: (id: string) => post<Job>(`/api/jobs/${id}/retry`),
  recoverJob: (id: string) => post<Job>(`/api/jobs/${id}/recover`),
  builds3d: () => j<{ active: Build3D[]; failed: FailedBuild3D[] }>("/api/3d/builds"),
  modelUsage: (name: string) => j<{ name: string; used_by: { kind: string; project: string | null; project_name: string | null; as: string }[]; busy: any[] }>(`/api/3d/${name}/usage`),
  task: (id: string) => j<TaskDetail>(`/api/tasks/${id}`),
  integrations: () => j<{ builtin: Integration[]; mcp: McpServerInfo[]; own_file: string; time: number }>("/api/integrations"),
  mcpTools: (id: string) => post<{ tools: { name: string; description: string }[] | null; error?: string; seconds: number }>(`/api/integrations/mcp/${id}/tools`),
  addMcp: (b: { name: string; command?: string; args?: string[]; url?: string }) => post<McpServerInfo[]>("/api/integrations/mcp", b),
  removeMcp: (name: string) => j<McpServerInfo[]>(`/api/integrations/mcp/${encodeURIComponent(name)}`, { method: "DELETE" }),
  unityProjects: () => j<UnityProject[]>("/api/unity/projects"),
  unityPlan: (name: string, project: string) => post<any>(`/api/3d/${name}/unity/plan`, { project }),
  unityInstall: (name: string, project: string) => post<any>(`/api/3d/${name}/unity/install`, { project }),
  unityUninstall: (name: string, project: string) => post<{ removed: number; restored: number }>(`/api/3d/${name}/unity/uninstall`, { project }),
  blenderOpen: (name: string) => post<any>(`/api/3d/${name}/blender/open`),
  blenderReexport: (name: string) => post<Job>(`/api/3d/${name}/blender/reexport`),
  videoJob: (b: object) => post<Job>("/api/jobs/video", b),
  maxElevate: () => post<{ launched: boolean; applied: boolean; limit_w?: number; note: string }>("/api/max/elevate"),
  maxInfo: () => j<any>("/api/max"),
  speed: (model: string) => j<any>(`/api/speed?model=${encodeURIComponent(model)}`),
  benchmark: () => post<any>("/api/max/benchmark"),
  setMax: (enable: boolean) => post<any>("/api/max", { enable }),
  memory: () => j<Memory[]>("/api/memory"),
  memoryAll: () => j<Memory[]>("/api/memory/all"),
  addMemory: (text: string, folder_id?: string) => post<any>("/api/memory", { text, folder_id }),
  folders: () => j<Folder[]>("/api/folders"),
  folder: (id: string) => j<Folder & { chats: Conversation[]; memories: Memory[] }>(`/api/folders/${id}`),
  tasks: () => j<Tasks>("/api/tasks"),
  folderMd: (id: string) => j<{ path: string; text: string }>(`/api/folders/${id}/md`),
  saveFolderMd: (id: string, text: string) => j<any>(`/api/folders/${id}/md`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) }),
  revealFolderMd: (id: string) => post<any>(`/api/folders/${id}/reveal`),
  createFolder: (name: string, instructions = "", project_memory = false) => post<Folder>("/api/folders", { name, instructions, project_memory }),
  updateFolder: (id: string, p: { name?: string; instructions?: string; project_memory?: boolean }) => j<Folder>(`/api/folders/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) }),
  deleteFolder: (id: string, deleteChats = false) => j<any>(`/api/folders/${id}?delete_chats=${deleteChats}`, { method: "DELETE" }),
  newConversation: (folder_id?: string) => post<Conversation>("/api/conversations", { folder_id }),
  setEffort: (id: string, effort: number) => j<Conversation>(`/api/conversations/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ effort }) }),
  moveChat: (id: string, folder_id: string) => j<Conversation>(`/api/conversations/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ folder_id }) }),
  deleteAsset: (id: string) => j<{ ok: boolean; freed: number }>(`/api/assets/${id}`, { method: "DELETE" }),
  deleteModel3d: (name: string) => j<{ ok: boolean; freed: number }>(`/api/3d/${name}`, { method: "DELETE" }),
  deleteOllamaModel: (name: string) => j<{ ok: boolean }>(`/api/ollama/models/${encodeURIComponent(name)}?confirm=${encodeURIComponent(name)}`, { method: "DELETE" }),
  storage: () => j<Storage>("/api/storage"),
  setStorage: (p: { limit_gb?: number; data_root?: string }) => j<any>("/api/storage", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) }),
  pickFolder: () => post<{ path: string | null }>("/api/storage/pick"),
  cleanCache: () => post<{ files: number; freed: number }>("/api/storage/clean-cache"),
  system: () => j<{ cpu_threads: number; ram_total: number; ram_free: number }>("/api/system"),
  feedback: (id: string, rating: number) => post<any>(`/api/messages/${id}/feedback`, { rating }),
  learning: () => j<any>("/api/learning"),
  exportLearning: () => post<{ rows: number; path: string }>("/api/learning/export"),
  delMemory: (id: string) => j<any>(`/api/memory/${id}`, { method: "DELETE" }),
  internetTest: () => j<any>("/api/internet/test"),
  agents: () => j<{ agents: AgentInfo[]; unsupported: { id: string; name: string; provider: string; why: string }[] }>("/api/agents"),
  enableAgent: (id: string, enabled: boolean) => post<any>(`/api/agents/${id}/enable`, { enabled }),
  testAgent: (id: string) => post<{ ok: boolean; text: string; seconds: number; error?: string }>(`/api/agents/${id}/test`),
};

export interface AgentInfo { id: string; name: string; provider: string; installed: boolean; enabled: boolean; path?: string; version?: string }

export interface ToolRec { name: string; args: any; summary?: string; sources?: { title: string; url: string }[] }

/** Read a text/event-stream response, calling onEvent for every `data:` JSON payload. */
async function readSSE(res: Response, onEvent: (e: any) => void) {
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      const line = chunk.split("\n").find((l) => l.startsWith("data: "));
      if (line) { try { onEvent(JSON.parse(line.slice(6))); } catch { /* ignore */ } }
    }
  }
}

export interface CodeEntry { name: string; dir: boolean; size: number; rel: string }
export interface CodeScan { root: string; name: string; files: number; bytes: number; truncated: boolean; languages: [string, number][]; extensions: [string, number][]; key_files: string[]; has_demon_md: boolean; has_git: boolean }
const qs = (o: Record<string, string>) => Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
export const codeApi = {
  recent: () => j<string[]>("/api/code/recent"),
  open: (path: string) => post<{ root: string; name: string; scan: CodeScan }>("/api/code/open", { path }),
  pick: () => post<{ path: string | null }>("/api/code/pick"),
  forget: (path: string) => j<any>(`/api/code/recent?${qs({ path })}`, { method: "DELETE" }),
  tree: (root: string, dir = "") => j<CodeEntry[]>(`/api/code/tree?${qs({ root, dir })}`),
  file: (root: string, rel: string) => j<{ rel: string; binary: boolean; size: number; truncated?: boolean; text: string }>(`/api/code/file?${qs({ root, rel })}`),
  last: () => j<{ root: string | null }>("/api/code/last"),
  prefs: (root: string) => j<Record<string, any>>(`/api/code/prefs?${qs({ root })}`),
  approve: (id: string, decision: "once" | "always" | "deny") => post<{ ok: boolean }>("/api/code/approve", { id, decision }),
  procs: (root: string) => j<{ name: string; cmd: string; running: boolean; url: string | null; started: number; tail: string }[]>(`/api/code/procs?${qs({ root })}`),
  stopProc: (root: string, name: string) => post<any>("/api/code/procs/stop", { root, name }),
  mcp: () => j<{ id: string; name: string; source: string; transport: string; url?: string | null; command?: string | null; running: boolean }[]>("/api/code/mcp"),
  mcpTest: (id: string) => post<{ ok: boolean; tools: { name: string; description: string }[] }>("/api/code/mcp/test", { id }),
  context: (b: object) => post<{ max: number; used: number; parts: { name: string; tokens: number }[]; autocompact_buffer: number; free: number; until_compact: number; memory_files: string[]; mcp_tools: string[]; mcp_unloaded: string[] }>("/api/code/context", b),
  savePrefs: (root: string, prefs: Record<string, any>) => j<any>("/api/code/prefs", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ root, prefs }) }),
  compact: (root: string, history: { role: string; content: string }[], previous: string | null, model: string | undefined, md_auto: boolean) =>
    post<{ summary: string; md: string | null }>("/api/code/compact", { root, history, previous, model, md_auto }),
  session: (root: string, id = "") => j<{ id: string | null; messages: any[] }>(`/api/code/session?${qs(id ? { id } : { root })}`),
  saveSession: (root: string, id: string | null, messages: any[]) => j<{ id: string }>("/api/code/session", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ root, id, messages }) }),
  sessions: (root: string) => j<{ id: string; title: string; updated: number }[]>(`/api/code/sessions?${qs({ root })}`),
  deleteSession: (id: string) => j<any>(`/api/code/session/${id}`, { method: "DELETE" }),
  restore: (root: string, undo: string) => post<{ restored: string[]; removed: string[]; missing: string[]; undo_of_undo: string }>("/api/code/restore", { root, undo }),
  repomap: (root: string) => j<any>(`/api/code/repomap?root=${encodeURIComponent(root)}`),
  saveMd: (root: string, name: string, text: string, overwrite = false) => post<{ path: string }>("/api/code/save-md", { root, name, text, overwrite }),
};

/** POST a JSON body and read the server-sent events it answers with. */
export async function streamPost(url: string, body: object, onEvent: (e: any) => void, signal: AbortSignal) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail ?? d; } catch { /* ignore */ } throw new Error(typeof d === "string" ? d : JSON.stringify(d)); }
  await readSSE(res, onEvent);
}

export async function streamChat(body: object, onEvent: (e: any) => void, signal: AbortSignal) {
  const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  await readSSE(res, onEvent);
}

// ---------------------------------------------------------------- 3D Reference Studio
export type RsView = "front" | "back" | "left" | "right" | "top" | "bottom";
export interface RsJob { id: string; status: Job["status"]; progress: number; message: string; error: string | null; position?: number }
export interface RsVersion {
  asset_id: string; prompt: string; engine: string; seed: number | null; time: number; seconds?: number; width?: number; height?: number; design_by?: string;
  check?: { problems?: string[]; view?: string; object?: string; skipped?: string; model?: string; score?: number; same_object?: boolean; right_view?: boolean; camera?: string;
    differences?: string[]; only_that_part?: boolean; complete?: boolean; is_that_part?: boolean; issues?: string[] };
}
export interface RsSlot { versions: RsVersion[]; current: number | null; status?: string; error?: string | null; job?: RsJob | null; approved?: boolean; accepted?: boolean }
export interface RsPart extends RsSlot { id: string; name: string; bbox: number[] | null; moving: boolean; crop: string | null; added_by_user?: boolean }
export interface RsModelRun { job: RsJob | null; source: string; label: string; time: number; status?: string; name?: string; triangles?: number; similarity?: any; error?: string }
export interface RsProject {
  id: string; name: string; prompt?: string; category?: string; style?: string; materials?: string; details?: string; angle?: string; refs?: string[];
  created: number; updated: number; seed: number;
  main: RsSlot & { object?: string }; views: Record<RsView, RsSlot>;
  parts: { status: string; error?: string | null; items: RsPart[]; object?: string; found_by?: string; job?: RsJob | null };
  models: RsModelRun[]; history: { time: number; text: string }[];
  comparisons?: Record<string, { job?: RsJob | null; status: string; error?: string | null; time?: number; score?: number | null; yaw?: number;
    views?: Partial<Record<RsView, { iou?: number; diff?: string; error?: string; approved_view?: boolean }>> }>;
  ready_for_3d: { orbit_approved: RsView[]; accepted: boolean };
}
export interface RsSummary { id: string; name: string; updated: number; thumb: string | null; views: number; parts: number }
const rsP = (id: string) => `/api/refstudio/projects/${id}`;
type RsRun = { job: Job; project: RsProject };
export const rs = {
  list: () => j<RsSummary[]>("/api/refstudio/projects"),
  create: (b: Partial<RsProject>) => post<RsProject>("/api/refstudio/projects", b),
  get: (id: string) => j<RsProject>(rsP(id)),
  update: (id: string, b: Partial<RsProject>) => j<RsProject>(rsP(id), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }),
  run: (id: string, b: { op: "main" | "views" | "parts" | "part"; views?: RsView[]; only_missing?: boolean; part?: string; use_upload?: boolean; draw?: boolean }) =>
    post<RsRun>(`${rsP(id)}/run`, b),
  choose: (id: string, b: { slot: "main" | "view" | "part"; key?: string; version?: number; approved?: boolean }) => post<RsProject>(`${rsP(id)}/choose`, b),
  addPart: (id: string, name: string) => post<RsProject>(`${rsP(id)}/parts`, { name }),
  renamePart: (id: string, part: string, name: string) => j<RsProject>(`${rsP(id)}/parts/${part}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }),
  removePart: (id: string, part: string) => j<RsProject>(`${rsP(id)}/parts/${part}`, { method: "DELETE" }),
  model: (id: string, b: { source: string; budget?: string; tex?: number; parts?: string }) => post<RsRun>(`${rsP(id)}/model`, b),
  compare: (id: string, model: string) => post<RsRun>(`${rsP(id)}/compare`, { model }),
  partMeshes: (id: string, b: { budget?: string; tex?: number }) => post<{ jobs: Job[]; project: RsProject }>(`${rsP(id)}/part-meshes`, b),
  assemble: (id: string, b: { atlas?: number; stretch?: boolean }) => post<RsRun>(`${rsP(id)}/assemble`, b),
  queue: () => j<{ paused: boolean; queued: number }>("/api/queue"),
  pause: (on: boolean) => post<{ paused: boolean; queued: number }>(`/api/queue/${on ? "pause" : "resume"}`),
};

// ---------------------------------------------------------------- Export Studio
export interface EsSummary {
  run: string; model_name: string; target: string; target_name: string; time: number; seconds: number; triangles: number; vertices: number; objects: number;
  materials: number; texture_size: number; lods: { level: number; triangles: number; vertices: number; ratio: number }[]; lod_count: number;
  collision_pieces?: number; dimensions_m?: number[]; ao_bake?: { device: string; size: number } | null; files: Record<string, number>; zip: string; zip_bytes: number;
  formats: Record<string, string>; status: string; engine_name: string; unreal_mesh?: string;
  mesh_checks?: { part: string; faces: number; open_edges: number; non_manifold_edges: number; loose_vertices: number; zero_area_faces: number;
    duplicate_vertices: number; flipped_faces: number; scale_applied: boolean; rotation_applied: boolean }[];
  pivot?: { origin_to_bottom_centre_m: number[] };
  validation: { problems: string[]; files_reimported: Record<string, { objects?: number; triangles?: number; materials?: number; size?: number[]; error?: string }>;
    unreal?: { lods?: { level: number; triangles: number; vertices: number }[]; bounds_cm?: number[]; simple_collision?: number; material_slots?: number; materials?: string[]; engine?: string; engine_version?: string; seconds?: number; errors?: string[] };
    unity?: { verdict: string; reasons: string[]; notes?: string[]; lod_group?: number[]; colliders?: number; materials?: string[] } };
}
export interface EsState { targets: Record<string, string>; formats: string[]; tex_sizes: number[]; unreal: string | null; unity: string[]; runs: EsSummary[]; running: Job[] }
export const es = {
  get: (model: string) => j<EsState>(`/api/3d/${model}/export-studio`),
  start: (model: string, b: { target: string; formats: string[]; lods: number[]; tex: number; bake_ao: boolean; validate: boolean }) => post<Job>(`/api/3d/${model}/export-studio`, b),
  zip: (model: string, run: string) => `/api/3d/${model}/export-studio/${run}/zip`,
};

export async function watchJob(id: string, onEvent: (e: JobEvent) => void, signal?: AbortSignal) {
  const res = await fetch(`/api/jobs/${id}/events`, { signal });
  await readSSE(res, (e) => e.type === "job" && onEvent(e));
}

// ---- GPU pool: worker PCs on your private network (cluster/GodsEye-Worker.bat), each GPU's VRAM and the total
export interface ClusterGpu { pc: string; where: "this PC" | "worker"; ip: string | null; online: boolean; id: string; name: string; total_mb: number; free_mb: number; used_mb: number; integrated?: boolean; source: string }
export interface ClusterWorker { ip: string; name: string; tag: string; backend: string; rpc_port: number; devices: { id: string; name: string; total_mb: number; free_mb: number }[]; online?: boolean; latency_ms?: number | null; error?: string; tag_ok?: boolean; seen?: number }
export interface ClusterStatus {
  tag: string; gpus: ClusterGpu[]; workers: ClusterWorker[]; missing: { ip: string; name: string }[]; manual: string[]; connected_at?: number | null; offline: string[];
  total: { gpus: number; pcs: number; vram_gb: number; free_gb: number; this_pc_gb: number; workers_gb: number };
}
export const cluster = {
  status: () => j<ClusterStatus>("/api/cluster/status"),
  connect: (addresses: string[] = []) => post<ClusterStatus>("/api/cluster/connect", { addresses }),
  forget: (ip?: string) => post<ClusterStatus>("/api/cluster/forget", { addresses: ip ? [ip] : [] }),
  llama: () => j<LlamaInfo>("/api/cluster/llama"),
  install: (flavour: string) => post<LlamaInfo>("/api/cluster/llama/install", { flavour }),
  pool: () => j<PoolStatus>("/api/cluster/pool"),
  poolStart: (model: string, ctx?: number) => post<PoolStatus>("/api/cluster/pool/start", { model, ctx }),
  poolUse: (model: string, ctx?: number) => post<PoolStatus>("/api/cluster/pool/use", { model, ctx }),
  poolPlan: (model: string) => j<PoolPlan>(`/api/cluster/pool/plan?model=${encodeURIComponent(model)}`),
  poolStop: () => post<PoolStatus>("/api/cluster/pool/stop"),
};
export interface PoolPlan {
  model: string; max_ctx: number; best: number; auto: number; free_gb: number; extra_devices: number;
  options: { ctx: number; need_gb: number | null; fits: boolean }[]; devices: { pc: string; gpu?: string; gb: number }[];
}
export interface LlamaInfo {
  tag: string; installed: string[]; suggested: string[]; options: { flavour: string; label: string; mb: number; installed: boolean }[];
  install: { status: string; flavour: string | null; done_mb: number; total_mb: number; file: string; error: string | null };
}
export interface PoolDevice { device: string; where: "this PC" | "worker" | "cpu"; ip: string | null; pc?: string; model_mb: number; kv_mb: number; compute_mb: number; total_mb: number }
export interface PoolStatus {
  running: boolean; port: number; model?: string; ctx?: number; status?: "loading" | "ready" | "failed"; error?: string | null; flavour?: string;
  workers?: string[]; skipped?: string[]; rpc?: string[]; started?: number; ready_at?: number; devices?: PoolDevice[];
  layers?: { on_gpu: number; total: number } | null; errors?: string[]; last_line?: string; chat_url?: string | null;
}

// ---- NVIDIA NOCA computer-use agent: drives a separate Ubuntu VM through WSL (backend/app/noca.py); approvals are the user's
export interface NocaStatus {
  installed: boolean; ready: boolean; problems: string[]; version?: string; setup_dir?: string;
  gateway?: any; router?: any; sandbox?: any; vms?: any[]; linked_vm?: string; routes?: { alias: string; provider: string; model: string }[];
  services?: Record<string, string>; notes?: string[]; vm?: { state: string | null; error?: string };
}
export interface NocaTaskRow { task_id: string; query?: string; created?: number; state?: string; finished?: number }
export interface NocaTask { task_id: string; state: string | null; status: any; events: any[]; pending: any[]; result: any; answer?: string | null; query?: string }
export const noca = {
  status: () => j<NocaStatus>("/api/noca/status"),
  tasks: () => j<{ tasks: NocaTaskRow[] }>("/api/noca/tasks"),
  start: (query: string) => post<{ task_id: string; started: boolean; message?: string }>("/api/noca/tasks", { query }),
  task: (id: string, after = 0) => j<NocaTask>(`/api/noca/tasks/${encodeURIComponent(id)}?after=${after}`),
  respond: (id: string, request_id: string, decision?: "approve" | "deny", message?: string) =>
    post<{ ok: boolean }>(`/api/noca/tasks/${encodeURIComponent(id)}/respond`, { request_id, decision, message }),
  stop: (id: string) => post<{ ok: boolean }>(`/api/noca/tasks/${encodeURIComponent(id)}/stop`),
};
