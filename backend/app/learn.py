"""How Demon gets better with use - honestly.

The model's weights are NOT retrained (that needs a training run on a GPU and risks making it worse). Instead God's Eye
keeps a growing, local, editable knowledge base about you and feeds the relevant parts back into every chat:
  * durable facts / preferences / corrections extracted after each conversation (stored as memories)
  * folder (project) instructions and folder-only memories
  * answers you rated with a thumbs-up, reused as style examples for similar questions
  * an exportable JSONL of your liked Q/A pairs, if you ever want to fine-tune a model yourself
Everything stays on this PC under the God's Eye data folder and can be viewed or deleted.
"""
import json, re
import httpx
from . import config as C, db, jobs

EXTRACT_PROMPT = (
    "You maintain a private notebook about one user of a local AI studio. From the exchange below, list ONLY durable facts that will "
    "still matter in future chats: the user's preferences, their projects and goals, names, tools, decisions, constraints, or an explicit "
    "correction of the assistant. Ignore small talk, one-off questions, and anything the assistant merely said. Each fact: one short, "
    "self-contained sentence in the third person (e.g. 'The user prefers dark UIs.'). Return JSON: {\"facts\": [\"...\"]}. "
    "Return {\"facts\": []} if nothing is worth keeping. At most 3 facts."
)


async def extract(model: str, user_text: str, answer: str, known: list[str] | None = None) -> list[str]:
    if len(user_text.strip()) < 12:
        return []
    from . import routing
    model = await routing.pick_name("memory", current=model)   # Memory route: the chat's own model unless one is pinned
    kn = ("ALREADY KNOWN (do not repeat or rephrase these):\n" + "\n".join("- " + k for k in (known or [])[:25]) + "\n\n") if known else ""
    body = {"model": model, "stream": False, "think": False, "format": "json", "keep_alive": "10m",
            "options": {"temperature": 0, "num_predict": 220, "num_ctx": await routing.reuse_ctx(model, 4096)},   # no reload of the chat model
            "messages": [{"role": "system", "content": EXTRACT_PROMPT},
                         {"role": "user", "content": kn + f"USER SAID:\n{user_text[:1500]}\n\nASSISTANT REPLIED:\n{answer[:800]}"}]}
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(f"{C.OLLAMA_URL}/api/chat", json=body)
        r.raise_for_status()
    txt = r.json().get("message", {}).get("content", "")
    try:
        facts = json.loads(txt).get("facts", [])
    except Exception:
        return []
    out = []
    for f in facts if isinstance(facts, list) else []:
        f = " ".join(str(f).split())
        if 8 <= len(f) <= 300 and not re.search(r"password|api[_ ]?key|token|secret|credit card", f, re.I):
            out.append(f)
    return out[:3]


async def learn_from_exchange(cid: str, folder_id: str | None, model: str, user_text: str, answer: str):
    """Background task after a chat reply. Skipped while image/video/3D jobs hold the GPU."""
    try:
        st = C.get_settings()
        if not st.get("auto_learn", True) or not answer.strip():
            return
        from . import qwen
        fm = qwen.memory_mode(st, db.get_folder(folder_id) if folder_id else None)
        if not (fm["overall"] or fm["project_memory"]):
            return   # memory is switched off for this chat
        if any(j["status"] in ("queued", "running") for j in jobs._jobs.values()):
            return
        saved = []
        known = [m["text"] for m in db.list_memories(folder_id=folder_id, scope="visible")]
        for f in await extract(model, user_text, answer, known):
            m = db.add_memory(f, "auto", folder_id)
            if m:
                saved.append(f)
        if saved:
            db.log_activity("learned", " | ".join(saved), folder_id, cid)
    except Exception:
        pass  # learning must never disturb a chat


def _pairs_with_feedback(rating: int, limit: int = 400):
    con = db.conn()
    like = '%"feedback": ' + str(rating) + '%'
    rows = con.execute("SELECT * FROM messages WHERE role='assistant' AND meta LIKE ? ORDER BY created DESC LIMIT ?", (like, limit)).fetchall()
    for r in rows:
        u = con.execute("SELECT content FROM messages WHERE conversation_id=? AND role='user' AND created<=? ORDER BY created DESC, rowid DESC LIMIT 1",
                        (r["conversation_id"], r["created"])).fetchone()
        if u and u["content"] and r["content"]:
            yield {"question": u["content"], "answer": r["content"], "conversation_id": r["conversation_id"], "id": r["id"]}


def liked_examples(user_text: str, k: int = 2) -> list[dict]:
    words = db._words(user_text)
    if len(words) < 2:
        return []
    scored = []
    for p in _pairs_with_feedback(1):
        s = len(words & db._words(p["question"]))
        if s >= 2 and len(p["answer"]) < 3000:
            scored.append((s, p))
    scored.sort(key=lambda x: -x[0])
    return [p for _, p in scored[:k]]


def export_dataset() -> tuple[int, str]:
    """Write liked Q/A pairs as chat-format JSONL under <data>/exports. Returns (rows, path)."""
    C.EXPORTS.mkdir(parents=True, exist_ok=True)
    path = C.EXPORTS / "liked_answers.jsonl"
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for p in _pairs_with_feedback(1, 5000):
            f.write(json.dumps({"messages": [{"role": "user", "content": p["question"]}, {"role": "assistant", "content": p["answer"]}]}, ensure_ascii=False) + "\n")
            n += 1
    return n, str(path)


def summary() -> dict:
    con = db.conn()
    fb = con.execute("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND meta LIKE '%\"feedback\": 1%'").fetchone()["n"]
    bad = con.execute("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND meta LIKE '%\"feedback\": -1%'").fetchone()["n"]
    mems = db.list_memories(scope="all")
    return {"memories": len(mems), "auto_memories": sum(1 for m in mems if m["source"] == "auto"),
            "liked": fb, "disliked": bad, "activity": db.activity_stats(),
            "recent": [a for a in db.list_activity(40) if a["kind"] == "learned"][:10]}


# ---------------------------------------------------------------- explicit "remember this" commands
import re as _re

_LEAD = r"^\s*(?:(?:ok|okay|hey|also|and|please|can you|could you|just)[\s,]+)*"
_CMD = [_re.compile(_LEAD + r"(?:remember|memori[sz]e)\b[:,]?\s*(?:that\s+)?(.+)", _re.I | _re.S),
        _re.compile(r"\bfrom now on[,:]?\s*(.+)", _re.I | _re.S)]
_CMD2 = _re.compile(r"\b(?:update|save|add|put|store|write|keep|note)\b[^.\n]{0,30}?\b(?:in|to|into|on)\b\s*(?:your|the|my)?\s*memory\b", _re.I)
_QUESTION = _re.compile(r"^\s*(?:what|do you|did you|how|why|where|when|which|is |are )", _re.I)


def memory_command(text: str) -> str | None:
    """If the message is an explicit instruction to remember something, return what to remember, else None."""
    t = text.strip()
    if not t or len(t) > 600 or _QUESTION.match(t):
        return None
    fact = None
    m = _CMD2.search(t)
    if m:
        fact = (t[:m.start()] + " " + t[m.end():]).strip(" .,:;-")
    else:
        for p in _CMD:
            mm = p.search(t)
            if mm:
                fact = mm.group(1).strip()
                break
    return fact if fact and len(fact) >= 4 else None


async def phrase_fact(model: str, raw: str) -> str:
    """Turn the user's wording into one clear third-person note. Falls back to the raw words."""
    try:
        from . import routing
        model = await routing.pick_name("memory", current=model)
        body = {"model": model, "stream": False, "think": False, "keep_alive": "10m", "options": {"temperature": 0, "num_predict": 60, "num_ctx": await routing.reuse_ctx(model, 2048)},
                "messages": [{"role": "system", "content": "Rewrite the user's note as ONE short, clear sentence in the third person (for example: 'The user wants one-word answers.'). Return only that sentence."},
                             {"role": "user", "content": raw}]}
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{C.OLLAMA_URL}/api/chat", json=body)
            r.raise_for_status()
        out = " ".join(r.json().get("message", {}).get("content", "").split()).strip("\"' ")
        if 8 <= len(out) <= 300:
            return out
    except Exception:
        pass
    return "The user says: " + " ".join(raw.split())[:300]
