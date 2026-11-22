"""ModelConfigurationManager: the generation settings each installed picture model really has.

Every setting is either mapped to a real input of the model's workflow (and says which) or marked unsupported with the reason, so
the interface never shows a slider that does nothing. Checked against the workflow templates in E:\\AI\\GodsEye\\workflows.
"""
from .. import comfy

H3_EDIT = {
    "seed": {"supported": True, "kind": "int", "default": None, "maps_to": "KSampler seed",
             "help": "Same seed + same pictures + same prompt gives the same picture. Empty = the project's seed."},
    "steps": {"supported": True, "kind": "int", "min": 4, "max": 12, "default": 6, "maps_to": "KSampler steps",
              "help": "H3 Image is distilled for 6 steps; more steps cost time and rarely add detail."},
    "guidance": {"supported": True, "kind": "float", "min": 1.0, "max": 3.0, "step": 0.1, "default": 1.0, "maps_to": "KSampler cfg",
                 "help": "Prompt guidance. The model is distilled for 1.0; higher follows the text harder but can over-saturate."},
    "resolution": {"supported": True, "kind": "choice", "choices": [1.0, 2.4, 4.0], "default": 1.0, "maps_to": "working size in megapixels",
                   "help": "Picture 1 is scaled to this many megapixels and the result has that size (1.0 = 1024 x 1024). 4.0 is native but ~3x slower."},
    "reference_pictures": {"supported": True, "kind": "int", "min": 1, "max": 5, "default": 5, "maps_to": "pictures connected to MiniMaxH3ImageConditioning",
                           "help": "Image influence: how many real pictures condition the result (the original, the view being fixed, approved views)."},
    "enhancer": {"supported": True, "kind": "bool", "default": False, "maps_to": "H3 prompt enhancer (TextGenerateV2)",
                 "help": "Rewrites the instruction into a long caption. Off sends your exact wording, which keeps details more reliably."},
    "reference_strength": {"supported": False, "why": "H3 Image has no reference-strength input: connected pictures always condition fully. "
                                                      "Use 'reference pictures' to change how many are used."},
    "denoise": {"supported": False, "why": "H3 Image edit starts from noise and takes the reference through its conditioning, so there is no "
                                           "image-to-image denoise strength."},
    "style_strength": {"supported": False, "why": "H3 Image has no style input."},
    "detail_preservation": {"supported": False, "why": "Not a model parameter. Turning the prompt enhancer off keeps your exact wording."},
}
QWEN_EDIT = {
    "seed": H3_EDIT["seed"],
    "reference_pictures": {"supported": True, "kind": "int", "min": 1, "max": 1, "default": 1, "maps_to": "the template's one LoadImage",
                           "help": "This template takes one picture: the original is NOT sent with corrections when this model is used."},
    **{k: {"supported": False, "why": "fixed by the 4-step Lightning template"} for k in ("steps", "guidance", "resolution", "enhancer")},
    **{k: H3_EDIT[k] for k in ("reference_strength", "denoise", "style_strength", "detail_preservation")},
}
SPECS = {"edit_h3": {"name": comfy.ENGINE_NAMES["edit_h3"], "max_pictures": 5, "settings": H3_EDIT},
         "edit": {"name": comfy.ENGINE_NAMES["edit"], "max_pictures": 1, "settings": QWEN_EDIT}}


def engines() -> list[dict]:
    """Installed picture-edit engines with their settings, best first."""
    out = []
    for key in ("edit_h3", "edit"):
        miss = comfy.missing(key)
        out.append({"key": key, **SPECS[key], "installed": not miss, "missing": [m["file"] for m in miss]})
    return out


def default_engine() -> str:
    return comfy.pick("edit")


def defaults(engine: str) -> dict:
    d = {k: s["default"] for k, s in SPECS[engine]["settings"].items() if s.get("supported")}
    if engine == "edit_h3":   # the quality mode sets the working resolution (FAST 1.0, HIGH 2.4, ULTRA 4.0 = native)
        from .. import quality_modes
        d["resolution"] = quality_modes.get("h3_mp")
    return d


def validate(engine: str, settings: dict | None) -> dict:
    """Clamp the given settings to what the engine supports. A value for an unsupported setting is refused with the reason."""
    if engine not in SPECS:
        raise ValueError(f"unknown picture model {engine}")
    spec, out = SPECS[engine]["settings"], defaults(engine)
    for k, v in (settings or {}).items():
        if v in (None, ""):
            continue
        s = spec.get(k)
        if s is None:
            raise ValueError(f"unknown setting '{k}'")
        if not s.get("supported"):
            raise ValueError(f"{SPECS[engine]['name']} has no '{k}' setting: {s['why']}")
        if s["kind"] == "bool":
            out[k] = bool(v)
        elif s["kind"] == "choice":
            out[k] = min(s["choices"], key=lambda c: abs(float(c) - float(v)))
        elif s["kind"] == "int":
            out[k] = int(v) if "min" not in s else max(s["min"], min(s["max"], int(v)))
        else:
            out[k] = max(s["min"], min(s["max"], float(v)))
    return out


def workflow_params(engine: str, settings: dict) -> dict:
    """Validated settings -> the parameters comfy.build reads."""
    s = validate(engine, settings)
    p = {"enhance": bool(s.get("enhancer", False))}
    if engine == "edit_h3":
        p.update(steps=s["steps"], cfg=s["guidance"], mp=s["resolution"], extra_mp=1.0)
    return p
