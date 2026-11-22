"""Which model serves each agent role, and why.

- A role pinned by the user (settings.json "core"."roles") must be installed, enabled and capable; otherwise RoleError says what is
  wrong. Nothing is swapped silently.
- Automatic: the measured benchmark scores of the role's dimensions when the model has been benchmarked (core/llmbench.py), else a
  stated heuristic (newer generation and more parameters first; MoE ranks below dense of similar size). Models that do not fit on the
  GPU at the role's context rank lower, and the reason says so.
- QA is independent: it prefers a model other than the one whose work it checks. When only one suitable model exists, the
  decision is marked self_review=True and the report says the check is weaker.
"""
from __future__ import annotations

from . import providers as P, registry

ROLES: dict[str, dict] = {
    "main":      {"name": "Main assistant", "needs": ["tools"], "ctx": 32768, "weights": {"instruction": .35, "tools": .25, "reasoning": .2, "speed": .2}},
    "reasoning": {"name": "Reasoning", "needs": ["thinking"], "ctx": 32768, "weights": {"reasoning": .7, "instruction": .1, "context": .2}},
    "coding":    {"name": "Coding", "needs": ["tools"], "ctx": 65536, "weights": {"coding": .6, "tools": .25, "reasoning": .15}},
    "research":  {"name": "Research", "needs": ["tools"], "ctx": 32768, "weights": {"tools": .35, "instruction": .25, "context": .25, "reasoning": .15}},
    "vision":    {"name": "Vision", "needs": ["vision"], "ctx": 16384, "weights": {"vision": .8, "instruction": .2}},
    "threed":    {"name": "3D specialist", "needs": ["tools", "vision"], "ctx": 32768, "weights": {"vision": .4, "tools": .4, "instruction": .2}},
    "qa":        {"name": "Quality assurance", "needs": [], "ctx": 32768, "weights": {"reasoning": .45, "coding": .35, "instruction": .2}, "independent": True},
    "prompt":    {"name": "Prompt enhancement", "needs": [], "ctx": 8192, "weights": {"instruction": .6, "speed": .4}},
    "summary":   {"name": "Summaries and compression", "needs": [], "ctx": 32768, "weights": {"instruction": .4, "speed": .4, "context": .2}},
    "embedding": {"name": "Embeddings (retrieval)", "needs": ["embedding"], "ctx": 8192, "weights": {}},
}
CAP_WORD = {"vision": "image input", "tools": "tool calling", "thinking": "thinking", "embedding": "embeddings"}


class RoleError(RuntimeError):
    pass


def pins() -> dict:
    return dict(P.core_settings().get("roles") or {})


def set_pin(role: str, key: str | None):
    if role not in ROLES:
        raise KeyError(role)
    p = pins()
    if key:
        p[role] = key
    else:
        p.pop(role, None)
    P.save_core({"roles": p})


def _lacks(m: dict, needs: list[str]) -> list[str]:
    return [c for c in needs if c not in (m.get("caps") or [])]


def heuristic(m: dict) -> float:
    """0-100 when nothing was measured: generation, size, dense over MoE (the same order the Models page uses)."""
    from .. import routing
    v = routing._version({"basename": None, "name": m["id"]})
    pb = m.get("param_b") or 0
    return round(max(0.0, min(100.0, v * 12 + min(pb, 40) * 0.8 - (8 if m.get("moe") else 0))), 1)


def measured(m: dict, weights: dict) -> float | None:
    b = (m.get("bench") or {}).get("scores") or {}
    if not weights or not all(k in b and b[k] is not None for k in weights):
        return None
    return round(sum(b[k] * w for k, w in weights.items()) / sum(weights.values()), 1)


def _fits(m: dict, ctx: int) -> bool | None:
    need = (m.get("vram_need_gb") or {})
    if m.get("gpu_ctx_max") is None:
        return None
    return int(m["gpu_ctx_max"] or 0) >= ctx


async def pick(role: str, exclude: list[str] | None = None, avoid_same_as: str | None = None) -> dict:
    """{"role", "key", "provider", "model", "reason", "evidence", "score", "fits_gpu", "self_review", "alternatives"}."""
    spec = ROLES[role]
    reg = await registry.refresh()
    models = [m for m in reg["models"] if m.get("enabled", True)]
    pin = pins().get(role)
    if pin:
        pid, mid = P.split_key(pin)
        m = next((x for x in reg["models"] if x["key"] == f"{pid}/{mid}"), None)
        if not m:
            why = reg["errors"].get(pid)
            raise RoleError(f"{spec['name']} is set to {pin}, which is not available" + (f" ({pid}: {why})" if why else " (not installed)") +
                            ". Pick another model or Automatic in Settings > Model Registry.")
        if not m.get("enabled", True):
            raise RoleError(f"{spec['name']} is set to {pin}, which is disabled in the Model Registry.")
        miss = _lacks(m, spec["needs"])
        if miss:
            raise RoleError(f"{pin} cannot be the {spec['name'].lower()} model: it has no {', '.join(CAP_WORD.get(x, x) for x in miss)}.")
        return {"role": role, "key": m["key"], "provider": m["provider"], "model": m["id"], "reason": "chosen by you in Settings > Model Registry",
                "evidence": "pinned", "score": measured(m, spec["weights"]), "fits_gpu": _fits(m, spec["ctx"]), "self_review": avoid_same_as == m["key"],
                "alternatives": []}
    cands = [m for m in models if not _lacks(m, spec["needs"]) and m["key"] not in (exclude or []) and (role == "embedding" or not m.get("embedding"))]
    if not cands:
        need = ", ".join(CAP_WORD.get(x, x) for x in spec["needs"]) or "text"
        extra = " An embedding model is not installed; retrieval uses keyword search (BM25) until one is." if role == "embedding" else ""
        raise RoleError(f"No enabled model can be the {spec['name'].lower()} model: it needs {need}.{extra}")
    rows = []
    # measured scores are compared only with measured scores: until every candidate has been benchmarked, all are ranked by the rule
    all_measured = all(measured(m, spec["weights"]) is not None for m in cands)
    for m in cands:
        s = measured(m, spec["weights"]) if all_measured else None
        ev = "benchmark" if s is not None else "heuristic"
        s = s if s is not None else heuristic(m)
        fits = _fits(m, spec["ctx"])
        adj = s - (25 if fits is False else 0) + heuristic(m) * 0.001   # equal scores: the newer / larger model first
        if spec.get("independent") and avoid_same_as and m["key"] == avoid_same_as:
            adj -= 1000   # never the executor's own model when another one can check its work
        rows.append((adj, s, ev, fits, m))
    rows.sort(key=lambda r: -r[0])
    adj, s, ev, fits, best = rows[0]
    some = any(measured(m, spec["weights"]) is not None for m in cands)
    measured_note = ("measured benchmark score" if ev == "benchmark" else
                     "not every model is benchmarked yet: ranked by generation and size" if some else "no benchmark yet: ranked by generation and size")
    reason = f"Automatic: best {spec['name'].lower()} model ({measured_note} {s:g})"
    if fits is False:
        reason += f"; it does not fit fully on the GPU at {spec['ctx']:,} tokens, so part of it runs from system RAM"
    self_review = bool(spec.get("independent") and avoid_same_as and best["key"] == avoid_same_as)
    if spec.get("independent") and avoid_same_as:
        reason += ("; it is the same model that did the work (no other suitable model), so this check is weaker" if self_review
                   else f"; a different model from the one that did the work ({avoid_same_as.split('/', 1)[-1]})")
    alts = [{"key": r[4]["key"], "score": r[1], "evidence": r[2], "fits_gpu": r[3]} for r in rows[1:4]]
    return {"role": role, "key": best["key"], "provider": best["provider"], "model": best["id"], "reason": reason, "evidence": ev, "score": s,
            "fits_gpu": fits, "self_review": self_review, "alternatives": alts, "ctx": spec["ctx"]}


async def table() -> list[dict]:
    out = []
    for r, spec in ROLES.items():
        row = {"role": r, "name": spec["name"], "needs": spec["needs"], "ctx": spec["ctx"], "pinned": pins().get(r)}
        try:
            row.update(await pick(r))
        except RoleError as e:
            row["error"] = str(e)
        out.append(row)
    return out
