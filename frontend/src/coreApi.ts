// AI core client (backend: backend/app/core, routes /api/core/*): agents, tasks, model registry, roles, hardware, benchmarks, memory.

async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const text = await r.text();
  let body: any = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!r.ok) throw new Error((body && (body.detail || body.error)) || `${r.status} ${r.statusText}`);
  return body as T;
}
const send = <T = any>(method: string, url: string, data?: any) =>
  call<T>(url, { method, headers: { "Content-Type": "application/json" }, body: data === undefined ? undefined : JSON.stringify(data) });

export type TaskStatus = "queued" | "running" | "paused" | "waiting" | "done" | "incomplete" | "failed" | "cancelled" | "interrupted";
export interface TaskRow { id: string; title: string; status: TaskStatus; phase: string; created: number; updated: number; finished: number | null; root: string | null; verification?: string | null; running: boolean }
export interface Step {
  id: string; idx: number; title: string; agent: string; goal: string; acceptance: string; depends: number[]; status: string; attempts: number; model: string | null;
  output: string | null; evidence: any; verdict: any; checkpoint: { messages: number; final?: boolean } | null; started: number | null; finished: number | null;
}
export interface Approval { id: string; task_id: string; step_id: string | null; kind: string; detail: string; args: any; always_key: string | null; status: string; created: number }
export interface ToolCall { id: string; step_id: string | null; agent: string; ts: number; tool: string; args: any; permission: string; decision: string; ok: boolean; summary: string; seconds: number; output: string; attempts: number }
export interface Task {
  id: string; title: string; request: string; status: TaskStatus; phase: string; options: any; plan: any; requirements: string[] | null; context: any; result: any; error: string | null;
  created: number; updated: number; finished: number | null; root: string | null; steps: Step[]; approvals: Approval[]; tool_calls: ToolCall[]; running: boolean;
}
export interface TaskEvent { n: number; task_id?: string; step_id?: string | null; ts?: number; type: string; data: any }
export interface AgentSpec { id: string; name: string; role: string; tools: string[]; write: boolean; think: boolean | null; max_rounds: number; duty: string; output: string }
export interface RegModel {
  id: string; key: string; provider: string; size_gb: number | null; params: string | null; param_b: number | null; quant: string | null; family: string | null; moe: boolean | null;
  experts?: (number | null)[] | null; layers?: number | null; max_ctx: number | null; caps: string[]; caps_reported: string[]; embedding: boolean; kv_per_token: number | null;
  loaded: { size_gb: number; vram_gb: number; context: number; gpu_share: number; expires?: string } | null; enabled: boolean; note: string; bench: any;
  vram_need_gb: Record<string, number> | null; gpu_ctx_max: number | null;
}
export interface RoleRow { role: string; name: string; needs: string[]; ctx: number; pinned?: string; key?: string; reason?: string; evidence?: string; score?: number; fits_gpu?: boolean | null; alternatives?: any[]; error?: string }

export const core = {
  health: () => call<any>("/api/core/health"),
  agents: () => call<{ agents: AgentSpec[]; roles: Record<string, any> }>("/api/core/agents"),
  tools: () => call<{ tools: any[]; mcp_servers: any[]; permissions: string[] }>("/api/core/tools"),
  tasks: (limit = 60) => call<{ tasks: TaskRow[] }>(`/api/core/tasks?limit=${limit}`),
  task: (id: string) => call<Task>(`/api/core/tasks/${id}`),
  submit: (request: string, options: any, title?: string) => send<Task>("POST", "/api/core/tasks", { request, options, title }),
  action: (id: string, a: "pause" | "resume" | "retry" | "cancel") => send<{ ok: boolean; task: string }>("POST", `/api/core/tasks/${id}/${a}`),
  remove: (id: string) => send("DELETE", `/api/core/tasks/${id}`),
  undo: (id: string, idx: number) => send<any>("POST", `/api/core/tasks/${id}/steps/${idx}/undo`),
  decide: (aid: string, decision: "once" | "always" | "deny") => send("POST", `/api/core/approvals/${aid}`, { decision }),
  approvals: () => call<{ approvals: Approval[] }>("/api/core/approvals"),
  providers: () => call<{ providers: any[]; detected: any[]; local_only: boolean }>("/api/core/providers"),
  addProvider: (name: string, url: string, kind: "openai" | "ollama") => send("POST", "/api/core/providers", { name, url, kind }),
  removeProvider: (id: string) => send("DELETE", `/api/core/providers/${id}`),
  models: (refresh = false) => call<{ models: RegModel[]; providers: Record<string, any>; errors: Record<string, string>; server: any }>(`/api/core/models${refresh ? "?refresh=true" : ""}`),
  patchModel: (p: { key: string; enabled?: boolean; caps_add?: string[]; caps_remove?: string[]; note?: string }) => send("PATCH", "/api/core/models", p),
  load: (key: string, ctx?: number) => send<any>("POST", "/api/core/models/load", { key, ctx }),
  unload: (key: string) => send<any>("POST", "/api/core/models/unload", { key }),
  roles: () => call<{ roles: RoleRow[] }>("/api/core/roles"),
  pin: (role: string, key: string | null) => send<any>("PUT", "/api/core/roles", { role, key }),
  hardware: () => call<any>("/api/core/hardware"),
  benchmarks: () => call<{ latest: Record<string, any>; runs: any[] }>("/api/core/benchmarks"),
  benchStart: (models: string[]) => send<{ job_id: string }>("POST", "/api/core/benchmarks", { models }),
  memory: (root?: string | null) => call<{ notes: any[]; user: any[]; index: any[] }>(`/api/core/memory${root ? `?root=${encodeURIComponent(root)}` : ""}`),
  addNote: (text: string, root: string | null, kind = "note") => send("POST", "/api/core/memory/notes", { text, root, kind, scope: "project" }),
  editNote: (id: string, text: string) => send("PATCH", `/api/core/memory/notes/${id}`, { text }),
  deleteNote: (id: string) => send("DELETE", `/api/core/memory/notes/${id}`),
  search: (q: string, root?: string | null) => call<{ hits: any[] }>(`/api/core/memory/search?q=${encodeURIComponent(q)}${root ? `&root=${encodeURIComponent(root)}` : ""}`),
  index: (root: string) => send<any>("POST", "/api/core/index", { root }),
  skills: () => call<{ skills: any[]; folder: string }>("/api/core/skills"),
  skill: (id: string) => call<{ id: string; text: string }>(`/api/core/skills/${id}`),
  skillEnable: (id: string, on: boolean) => send("POST", `/api/core/skills/${id}/enable`, { on }),
  skillPlan: (repo: string, name: string) => send<any>("POST", "/api/core/skills/plan", { repo, name }),
  skillInstall: (repo: string, name: string) => send<any>("POST", "/api/core/skills/install", { repo, name, confirm: true }),
  branch: (cid: string, mid: string) => send<{ id: string }>("POST", `/api/core/conversations/${cid}/branch`, { message_id: mid }),
};

/** Server-sent events of one task, replayed from `after` and then live. Returns a stop function. */
export function taskEvents(id: string, after: number, on: (e: TaskEvent) => void, onEnd?: () => void): () => void {
  const es = new EventSource(`/api/core/tasks/${id}/events?after=${after}`);
  es.onmessage = (m) => {
    try {
      const e = JSON.parse(m.data) as TaskEvent;
      if (e.type === "end") { es.close(); onEnd?.(); return; }
      if (e.type !== "ping") on(e);
    } catch { /* ignore a broken line */ }
  };
  es.onerror = () => { es.close(); onEnd?.(); };
  return () => es.close();
}

export const AGENT_LABEL: Record<string, string> = { main: "Main", reasoning: "Reasoning", coding: "Coding", research: "Research", vision: "Vision", threed: "3D", qa: "QA" };
export const STATUS_TONE: Record<string, "ok" | "warn" | "bad" | "mute" | "gold"> = {
  done: "ok", incomplete: "warn", failed: "bad", cancelled: "mute", interrupted: "warn", paused: "mute", waiting: "gold", running: "gold", queued: "mute",
  pass: "ok", partial: "warn", fail: "bad", unverified: "mute", unclear: "warn", skipped: "mute", pending: "mute",
};
