// Copies MediaPipe's WASM runtime (Apache-2.0) into public/ so RGB Mocap works offline, served by God's Eye itself (no CDN).
import { cpSync, existsSync, mkdirSync } from "node:fs";
const src = new URL("../node_modules/@mediapipe/tasks-vision/wasm/", import.meta.url);
const dst = new URL("../public/mediapipe-wasm/", import.meta.url);
if (existsSync(src)) { mkdirSync(dst, { recursive: true }); cpSync(src, dst, { recursive: true }); console.log("MediaPipe WASM copied to public/mediapipe-wasm"); }
else console.warn("@mediapipe/tasks-vision is not installed: run npm install");
