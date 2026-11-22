"""PromptContextCompiler: builds the context package for every chat answer and every picture edit.

A request never goes out as "just the latest message" when the work depends on earlier context. The package holds the current
request, the original upload, the latest accepted / generated picture, pinned instructions, earlier corrections, the summary of
older messages, the workflow stage and the model settings. Pictures are attached as real image inputs (Ollama `images`, H3
`<Picture n>` inputs), never only named in the text, and each package reports exactly which files were attached.
"""
import base64
import io
import json
from pathlib import Path

from PIL import Image

from .. import db
from . import context, memory, refimages, tokens, versions

MAX_CHAT_PICTURES = 3


# ------------------------------------------------------------------ chat pictures -> project memory
def sync_conversation(cid: str) -> dict:
    """Register this chat's uploads (originals) and generated pictures in its project, once each. Idempotent."""
    p = memory.for_conversation(cid)
    pid = p["id"]
    for m in db.list_messages(cid):
        for aid in m["meta"].get("attachments") or []:
            a = db.get_asset(aid)
            if a and Path(a["path"]).is_file() and not refimages.by_asset(pid, aid):
                try:
                    memory.add_original(pid, a["path"], aid, m["content"] if m["role"] == "user" else "")
                except Exception:
                    pass
        for it in m["meta"].get("media") or []:
            aid = it.get("asset_id")
            a = db.get_asset(aid) if aid and it.get("type") == "image" else None
            if not a or not Path(a["path"]).is_file() or refimages.by_asset(pid, aid):
                continue
            ctx = m["meta"].get("context") or {}
            srcs = [x.get("image_id") for x in ctx.get("pictures") or [] if x.get("image_id")]
            meta = a.get("meta") or {}
            try:
                versions.add(pid, "chat", Path(a["path"]).read_bytes(), role="generated", status="generated",
                             prompt=ctx.get("prompt") or meta.get("prompt") or "", user_prompt=ctx.get("request") or meta.get("prompt") or "",
                             model=meta.get("engine") or "", seed=meta.get("seed"), settings=ctx.get("settings") or {},
                             parent_id=srcs[0] if srcs else None, sources=srcs, asset_id=aid, register_asset=False,
                             job_id=ctx.get("job_id"))
                memory.event(pid, "generation", f"picture generated: {it.get('prompt') or meta.get('prompt') or ''}"[:300], {"asset": aid})
            except Exception:
                pass
    return p


def picture_refs(pid: str) -> list[tuple[str, dict]]:
    """The pictures every request in this project should carry, most important first, without duplicates (same sha256)."""
    out, seen = [], set()

    def add(label, img):
        if img and img["sha256"] not in seen and Path(img["path"]).is_file():
            seen.add(img["sha256"])
            out.append((label, img))
    origs = memory.originals(pid)
    if origs:
        add("the original reference the user uploaded (primary design reference)", origs[0])
    acc = memory.latest_accepted(pid)
    if acc and acc["role"] != "original":
        add(f"the latest picture the user ACCEPTED (version {acc['version']}, {acc['model'] or 'generated'})", acc)
    gen = memory.latest_generated(pid)
    if gen:
        add(f"the latest generated picture (version {gen['version']}, not accepted yet)" if not acc or acc["id"] != gen["id"]
            else "the latest generated picture", gen)
    if len(origs) > 1:
        add("the newest picture the user uploaded", origs[-1])
    return out


def b64(path: str, max_side: int = 1024) -> tuple[str, tuple[int, int]]:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        return base64.b64encode(buf.getvalue()).decode(), im.size


# ------------------------------------------------------------------ Demon chat
def _memory_block(p: dict, pics: list[dict], pinned: list[dict], summary: dict | None) -> str:
    st = p.get("state") or {}
    lines = ["## Project memory (stored on this PC; it is the source of truth for this conversation)",
             f"Project: {p['name']}." + (f" Workflow stage: {st['stage']}." if st.get("stage") else "")]
    if pics:
        lines.append("Pictures attached to the user's latest message, in this order:")
        lines += [f"- Picture {k}: {x['label']} ({x['file']}, {x['width']}x{x['height']})" for k, x in enumerate(pics, 1)]
        lines.append("Work on the same object as these pictures. Do not invent a different design.")
    if pinned:
        lines.append("Pinned instructions (always apply, never drop):")
        lines += [f"- {i['text']}" for i in pinned]
    if summary:
        lines.append("Summary of the earlier part of this conversation (the messages themselves are stored, not sent):")
        lines.append(context.summary_text(summary))
    return "\n".join(lines)


def _chat_messages(system: str, hist: list[dict], pics: list[dict]) -> list[dict]:
    from ..main import _media_note
    msgs = [{"role": "system", "content": system}]
    last_user = max((i for i, m in enumerate(hist) if m["role"] == "user"), default=-1)
    for i, m in enumerate(hist):
        content = (m["content"] or "").strip()
        note = _media_note(m["meta"])
        if note:
            content = (content + " " + note).strip()
        if not content and m["role"] == "assistant":
            continue
        d = {"role": m["role"], "content": content or "(image)"}
        if i == last_user and pics:
            d["images"] = [x["b64"] for x in pics]
        msgs.append(d)
    return msgs


async def compile_chat(cid: str, model: str, num_ctx: int, system: str, think: bool = False, tools: list | None = None) -> tuple[list[dict], dict]:
    """Messages for Ollama + a report of what is in them. Compacts older history (stored summary) when the budget is exceeded."""
    p = sync_conversation(cid)
    pid = p["id"]
    hist_all = [m for m in db.list_messages(cid) if m["role"] in ("user", "assistant")]
    last_user = next((m for m in reversed(hist_all) if m["role"] == "user"), None)
    # pictures: this message's own uploads first, then the project's references; each file once
    pics, seen = [], set()
    own = [refimages.by_asset(pid, a) for a in ((last_user or {}).get("meta", {}).get("attachments") or [])]
    has_pictures = bool(memory.images(pid))
    refs = [("attached to this message", x) for x in own if x] + (picture_refs(pid) if has_pictures else [])
    for label, img in refs:
        if img["sha256"] in seen or len(pics) >= MAX_CHAT_PICTURES:
            continue
        seen.add(img["sha256"])
        data, size = b64(img["path"])
        pics.append({"label": label, "file": Path(img["path"]).name, "image_id": img["id"], "sha256": img["sha256"],
                     "width": size[0], "height": size[1], "b64": data})
    tool_tokens = tokens.count(json.dumps(tools), model)[0] + tokens.TOOLS_TEMPLATE if tools else 0
    limit = context.budget(num_ctx)
    summary = memory.latest_summary(pid)
    compactions = []
    for _ in range(3):
        p = memory.get(pid)
        hist = context.history_after(cid, summary)
        sysmsg = system + "\n\n" + _memory_block(p, pics, memory.instructions(pid), summary)
        msgs = _chat_messages(sysmsg, hist, pics)
        cnt = tokens.count_messages(msgs, model, think)
        used = cnt["tokens"] + tool_tokens
        if used <= limit * context.COMPACT_AT or len(hist) <= 2:
            break
        keep = context.KEEP_RECENT if len(hist) > context.KEEP_RECENT else 2
        old = hist[:-keep]
        if not old:
            break
        for m in old:   # rules the user stated are pinned word for word before their messages are summarised
            if m["role"] == "user":
                for c in context.extract_constraints(m["content"]):
                    memory.add_instruction(pid, c, "auto: kept word for word when older messages were summarised")
        prev = [{"role": "system", "content": "Summary of the part before this:\n" + context.summary_text(summary)}] if summary else []
        s = await context.summarise(model, prev + [{"role": m["role"], "content": m["content"]} for m in old], num_ctx)
        n, _ = tokens.count(json.dumps(s), model)
        summary = memory.add_summary(pid, old[-1]["id"], old[-1]["created"], json.dumps(s, ensure_ascii=False), n, model)
        compactions.append({"messages": len(old), "summary_tokens": n, "before": used})
    report = {"project": pid, "model": model, "num_ctx": num_ctx, "budget": limit, "tokens": used, "exact": cnt["exact"],
              "text_tokens": cnt["text_tokens"], "image_tokens": cnt["image_tokens"], "tool_tokens": tool_tokens,
              "messages_sent": len(msgs) - 1, "messages_total": len(hist_all), "summary": bool(summary),
              "pictures": [{k: v for k, v in x.items() if k != "b64"} for x in pics], "pinned": len(memory.instructions(pid)),
              "compacted": compactions, "over_budget": used > limit}
    memory.update_state(pid, context=report, active_model=model)
    if compactions:
        memory.event(pid, "decision", f"context compacted before answering: {sum(c['messages'] for c in compactions)} older messages summarised")
    return msgs, report


# ------------------------------------------------------------------ picture edits
def compile_image_edit(cid: str, request: str, ref_asset: str, max_pictures: int = 3) -> dict:
    """<Picture 1> = the picture being edited, <Picture 2> = the original upload, <Picture 3> = the accepted version, each once,
    plus the earlier corrections and pinned rules written into the instruction."""
    p = sync_conversation(cid)
    pid = p["id"]
    cur = refimages.by_asset(pid, ref_asset)
    if not cur:
        a = db.get_asset(ref_asset)
        cur = memory.add_original(pid, a["path"], ref_asset, request) if a else None
    pics, seen = [], set()

    def add(img, label):
        if img and img["sha256"] not in seen and len(pics) < max_pictures and Path(img["path"]).is_file():
            seen.add(img["sha256"])
            pics.append({"n": len(pics) + 1, "label": label, "image_id": img["id"], "asset_id": img["asset_id"], "file": Path(img["path"]).name,
                         "path": img["path"], "sha256": img["sha256"]})
    add(cur, "the picture to edit")
    origs = memory.originals(pid)
    add(origs[0] if origs else None, "the original reference the user uploaded")
    add(memory.latest_accepted(pid), "the version the user accepted")
    lines = [f"Edit <Picture 1>, {pics[0]['label'] if pics else 'the picture'}."]
    for x in pics[1:]:
        lines.append(f"<Picture {x['n']}> is {x['label']}: keep the object's design, proportions, structure, materials and colours consistent with it.")
    earlier = [i["user_prompt"] for i in memory.images(pid, role="generated") if i["user_prompt"]][-4:]
    if earlier:
        lines.append("Earlier changes the user asked for, which must stay applied: " + " | ".join(e[:200] for e in earlier))
    pinned = [i["text"] for i in memory.instructions(pid)]
    if pinned:
        lines.append("Project rules: " + " | ".join(pinned[:8]))
    lines.append(f"Change now: {request}")
    lines.append("Change only what is asked. Keep everything else in <Picture 1> as it is: the same object, design, proportions, "
                 "text and logos, materials, colours and lighting. Do not redesign it or turn it into a different object.")
    for c in context.extract_constraints(request):
        memory.add_instruction(pid, c, "auto: from your message")
    pkg = {"project": pid, "request": request, "prompt": "\n".join(lines), "pictures": [{k: v for k, v in x.items() if k != "path"} for x in pics],
           "picture_assets": [x["asset_id"] for x in pics]}
    memory.event(pid, "correction", f"edit requested: {request}"[:300], {"pictures": [x["file"] for x in pics]})
    return pkg
