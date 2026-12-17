"""Paths, endpoints and persisted user settings for God's Eye."""
import json, os, threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # application code (wherever it was cloned; E:\AI\GodsEye on the original PC)
CONFIG_DIR = ROOT / "config"
STORAGE_FILE = CONFIG_DIR / "storage.json"
DEFAULT_DATA_ROOT = r"E:\GodsEye" if Path("E:\\").exists() else str(ROOT / "data")   # change it in Settings > Local Model Storage


def _load_storage() -> dict:
    try:
        return json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


_st = _load_storage()
DATA_ROOT = Path(_st.get("data_root") or DEFAULT_DATA_ROOT)   # everything the app produces lives here
CACHE_DIR = DATA_ROOT / "cache"
DB_PATH = DATA_ROOT / "database" / "godseye.db"
OUTPUTS = DATA_ROOT / "outputs"
IMAGES = OUTPUTS / "images"
VIDEOS = OUTPUTS / "videos"
MODELS3D = OUTPUTS / "3d-models"
UPLOADS = DATA_ROOT / "uploads"
EXPORTS = DATA_ROOT / "exports"


def save_storage(**kw) -> None:
    d = {**_load_storage(), **kw}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    STORAGE_FILE.write_text(json.dumps(d, indent=2), encoding="utf-8")


def storage_limit_gb() -> float:
    return float(_load_storage().get("limit_gb", 0) or 0)   # 0 = unlimited


WORKFLOWS = ROOT / "workflows"
LOGS = ROOT / "logs"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
FRONTEND_DIST = ROOT / "frontend" / "dist"
BLENDER_SCRIPT = ROOT / "backend" / "blender" / "process.py"

HOST, PORT = "127.0.0.1", 8700
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", "127.0.0.1:5173", "localhost:5173"}
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}", "http://127.0.0.1:5173", "http://localhost:5173"}

OLLAMA_URL = "http://127.0.0.1:11434"   # not "localhost": on Windows that tries IPv6 first and costs ~0.3 s per connection
COMFY_URL = "http://127.0.0.1:8188"
COMFY_WS = "ws://127.0.0.1:8188"
COMFY_SHARED = Path(r"C:\Users\akash\AppData\Local\Comfy-Desktop\ComfyUI-Shared")
COMFY_IN = COMFY_SHARED / "input"
COMFY_OUT = COMFY_SHARED / "output"
MODEL_ROOTS = [COMFY_SHARED / "models", Path(r"E:\comfy\ComfyUI\ComfyUI\models")]
COMFY_PY = Path(r"E:\comfy\ComfyUI\ComfyUI\.venv\Scripts\python.exe")
COMFY_DIR = Path(r"E:\comfy\ComfyUI")
COMFY_YAML = Path(os.path.expandvars(r"%APPDATA%\Comfy Desktop\instance-model-paths\inst-1794939179912.yaml"))
COMFY_MCP = Path(r"C:\Users\akash\AppData\Roaming\Python\Python313\Scripts\comfy-mcp.exe")
COMFY_CLI = Path(r"C:\Users\akash\AppData\Roaming\Python\Python313\Scripts\comfy.exe")
OPENCODE_CFG = Path(r"C:\Users\akash\.config\opencode\opencode.json")
BLENDER_ROOT = Path(r"C:\Program Files\Blender Foundation")

PREFERRED_MODELS = ["qwen3.8:27b", "gemma4:26b-a4b-it-mtp-q4_K_M", "qwen3-coder:30b", "gpt-oss:20b", "glm-4.7-flash:latest", "qwen3.5:4b",
                    "qwen3.6:27b", "qwen3.5:27b", "qwen3.6:35b", "qwen3.5:9b"]

DEFAULT_SYSTEM = (
    "You are Demon, the AI assistant inside God's Eye, a private local studio running entirely on the user's own PC. "
    "Answer clearly and accurately; use Markdown and fenced code blocks where useful. "
    "The application, not you, handles image, video and 3D generation requests - if the user wants media "
    "generated, say they can simply describe it (or use the Image / Video / 3D tiles)."
)

_lock = threading.Lock()
_defaults = {
    "preferred_model": "",  # empty => first available from PREFERRED_MODELS
    "system_prompt": DEFAULT_SYSTEM,
    "num_ctx": 16384,
    "quality_mode": "ultra",   # FAST / HIGH QUALITY / ULTRA PRECISION (app/quality_modes.py); the user's preferred default is ULTRA
    "show_thinking": False,
    "temperature": 0.7,
    "max_mode": False,   # performance profile (bigger context, models kept resident, deeper web research)
    "internet": False,   # let Demon search the web / read pages
    "autostart_comfy": True,  # start ComfyUI automatically when God's Eye starts and it is not running
    "theme": "retro",    # UI theme: dark | light | gold | green | retro
    "folder_memory_only": False,  # inside a folder with project memory, use ONLY that folder's MEMORY.md (and its chats)
    "auto_learn": True,  # extract durable facts from chats into memory + reuse liked answers as examples
    "combined": False,
    "ram_context": False,
    "legacy_ladder": False,  # Thinking slider: False = Low 4K, Medium 8K, High 16K, Extra 32K ... King; True = even steps from a quarter of King
    "graphify_context": True,   # Code tab: build a Graphify code graph of each opened project (in God's Eye's cache) and give Demon the related slice   # long memory: when the memory length does not fit on the GPU, keep it and let Demon AI hold the rest in system RAM (slower)   # Combined mode: GPU + CPU + RAM + SSD together (part of the model in RAM, more headroom). Off = GPU only
    "cpu_threads": 0,    # 0 = Ollama default; otherwise CPU threads for the parts of a model that run on the CPU
    "gpu_share": 100,    # % of model layers kept on the GPU; the rest run on CPU + system RAM (saves VRAM, slower)
    "num_batch": 0,      # 0 = Ollama default prompt batch size
    "memory": True,      # local long-term notes retrieved into every chat
    "agents_enabled": {},
    "engines": {},          # per task which ComfyUI model to use: {"t2i": "t2i_h3" | "t2i", "edit": ..., "video": ...}; empty = best installed
    "routing": {},          # per task which Demon model to use (code, review, vision, prompt, memory); empty = Automatic. Chat uses preferred_model
    "model_ctx": {},        # per Demon model a fixed context length in tokens; missing/0 = the global num_ctx (capped to what fits on the GPU)
    "code_last": "",      # last project folder opened in the Code tab
    "code_prefs": {},     # per project folder: agent, model, thinking, web, editing, DEMON.md upkeep, panel
    "ai_manager": {},     # AI Agent Manager: active/default provider, local-only mode, routing, per-provider settings (keys are NOT here: DPAPI secrets)
    "models3d": {},       # 3D Generation Models: default single-picture / multi-view backend (see aimanager/models3d.py)
    "pipeline": {},       # 3D Asset Pipeline: {"tripo_enabled": false} (the optional Tripo cloud provider is off by default; key = DPAPI secret)
    "workspace_agents": {},   # the AI agent each workspace uses (pipeline/agent.py): {"model3d": "auto" | "model:<key>" | "cli:<id>", ...}
    "core": {},           # AI core (app/core): role pins, model overrides, extra providers, skills, remote access, auto_resume, approval timeout
    "code_recent": [],   # project folders opened in the Code tab  # per-agent opt-in to send prompts to other signed-in AI CLIs (Claude Code, Codex, Kimi)
}


def get_settings() -> dict:
    with _lock:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    return {**_defaults, **data}


def save_settings(patch: dict) -> dict:
    cur = get_settings()
    for k, v in patch.items():
        if k in _defaults:
            cur[k] = v
    with _lock:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


for p in (IMAGES, VIDEOS, MODELS3D, UPLOADS, CACHE_DIR, EXPORTS, WORKFLOWS, LOGS, CONFIG_DIR, DB_PATH.parent):
    Path(p).mkdir(parents=True, exist_ok=True)
