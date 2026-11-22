"""CAD design specification: the single source of truth of a CAD project version.

The spec is plain JSON. Every length is in millimetres and every angle in degrees inside the spec (the UI shows the project's
display units). Any numeric field can be a number or an expression string "=base_length/2 - 10" that refers to parameters;
normalise() turns those into {"value": <mm>, "expr": "Params.base_length/2 - 10"} so FreeCAD binds them to its spreadsheet.

compile_spec() asks the selected AI (local Ollama model with the reference images as real image inputs, or a CLI agent such as
Claude Code / Codex / Gemini with the local vision model's reading of the images) to turn a request into this spec. The AI only
writes the spec; the geometry is always made by FreeCAD (app/cad/fc_build.py). Estimated values are marked "estimated", never
presented as measured, and missing essentials come back as questions.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re

UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
OPS = {"box", "cylinder", "cone", "sphere", "torus", "pad", "pocket", "hole", "revolve", "loft", "sweep", "fillet", "chamfer", "shell",
       "linear_pattern", "polar_pattern", "mirror"}
SHAPES = {"rect", "circle", "circles", "polygon", "slot"}
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
RESERVED = {"mm", "cm", "m", "km", "in", "ft", "deg", "rad", "t", "g", "kg", "s", "h", "N", "W", "V", "A", "pi", "e"}


class SpecError(ValueError):
    pass


# ------------------------------------------------------------------ safe arithmetic for expressions
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUN = {"sqrt": math.sqrt, "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
        "tan": lambda d: math.tan(math.radians(d)), "abs": abs, "min": min, "max": max}


def evaluate(expr: str, params: dict[str, float]) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.Name):
            if n.id in params:
                return float(params[n.id])
            if n.id == "pi":
                return math.pi
            raise SpecError(f"unknown parameter '{n.id}' in '{expr}'")
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUN:
            return float(_FUN[n.func.id](*[ev(a) for a in n.args]))
        raise SpecError(f"unsupported expression '{expr}'")
    return ev(ast.parse(expr, mode="eval"))


def freecad_expr(expr: str, params: dict) -> str:
    """'base_length/2 - 10' -> 'Params.base_length/2 - 10' (FreeCAD reads unitless numbers in a length expression as mm)."""
    return re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", lambda m: f"Params.{m.group(1)}" if m.group(1) in params else m.group(1), expr)


def _num(v, params, where):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict) and "value" in v:
        return v
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("="):
            s = s[1:]
        if s in params or re.search(r"[A-Za-z_]", s):
            return {"value": round(evaluate(s, params), 6), "expr": freecad_expr(s, params)}
        try:
            return float(s)
        except ValueError:
            raise SpecError(f"{where}: '{v}' is not a number or an expression")
    return v


def _plain(v):
    return v["value"] if isinstance(v, dict) else v


NUMERIC = {"x", "y", "z", "rx", "ry", "rz", "offset", "length", "width", "height", "radius", "radius1", "radius2", "depth", "diameter", "angle",
           "size", "thickness", "count", "spacing", "w", "h", "d", "r"}


def normalise(spec: dict) -> dict:
    """Validated copy with parameters in mm / deg and every numeric field resolved. Raises SpecError with what is wrong."""
    if not isinstance(spec, dict):
        raise SpecError("the specification must be a JSON object")
    s = json.loads(json.dumps(spec))
    s.setdefault("name", "CAD design")
    s["units"] = s.get("units") if s.get("units") in UNITS else "mm"
    params: dict[str, float] = {}
    raw = s.get("parameters") or {}
    if isinstance(raw, list):
        raw = {p["name"]: p for p in raw if isinstance(p, dict) and p.get("name")}
    clean = {}
    for name, p in raw.items():
        if not NAME.match(name) or name in RESERVED:
            raise SpecError(f"parameter name '{name}' is not allowed (letters, digits, _; not a unit name)")
        p = p if isinstance(p, dict) else {"value": p}
        v = p.get("value")
        if isinstance(v, str) and (v.strip().startswith("=") or re.search(r"[A-Za-z_]", v)):
            v = evaluate(v.strip().lstrip("="), params)
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise SpecError(f"parameter '{name}' has no numeric value")
        unit = p.get("unit") if p.get("unit") in ("mm", "deg", "") else ("deg" if "angle" in name else "mm")
        params[name] = v
        clean[name] = {"value": v, "unit": unit, "desc": str(p.get("desc") or "")[:160], "source": p.get("source") or "user"}
    s["parameters"] = clean
    comps = s.get("components") or []
    if not comps:
        raise SpecError("the design has no components")
    names = set()
    for ci, c in enumerate(comps):
        c["name"] = str(c.get("name") or f"Part{ci + 1}")[:60]
        if c["name"] in names:
            raise SpecError(f"two components are called '{c['name']}'")
        names.add(c["name"])
        pl = c.get("placement") or {}
        c["placement"] = {k: _num(pl.get(k, 0), params, f"{c['name']}.placement.{k}") for k in ("x", "y", "z", "rx", "ry", "rz")}
        if c.get("color") and not (isinstance(c["color"], list) and len(c["color"]) == 3):
            c["color"] = None
        ids = set()
        for fi, f in enumerate(c.get("features") or []):
            where = f"{c['name']} feature {fi + 1}"
            if f.get("op") not in OPS:
                raise SpecError(f"{where}: unknown operation '{f.get('op')}' (allowed: {', '.join(sorted(OPS))})")
            f["id"] = re.sub(r"[^A-Za-z0-9_]", "_", str(f.get("id") or f"{f['op'].title().replace('_', '')}{fi + 1:03d}"))
            if f["id"] in ids:
                raise SpecError(f"{where}: duplicate feature id {f['id']}")
            ids.add(f["id"])
            for k in list(f):
                if k in NUMERIC:
                    f[k] = _num(f[k], params, f"{where}.{k}")
            if f.get("profile"):
                pr = f["profile"]
                if pr.get("shape", "rect") not in SHAPES:
                    raise SpecError(f"{where}: profile shape must be one of {sorted(SHAPES)}")
                for k in ("w", "h", "d", "r", "length", "width"):
                    if k in pr:
                        pr[k] = _num(pr[k], params, f"{where}.profile.{k}")
                if pr.get("positions"):
                    pr["positions"] = [[_num(a, params, where), _num(b, params, where)] for a, b in pr["positions"]]
            if f.get("positions"):
                f["positions"] = [[_num(a, params, where), _num(b, params, where)] for a, b in f["positions"]]
            for key in ("points", "path"):   # revolve / polygon outlines and sweep paths may use parameters too (values only: outlines are rebuilt)
                if f.get(key):
                    f[key] = [[_plain(_num(a, params, where)), _plain(_num(b, params, where))] for a, b in f[key]]
            if f.get("profile", {}).get("points"):
                f["profile"]["points"] = [[_plain(_num(a, params, where)), _plain(_num(b, params, where))] for a, b in f["profile"]["points"]]
            if f["op"] in ("pad", "pocket") and not f.get("profile"):
                raise SpecError(f"{where}: {f['op']} needs a profile (rect, circle, circles, polygon or slot)")
            if f["op"] == "hole" and not (f.get("positions") or f.get("profile")):
                raise SpecError(f"{where}: hole needs positions [[x, y], ...]")
            if f["op"] == "revolve" and len(f.get("points") or []) < 3:
                raise SpecError(f"{where}: revolve needs a closed profile of 3+ points [r, z]")
            if f["op"] in ("linear_pattern", "polar_pattern", "mirror") and not f.get("features"):
                raise SpecError(f"{where}: {f['op']} must name the features it repeats")
            if f["op"] == "loft":
                for sec in f.get("sections") or []:
                    for k in ("w", "h", "d", "r", "offset", "x", "y"):
                        if k in sec:
                            sec[k] = _num(sec[k], params, where)
                if len(f.get("sections") or []) < 2:
                    raise SpecError(f"{where}: loft needs 2+ sections")
        if not c.get("features"):
            raise SpecError(f"component '{c['name']}' has no features")
    return s


def set_params(spec: dict, values: dict[str, float]) -> dict:
    """A new spec with some parameter values changed (values in mm / deg). Everything that refers to them follows at the rebuild."""
    s = json.loads(json.dumps(spec))
    for k, v in values.items():
        if k not in s.get("parameters", {}):
            raise SpecError(f"no parameter '{k}'")
        s["parameters"][k]["value"] = float(v)
        s["parameters"][k]["source"] = "user"
    return reevaluate(s)


def reevaluate(spec: dict) -> dict:
    """Recompute every expression's value from the current parameters (the expressions themselves are kept)."""
    params = {k: p["value"] for k, p in spec.get("parameters", {}).items()}

    def walk(o):
        if isinstance(o, dict):
            if "expr" in o and "value" in o and isinstance(o["expr"], str):
                o["value"] = round(evaluate(o["expr"].replace("Params.", ""), params), 6)
                return o
            for k, v in o.items():
                o[k] = walk(v)
        elif isinstance(o, list):
            return [walk(x) for x in o]
        return o
    return walk(json.loads(json.dumps(spec)))


# ------------------------------------------------------------------ the AI compiler
SCHEMA = """Write a CAD design specification as ONE ```json block. All lengths in millimetres, angles in degrees.
{
 "name": "short name", "units": "mm" (display units the user asked for: mm, cm, m or in; values are still written in mm),
 "material": "e.g. aluminium 6061",
 "parameters": {"base_length": {"value": 100, "unit": "mm", "desc": "...", "source": "user" | "image" | "estimated"}, ...},
 "components": [
  {"name": "Base", "material": "...", "color": [0.6, 0.62, 0.65],
   "placement": {"x": 0, "y": 0, "z": 0, "rx": 0, "ry": 0, "rz": 0},
   "features": [ {"id": "BasePlate", "op": "...", ...}, ... ]}
 ],
 "assembly": [{"part": "Neck", "relation": "sits on top of Base", "how": "placement z = base_thickness"}],
 "manufacturing": ["e.g. CNC milled, 3D printed, sheet metal"],
 "estimated": ["what you had to estimate and why"],
 "questions": ["essential dimensions that are missing"]
}
Numbers may be expressions of parameters: "=base_length/2 - 10". Put every important dimension in "parameters" and refer to it,
so the user can edit it. Placement and features are in each component's own coordinates; the XY plane is the ground, +Z is up.
Operations (each is a real FreeCAD PartDesign feature, applied in order):
- box {length (X), width (Y), height (Z), x, y, z, rx, ry, rz, centered: true (centred in X/Y, bottom at z), subtract: false}
- cylinder {radius, height, x, y, z, rx, ry, rz, subtract}   - cone {radius1, radius2, height, ...}   - sphere {radius, ...}   - torus {radius1, radius2, ...}
- pad {plane: "XY"|"XZ"|"YZ", offset (distance along the plane normal), x, y (profile centre), length, midplane, reversed,
       profile: {shape: "rect", w, h} | {shape: "circle", d} | {shape: "circles", d, positions: [[x, y], ...]} | {shape: "polygon", points: [[x, y], ...]} | {shape: "slot", length, width}}
- pocket {same as pad, depth (or through: true for through-all)}
- hole {plane, offset (the face it starts from), positions: [[x, y], ...], diameter, through: true | depth, thread: "M6" (optional, modelled ISO thread)}
- revolve {points: [[r, z], ...] closed profile right of the Z axis, angle: 360}   (round parts: bases, knobs, hubs, housings)
- loft {sections: [{shape: "rect"|"circle", w, h | d, offset (height)}, ...]}
- sweep {path: [[x, z], ...] polyline in the XZ plane starting upward, radius}   (tubes, wire, handles)
- fillet {radius, edges: "vertical" | "top" | "bottom" | "circular" | "outer" | "all"}   - chamfer {size, edges: same}
- shell {thickness, open: "top" | "bottom" | null}
- linear_pattern {features: [ids], direction: "X"|"Y"|"Z", count, spacing}   - polar_pattern {features: [ids], axis: "Z", count, angle: 360}
- mirror {features: [ids], plane: "YZ"|"XZ"|"XY"}
Rules: use the user's numbers exactly. A value the user did not give is "estimated" (say so in "estimated"); never present an estimate
from a photograph as a measurement. If an essential dimension is missing and cannot be reasonably estimated, ask in "questions".
Each component must be one closed solid: its first feature adds material. Multi-part objects get one component per real part,
placed so they touch where they should (use parameter expressions in placement)."""

EXAMPLE = """Example request: "mounting bracket, 100 mm base length, 60 mm width, 8 mm thickness, two 6 mm mounting holes, a 90-degree vertical support plate".
```json
{"name": "Mounting bracket", "units": "mm", "material": "steel",
 "parameters": {"base_length": {"value": 100, "unit": "mm", "source": "user"}, "base_width": {"value": 60, "unit": "mm", "source": "user"},
  "thickness": {"value": 8, "unit": "mm", "source": "user"}, "hole_d": {"value": 6, "unit": "mm", "source": "user"},
  "plate_height": {"value": 60, "unit": "mm", "source": "estimated", "desc": "height of the vertical plate (not given)"},
  "hole_inset": {"value": 15, "unit": "mm", "source": "estimated"}},
 "components": [{"name": "Bracket", "material": "steel", "features": [
  {"id": "BasePlate", "op": "box", "length": "=base_length", "width": "=base_width", "height": "=thickness"},
  {"id": "Upright", "op": "box", "length": "=thickness", "width": "=base_width", "height": "=plate_height", "x": "=-base_length/2 + thickness/2", "z": "=thickness"},
  {"id": "MountHoles", "op": "hole", "plane": "XY", "offset": "=thickness", "diameter": "=hole_d", "through": true,
   "positions": [["=base_length/2 - hole_inset", "=base_width/4"], ["=base_length/2 - hole_inset", "=-base_width/4"]]},
  {"id": "Rounds", "op": "fillet", "radius": 2, "edges": "vertical"}]}],
 "estimated": ["plate height 60 mm and hole inset 15 mm were not given"], "questions": []}
```"""


def extract_json(text: str) -> dict:
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    for b in blocks[::-1] or [text]:
        try:
            return json.loads(b)
        except (ValueError, TypeError):
            m = re.search(r"\{.*\}", b or "", re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except ValueError:
                    pass
    raise SpecError("the AI did not return a readable JSON specification")
