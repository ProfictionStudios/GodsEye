"""Bone roles and the names common rigs use for them (Mixamo, Mesh2Motion / Unreal-style, Blender Rigify-style, Unity humanoid, Biped).
Pure Python, imported by the Blender scripts (blender_rig.py, blender_mocap.py) and by the backend."""

_SIDE = {
    "thigh": ["{L}upleg", "thigh_{l}", "thigh.{l}", "{l}_thigh", "{L}upperleg", "upperleg.{l}", "upperleg_{l}", "{l}_upperleg", "{L}thigh", "{l}thigh"],
    "shin": ["{L}leg", "calf_{l}", "shin.{l}", "{l}_calf", "{L}lowerleg", "lowerleg.{l}", "lowerleg_{l}", "{l}_shin", "{l}_lowerleg", "{L}knee", "{l}calf", "{L}calf"],
    "foot": ["{L}foot", "foot_{l}", "foot.{l}", "{l}_foot", "{l}foot"],
    "toe": ["{L}toebase", "ball_{l}", "toe.{l}", "{l}_toe", "toes_{l}", "{L}toe", "toe_{l}", "{l}toe0", "{L}toes", "{l}_ball"],
    "clavicle": ["{L}shoulder", "clavicle_{l}", "shoulder.{l}", "{l}_clavicle", "{l}clavicle", "{L}clavicle", "{l}_shoulder"],
    "upperarm": ["{L}arm", "upperarm_{l}", "upper_arm.{l}", "{l}_upperarm", "{L}upperarm", "arm_{l}", "upperarm.{l}", "{l}upperarm", "{l}_arm"],
    "forearm": ["{L}forearm", "lowerarm_{l}", "forearm.{l}", "{l}_forearm", "{L}lowerarm", "lowerarm.{l}", "{l}forearm", "{l}_lowerarm", "forearm_{l}"],
    "hand": ["{L}hand", "hand_{l}", "hand.{l}", "{l}_hand", "{l}hand"],
}
NAMES: dict[str, list[str]] = {
    "hips": ["hips", "pelvis", "hip", "root_pelvis", "bip01pelvis", "bip001pelvis"],
    "spine": ["spine", "spine_01", "spine.001", "spine1", "spine01", "spine_1"],
    "neck": ["neck", "neck_01", "neck.001", "neck1", "neck01", "neck_1"],
    "head": ["head", "head_01"],
}
for _k, _pats in _SIDE.items():
    for _s, _L, _l in (("l", "left", "l"), ("r", "right", "r")):
        NAMES[f"{_s}_{_k}"] = [p.format(L=_L, l=_l) for p in _pats]

# roles a full-body retarget needs; everything else is optional
REQUIRED = ["hips", "l_thigh", "l_shin", "r_thigh", "r_shin", "l_upperarm", "l_forearm", "r_upperarm", "r_forearm"]
ROLES = ["hips", "spine", "neck", "head", "l_clavicle", "l_upperarm", "l_forearm", "l_hand", "r_clavicle", "r_upperarm", "r_forearm", "r_hand",
         "l_thigh", "l_shin", "l_foot", "l_toe", "r_thigh", "r_shin", "r_foot", "r_toe"]


def norm(name: str) -> str:
    n = name.lower().replace(" ", "")
    for p in ("mixamorig:", "mixamorig1:", "mixamorig_", "mixamorig1_", "def-", "orig_", "bip01", "bip001", "armature|", "cc_base_"):
        if n.startswith(p):
            n = n[len(p):]
    return n.split("|")[-1].split(":")[-1] if ("|" in n or ":" in n) else n


def find(names: list[str], role: str) -> str | None:
    want = NAMES[role]
    for n in names:
        if norm(n) in want:
            return n
    return None


def auto_map(names: list[str]) -> dict[str, str | None]:
    return {r: find(names, r) for r in ROLES}
