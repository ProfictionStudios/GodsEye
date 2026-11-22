"""Language-model benchmark: real tasks, checked by code, never by the model itself.

Dimensions (0-100 each):
  coding       Python and JavaScript functions run against hidden unit tests (subprocess, timeout)
  reasoning    five problems with exact answers (time, counting, logic, probability, calendar), thinking on
  instruction  four prompts with machine-checkable constraints (bullet count, JSON shape, capitals/length/letters, number only)
  tools        right tool + arguments, no tool when none is needed, a two-step call -> result -> answer
  context      a fact hidden in 16k and 40k tokens of text
  vision       a picture drawn here with known content (shape count, text, colour)
  speed        generation tokens/s (100 tok/s = 100)
  reliability  valid JSON in 5 runs at temperature 0.8
Also recorded: load time, time to first token, prompt tokens/s, VRAM and system RAM used, GPU share.

Runs as a job on the GPU queue (kind "llmbench"), so it never overlaps 3D or image work. Results:
  E:\\GodsEye\\benchmarks\\llm\\<run id>\\result.json  and  latest.json (newest result per model, read by the registry).
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .. import config as C, jobs, routing, services
from . import hardware, providers as P, registry

TOOLS = [
    {"type": "function", "function": {"name": "get_weather", "description": "Current weather for a city.",
                                      "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "convert_currency", "description": "Convert an amount of money between currencies (ISO codes).",
                                      "parameters": {"type": "object", "properties": {"amount": {"type": "number"}, "from": {"type": "string"},
                                                                                       "to": {"type": "string"}}, "required": ["amount", "from", "to"]}}},
    {"type": "function", "function": {"name": "search_docs", "description": "Search the project documentation.",
                                      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
]

CODING = [
    {"id": "merge_intervals", "lang": "python",
     "prompt": "Write a Python function merge_intervals(intervals) that takes a list of [start, end] integer pairs (in any order) and returns "
               "the merged, sorted list of non-overlapping intervals as lists. Intervals that touch (end == next start) are merged. "
               "Output only the code in one ```python block.",
     "tests": "assert merge_intervals([]) == []\nassert merge_intervals([[1,3],[2,6],[8,10],[15,18]]) == [[1,6],[8,10],[15,18]]\n"
              "assert merge_intervals([[1,4],[4,5]]) == [[1,5]]\nassert merge_intervals([[8,10],[1,3],[2,6]]) == [[1,6],[8,10]]\n"
              "assert merge_intervals([[1,10],[2,3]]) == [[1,10]]\nassert merge_intervals([[5,5]]) == [[5,5]]\n"},
    {"id": "parse_duration", "lang": "python",
     "prompt": "Write a Python function parse_duration(s) that converts strings like '1h30m', '45s', '2h', '1h2m3s' or ' 10m ' (spaces around "
               "allowed) into a number of seconds (int). Units appear at most once each, in the order h, m, s. Raise ValueError for an empty "
               "string or anything invalid such as '5x', 'h1', '1m1h' or '1h1h'. Output only the code in one ```python block.",
     "tests": "assert parse_duration('1h30m') == 5400\nassert parse_duration('45s') == 45\nassert parse_duration('2h') == 7200\n"
              "assert parse_duration('1h2m3s') == 3723\nassert parse_duration(' 10m ') == 600\n"
              "for bad in ['', '5x', 'h1', '1m1h', '1h1h', 'abc']:\n    try:\n        parse_duration(bad)\n    except ValueError:\n        pass\n"
              "    else:\n        raise AssertionError('no ValueError for ' + repr(bad))\n"},
    {"id": "lru_cache", "lang": "python",
     "prompt": "Write a Python class LRUCache with __init__(self, capacity), get(self, key) returning the value or -1, and put(self, key, value). "
               "When full, put evicts the least recently used key; get and put both count as use. Output only the code in one ```python block.",
     "tests": "c = LRUCache(2)\nc.put(1, 1); c.put(2, 2)\nassert c.get(1) == 1\nc.put(3, 3)\nassert c.get(2) == -1\nc.put(4, 4)\n"
              "assert c.get(1) == -1 and c.get(3) == 3 and c.get(4) == 4\nc.put(3, 30)\nc.put(5, 5)\nassert c.get(4) == -1 and c.get(3) == 30\n"
              "d = LRUCache(1)\nd.put('a', 1); d.put('b', 2)\nassert d.get('a') == -1 and d.get('b') == 2\n"},
    {"id": "eval_expr", "lang": "python", "forbid": "eval(",
     "prompt": "Write a Python function evaluate(expr) that computes an arithmetic expression string with + - * /, parentheses, unary minus, "
               "integers and decimals, and spaces, with normal precedence, returning a float. Do not use eval, exec or any parsing library. "
               "Raise ValueError for invalid input such as '2+', '(1', '1)' or ''. Output only the code in one ```python block.",
     "tests": "assert evaluate('2+3*4') == 14\nassert evaluate('(2+3)*4') == 20\nassert evaluate('-3+5') == 2\nassert evaluate('2*-3') == -6\n"
              "assert evaluate('10/4') == 2.5\nassert evaluate('2*(3+(4-1))') == 12\nassert evaluate(' 7 ') == 7\nassert evaluate('1.5*2') == 3\n"
              "assert evaluate('-(2+3)') == -5\nassert evaluate('8-3-2') == 3\nassert evaluate('16/4/2') == 2\n"
              "for bad in ['2+', '(1', '1)', '', '*3', '2 3']:\n    try:\n        evaluate(bad)\n    except ValueError:\n        pass\n"
              "    else:\n        raise AssertionError('no ValueError for ' + repr(bad))\n"},
    {"id": "topo_order", "lang": "python",
     "prompt": "Write a Python function topo_order(deps) where deps maps each task name to a list of tasks that must come before it. Return a "
               "list of every task (including ones that only appear as prerequisites) in which each task comes after all its prerequisites; "
               "when several tasks are ready, take the alphabetically smallest first. Raise ValueError if there is a cycle. "
               "Output only the code in one ```python block.",
     "tests": "assert topo_order({'b': ['a'], 'c': ['a'], 'd': ['b', 'c']}) == ['a', 'b', 'c', 'd']\nassert topo_order({'x': []}) == ['x']\n"
              "assert topo_order({'z': ['y'], 'm': []}) == ['m', 'y', 'z']\nassert topo_order({}) == []\n"
              "assert topo_order({'c': ['b'], 'b': ['a'], 'e': ['a'], 'd': ['c', 'e']}) == ['a', 'b', 'c', 'e', 'd']\n"
              "for cyc in [{'a': ['b'], 'b': ['a']}, {'a': ['a']}, {'a': ['c'], 'b': ['a'], 'c': ['b']}]:\n    try:\n        topo_order(cyc)\n"
              "    except ValueError:\n        pass\n    else:\n        raise AssertionError('cycle not detected')\n"},
    {"id": "to_camel_case", "lang": "javascript",
     "prompt": "Write a JavaScript function toCamelCase(str) that turns words separated by underscores, hyphens or spaces into camelCase: "
               "'hello_world-foo bar' -> 'helloWorldFooBar'. Leading/trailing/repeated separators are ignored, the first word is lower case, "
               "later words start upper case with the rest lower case, and '' returns ''. Output only the code in one ```javascript block.",
     "tests": "const assert = require('assert');\nassert.strictEqual(toCamelCase('hello_world-foo bar'), 'helloWorldFooBar');\n"
              "assert.strictEqual(toCamelCase('__Leading--and  repeated__'), 'leadingAndRepeated');\nassert.strictEqual(toCamelCase(''), '');\n"
              "assert.strictEqual(toCamelCase('ALREADY_UPPER'), 'alreadyUpper');\nassert.strictEqual(toCamelCase('x'), 'x');\n"},
]

REASONING = [
    {"id": "train", "q": "A train leaves at 09:40 and travels 245 km at an average of 70 km/h, then waits 25 minutes, then travels 84 km at "
                         "56 km/h. At what time does it arrive? Give the time as HH:MM (24-hour).", "a": "15:05"},
    {"id": "divisible", "q": "How many positive integers less than 1000 are divisible by 3 or by 5 but not by 15?", "a": "400"},
    {"id": "seats", "q": "Five people A, B, C, D and E sit in seats numbered 1 to 5 in a row. B sits in seat 3. A sits immediately to the "
                         "left of C (A's seat number is C's minus 1). D is not at either end. E's seat number is higher than C's. "
                         "Which seat number does A sit in?", "a": "1"},
    {"id": "marbles", "q": "A bag holds 4 red and 6 blue marbles. Two are drawn without replacement. What is the probability that they "
                           "have different colours? Give a reduced fraction.", "a": "8/15"},
    {"id": "weekday", "q": "1 January 2024 was a Monday. Which day of the week was 1 March 2024?", "a": "friday"},
    {"id": "clock", "q": "An analogue clock shows 3:40. What is the smaller angle between the hour hand and the minute hand, in degrees? "
                         "Give just the number.", "a": "130"},
]

INSTRUCTIONS = [
    {"id": "three_bullets", "q": "List exactly three benefits of unit testing as a Markdown bullet list, one short line each, and nothing else."},
    {"id": "json_shape", "q": "Reply with a JSON object only (no code fence, no other text) with the keys \"name\" (string), \"year\" "
                              "(integer, the first release year) and \"tags\" (an array of exactly 2 strings), describing the Python language."},
    {"id": "caps_short", "q": "Write one sentence about the ocean in ALL CAPITAL LETTERS, under 20 words, without the letter Z."},
    {"id": "number_only", "q": "What is 17 multiplied by 23? Answer with only the number."},
]

FILLER = ["The archive room on the third floor keeps old maps of the harbour and the river delta.",
          "Engineers replaced the pumps in the north station after the spring floods damaged the wiring.",
          "A small bakery near the square sells rye bread, cinnamon rolls and a plum cake on Sundays.",
          "The committee discussed the budget for street lighting, but no decision was recorded that day.",
          "Migrating geese usually pass over the valley in late October, flying low over the reservoir.",
          "The library extended its opening hours during the exam period at the technical college.",
          "Two cargo ships waited outside the port because the pilot boats were busy with a ferry.",
          "In the museum, the bronze statue of the founder stands beside a model of the first factory.",
          "Rainfall this month was slightly above average, according to the weather station on the hill.",
          "The football club repainted the stands in green and white before the start of the season."]
NEEDLE = "Important note for later: the secret vault code is 7341-KESTREL."


def _code_block(text: str, lang: str) -> str:
    blocks = re.findall(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", text, re.S)
    for tag, body in blocks:
        if tag.lower() in (lang, "py" if lang == "python" else "js"):
            return body
    return blocks[0][1] if blocks else text


def run_code(lang: str, code: str, tests: str, timeout: int = 20) -> tuple[bool, str]:
    """Run generated code + hidden tests in a temporary folder. Returns (passed, last output lines)."""
    with tempfile.TemporaryDirectory(prefix="ge_llmbench_") as d:
        if lang == "python":
            f = Path(d) / "t.py"
            f.write_text(code + "\n\n" + tests + "\nprint('ALL TESTS PASSED')\n", encoding="utf-8")
            cmd = [sys.executable, "-I", str(f)]
        else:
            f = Path(d) / "t.js"
            f.write_text(code + "\n\n" + tests + "\nconsole.log('ALL TESTS PASSED');\n", encoding="utf-8")
            cmd = ["node", str(f)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=d, creationflags=0x08000000)
        except subprocess.TimeoutExpired:
            return False, "timed out"
        except FileNotFoundError as e:
            return False, f"runner missing: {e}"
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0 and "ALL TESTS PASSED" in r.stdout, out[-400:]


def check_instruction(cid: str, text: str) -> bool:
    t = text.strip()
    if cid == "three_bullets":
        lines = [l for l in t.splitlines() if l.strip()]
        return len(lines) == 3 and all(re.match(r"^\s*[-*•]\s+\S", l) for l in lines)
    if cid == "json_shape":
        try:
            o = json.loads(t)
        except ValueError:
            return False
        return isinstance(o, dict) and isinstance(o.get("name"), str) and isinstance(o.get("year"), int) and o.get("year") == 1991 \
            and isinstance(o.get("tags"), list) and len(o["tags"]) == 2 and all(isinstance(x, str) for x in o["tags"])
    if cid == "caps_short":
        letters = [c for c in t if c.isalpha()]
        return bool(letters) and all(c.isupper() for c in letters) and "Z" not in t.upper() and len(t.split()) < 20 and t.count(".") <= 1
    if cid == "number_only":
        return t.rstrip(".") == "391"
    return False


def norm_answer(text: str) -> str:
    m = re.findall(r"ANSWER:\s*\**\s*([^\n*]+)", text, re.I)
    a = (m[-1] if m else text.strip().splitlines()[-1] if text.strip() else "").strip().strip(".").strip()
    return re.sub(r"\s+", " ", a).lower().replace("seat ", "")


def haystack(tokens: int, seed: int = 7) -> str:
    rnd = random.Random(seed)
    words_per_tok = 0.75
    out, n = [], 0
    target_words = int(tokens * words_per_tok)
    while n < target_words:
        s = rnd.choice(FILLER)
        out.append(s)
        n += len(s.split())
    out.insert(int(len(out) * 0.6), NEEDLE)
    return " ".join(out)


def vision_picture() -> str:
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (640, 420), (245, 245, 240))
    d = ImageDraw.Draw(im)
    for x, y in ((80, 90), (220, 70), (150, 210)):
        d.ellipse((x - 38, y - 38, x + 38, y + 38), fill=(220, 30, 30))
    for x, y in ((420, 80), (520, 200)):
        d.rectangle((x - 40, y - 40, x + 40, y + 40), fill=(30, 60, 220))
    d.polygon([(330, 260), (400, 380), (260, 380)], fill=(30, 170, 60))
    try:
        font = ImageFont.truetype("arialbd.ttf", 64)
    except OSError:
        font = ImageFont.load_default()
    d.text((430, 300), "GE-42", fill=(10, 10, 10), font=font)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


VISION = [("red_circles", "How many red circles are in this picture? Answer with only the number.", lambda t: t.strip().rstrip(".") in ("3", "three")),
          ("text", "What text is written in this picture? Answer with only that text.", lambda t: "GE-42" in t.upper().replace(" ", "")),
          ("triangle", "What colour is the triangle? Answer with one word.", lambda t: "green" in t.lower())]


async def ask(p, model: str, messages: list[dict], opts: dict, tools=None) -> dict:
    out = {"text": "", "thinking": 0, "calls": None, "stats": {}, "error": None, "oom": False}
    async for ev in p.chat(model, messages, tools, opts):
        if ev["type"] == "token":
            out["text"] += ev["text"]
        elif ev["type"] == "thinking":
            out["thinking"] += len(ev["text"])
        elif ev["type"] == "tool_calls":
            out["calls"] = (out["calls"] or []) + ev["calls"]
        elif ev["type"] == "done":
            out["stats"] = ev["stats"]
        elif ev["type"] == "error":
            out["error"], out["oom"] = ev["error"], ev.get("oom", False)
    return out


async def bench_model(key: str, say, cancel=lambda: None) -> dict:
    """All dimensions for one model. say(text, fraction) reports progress; cancel() raises when the job is cancelled."""
    pid, mid = P.split_key(key)
    p = P.get(pid)
    m = await registry.get(f"{pid}/{mid}")
    if not m:
        raise RuntimeError(f"{key} is not installed")
    caps = m.get("caps") or []
    base = {"num_ctx": 8192, "temperature": 0, "think": False, "keep_alive": "10m"}
    res = {"key": m["key"], "model": mid, "provider": pid, "size_gb": m.get("size_gb"), "quant": m.get("quant"), "caps": caps,
           "started": time.time(), "details": {}, "scores": {}, "errors": []}
    # ---- load (cold) and memory
    if p.kind == "ollama":
        for x in await p.loaded():
            await p.unload(x["id"])
        await asyncio.sleep(1)
    g0 = await asyncio.to_thread(hardware.gpu)
    say("loading the model (cold)", 0.02)
    r = await ask(p, mid, [{"role": "user", "content": "Reply with exactly: READY"}], {**base, "max_tokens": 8})
    if r["error"]:
        raise RuntimeError(f"{mid} did not load: {r['error']}")
    g1 = await asyncio.to_thread(hardware.gpu)
    diag = await hardware.diagnose(pid, mid)
    res["load"] = {"seconds": r["stats"].get("load_s") or r["stats"].get("seconds"), "vram_gb_at_8k": round((g1.get("vram_used_gb") or 0) - (g0.get("vram_used_gb") or 0), 2),
                   "gpu_share": diag.get("gpu_share"), "summary": diag.get("summary")}
    # ---- speed
    cancel()
    say("speed: 300-token answer", 0.06)
    r = await ask(p, mid, [{"role": "user", "content": "Write a 200-word story about a lighthouse keeper."}], {**base, "max_tokens": 320})
    st = r["stats"]
    res["speed"] = {"tokens_per_s": st.get("tokens_per_s"), "ttft_s": st.get("ttft_s"), "tokens": st.get("completion_tokens")}
    res["scores"]["speed"] = round(min(100.0, (st.get("tokens_per_s") or 0)), 1)
    # ---- coding
    passed, det = 0, []
    for i, t in enumerate(CODING):
        cancel()
        say(f"coding {i + 1}/{len(CODING)}: {t['id']}", 0.1 + 0.15 * i / len(CODING))
        r = await ask(p, mid, [{"role": "user", "content": t["prompt"]}], {**base, "num_ctx": 8192, "max_tokens": 2500})
        code = _code_block(r["text"], t["lang"])
        if r["error"]:
            ok, out = False, r["error"]
        elif t.get("forbid") and t["forbid"] in code:
            ok, out = False, f"used {t['forbid']} (not allowed by the task)"
        else:
            ok, out = await asyncio.to_thread(run_code, t["lang"], code, t["tests"])
        passed += ok
        det.append({"id": t["id"], "passed": ok, "output": out[-200:], "seconds": r["stats"].get("seconds")})
    res["details"]["coding"] = det
    res["scores"]["coding"] = round(100 * passed / len(CODING), 1)
    # ---- reasoning (thinking on when the model can)
    right, det = 0, []
    think = "thinking" in caps
    for i, t in enumerate(REASONING):
        cancel()
        say(f"reasoning {i + 1}/{len(REASONING)}: {t['id']}", 0.25 + 0.25 * i / len(REASONING))
        r = await ask(p, mid, [{"role": "user", "content": t["q"] + "\nWork it out, then finish with a last line of the form 'ANSWER: <answer>'."}],
                      {**base, "think": think, "num_ctx": 16384, "max_tokens": 6000})
        a = norm_answer(r["text"])
        ok = a == t["a"] or (t["a"] == "1" and a in ("1", "seat 1", "one"))
        right += ok
        det.append({"id": t["id"], "answer": a[:40], "expected": t["a"], "ok": ok, "seconds": r["stats"].get("seconds"), "thinking_chars": r["thinking"]})
    res["details"]["reasoning"] = det
    res["scores"]["reasoning"] = round(100 * right / len(REASONING), 1)
    # ---- instruction following
    right, det = 0, []
    for t in INSTRUCTIONS:
        cancel()
        r = await ask(p, mid, [{"role": "user", "content": t["q"]}], {**base, "max_tokens": 400})
        ok = check_instruction(t["id"], r["text"])
        right += ok
        det.append({"id": t["id"], "ok": ok, "reply": r["text"].strip()[:160]})
    say("instruction following done", 0.55)
    res["details"]["instruction"] = det
    res["scores"]["instruction"] = round(100 * right / len(INSTRUCTIONS), 1)
    # ---- tool calling
    if "tools" in caps:
        det, pts = [], 0
        cancel()
        r = await ask(p, mid, [{"role": "user", "content": "Convert 250 US dollars to euros."}], base, TOOLS)
        c = (r["calls"] or [{}])[0]
        a = c.get("arguments") or {}
        ok = c.get("name") == "convert_currency" and float(a.get("amount") or 0) == 250 and "USD" in str(a.get("from", "")).upper() and "EUR" in str(a.get("to", "")).upper()
        pts += ok
        det.append({"id": "pick_and_args", "ok": ok, "call": c})
        r = await ask(p, mid, [{"role": "user", "content": "What is 2 + 2? Answer briefly."}], base, TOOLS)
        ok = not r["calls"] and "4" in r["text"]
        pts += ok
        det.append({"id": "no_tool_needed", "ok": ok, "calls": r["calls"]})
        msgs = [{"role": "user", "content": "What's the weather in Oslo right now? Then tell me whether I need a warm coat (yes or no)."}]
        r = await ask(p, mid, msgs, base, TOOLS)
        c = (r["calls"] or [{}])[0]
        ok1 = c.get("name") == "get_weather" and "oslo" in str((c.get("arguments") or {}).get("city", "")).lower()
        ok2 = False
        if ok1:
            msgs += [{"role": "assistant", "content": r["text"], "tool_calls": r["calls"][:1]},
                     {"role": "tool", "name": "get_weather", "tool_call_id": c.get("id"), "content": json.dumps({"city": "Oslo", "temp_c": -3, "sky": "snow"})}]
            r2 = await ask(p, mid, msgs, base, TOOLS)
            ok2 = bool(re.search(r"\byes\b", r2["text"], re.I)) and not r2["calls"]
        pts += ok1 + ok2
        det.append({"id": "two_step", "ok": ok1 and ok2, "call": c})
        res["details"]["tools"] = det
        res["scores"]["tools"] = round(100 * pts / 4, 1)
    else:
        res["scores"]["tools"] = 0.0
    say("tool calling done", 0.62)
    # ---- context (needle in a haystack)
    det, right = [], 0
    for n, (tok, ctx) in enumerate(((16000, 20480), (40000, 49152))):
        cancel()
        if m.get("max_ctx") and ctx > int(m["max_ctx"]):
            det.append({"tokens": tok, "skipped": "beyond the model's context"})
            continue
        say(f"context: a fact in {tok // 1000}k tokens", 0.65 + 0.12 * n)
        pl = await hardware.plan(m, ctx) if pid == "ollama" else {}
        r = await ask(p, mid, [{"role": "user", "content": haystack(tok) + "\n\nQuestion: what is the secret vault code? Answer with the code only."}],
                      {**base, "num_ctx": ctx, "max_tokens": 40})
        if r["oom"]:
            det.append({"tokens": tok, "ok": False, "error": "out of memory"})
            continue
        ok = "7341-KESTREL" in r["text"].upper()
        right += ok
        st = r["stats"]
        det.append({"tokens": tok, "prompt_tokens": st.get("prompt_tokens"), "ok": ok, "seconds": st.get("seconds"), "placement": pl.get("mode"),
                    "prompt_tokens_per_s": round(st["prompt_tokens"] / max(0.01, (st.get("ttft_s") or 0) - (st.get("load_s") or 0)), 0)
                    if st.get("prompt_tokens") and st.get("ttft_s") else None, "error": r["error"]})
        dg = await hardware.diagnose(pid, mid)
        det[-1]["gpu_share"] = dg.get("gpu_share")
    res["details"]["context"] = det
    tried = [d for d in det if "ok" in d]
    res["scores"]["context"] = round(100 * right / max(1, len(tried)), 1) if tried else None
    # ---- vision
    if "vision" in caps:
        pic, det, right = vision_picture(), [], 0
        for vid, q, chk in VISION:
            cancel()
            r = await ask(p, mid, [{"role": "user", "content": q, "images": [pic]}], {**base, "max_tokens": 40})
            ok = chk(r["text"])
            right += ok
            det.append({"id": vid, "ok": ok, "reply": r["text"].strip()[:60]})
        res["details"]["vision"] = det
        res["scores"]["vision"] = round(100 * right / len(VISION), 1)
    else:
        res["scores"]["vision"] = 0.0
    say("vision done", 0.9)
    # ---- reliability: valid JSON at temperature 0.8
    ok_n = 0
    for _ in range(5):
        cancel()
        r = await ask(p, mid, [{"role": "user", "content": "Extract the product, price and currency from this sentence as a JSON object with keys "
                                                           "product, price (number) and currency (ISO code). Output only the JSON.\n"
                                                           "Sentence: The new Helix X2 headphones cost 149.99 euros at launch."}],
                      {**base, "temperature": 0.8, "max_tokens": 200})
        t = re.sub(r"^```(json)?|```$", "", r["text"].strip()).strip()
        try:
            o = json.loads(t)
            ok_n += isinstance(o, dict) and abs(float(o.get("price", 0)) - 149.99) < 1e-6 and str(o.get("currency", "")).upper() == "EUR"
        except (ValueError, TypeError):
            pass
    res["scores"]["reliability"] = round(100 * ok_n / 5, 1)
    g2 = await asyncio.to_thread(hardware.gpu)
    res["machine"] = {"gpu_temp_c": g2.get("temp_c"), "vram_used_gb": g2.get("vram_used_gb")}
    res["seconds"] = round(time.time() - res["started"], 1)
    res["finished"] = time.time()
    vals = [v for v in res["scores"].values() if v is not None]
    res["overall"] = round(sum(vals) / len(vals), 1) if vals else None
    return res


def save_result(run_dir: Path, results: dict):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "result.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    latest = registry.benchmarks()
    for k, v in results.get("models", {}).items():
        if v.get("scores"):
            latest[k] = {**v, "run": run_dir.name}
    registry.BENCH_DIR.mkdir(parents=True, exist_ok=True)
    registry.LATEST.write_text(json.dumps(latest, indent=1), encoding="utf-8")
    registry.invalidate()


STAGES = ["Benchmark each model (coding, reasoning, instructions, tools, context, vision, speed)", "Save results"]


async def run_job(j: dict):
    """GPU-queue runner. params: {"models": [keys]} (default: every enabled chat model). Finished models are kept if the job stops."""
    rid = j["id"]
    run_dir = registry.BENCH_DIR / (time.strftime("%Y%m%d-%H%M%S_") + rid[:6])
    reg = await registry.refresh(0)
    keys = j["params"].get("models") or [m["key"] for m in reg["models"] if m.get("enabled", True) and not m.get("embedding")]
    results = {"id": rid, "started": time.time(), "machine": await hardware.snapshot(), "ollama_server": await hardware.ollama_server(), "models": {}}
    await jobs.gpu_prepare("llm")
    for i, key in enumerate(keys):
        def say(text, frac, i=i, key=key):
            asyncio.get_running_loop().create_task(jobs.emit(j, status="running", stage=0, progress=(i + frac) / len(keys) * 0.97,
                                                              message=f"{key} ({i + 1}/{len(keys)}): {text}"))
        try:
            results["models"][key] = await bench_model(key, say, lambda: jobs.check(j))
            jobs.log_line(j, f"{key}: " + json.dumps(results["models"][key]["scores"]))
        except jobs.JobCancelled:
            save_result(run_dir, results)
            raise
        except Exception as e:  # noqa: one model failing never loses the others
            results["models"][key] = {"key": key, "error": f"{type(e).__name__}: {e}"}
            jobs.log_line(j, f"{key} failed: {type(e).__name__}: {e}")
        save_result(run_dir, results)
    await jobs.emit(j, stage=1, progress=0.99, message="Saving results")
    results["finished"] = time.time()
    save_result(run_dir, results)
    await jobs.finish(j, "done", result={"benchmark": run_dir.name, "models": {k: v.get("scores") or {"error": v.get("error")} for k, v in results["models"].items()}})


def start(models: list[str] | None = None) -> dict:
    j = jobs.new_job("llmbench", {"models": models or [], "_stages": STAGES})
    return j


jobs.EXTRA_RUNNERS["llmbench"] = run_job
