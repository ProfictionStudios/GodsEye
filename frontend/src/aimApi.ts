// AI Agent Manager + 3D Generation Model Manager client (backend: backend/app/aimanager). Keys are sent once to be encrypted on the
// PC (Windows DPAPI) and are never read back: the backend only says whether one is saved.

async function call<T = any>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const text = await r.text();
  let body: any = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!r.ok) throw new Error((body && (body.detail || body.error)) || `${r.status} ${r.statusText}`);
  return body as T;
}
const post = <T = any>(url: string, data?: any) => call<T>(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data ?? {}) });

export type ProviderCfg = { model: string; endpoint: string; context: number | null; max_tokens: number | null; temperature: number | null; timeout: number; retries: number; permissions: "per_request" | "read_only" };
export interface Provider {
  id: string; name: string; vendor: string; type: "ollama" | "cli" | "openai"; cloud: boolean | null; cloud_note?: string | null; custom?: boolean;
  endpoint?: string; needs_key?: boolean; installed: boolean; connected: boolean | null; version?: string | null; path?: string | null; install?: string | null;
  auth: { state: string; detail?: string | null }; models: string[]; enabled: boolean; key_set?: boolean; active: boolean; default: boolean; blocked: boolean;
  config: ProviderCfg; usage?: { runs: number; ok: number; failed: number; seconds: number; tokens_in: number; tokens_out: number; last?: { time: number; ok: boolean; error?: string | null } } | null;
  last_test?: { time: number; ok: boolean; error?: string | null; seconds: number } | null; model_note?: string | null; cli_default_model?: string | null; error?: string | null;
}
export interface AimSettings { active: string; default: string; local_only: boolean; auto_routing: boolean; fallback: boolean; routing: Record<string, string>; custom: any[] }
export interface RoutingTable {
  auto_routing: boolean; fallback: boolean;
  agent_tasks: { task: string; name: string; rule: string; match?: string | null; override: string | null; override_name: string | null }[];
  fixed_tasks: { task: string; name: string; backend: string }[];
}
export interface AgentsState { settings: AimSettings; providers: Provider[]; routing: RoutingTable; unsupported?: { id: string; name: string; provider: string; why: string }[] }

export interface Model3D {
  id: string; name: string; vendor: string; version: string; architecture: string; inputs: string; multiview: boolean; outputs: string; texture: string; pbr: string;
  segmentation: string; license: string; windows: string; native: boolean; integrated: boolean; roles: string[]; vram: string; measured?: string | null;
  size_note?: string; test_note?: string; files: { folder: string; file: string; size_gb: number; present: boolean; where: string; repo: string; path: string }[];
  installed: boolean; download_gb: number; default_for: string[]; can_download: boolean;
  download?: { state: string; file: string | null; done_gb: number; total_gb: number; error: string | null; speed_mbs: number | null } | null;
}
export interface Models3DState { models: Model3D[]; defaults: Record<string, string>; disk: { folder: string; free_gb: number; total_gb: number }; davency: string; benchmarks: any }

export const aim = {
  agents: () => call<AgentsState>("/api/aim/agents"),
  settings: (p: Partial<Pick<AimSettings, "local_only" | "auto_routing" | "fallback">>) => post<AgentsState>("/api/aim/settings", p),
  config: (id: string, cfg: Partial<ProviderCfg>) => post<ProviderCfg>(`/api/aim/providers/${id}/config`, cfg),
  key: (id: string, key: string) => post(`/api/aim/providers/${id}/key`, { key }),
  test: (id: string) => post<{ ok: boolean; reply?: string; model?: string; models?: number; error?: string; seconds: number }>(`/api/aim/providers/${id}/test`),
  models: (id: string) => call<{ models: string[] }>(`/api/aim/providers/${id}/models`),
  active: (id: string, asDefault = false) => post<AgentsState>(`/api/aim/providers/${id}/active`, { default: asDefault }),
  enable: (id: string, on: boolean) => post<AgentsState>(`/api/aim/providers/${id}/enable`, { on }),
  disconnect: (id: string) => post<AgentsState & { note: string }>(`/api/aim/providers/${id}/disconnect`),
  install: (id: string) => post<{ ok: boolean; output: string; next?: string }>(`/api/aim/providers/${id}/install`, { confirm: true }),
  addCustom: (name: string, endpoint: string, needs_key: boolean) => post<AgentsState>("/api/aim/custom", { name, endpoint, needs_key }),
  removeCustom: (id: string) => call<AgentsState>(`/api/aim/custom/${id}`, { method: "DELETE" }),
  routing: (map: Record<string, string | null>) => post<RoutingTable>("/api/aim/routing", map),
  preview: (text: string) => post<{ task: string; task_name: string; provider: string; how: string; reason: string; available: boolean }>("/api/aim/routing/preview", { text }),
  models3d: () => call<Models3DState>("/api/aim/models3d"),
  plan: (id: string) => call<{ name: string; files: { file: string; folder: string; size_gb: number; source: string }[]; download_gb: number; free_gb: number; free_after_gb: number; folder: string; fits: boolean; license: string; vram: string }>(`/api/aim/models3d/${id}/plan`),
  download: (id: string) => post(`/api/aim/models3d/${id}/download`, { confirm: true }),
  cancel: (id: string) => post(`/api/aim/models3d/${id}/cancel`),
  verify: (id: string) => post<{ ok: boolean; files: { file: string; ok: boolean; problem?: string | null; note?: string | null; sha256?: string }[] }>(`/api/aim/models3d/${id}/verify`),
  remove: (id: string) => post<{ removed: string[]; freed_gb: number; kept_shared: string[] }>(`/api/aim/models3d/${id}/remove`, { confirm: true }),
  setDefault: (role: string, model: string) => post("/api/aim/models3d/default", { role, model }),
  gpu: () => call<any>("/api/aim/gpu"),
  unload: (target: "demon" | "davency") => post<{ ok: boolean; note: string; unloaded?: string[] }>("/api/aim/gpu/unload", { target }),
  bench: () => call<any>("/api/aim/benchmark"),
  benchStart: (p: { asset_id?: string; views?: Record<string, string>; models: string[]; seed?: number; label?: string }) => post<{ job: string }>("/api/aim/benchmark", p),
};
