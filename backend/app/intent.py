"""Rule-based intent classification. Explicit UI mode always wins; ordinary questions never reach ComfyUI.

Returns one of: chat | image | edit | video | animate | model3d | inspect3d | export3d
Image requests are never promoted to 3D unless the text explicitly mentions 3D / GLB / mesh.
"""
import re

R = lambda p: re.compile(p, re.I)
GEN = r"(generate|create|make|draw|render|paint|produce|design|give me|show me|i want|i need)"
IMG_NOUN = r"(image|picture|photo|photograph|illustration|portrait|wallpaper|artwork|render|poster|logo|icon|concept art|painting|drawing|sketch|shot)"
VIDEO_WORD = R(r"\b(video|clip|footage|movie|film|animation)\b")
ANIM = R(r"\b(animate|bring (it )?to life|make it move|image[- ]to[- ]video)\b")
THREE_D = R(r"\b(3d|three[- ]d|glb|gltf|mesh|3d model|photogrammetry)\b")
# a game asset is a 3D model even without the word "3D" ("a game-ready abandoned helicopter", "a low poly barrel for Unity")
GAME_ASSET = R(r"\b(game[- ]ready|game assets?|low[- ]poly|lowpoly|props? for (unity|unreal|my game|a game)|(asset|model|prop) for (unity|unreal|blender)|unity[- ]ready)\b")
CODE_WORDS = R(r"\b(code|script|scripts|function|class|shader|component|system|controller|ui|menu|level|scene|bug|error|compile)\b")
UNITY_WORD = R(r"\b(unity|urp|hdrp|game[- ]ready|unity[- ]ready|game assets?)\b")
BLENDER_WORD = R(r"\b(blender|game[- ]ready)\b")


def deliver_from_text(text: str) -> dict:
    """Hand-off steps a 3D request asks for: a Unity package (checked in Unity) and/or opening it in Blender."""
    t = text or ""
    out = {}
    if UNITY_WORD.search(t):
        out["unity"] = "hdrp" if re.search(r"\bhdrp\b", t, re.I) else "urp" if re.search(r"\burp\b", t, re.I) else "auto"
    if BLENDER_WORD.search(t):
        out["blender"] = True
    return out
ANGLES = R(r"\b(camera angles?|different (angles|views)|multiple (angles|views)|turnaround|from (several|different|other|multiple) (angles|sides)|front,? side,? and back)\b")
EXPORT = R(r"\b(export|save|convert)\b.*\b(glb|gltf|obj|fbx)\b")
INSPECT = R(r"\b(inspect|analy[sz]e|check|verify|poly(gon)? count|topology)\b.*\b(3d|mesh|model|glb)\b")
IMG_GEN = R(rf"\b{GEN}\b.*\b{IMG_NOUN}\b|\b{IMG_NOUN}\s+of\b|^(an?|the)?\s*(photo|picture|image)\s+of\b")
IMG_GEN2 = R(r"\b(generate|draw|paint|illustrate|render)\b\s+(me\s+)?(an?|the|some)\b")
EDIT = R(r"^(make|turn|change|convert|add|remove|replace|swap|put|give|paint|colou?r|recolou?r|restyle|apply|"
         r"make it|now|and|but|more|less|same|keep|use)\b|\b(make it|turn it|change (the|its|it)|instead|but with)\b")
# the message talks about an image that already exists in the chat ("on the uploaded image", "keep the logo", "don't change the fonts")
REF = R(r"\b(uploaded|attached|reference|previous|existing|original|above|same)\b.{0,30}\b(image|photo|picture|logo|pic|design|poster)\b"
        r"|\b(on|in|of|from|to) (the|this|that|my) (image|photo|picture|logo|pic|design|poster)\b"
        r"|\bdon'?t (change|touch|alter)\b|\bkeep (the|its|everything|it)\b|\bjust change\b|\bonly change\b")
QUESTION = R(r"^(what|why|how|who|when|where|which|explain|can you explain|tell me|define|is|are|does|do|should|could|would)\b|\?\s*$")


def classify(text: str, mode: str = "auto", has_image_attachment: bool = False, last_media: str | None = None) -> dict:
    """mode: auto|chat|image|video|3d. last_media: 'image'|'model3d'|'video'|None - latest generated media in the conversation."""
    t = text.strip()
    if mode == "chat":
        return {"intent": "chat", "reason": "mode: AI Chat"}
    if mode == "video":
        return {"intent": "animate" if has_image_attachment else "video", "reason": "mode: Video"}
    if mode == "3d":
        return {"intent": "model3d", "reason": "mode: 3D"}
    if mode == "image":
        if has_image_attachment or (last_media == "image" and (REF.search(t) or (EDIT.search(t) and not IMG_GEN.search(t)))):
            return {"intent": "edit", "reason": "mode: Image with a reference / previous image"}
        return {"intent": "image", "reason": "mode: Image"}

    # ---- auto
    if EXPORT.search(t):
        return {"intent": "export3d", "reason": "mentions exporting a 3D format"}
    if INSPECT.search(t) and THREE_D.search(t):
        return {"intent": "inspect3d", "reason": "asks to inspect a 3D model"}
    if THREE_D.search(t) and (has_image_attachment or re.search(GEN, t, re.I)):
        return {"intent": "model3d", "reason": "explicit 3D request"}
    if GAME_ASSET.search(t) and (has_image_attachment or re.search(GEN, t, re.I)) and not CODE_WORDS.search(t):
        return {"intent": "model3d", "reason": "game asset request"}
    if ANIM.search(t) and (has_image_attachment or last_media == "image"):
        return {"intent": "animate", "reason": "animate an image"}
    if VIDEO_WORD.search(t) and re.search(GEN, t, re.I):
        return {"intent": "video", "reason": "video generation request"}
    if (has_image_attachment or last_media == "image") and ANGLES.search(t):
        return {"intent": "edit", "angles": True, "reason": "multiple camera angles of an existing image"}
    if has_image_attachment and EDIT.search(t) and not QUESTION.search(t):
        return {"intent": "edit", "reason": "edit instruction with an attached image"}
    if QUESTION.search(t) and not re.match(rf"^\s*{GEN}\b", t, re.I):
        return {"intent": "chat", "reason": "question about a topic"}
    if last_media == "image" and REF.search(t):
        return {"intent": "edit", "reason": "edit of the image already in this chat"}
    if IMG_GEN.search(t) or IMG_GEN2.search(t):
        if re.search(r"\b(code|script|function|essay|story|poem|email|plan|list|summary|recipe)\b", t, re.I):
            return {"intent": "chat", "reason": "text request that mentions an image noun"}
        return {"intent": "image", "reason": "image generation request"}
    if last_media == "image" and EDIT.search(t) and not QUESTION.search(t) and len(t) < 200:
        return {"intent": "edit", "reason": "follow-up edit of the previous image"}
    return {"intent": "chat", "reason": "ordinary question / conversation"}
