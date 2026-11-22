"""Exact token counts for Demon models, computed locally before a request is sent.

Ollama 0.40 has no tokenize endpoint, but /api/show (verbose) returns the model's own tokenizer: the vocabulary and BPE merges of
a byte-level (gpt2-style) tokenizer. This module runs that tokenizer in Python. The Qwen 3.5+ pre-tokenizer regex uses Unicode
classes that Python's re module lacks, so letters / digits are matched with the equivalent \\w-based classes; counts are checked
against Ollama's own prompt_eval_count (see tests and docs/ALL-SIDES-MEMORY-PLAN.md). When Ollama is not running, or the model has no
BPE tokenizer, count() falls back to an estimate and says so (exact=False).
"""
import functools
import re
import threading

import httpx

from .. import config as C

# Qwen2 / Qwen3.5 pre-tokenizer, written with Python classes: [^\W\d_] = a letter, \d = a digit
PRE = re.compile(r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|(?:[^\r\n\w]|_)?[^\W\d_]+|\d| ?(?:[^\s\w]|_)+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+")
SPECIAL = re.compile(r"<\|[a-z_]+\|>|</?think>|</?tool_call>")
PER_MESSAGE = 5          # <|im_start|> role \n ... <|im_end|> \n
# measured against Ollama 0.40.16 /api/chat prompt_eval_count (qwen3.8:27b): the reply primer is 11 tokens with thinking off
# (it includes an empty <think></think>) and 9 with thinking on
REPLY_PRIMER = {False: 11, True: 9}
# the chat template wraps tool definitions in fixed instructions (# Tools ... <tools> ... <tool_call>): measured as a steady
# 190-token gap between the local count and prompt_eval_count over 6 requests with God's Eye's 3 tools (test 4, 19 Nov 2026)
TOOLS_TEMPLATE = 190
_tok: dict[str, "BPE"] = {}
_lock = threading.Lock()


def _byte_map() -> dict[int, str]:
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs, n = bs[:], 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs)))


BYTES = _byte_map()


class BPE:
    def __init__(self, tokens: list[str], merges: list[str], name: str):
        self.name = name
        self.vocab = set(tokens)
        self.ranks = {tuple(m.split(" ", 1)): i for i, m in enumerate(merges)}
        self.word = functools.lru_cache(maxsize=200_000)(self._word)

    def _word(self, w: str) -> int:
        if w in self.vocab:
            return 1
        parts = list(w)
        ranks = self.ranks
        while len(parts) > 1:
            best, bi = None, -1
            for i in range(len(parts) - 1):
                r = ranks.get((parts[i], parts[i + 1]))
                if r is not None and (best is None or r < best):
                    best, bi = r, i
            if best is None:
                break
            a, b = parts[bi], parts[bi + 1]
            out, i = [], 0
            while i < len(parts):     # merge every occurrence of the best pair, left to right
                if i < len(parts) - 1 and parts[i] == a and parts[i + 1] == b:
                    out.append(a + b)
                    i += 2
                else:
                    out.append(parts[i])
                    i += 1
            parts = out
        return len(parts)

    def count(self, text: str) -> int:
        n, pos = 0, 0
        for m in SPECIAL.finditer(text):   # special tokens are single tokens
            n += self._plain(text[pos:m.start()]) + 1
            pos = m.end()
        return n + self._plain(text[pos:])

    def _plain(self, text: str) -> int:
        return sum(self.word("".join(BYTES[b] for b in piece.encode("utf-8"))) for piece in PRE.findall(text))


def _load(model: str) -> BPE | None:
    with _lock:
        if model in _tok:
            return _tok[model]
        try:
            r = httpx.post(f"{C.OLLAMA_URL}/api/show", json={"model": model, "verbose": True}, timeout=60).json()
            mi = r.get("model_info") or {}
            if mi.get("tokenizer.ggml.model") != "gpt2" or not mi.get("tokenizer.ggml.merges"):
                _tok[model] = None
            else:
                _tok[model] = BPE(mi["tokenizer.ggml.tokens"], mi["tokenizer.ggml.merges"], f"{model} ({mi.get('tokenizer.ggml.pre')})")
        except (httpx.HTTPError, ValueError):
            return None   # not cached: try again next time Ollama is up
        return _tok[model]


def count(text: str, model: str) -> tuple[int, bool]:
    """(tokens, exact)."""
    t = _load(model) if model else None
    if t is None:
        return max(1, round(len(text) / 3.6)), False
    return t.count(text), True


def image_cost(w: int, h: int) -> int:
    """Vision tokens of one picture as sent (after the 1024 px thumbnail): one per 32x32 pixels + 3 markers. Measured: 997x467 ->
    468 tokens (formula 468), 348x131 -> 48 (formula 47)."""
    return max(1, round(w / 32)) * max(1, round(h / 32)) + 3


def b64_size(b64: str) -> tuple[int, int]:
    import base64
    import io
    from PIL import Image
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        return im.size


def count_messages(messages: list[dict], model: str, think: bool = False) -> dict:
    """Tokens of a chat request as the model will see it: text of every message + chat-template markers + pictures."""
    total, exact, imgs, img_tok = REPLY_PRIMER[bool(think)], True, 0, 0
    for m in messages:
        n, ok = count(str(m.get("content") or ""), model)
        total += n + PER_MESSAGE
        exact &= ok
        if m.get("tool_calls"):
            n2, _ = count(str(m["tool_calls"]), model)
            total += n2
        for b in m.get("images") or []:
            imgs += 1
            try:
                img_tok += image_cost(*b64_size(b))
            except Exception:
                img_tok += image_cost(1024, 1024)
    return {"tokens": total + img_tok, "text_tokens": total, "images": imgs, "image_tokens": img_tok, "exact": exact}
