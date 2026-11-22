"""AI core: benchmark checkers (they decide scores, so they must be right), role routing rules, hardware plan."""
import asyncio

import pytest


@pytest.fixture
def mem_settings(monkeypatch):
    from app import config as C
    store = {"core": {}, "ai_manager": {}}
    monkeypatch.setattr(C, "get_settings", lambda: dict(store))
    monkeypatch.setattr(C, "save_settings", lambda patch: store.update(patch) or dict(store))
    return store


# ------------------------------------------------------------------ benchmark checkers
GOOD = {
    "merge_intervals": "def merge_intervals(iv):\n    out=[]\n    for s,e in sorted(iv):\n        if out and s<=out[-1][1]:\n            out[-1][1]=max(out[-1][1],e)\n"
                       "        else:\n            out.append([s,e])\n    return out\n",
    "parse_duration": "import re\ndef parse_duration(s):\n    m=re.fullmatch(r'(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?', s.strip())\n"
                      "    if not s.strip() or not m or not any(m.groups()):\n        raise ValueError(s)\n"
                      "    h,mi,se=(int(x) if x else 0 for x in m.groups())\n    return h*3600+mi*60+se\n",
    "lru_cache": "from collections import OrderedDict\nclass LRUCache:\n    def __init__(self,c):\n        self.c=c; self.d=OrderedDict()\n"
                 "    def get(self,k):\n        if k not in self.d: return -1\n        self.d.move_to_end(k); return self.d[k]\n"
                 "    def put(self,k,v):\n        self.d[k]=v; self.d.move_to_end(k)\n        if len(self.d)>self.c: self.d.popitem(last=False)\n",
    "eval_expr": "import re\ndef evaluate(s):\n    toks=re.findall(r'\\d+\\.?\\d*|[-+*/()]|\\S', s)\n    if not toks: raise ValueError\n    pos=[0]\n"
                 "    def peek(): return toks[pos[0]] if pos[0]<len(toks) else None\n"
                 "    def take():\n        t=peek()\n        if t is None: raise ValueError\n        pos[0]+=1; return t\n"
                 "    def atom():\n        t=take()\n        if t=='-': return -atom()\n        if t=='(':\n            v=expr()\n            if take()!=')': raise ValueError\n            return v\n"
                 "        try: return float(t)\n        except ValueError: raise ValueError(t)\n"
                 "    def term():\n        v=atom()\n        while peek() in ('*','/'):\n            v = v*atom() if take()=='*' else v/atom()\n        return v\n"
                 "    def expr():\n        v=term()\n        while peek() in ('+','-'):\n            v = v+term() if take()=='+' else v-term()\n        return v\n"
                 "    v=expr()\n    if peek() is not None: raise ValueError\n    return v\n",
    "topo_order": "import heapq\ndef topo_order(deps):\n    nodes=set(deps)|{p for v in deps.values() for p in v}\n    indeg={n:0 for n in nodes}; out={n:[] for n in nodes}\n"
                  "    for t,ps in deps.items():\n        for p in ps:\n            indeg[t]+=1; out[p].append(t)\n"
                  "    h=[n for n in nodes if indeg[n]==0]; heapq.heapify(h); res=[]\n"
                  "    while h:\n        n=heapq.heappop(h); res.append(n)\n        for m in out[n]:\n            indeg[m]-=1\n            if indeg[m]==0: heapq.heappush(h,m)\n"
                  "    if len(res)!=len(nodes): raise ValueError('cycle')\n    return res\n",
    "to_camel_case": "function toCamelCase(s){const w=s.split(/[_\\-\\s]+/).filter(Boolean).map(x=>x.toLowerCase());"
                     "return w.map((x,i)=>i?x[0].toUpperCase()+x.slice(1):x).join('');}\n",
}


@pytest.mark.parametrize("task_id", list(GOOD))
def test_hidden_tests_pass_a_correct_solution(task_id):
    from app.core import llmbench
    t = next(x for x in llmbench.CODING if x["id"] == task_id)
    ok, out = llmbench.run_code(t["lang"], GOOD[task_id], t["tests"])
    assert ok, out


def test_hidden_tests_fail_a_wrong_solution():
    from app.core import llmbench
    t = next(x for x in llmbench.CODING if x["id"] == "merge_intervals")
    ok, _ = llmbench.run_code("python", "def merge_intervals(iv):\n    return sorted(iv)\n", t["tests"])
    assert not ok
    t = next(x for x in llmbench.CODING if x["id"] == "parse_duration")   # accepts '1m1h': must fail
    lax = "import re\ndef parse_duration(s):\n    t=0\n    for n,u in re.findall(r'(\\d+)([hms])', s):\n        t+=int(n)*{'h':3600,'m':60,'s':1}[u]\n    if not t: raise ValueError\n    return t\n"
    assert not llmbench.run_code("python", lax, t["tests"])[0]


def test_code_block_extraction():
    from app.core import llmbench
    txt = "Here:\n```python\ndef f():\n    return 1\n```\nand a test\n```\nprint(1)\n```"
    assert llmbench._code_block(txt, "python").startswith("def f()")
    assert llmbench._code_block("```js\nlet a=1\n```", "javascript") == "let a=1\n"


def test_instruction_checks():
    from app.core import llmbench as L
    assert L.check_instruction("three_bullets", "- a\n- b\n* c")
    assert not L.check_instruction("three_bullets", "Here you go:\n- a\n- b\n- c")
    assert L.check_instruction("json_shape", '{"name": "Python", "year": 1991, "tags": ["dynamic", "interpreted"]}')
    assert not L.check_instruction("json_shape", '```json\n{"name": "Python", "year": 1991, "tags": ["a", "b"]}\n```')
    assert not L.check_instruction("json_shape", '{"name": "Python", "year": "1991", "tags": ["a", "b"]}')
    assert L.check_instruction("caps_short", "THE OCEAN COVERS MOST OF OUR PLANET.")
    assert not L.check_instruction("caps_short", "The ocean is vast.")
    assert not L.check_instruction("caps_short", "THE OCEAN HAS A HAZY HORIZON.")
    assert L.check_instruction("number_only", "391") and not L.check_instruction("number_only", "The answer is 391")


def test_answers_and_haystack():
    from app.core import llmbench as L
    assert L.norm_answer("lots of work\nANSWER: 15:05") == "15:05"
    assert L.norm_answer("ANSWER: **8/15**") == "8/15"
    assert L.norm_answer("so\nANSWER: Seat 1.") == "1"
    assert L.norm_answer("ANSWER: Friday") == "friday"
    h = L.haystack(16000)
    assert L.NEEDLE in h and 10000 < len(h.split()) < 14000
    assert len(L.vision_picture()) > 1000


# ------------------------------------------------------------------ role routing
def _reg(models):
    async def fake(max_age=15.0):
        return {"models": models, "providers": {}, "errors": {}}
    return fake


def M(key, caps, param_b=27.0, moe=False, bench=None, gpu_ctx_max=80000, enabled=True):
    pid, mid = key.split("/", 1)
    return {"key": key, "provider": pid, "id": mid, "caps": caps, "param_b": param_b, "moe": moe, "bench": bench, "gpu_ctx_max": gpu_ctx_max,
            "vram_need_gb": {}, "enabled": enabled, "embedding": "embedding" in caps}


def test_auto_routing_prefers_measured_scores(monkeypatch, mem_settings):
    from app.core import registry, roles
    big = M("ollama/qwen3.8:27b", ["tools", "thinking", "vision"], bench={"scores": {"coding": 50, "tools": 50, "reasoning": 50}})
    small = M("ollama/qwen3.5:9b", ["tools", "thinking", "vision"], 9.0, bench={"scores": {"coding": 100, "tools": 100, "reasoning": 75}})
    monkeypatch.setattr(registry, "refresh", _reg([big, small]))
    r = asyncio.run(roles.pick("coding"))
    assert r["key"] == "ollama/qwen3.5:9b" and r["evidence"] == "benchmark" and "measured" in r["reason"]


def test_measured_scores_are_not_compared_with_rule_scores(monkeypatch, mem_settings):
    from app.core import registry, roles
    big = M("ollama/qwen3.8:27b", ["tools", "thinking"])                                   # not benchmarked yet
    small = M("ollama/qwen3.5:9b", ["tools", "thinking"], 9.0, bench={"scores": {"coding": 100, "tools": 100, "reasoning": 100}})
    monkeypatch.setattr(registry, "refresh", _reg([big, small]))
    r = asyncio.run(roles.pick("coding"))
    assert r["key"] == "ollama/qwen3.8:27b" and r["evidence"] == "heuristic" and "not every model is benchmarked" in r["reason"]


def test_cloud_provider_is_not_contacted_without_a_key(monkeypatch, mem_settings):
    from app.aimanager import secretstore
    from app.core.providers import OpenAICompatProvider
    monkeypatch.setattr(secretstore, "has", lambda name: False)
    p = OpenAICompatProvider("openai", "OpenAI API", "https://api.openai.com/v1", "openai", cloud=True)
    h = asyncio.run(p.health())          # would raise / hang on a network call; must return without contacting anything
    assert h["ok"] is False and h.get("skipped") and "without a key" in h["detail"]


def test_heuristic_when_not_benchmarked_and_gpu_fit_penalty(monkeypatch, mem_settings):
    from app.core import registry, roles
    a = M("ollama/qwen3.8:27b", ["tools", "thinking"])
    b = M("ollama/qwen3.6:35b", ["tools", "thinking"], 35.5, moe=True, gpu_ctx_max=30720)
    monkeypatch.setattr(registry, "refresh", _reg([a, b]))
    r = asyncio.run(roles.pick("coding"))      # coding wants 65,536 tokens: the MoE fits only 30,720 on the GPU
    assert r["key"] == "ollama/qwen3.8:27b" and r["evidence"] == "heuristic" and "no benchmark yet" in r["reason"]


def test_pinned_model_is_never_swapped(monkeypatch, mem_settings):
    from app.core import registry, roles
    monkeypatch.setattr(registry, "refresh", _reg([M("ollama/qwen3.8:27b", ["tools"])]))
    mem_settings["core"] = {"roles": {"coding": "ollama/missing:7b"}}
    with pytest.raises(roles.RoleError, match="not available"):
        asyncio.run(roles.pick("coding"))
    mem_settings["core"] = {"roles": {"vision": "ollama/qwen3.8:27b"}}
    with pytest.raises(roles.RoleError, match="no image input"):
        asyncio.run(roles.pick("vision"))


def test_qa_is_independent_or_says_it_is_not(monkeypatch, mem_settings):
    from app.core import registry, roles
    a, b = M("ollama/qwen3.8:27b", ["tools"]), M("ollama/qwen3.6:27b", ["tools"])
    monkeypatch.setattr(registry, "refresh", _reg([a, b]))
    r = asyncio.run(roles.pick("qa", avoid_same_as="ollama/qwen3.8:27b"))
    assert r["key"] == "ollama/qwen3.6:27b" and not r["self_review"] and "different model" in r["reason"]
    monkeypatch.setattr(registry, "refresh", _reg([a]))
    r = asyncio.run(roles.pick("qa", avoid_same_as="ollama/qwen3.8:27b"))
    assert r["key"] == "ollama/qwen3.8:27b" and r["self_review"] and "weaker" in r["reason"]


def test_disabled_and_embedding_models_are_not_routed(monkeypatch, mem_settings):
    from app.core import registry, roles
    off = M("ollama/qwen3.8:27b", ["tools"], enabled=False)
    emb = M("ollama/nomic-embed-text", ["embedding"], 0.1)
    on = M("ollama/qwen3.5:9b", ["tools"], 9.0)
    monkeypatch.setattr(registry, "refresh", _reg([off, emb, on]))
    assert asyncio.run(roles.pick("main"))["key"] == "ollama/qwen3.5:9b"
    assert asyncio.run(roles.pick("embedding"))["key"] == "ollama/nomic-embed-text"
    monkeypatch.setattr(registry, "refresh", _reg([on]))
    with pytest.raises(roles.RoleError, match="keyword search"):
        asyncio.run(roles.pick("embedding"))
