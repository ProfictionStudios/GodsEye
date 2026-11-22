# God's Eye AI platform: audit, architecture and milestones

Started 22 Nov 2026. This document holds the audit (Milestone 1), the target architecture and one section per milestone with what was really built, tested and measured. Progress between sessions: `E:\GodsEye\cache\agent_platform\PROGRESS.md`.

---

## M1. Audit of the existing system (22 Nov 2026)

Everything below was read from the code and from the running machine, not from earlier notes.

### Machine and services (measured)
| Item | Value |
|---|---|
| GPU | RTX 3090, 24,576 MiB, driver 617.42 |
| RAM / CPU | 63.9 GB, Ryzen 9 5950X (32 threads) |
| Ollama | 0.40.16, models in `E:\AI\Models`, API 127.0.0.1:11434 |
| Ollama server settings | flash attention **off**, KV cache **f16**, context 262,144, 1 parallel request, keep-alive 5 min |
| Other inference servers | none running (ports 1234 / 8080 / 8000 closed, no `llama-server` on PATH) |
| ComfyUI (Davency) | 0.45.6 on :8188 |
| Blender | 5.3 |
| Free disk | C: 55 GB, D: 141 GB, E: 16.7 GB |
| Backend tests | 131 passed |

### Installed language models (from `/api/tags` + `/api/show`)
| Model | Size | Params | Quant | Arch | Max context | Capabilities | KV / token (f16) | Longest context fully on GPU now |
|---|---|---|---|---|---|---|---|---|
| qwen3.8:27b | 16.5 GB | 27.3B dense | Q4_K_M | qwen35 | 262,144 | completion, vision, tools, thinking | 64 KiB | 75,776 |
| qwen3.6:27b | 16.5 GB | 27.3B dense | Q4_K_M | qwen35 | 262,144 | same | 64 KiB | 75,776 |
| qwen3.5:27b | 16.3 GB | 26.9B dense | Q4_K_M | qwen35 | 262,144 | same | 64 KiB | 78,848 |
| qwen3.6:35b | 21.1 GB | 35.5B MoE (8 of 256 experts) | Q4_K_M | qwen35moe | 262,144 | same | 20 KiB | 30,720 |
| qwen3.5:9b | 6.1 GB | 9.0B dense | Q4_K_M | qwen35 | 262,144 | same | 32 KiB | 262,144 |

- Every installed model reports vision, tool calling and thinking. None is an embedding model: Ollama answers `/api/embed` for them with "This server does not support embeddings". **Vector search therefore needs an embedding model download (user approval).**
- The KV cache is f16 and flash attention is off. q8_0 KV would roughly halve the KV memory, which is what limits long contexts on the 24 GB card (measured in M3).

### Existing architecture
- **Backend** (`backend/app`, FastAPI, about 25,000 lines): chat streaming (`main.py chat_stream`), media/3D jobs on one GPU queue (`jobs.py`), Davency/Blender/Unity integrations, project memory (`projectmemory/`), Settings.
- **Frontend** (React 19, Vite, Tailwind, react-markdown + GFM, highlight.js, three.js): Chat, Code, Images, Video, 3D, Reference Studio, All Sides, Tasks, Integrations, Settings, a right context panel (project, model, GPU/VRAM/RAM/CPU, context window, connections, tasks, outputs).

### Current agents and what they really do
| Agent | Where | Model / provider | Tools | Notes |
|---|---|---|---|---|
| Demon chat | `qwen.py run` | Ollama only (`/api/chat` hard-coded) | web_search, fetch_url, remember | 7 effort levels; "verify" passes regenerate the whole answer **with the same model** |
| Demon coding agent (Code tab) | `codeagent.py run` | Ollama only | list/read/search/find_symbol, repo_map, project_graph (Graphify), edit/append/write with backups + undo manifest, todo_write, verify (project's build/test or Unity compile), git status/diff/log/commit, run_command / processes / check_url (approval per command, danger regex), Unity primitive, web, studio 3D tools, MCP tools | Strong already: read-before-edit, syntax check after each write, verify loop (3 runs), self-review of diffs. Review route defaults to **the same model** |
| External CLI agents | `agents.py`, `aimanager/providers.py` | Claude Code, Codex, Kimi (installed), Gemini, OpenCode (adapters, not installed), OpenAI API, custom OpenAI-compatible servers | none inside God's Eye (the CLI's own, in plan / read-only mode) | Chosen explicitly or by `taskrouting.py` keywords |
| 3D pipeline "agents" | `jobs.py`, `refstudio.py`, `allsides/`, `components.py` | Demon (vision) + Davency + Blender | fixed pipeline | Not an agent: a scripted pipeline |

MCP: `config/mcp.json` (God's Eye's own) is empty; `mcptools.discover()` finds blender, UnityMCP, browse and comfyui from other apps' configs. They are started on demand by the Code tab.

### Problems found
1. **No provider abstraction for chat models.** Chat and the coding agent both call Ollama's `/api/chat` directly, with two separate tool loops. `aimanager/providers.py` runs whole external agents (CLI or a single OpenAI-compatible completion), not models with tool calling.
2. **No orchestrator.** Nothing plans a request into steps, gives steps to different agents, or checks the result against the request. "Agents" differ only by their prompt and tool list.
3. **Self-approval.** The coding agent's review and chat's verify passes use the same model unless a review model is pinned.
4. **Chat and agent runs are not persistent.** GPU jobs survive restarts (`jobs` table with state); a chat or Code run cut off by a restart or a context limit is lost, apart from the partial text. Approvals live in memory only.
5. **Retrieval is keyword-only.** FTS5 over messages, word overlap over memories; no index of project files or decisions; no embeddings (no embedding model).
6. **Memory settings.** Flash attention off and f16 KV cache waste VRAM on long contexts; qwen3.6:35b fits only 30k tokens on the GPU.
7. **Chat editing destroys history.** Editing a message deletes everything after it; there is no branching.
8. **Model benchmark covers 3D only.** Nothing measures the language models' coding, reasoning, tool calling or speed.
9. **No aggregated health / structured logs** for the AI side (`/api/status` and `/api/system/live` exist for services and the machine).
10. **Remote access is impossible by design** (host allow-list, 127.0.0.1). Correct default; there is no authenticated option.

What works and must be kept: everything listed under "Current agents", media/3D pipelines, project memory, Settings > AI Agent Manager, the Models page, the right panel, the Tasks page.

---

## Target architecture

```
frontend (React)            Chat · Agent tasks · Code · Models · Memory · Settings · right context panel
   │ HTTP + SSE
backend/app/main.py         existing routes (unchanged) + include core.api router (/api/core/*)
   │
core/                       the God's Eye AI core (new, modular)
 ├─ providers.py            Provider interface; Ollama (native) and OpenAI-compatible (llama.cpp, LM Studio, vLLM, cloud by choice)
 ├─ registry.py             model registry: every model of every provider, capabilities, size, quant, context, VRAM need, enabled, benchmarks
 ├─ hardware.py             VRAM / RAM / CPU / temperature, fit and offload plan, unload, OOM recovery, load diagnostics
 ├─ routing.py              role -> model with a written reason; never a silent weak fallback
 ├─ tools.py                tool registry with JSON schemas, argument validation, permissions, approvals, logs, retries (fs, terminal, git, verify, web, memory, Blender, Unity, ComfyUI, Ollama, MCP)
 ├─ runtime.py              agent runtime: provider-independent tool loop, context budget, compression
 ├─ agents.py               Main, Reasoning, Coding, Research, Vision, 3D, QA: role, model role, tools, write rights, output contract
 ├─ orchestrator.py         UNDERSTAND → INVESTIGATE → PLAN → EXECUTE → OBSERVE → VERIFY → CORRECT → DELIVER
 ├─ store.py                SQLite: tasks, steps, events, checkpoints, tool calls, approvals (survive restarts)
 ├─ memory.py               short-term (task state), long-term (existing memories), project memory, hybrid retrieval (FTS5 BM25 + vectors when an embedding model exists), compression
 ├─ evaluation.py           objective checks (tests, compile, geometry) + independent QA model; self-review is labelled as such
 ├─ skills.py               SKILL.md skills (Agent Skills format, as on skills.sh) from E:\GodsEye\skills
 ├─ llmbench.py             language-model benchmark (coding with real tests, reasoning, instructions, tool calls, context, vision, speed, memory)
 └─ api.py                  /api/core/* routes
```

Existing modules are reused, not copied: `codeagent` tool implementations, `routing.catalog / num_ctx_for / make_room`, `sysmon`, `mcptools`, `web`, `db`, `projectmemory`, `jobs` (GPU queue), `studiotools`, `unitycheck`, `blender`.

---

## M2. Provider abstraction (done 22 Nov 2026)
- `core/providers.py`: one `chat()` event stream for every provider (token, thinking, tool_calls, done with stats, error with an out-of-memory flag), one internal message format (images, tool calls, tool results).
- `OllamaProvider` (native API) and `OpenAICompatProvider` (llama.cpp `llama-server`, LM Studio, vLLM, or a cloud API added in AI Agent Manager). Models switch without rebuilding: `provider/model` keys.
- More Ollama hosts (other machines on the LAN) can be added: that is the start of distributed inference (each machine is a provider).
- Cloud providers are contacted only with a saved key and local-only mode off; local-only refuses them before anything is sent.
- Tested live: plain replies, tool calls and tool-result round trips on qwen3.5:9b through Ollama's native API and through its OpenAI-compatible `/v1` (the same path llama.cpp and LM Studio use). Unit tests use a real local HTTP server that streams tool-call fragments the way llama-server and vLLM do.

## M3. Model registry, routing, hardware (done 22 Nov 2026)
- `core/registry.py`: every model of every provider, read from the providers: size, quantisation, parameters, MoE experts, layers, context, capabilities (reported, plus ones the user marks), VRAM need at 8k / 32k / 128k (exact KV bytes per token), the longest context that stays on the GPU now, load state and GPU share, enabled state, benchmark scores.
- `core/roles.py`: agent roles (main, reasoning, coding, research, vision, 3D, QA, prompt, summary, embedding) with their own capability needs, context and score weights.
  - A pinned model is never swapped: if unusable, the task stops and says why.
  - Automatic uses measured benchmark scores only when every candidate has them, otherwise a stated rule.
  - A model that does not fit on the GPU at the role's context ranks lower, and the reason says so.
  - QA prefers a different model from the one whose work it checks; when there is none, the verdict is labelled self-review.
- `core/hardware.py`: GPU (VRAM, use, temperature, power, clocks), RAM, CPU; where a model would live at a context (GPU, GPU + system RAM, too big); room-making that keeps other models loaded only when the budget holds them all; one generation at a time per inference host; out-of-memory recovery (unload, free Davency's idle VRAM, halve the context, retry once); load diagnostics (GPU share); Ollama server memory settings with their cost.
- The runtime sizes the context to what is actually sent (long documents, resumed steps), within the model's maximum, then the hardware plan decides GPU or GPU + RAM.
- `core/llmbench.py`: the language-model benchmark (job kind `llmbench` on the GPU queue). Everything is checked by code: 6 programming tasks (Python and JavaScript) run against hidden unit tests, 6 exact-answer reasoning problems with thinking on, 4 machine-checked instruction prompts, tool calling (choice, arguments, no-tool, two-step), a fact hidden in 16k and 40k tokens, a picture drawn with known content, speed, JSON reliability at temperature 0.8, load time, VRAM.

## M4. Orchestrator and agents (done 22 Nov 2026)
- `core/agents.py`: Main, Reasoning, Coding, Research, Vision, 3D specialist, QA. They differ in model role, tools (read-only agents have no write or execute tools), write rights, thinking and output contract (QA returns a JSON verdict, research a source list, the planner a JSON plan).
- `core/runtime.py`: one tool loop for every provider. It checkpoints after every round, compresses near the context limit, recovers from out-of-memory, retries connection errors, nudges a model that describes a change without making it, and does not let a writing agent finish while its changes fail the project's own verification (3 runs, then it must report the failure).
- `core/orchestrator.py`: UNDERSTAND (complexity, agent, explicit requirements) → INVESTIGATE (memory and retrieval) → PLAN (one step, or a reasoning-agent plan with acceptance criteria and dependencies) → EXECUTE → OBSERVE (evidence: model, files, diffs, verification output) → VERIFY (objective checks, then independent QA) → CORRECT (one more attempt with the defects) → DELIVER (final QA of the whole request, then a report). A task is `done` only when the check passed or nothing could check it (`unverified`); otherwise `incomplete`.
- `core/tools.py`: 41 tools with JSON schemas, argument validation and coercion, seven permission levels (read, write, execute, network, gpu, external, destructive), approvals ('always' remembered per project), a logged execution record and retries for transient errors. File, terminal and git tools reuse the Code tab's tested code (read before edit, backups, undo manifest, syntax check, danger list). MCP tools come from the discovered servers with their own schemas.

## M5. Memory, retrieval, persistence (done 22 Nov 2026)
- `core/store.py` (SQLite in godseye.db): tasks, steps (with checkpoints), events, tool calls, approvals. Everything a task needs to continue after a restart.
- `core/memory.py`:
  - project memory notes (decisions, architecture, results), editable;
  - the existing long-term memory, which agents write only with approval;
  - a project index: files chunked into FTS5 with BM25, incremental by size and time, deleted files dropped;
  - hybrid search fusing notes, preferences, files and earlier chats; vectors join automatically when an embedding model exists;
  - context compression that never splits a tool call from its result and keeps the requirements outside the window.
- No embedding model is installed: Ollama refuses `/api/embed` for the chat models, so retrieval is keyword-based until the user approves an embedding model download.

## M6. Coding agent and tools (done 22 Nov 2026)
The coding agent:
- reads before it edits (enforced);
- finds definitions and callers before renaming (`find_symbol`);
- uses the project graph (Graphify) and the repository map;
- edits with backups and an undo per step, across all attempts;
- runs the project's own build or tests, or for Unity compiles C# against the project's Unity assemblies, and loops on real errors;
- works with git (status, diff, log, and commit with approval);
- runs commands only with approval, and dangerous ones are asked every time.

## M7. Interface (done 22 Nov 2026)
- **Agents page:**
  - task composer: agent, model, project folder, plan mode, thinking level, edit / web / commands / independent check switches, images;
  - task list with search;
  - task view: status and check badges, pause / resume / retry / cancel / delete / export, permission requests (allow once / always / deny), requirements, steps (agent, model, attempts, verdict, files changed with Undo, verification output, diffs), live agent text and thinking, the result, and the activity log (model choices with reasons, hardware plan, tool calls, compression, retries, verdicts, corrections, delegation).
- **Settings:** Model Registry (models, capabilities, VRAM per context, load / unload, enable, roles with reasons and pins, benchmark table, providers, Ollama memory settings), Agent Memory (index, search test, project notes, long-term memory), Agent Skills.
- **Right panel:** an Agents section (running tasks, phase, model, waiting permission requests).
- **Chat:** Branch (continue in a new chat from any answer; the original stays) and Export as Markdown.

## M8. Long-running tasks and recovery (done 22 Nov 2026)
- Checkpoint after every tool round.
- Pause, resume, cancel and retry (only failed and skipped steps run again).
- Interrupted tasks resume once automatically after a backend restart (`core.auto_resume`).
- Approvals survive in the database; ones pending at a restart expire and are asked again.
- Correction attempts are always re-checked.

## M10. Local server (done 22 Nov 2026)
- `/api/core/health` (providers, services, tasks, pending approvals).
- Structured JSON-lines log `E:\GodsEye\logs\core.jsonl` (events and tool calls, rotated at 20 MB).
- `backend\supervise.ps1`: restarts the backend if it stops answering for 3 minutes, and only touches God's Eye's own process. It is not registered at login; that is the user's choice.
- Optional remote access, off by default:
  - a 256-bit token stored with DPAPI and shown once;
  - Bearer header or an HttpOnly SameSite cookie;
  - same-origin requests only;
  - remote access can be managed from this PC only;
  - `start-godseye.ps1 -Remote` makes the backend listen on the network, and the Windows Firewall rule is the user's.
- Skills: Agent Skills format (skills.sh). Local skills in `E:\GodsEye\skills`. An install from skills.sh shows the files first and downloads only after confirmation, and the skill starts disabled.

## Measured: language-model benchmark (22 Nov 2026, job 93fe619fde004b2f, RTX 3090, Ollama 0.40.16, f16 KV cache, flash attention off)
Scores 0-100, checked by code. Coding = 6 tasks with hidden unit tests; reasoning = 6 exact-answer problems with thinking (6,000-token budget).

| Model | Coding | Reasoning | Instr. | Tools | Context 14k/34k | Vision | JSON | tok/s | Cold load | VRAM at 8k |
|---|---|---|---|---|---|---|---|---|---|---|
| qwen3.6:27b | **100** | 67 | 100 | 100 | 100 | 100 | 100 | 57.9 | 58 s | 17.8 GB |
| qwen3.8:27b | 83 | **100** | 75 | 100 | 100 | 100 | 100 | 57.5 | 65 s | 17.9 GB |
| qwen3.6:35b MoE | 83 | 83 | 100 | 100 | 100 | 100 | 100 | **158.2** | 90 s | 21.2 GB |
| qwen3.5:27b | 83 | 67 | 100 | 100 | 100 | 100 | 100 | 42.9 | 56 s | 17.0 GB |
| qwen3.5:9b | 67 | 83 | 100 | 100 | 100 | 100 | 100 | 113.8 | 3 s | 6.6 GB |

- Failures that separate the models: eval_expr (an arithmetic parser) failed on 9b, 3.8:27b and 3.5:27b; lru_cache on 9b; parse_duration on 35b. The "divisible" counting problem used up the thinking budget without an answer on four of five models (only qwen3.8:27b answered all six).
- Prompt reading speed at 34k tokens: 9b about 4,300 tokens/s, 35b MoE 2,700 (4% of it in system RAM at 49k context), the 27B models about 1,230.
- Instruction following, tool calling, long context (to 34k), vision and JSON reliability were 100 for all: these tests are too easy to separate the models and should be made harder.
- Automatic routing from these scores: coding qwen3.6:27b, reasoning and QA qwen3.8:27b (so QA is a different model from the coder), main / research / summaries qwen3.5:9b (fastest at equal quality on these tests), vision and 3D qwen3.6:27b (tie at 100, broken by size).

## Measured: agent suite (22 Nov 2026, `E:\GodsEye\benchmarks\agent_suite`, runs 20261122-033823 and 20261122-100146)
All 13 scenarios passed every check written in run_suite.py (files, real compiler, real tests, exact strings, the 3D Engine report):
3D model inspection, deadlock explanation, Unity project analysis (3 planted issues found), C# compiler error fixed (Unity compile check),
multi-file C# rename + clamp (compiles), failing tests fixed without touching tests, game-menu image read, multi-step feature (code + tests +
README), project-memory retrieval, multi-agent plan (slugify per docs), a 50k-token log (planted line found), pause / resume, and recovery after
a backend restart mid-task (interrupted at 10:04:00, resumed from its checkpoint 3 s later, finished with QA pass).
- Models chosen: coding qwen3.6:27b, QA qwen3.8:27b (always a different model from the coder), main qwen3.5:9b.
- Peaks: VRAM 23.4 GB of 24 GB, typical 20.8-22.8 GB; output 85-103 tokens/s on most scenarios (54 on the long-log task with qwen3.8:27b).
- Bugs the suite exposed and that were fixed: Resume ran in a worker thread with no event loop (task left 'queued'); unanswered permission
  requests waited forever and held the agent slot (now refused after 30 min, `core.approval_timeout_min`); Cancel of a queued task was lost;
  Pause did not work while a question was open. Runner bugs: unbounded event replay; captured output of the restart script hung it.

## User-approved changes (22 Nov 2026)
- **Embedding model** `qwen3-embedding:0.6b` (0.60 GB, Ollama verified SHA-256). God's Eye loads it with an 8k context (Ollama's 262k default made it take 4.3 GB of VRAM). Retrieval test on God's Eye's own backend, 10 plain-language questions: right file in the top 5 for 9/10 with vectors vs 8/10 keyword-only; 642 passages embedded in 39 s.
- **Ollama memory settings**: user environment `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0` (Ollama restarted with no job running). KV per token halves (27B: 64 KiB to 34 KiB). A fact in 99,763 tokens was found by qwen3.8:27b at a 106,496-token context fully on the GPU (22.9 GB, 119 s). Re-benchmark: quality the same or better (qwen3.6:27b reasoning 67 to 83); speed measured three times each: qwen3.8:27b 53.7 tok/s (57.5 before), qwen3.6:27b 59.8 (57.9). The benchmark's single speed sample of 26.1 for qwen3.8:27b was a one-off after a cold load. Undo: delete the two user environment variables and restart Ollama.
- **Supervisor at login**: Startup shortcut "God's Eye" now runs `E:\AI\GodsEye\GodsEye-supervised.vbs` (supervise.ps1 -Remote). The old `GodsEye-hidden.vbs` is unchanged; a shortcut backup is in `E:\GodsEye\cache\backups`.
- **Remote access on**: the backend listens on 0.0.0.0:8700; every request from another host needs the token (checked: 403 without, 200 with). An existing Windows Firewall rule ("Python", inbound allow, Public profile, any TCP port for C:\Python313\python.exe) already lets the Wi-Fi network (Public) reach it; Tailscale (Private) needs a rule the user adds.
- **Bug found while enabling remote access**: `config.save_settings` keeps only keys listed in `_defaults`, and `core` was not there, so no AI-core setting (role pins, model switches, providers, skills, remote access) was ever saved in the real app. Fixed (`"core": {}` in config defaults) with a test that writes a real file.
