// 3D Asset Pipeline (docs/pipeline): API client for /api/pipeline.

async function j<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  if (!r.ok) {
    let d: unknown = r.statusText;
    try { d = (await r.json()).detail ?? d; } catch { /* ignore */ }
    throw new Error(typeof d === "string" ? d : JSON.stringify(d));
  }
  return r.json();
}
const post = <T,>(url: string, body?: unknown) =>
  j<T>(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

export type PCheck = { name: string; value: unknown; limit: string; passed: boolean; gate?: boolean; note?: string };
export type PFile = { role: string; name: string; path: string; sha256: string; bytes: number };
export type PVersion = {
  id: string; project_id: string; stage: string; kind: string; number: number; parent_id: string | null; inputs: string[]; files: PFile[];
  provider: string; model: string; settings: Record<string, any>; status: string; approved: boolean; stale: string; run_id: string | null;
  summary: string; created: number; current?: boolean; group?: string;
  validation?: { passed: boolean; checks: PCheck[]; created: number; report?: Record<string, any> } | null;
  compare?: { checks: PCheck[]; created: number };
};
export type PRepairPlan = { version: { id: string; kind: string; number: number } | null; plan: { op: string; reason: string }[];
  unrepairable: string[]; note: string };
export type PHist = { state: string; ts: number; note: string };
export type PRun = {
  id: string; stage: string; state: string; label: string; attempt: number; provider: string; settings: Record<string, any>; inputs: string[];
  outputs: string[]; job_id: string | null; error: string; history: PHist[]; retry_of: string | null; created: number;
  job?: { id: string; status: string; progress: number; message: string; stage: number; stages: string[] } | null;
};
export type PProvider = { key: string; stage: string; title: string; local: boolean; available: boolean; reason: string; editor?: boolean };
export type PRigCheck = { riggable: boolean; type: string; pose: string; reasons: string[]; warnings: string[]; symmetry: number; facing: string;
  legs_apart: boolean; height_m: number; version: { id: string; kind: string; number: number } };
export type PTextureEdit ={ view: string; box: [number, number, number, number]; prompt: string; feather?: number };
export type PStage = {
  stage: string; title: string; required: boolean; description: string; makes: string | null; needs: string[]; takes: string[];
  latest_run: PRun | null; runs: Pick<PRun, "id" | "state" | "label" | "attempt" | "provider" | "created" | "error" | "outputs">[];
  versions: PVersion[]; ready: boolean; blocked_by: string[]; providers: PProvider[];
};
export type PSpec = {
  project_id: string; name: string; category: string; input_mode: string; target: string; topology: string; poly_budget: number | null;
  texture: string; segmentation: boolean; rig: boolean; spec: Record<string, any>; spec_model: string;
};
export type PProject = { id: string; name: string; kind: string; created: number; updated: number; state: Record<string, any>; spec: PSpec | null };
export type PDetail = { project: PProject; current: Record<string, string>; stages: PStage[]; inspected: Record<string, string>;
  events: { id: number; ts: number; kind: string; text: string }[] };
export type PSubjects = { count: number; method: string; width: number; height: number; url: string; asset_id: string;
  subjects: { box: [number, number, number, number]; share: number }[] };
export type PTripo = { enabled: boolean; has_key: boolean; local_only: boolean; available: boolean; reason: string };
export type PNew = { name: string; category: string; input_mode: string; target: string; topology: string; poly_budget: number | null;
  texture: string; segmentation: boolean; rig: boolean };

export const ACTIVE = new Set(["PENDING", "RUNNING", "VALIDATING"]);

export const pipeline = {
  stages: () => j<{ categories: string[]; targets: string[]; input_modes: string[] }>("/api/pipeline/stages"),
  projects: () => j<PProject[]>("/api/pipeline/projects"),
  create: (b: PNew) => post<PProject>("/api/pipeline/projects", b),
  project: (pid: string) => j<PDetail>(`/api/pipeline/projects/${pid}`),
  spec: (pid: string, force = false) => post<{ spec: PSpec; reused: boolean; model?: string; tokens?: number }>(`/api/pipeline/projects/${pid}/spec${force ? "?force=true" : ""}`),
  run: (pid: string, stage: string, b: { provider?: string; settings?: Record<string, unknown>; variants?: number; override?: boolean }) =>
    post<PRun | { runs: PRun[] }>(`/api/pipeline/projects/${pid}/stages/${stage}/run`, b),
  retry: (rid: string) => post<PRun>(`/api/pipeline/runs/${rid}/retry`),
  approve: (vid: string, note = "") => post<unknown>(`/api/pipeline/versions/${vid}/approve`, { note }),
  reject: (vid: string, note = "") => post<unknown>(`/api/pipeline/versions/${vid}/reject`, { note }),
  subjects: (asset_id: string) => post<PSubjects>("/api/pipeline/subjects", { asset_id }),
  repairPlan: (pid: string) => j<PRepairPlan>(`/api/pipeline/projects/${pid}/repair-plan`),
  partsEdit: (vid: string, ops: Record<string, unknown>[]) => post<PRun>(`/api/pipeline/versions/${vid}/parts-edit`, { ops }),
  textureEdit: (vid: string, b: PTextureEdit) => post<PRun>(`/api/pipeline/versions/${vid}/texture-edit`, b),
  compare: (vid: string) => post<{ id: string; status: string }>(`/api/pipeline/versions/${vid}/compare`),
  rigCheck: (pid: string) => post<PRigCheck>(`/api/pipeline/projects/${pid}/rig-check`),
  mesh2motion: (pid: string) => post<{ character: string; version: string; url: string }>(`/api/pipeline/projects/${pid}/mesh2motion`),
  characters: () => j<{ characters: { id: string; name: string }[] }>("/api/characters"),
  character: (cid: string) => j<{ id: string; name: string; motions: { id: string; name: string; source: string }[] }>(`/api/characters/${cid}`),
  tripo: () => j<PTripo>("/api/pipeline/tripo"),
  setTripo: (b: { enabled?: boolean; key?: string; remove_key?: boolean }) => post<PTripo>("/api/pipeline/tripo", b),
  file: (vid: string, role: string) => `/api/pipeline/versions/${vid}/file/${role}`,
};
