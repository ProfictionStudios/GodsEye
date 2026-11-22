// All Sides (3D Generate menu) and project memory (chats + All Sides): API client.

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

export type AsView = "front" | "back" | "left" | "right" | "top" | "bottom";
export const VIEWS: AsView[] = ["front", "back", "left", "right", "top", "bottom"];
export type AsChecks = {
  problems?: string[]; warnings?: string[]; original?: boolean;
  pictures?: { n: number; label: string; file: string; connected: boolean }[];
  demon?: { model?: string; missing?: string[]; extra_parts?: string[]; differences?: string[]; camera?: string | null; same_object?: boolean; skipped?: string;
    components?: { name: string; visible?: boolean; status?: "visible" | "occluded" | "missing"; note?: string }[] };
  measured?: { sharpness_vs_original?: number | null; colour_similarity?: number; width?: number; height?: number; touches?: string[] };
  impact?: { structural_change?: boolean; affects_views?: string[]; explanation?: string; skipped?: string };
};
export type AsImage = {
  id: string; version: number; role: string; url: string | null; file: string; width: number; height: number; sha256: string;
  model: string; request: string; seed: number | null; created: number; parent_id: string | null; problems?: string[] | null;
  prompt?: string; sources?: string[]; settings?: Record<string, unknown>; checks?: AsChecks;
};
export type AsSetting = { supported: boolean; kind?: "int" | "float" | "bool" | "choice"; min?: number; max?: number; step?: number; choices?: number[];
  default?: unknown; maps_to?: string; help?: string; why?: string };
export type AsJob = { id: string; status: string; progress: number; message: string; error: string | null; op: string; view: string | null;
  position: number | null; stage: number; stages: string[] };
export type AsComponent = { name: string; look?: string; views: Record<AsView, string> };
export type AsModel = { job: string; name: string; status: string; progress?: number; message?: string; error?: string | null; model_name?: string; triangles?: number;
  sent: Record<string, { version: number; file: string; sha256: string }>;
  views_check?: { all_four_used: boolean; views_given_to_job?: string[]; views_drawn_by_job?: string[]; asset_ids_match_approved_versions: boolean } | null;
  route?: string; carve?: { error?: string; rejected?: string; removed_area_share?: number; views_used?: string[] } | null };
export type AsSlot = { status: string; status_label: string; note: string; current: AsImage | null; approved_id: string | null; versions: AsImage[] };
export type AsState = {
  project: { id: string; name: string; created: number; updated: number };
  state: { stage?: string; prompt?: string; object?: string; original_view?: string; original_seen_as?: string | null; use_original?: boolean; engine?: string;
    settings?: Record<string, unknown>; components?: AsComponent[]; seed?: number };
  original: AsImage | null;
  views: Record<AsView, AsSlot>;
  all_approved: boolean; jobs: AsJob[]; paused: boolean; models: AsModel[];
  comparisons: Record<string, { score: number | null; yaw: number; method: string; verdict?: { status: string; pass_score: number; pass_view: number; weak_views: string[] };
    views: Record<string, { iou?: number; diff?: string; used_for_3d?: boolean; error?: string }> }>;
  engine: { key: string; name: string; max_pictures: number; settings: Record<string, AsSetting> };
  instructions: { id: string; text: string; source: string }[];
  history: { id: number; ts: number; kind: string; text: string }[];
  limits: { reconstruction: string; used_for_3d: string[]; checked_only: string[] };
  parts_route: { id: string; name?: string; missing?: boolean; parts?: number; approved_parts?: number; part_meshes?: number; parts_status?: string;
    assembled?: { job: string; status?: string; name?: string; triangles?: number; score?: number | null; views?: Record<string, number> }[] } | null;
};
const asP = (id: string) => `/api/allsides/projects/${id}`;
export const allsides = {
  settings: () => j<AsState["engine"]>("/api/allsides/settings"),
  list: () => j<{ id: string; name: string; updated: number; stage?: string; original: AsImage | null; approved: number; drawn: number }[]>("/api/allsides/projects"),
  create: (b: { asset_id: string; prompt: string; name?: string; original_view?: string; use_original?: boolean; settings?: Record<string, unknown> }) =>
    post<AsState>("/api/allsides/projects", b),
  get: (id: string) => j<AsState>(asP(id)),
  update: (id: string, b: Record<string, unknown>) =>
    j<AsState>(asP(id), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }),
  generate: (id: string, b: { settings?: Record<string, unknown>; only_missing?: boolean; views?: AsView[] }) => post<AsJob>(`${asP(id)}/generate`, b),
  partsList: (id: string) => post<AsJob>(`${asP(id)}/parts-list`),
  correct: (id: string, view: AsView, request: string, mode: "fix" | "redraw" = "fix", settings?: Record<string, unknown>) =>
    post<AsJob>(`${asP(id)}/views/${view}/correct`, { request, mode, settings: settings || {} }),
  action: (id: string, view: AsView, action: "approve" | "unapprove" | "needs-correction" | "restore" | "replace",
           b: { image_id?: string; asset_id?: string; note?: string } = {}) => post<AsState>(`${asP(id)}/views/${view}/${action}`, b),
  approveAll: (id: string) => post<AsState>(`${asP(id)}/approve-all`),
  model: (id: string, b: Record<string, unknown>) => post<AsJob>(`${asP(id)}/model`, b),
  compare: (id: string, model: string) => post<AsJob>(`${asP(id)}/compare`, { model }),
  partsRoute: (id: string) => post<{ refstudio: string; name: string }>(`${asP(id)}/parts-route`),
};

export type PmImage = { id: string; version: number; role: string; url: string | null; file: string; width: number; height: number; sha256: string;
  model: string; request: string; created: number; slot?: string };
export type CtxReport = { project?: string; model?: string; num_ctx: number; budget: number; tokens: number; exact: boolean; text_tokens: number;
  image_tokens: number; tool_tokens: number; messages_sent: number; messages_total: number; summary: boolean; pinned: number; over_budget: boolean;
  compacted: { messages: number }[]; pictures: { label: string; file: string; width: number; height: number }[]; error?: string };
export type PmPanel = {
  project: { id: string; name: string; kind: string; conversation_id: string | null; created: number; updated: number };
  state: { stage?: string; active_model?: string; context?: CtxReport }; settings: { context_preset?: string };
  originals: PmImage[]; latest: PmImage[]; approved: PmImage[];
  slots: Record<string, { status: string; current_id: string | null; approved_id: string | null }>;
  instructions: { id: string; text: string; source: string; created: number }[];
  summary: { text: string; tokens: number; upto_ts: number; model: string } | null;
  history: { id: number; ts: number; kind: string; text: string }[]; images_total: number; storage: string; database: string;
};
export type CtxPresets = { model: string; model_max: number | null; gpu_max: number; budget_gb: number; chosen: string | null; default_tokens: number;
  combined_mode: boolean; presets: { key: string; label: string; tokens: number; use: string; available: boolean; on_gpu?: boolean | null; reason: string; need_gb: number | null }[] };
const pmP = (id: string) => `/api/projects/${id}`;
export const pm = {
  forChat: (cid: string) => j<PmPanel>(`/api/projects/by-conversation/${cid}`),
  get: (id: string) => j<PmPanel>(pmP(id)),
  list: (kind?: string) => j<{ id: string; name: string; kind: string; updated: number; images: number; conversation_id: string | null }[]>(`/api/projects${kind ? `?kind=${kind}` : ""}`),
  pin: (id: string, text: string) => post(`${pmP(id)}/instructions`, { text }),
  unpin: (id: string, iid: string) => j(`${pmP(id)}/instructions/${iid}`, { method: "DELETE" }),
  accept: (id: string, iid: string) => post<PmPanel>(`${pmP(id)}/images/${iid}/accept`),
  save: (id: string) => post<{ saved: boolean; snapshot: string; images: number; damaged_images: string[] }>(`${pmP(id)}/save`),
  exportUrl: (id: string) => `${pmP(id)}/export`,
  remove: (id: string, withChat: boolean) =>
    j<{ files_removed: number; rows: Record<string, number>; conversation_deleted: boolean }>(`${pmP(id)}?delete_conversation=${withChat}`, { method: "DELETE" }),
  presets: (model: string, cid?: string) => j<CtxPresets>(`/api/context/presets?model=${encodeURIComponent(model)}${cid ? `&conversation_id=${cid}` : ""}`),
  setPreset: (cid: string, preset: string, model: string) => post(`/api/conversations/${cid}/context`, { preset, model }),
};
