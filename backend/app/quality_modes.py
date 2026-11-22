"""Quality modes: FAST, HIGH QUALITY, ULTRA PRECISION (the default). Each mode is a set of REAL settings of the installed models; a
mode never switches to a different (lower) model. A setting given explicitly in a request always wins over the mode.

What more time buys in each mode (measured on this RTX 3090; times are typical, not promised):
  picture resolution  H3 Image works at 1.0 / 2.4 / 4.0 MP (4.0 = its native size, ~3x the time of 1.0)
  polygon budget      game mesh 2,000 / 6,000 / 30,000 faces (QuadriFlow target; LODs are made from it)
  texture size        1024 / 2048 / 4096 px baked maps (base colour, normal, ORM)
  view redraws        a view or part picture that fails its check is redrawn 0 / 1 / 1 time(s)
  assembly atlas      2048 / 4096 / 4096 px when part meshes are assembled
"""
from . import config as C

MODES = {
    "fast": {"label": "FAST", "budget": "low", "tex": 1024, "h3_mp": 1.0, "redraws": 0, "atlas": 2048,
             "use": "Quick drafts: lower resolution pictures, lighter mesh, 1K textures"},
    "high": {"label": "HIGH QUALITY", "budget": "medium", "tex": 2048, "h3_mp": 2.4, "redraws": 1, "atlas": 4096,
             "use": "Balanced: 2.4 MP pictures, 6k-face game mesh, 2K textures"},
    "ultra": {"label": "ULTRA PRECISION", "budget": "ultra", "tex": 4096, "h3_mp": 4.0, "redraws": 1, "atlas": 4096,
              "use": "Maximum detail the installed models give: native 4 MP pictures, 30k-face game mesh, 4K textures"},
}
DEFAULT = "ultra"


def current() -> str:
    m = str(C.get_settings().get("quality_mode") or DEFAULT)
    return m if m in MODES else DEFAULT


def get(key: str, mode: str | None = None):
    return MODES[mode if mode in MODES else current()][key]


def describe() -> dict:
    return {"current": current(), "default": DEFAULT, "modes": MODES}
