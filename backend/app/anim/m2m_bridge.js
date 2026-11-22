// God's Eye bridge for the locally built Mesh2Motion app (vendor/mesh2motion-app, MIT). Mesh2Motion's own code is unchanged:
// - ?ge_char=<id>&ge_file=<original|current|vN> loads that God's Eye character through Mesh2Motion's own upload input (#model-upload);
// - every file Mesh2Motion exports (its hidden download link) is also saved to God's Eye as a new character version (never overwriting).
(() => {
  const q = new URLSearchParams(location.search);
  const cid = q.get("ge_char");
  if (!cid) return;
  const which = q.get("ge_file") || "current";
  const say = (t, bad) => {
    let el = document.getElementById("ge-bridge-note");
    if (!el) {
      el = document.createElement("div");
      el.id = "ge-bridge-note";
      el.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:99999;max-width:360px;padding:8px 12px;border-radius:10px;font:12px system-ui;" +
        "background:#262624;color:#f5f4ee;border:1px solid #d97757;box-shadow:0 4px 20px rgba(0,0,0,.4)";
      document.body.appendChild(el);
    }
    el.style.borderColor = bad ? "#f87171" : "#d97757";
    el.textContent = "God's Eye · " + t;
  };
  const tell = (msg) => { try { parent.postMessage({ ge: "m2m", ...msg }, location.origin); } catch (e) { /* not embedded */ } };

  async function feed(tries = 0) {
    const inp = document.querySelector("#model-upload");
    if (!inp) { if (tries < 60) setTimeout(() => feed(tries + 1), 250); return; }
    try {
      say("loading the character…");
      const r = await fetch(`/api/characters/${encodeURIComponent(cid)}/file/${encodeURIComponent(which)}`);
      if (!r.ok) throw new Error(r.status + " " + r.statusText);
      const blob = await r.blob();
      const m = (r.headers.get("content-disposition") || "").match(/filename="?([^";]+)/);
      const name = (m && m[1]) || "character.glb";
      const dt = new DataTransfer();
      dt.items.add(new File([blob], name, { type: blob.type || "model/gltf-binary" }));
      inp.files = dt.files;
      inp.dispatchEvent(new Event("change", { bubbles: true }));
      say(`loaded ${name}. Exports are saved to God's Eye as new versions.`);
      tell({ event: "loaded", name });
    } catch (e) {
      say("could not load the character: " + e.message, true);
      tell({ event: "error", error: String(e) });
    }
  }

  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (this.download && this.href && this.href.startsWith("blob:")) {
      const name = this.download;
      const kind = /retarget/i.test(location.pathname) ? "retargeted" : /composer/i.test(location.pathname) ? "animated" : "rigged";
      say(`saving ${name} to God's Eye…`);
      fetch(this.href).then((r) => r.blob()).then((b) => {
        const fd = new FormData();
        fd.append("file", b, name);
        fd.append("kind", kind);
        fd.append("note", "Mesh2Motion export: " + name);
        return fetch(`/api/characters/${encodeURIComponent(cid)}/versions`, { method: "POST", body: fd });
      }).then(async (r) => {
        if (!r.ok) throw new Error((await r.text()).slice(0, 200));
        return r.json();
      }).then((v) => { say(`saved as version ${v.n} (${kind}).`); tell({ event: "saved", version: v }); })
        .catch((e) => { say("saving to God's Eye failed: " + e.message, true); tell({ event: "error", error: String(e) }); });
    }
    return click.call(this);
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => feed()); else feed();
})();
