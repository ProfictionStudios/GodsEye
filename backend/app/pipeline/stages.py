"""The pipeline's stages: what each one takes, what it makes, what must be approved first, and which batch builds its local provider.

Version kinds are grouped. A stage that "needs" a group runs only on that group's current version, which must be approved, not
stale and validated. A stage that "takes" a group runs on that group's newest version, approved or not (inspection and repair look
at a mesh before anyone approves it).
"""
from dataclasses import dataclass

GEOMETRY_KINDS = ("hd_mesh", "prod_mesh", "repaired_mesh", "optimised_mesh", "retopo_mesh", "parts")
GROUP = {**{k: "geometry" for k in GEOMETRY_KINDS}, "reference": "reference", "uv": "uv", "texture_set": "texture", "rig": "rig",
         "animation": "animation", "export": "export"}
# a version of group G is valid only while the group versions it was made from are the project's current ones (Tripo: retopo
# invalidates UVs and textures, Smart UV discards textures). A newly approved version of a group makes the dependants of the
# group's older versions stale: they are kept, never deleted, but no gate accepts them.
DEPENDS = {"reference": (), "geometry": ("reference",), "uv": ("geometry",), "texture": ("geometry", "uv"), "rig": ("geometry",),
           "animation": ("rig",), "export": ("geometry", "texture", "rig", "animation")}


@dataclass(frozen=True)
class Stage:
    key: str
    title: str
    description: str
    capability: str
    output: str | None          # version kind it makes; None = a report about its input
    needs: tuple = ()           # groups whose current version must be approved, valid and not stale
    takes: tuple = ()           # groups whose newest version is the input (approval not required)
    uses: tuple = ()            # groups whose current version is used when there is one (approved, valid, not stale); none is fine
    batch: int = 2              # the batch that builds its local provider


STAGES: dict[str, Stage] = {s.key: s for s in (
    Stage("reference", "Reference picture", "Stores the picture as an untouchable original, builds one subject per picture, "
          "checks resolution and subject count.", "image_prep", "reference", batch=2),
    Stage("hd_mesh", "HD mesh", "Generates the high-detail source mesh from the approved reference. It is kept exactly as the "
          "generator made it.", "reconstruct_hd", "hd_mesh", needs=("reference",), batch=2),
    Stage("prod_mesh", "Smart mesh", "Generates a clean production mesh with a polygon budget (quads or triangles).",
          "reconstruct_prod", "prod_mesh", needs=("reference",), batch=3),
    Stage("inspect", "Inspect mesh", "Measures the newest mesh: holes, non-manifold edges, components, wall thickness, size.",
          "inspect", None, takes=("geometry",), batch=2),
    Stage("repair", "Repair mesh", "Repairs measured defects as a new version, measured again afterwards.", "repair",
          "repaired_mesh", takes=("geometry",), batch=4),
    Stage("optimise", "Optimise mesh", "Cleans up and simplifies the approved mesh as a new version: merge by distance, degenerate faces, "
          "loose pieces, normals, limited dissolve, planar, collapse decimation to a polygon target; a voxel remesh only when asked. "
          "Measured against its input both ways. Not retopology.", "optimise", "optimised_mesh", needs=("geometry",), batch=11),
    Stage("segment", "Segment", "Splits the mesh into named parts (simple, balanced or detailed).", "segment", "parts",
          needs=("geometry",), batch=5),
    Stage("retopo", "Retopologize", "Rebuilds the approved mesh as quads or triangles with a polygon budget.", "retopo", "retopo_mesh",
          needs=("geometry",), batch=6),
    Stage("uv", "UVs", "Unwraps the approved mesh.", "uv", "uv", needs=("geometry",), batch=6),
    Stage("texture", "Textures", "Generates textures for the approved mesh and UVs (never changes them).", "texture", "texture_set",
          needs=("geometry", "uv"), batch=7),
    Stage("rig", "Rig", "Builds a skeleton and weights, then tests joint deformation.", "rig", "rig", needs=("geometry",), batch=8),
    Stage("animation", "Animation", "Applies or generates motion for the approved rig.", "motion", "animation", needs=("rig",), batch=8),
    Stage("export", "Export", "Exports the approved asset and checks it by importing it again.", "export", "export",
          needs=("geometry",), uses=("texture", "rig", "animation"), batch=9),
)}

CATEGORIES = ("prop", "character", "creature", "vehicle", "weapon", "furniture", "architecture", "other")
TARGETS = ("game", "render", "animation", "print", "general")
INPUT_MODES = ("text", "image", "multi_image")


def workflow(spec: dict) -> list[dict]:
    """The stages this asset needs, in order (the brief's workflows: static prop, high detail, game character, 3D print). Decided
    from the spec's fields, never by a language model. 'required': False marks a stage that runs only when a measurement asks for
    it (repair when inspection finds defects, retopo when the mesh is over budget)."""
    from . import providers                     # late: providers imports this module
    target = spec.get("target") or "general"
    rigged = bool(spec.get("rig")) or (spec.get("category") in ("character", "creature") and target == "animation")
    out = [("reference", True)]
    # a Smart Mesh (production topology at generation) only when a provider for it can run here; otherwise the HD mesh is generated
    # and the retopo stage makes the production mesh (Tripo: retopo is not needed after Smart Mesh)
    smart = (spec.get("topology") in ("quad", "triangle") and target in ("game", "animation")
             and any(p.available()["ok"] for p in providers.REGISTRY["prod_mesh"]))
    out.append(("prod_mesh" if smart else "hd_mesh", True))
    out += [("inspect", True), ("repair", False), ("optimise", False)]     # optimise: only when the user asks (redesign Batch 3)
    if spec.get("segmentation"):
        out.append(("segment", True))
    if target != "print":
        out += [("retopo", target in ("game", "animation") and not smart), ("uv", True)]
        if (spec.get("texture") or "pbr") != "none":
            out.append(("texture", True))
    if rigged:
        out += [("rig", True), ("animation", True)]
    out.append(("export", True))
    return [{"stage": k, "required": r, "title": STAGES[k].title} for k, r in out]
