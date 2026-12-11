// QR scanning: the device camera through the BarcodeDetector API where the browser has it (Chrome on Android,
// ChromeOS, macOS), elsewhere (iPhone, Windows tablets and PCs, Firefox) through jsQR, a QR decoder kept in
// vendor/ (Apache-2.0, loaded on first use, nothing from the internet). Plus a text field that also takes input
// from USB / Bluetooth scanners (they type the code and press Enter). The phone's own camera app works too:
// the QR is a link to the card.
import { t } from "./i18n.js";
import { esc, icon, modal } from "./ui.js";

export const cameraState = () => {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) return "insecure";
  return "ok";
};

let jsqrPromise = null;
function loadJsQR() {
  if (window.jsQR) return Promise.resolve(window.jsQR);
  jsqrPromise ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = new URL("./vendor/jsQR.js", import.meta.url).href;     // same (cached) build as this module
    s.onload = () => (window.jsQR ? resolve(window.jsQR) : reject(new Error("jsQR")));
    s.onerror = () => { jsqrPromise = null; reject(new Error("jsQR")); };
    document.head.appendChild(s);
  });
  return jsqrPromise;
}

/** A QR reader for a <video>, <img> or <canvas>: async (source) => text | null. Native where the browser has
 *  one, jsQR elsewhere (the frame is scaled down to at most 720 px, enough for a label held near the camera). */
export async function makeDetector({ native = true } = {}) {
  if (native && "BarcodeDetector" in window) {
    let d;
    try {
      const formats = await window.BarcodeDetector.getSupportedFormats?.();
      d = new window.BarcodeDetector({ formats: formats?.includes("qr_code") ? ["qr_code"] : undefined });
    } catch {
      d = new window.BarcodeDetector();
    }
    return async (src) => (await d.detect(src))[0]?.rawValue || null;
  }
  const jsQR = await loadJsQR();
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  return async (src) => {
    const w0 = src.videoWidth || src.naturalWidth || src.width;
    const h0 = src.videoHeight || src.naturalHeight || src.height;
    if (!w0 || !h0) return null;
    const k = Math.min(1, 720 / Math.max(w0, h0));
    canvas.width = Math.round(w0 * k);
    canvas.height = Math.round(h0 * k);
    ctx.drawImage(src, 0, 0, canvas.width, canvas.height);
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
    return jsQR(img.data, img.width, img.height, { inversionAttempts: "dontInvert" })?.data || null;
  };
}

const CAM_KEY = "qrsys.camera";            // the camera last chosen on this device
const BACK = /back|rear|environment|world|задн|тыл|orqa/i;

const cameraError = (err) => {
  const key = { NotAllowedError: "inv_camera_denied", NotFoundError: "inv_camera_none", OverconstrainedError: "inv_camera_none",
    NotReadableError: "inv_camera_busy" }[err.name];
  return key ? t(key) : (err.message || t("e_generic"));
};

/** Start the camera in <video>; calls onCode(text) for each new code. Stops by itself when the video leaves the page.
 *  Windows tablets ignore "facingMode" and open the front camera, so the cameras are listed after the first start:
 *  the one chosen before (or one named back/rear) is used, and onCameras(n, next) lets a button switch between them. */
export async function startCamera(video, onCode, onError, onCameras) {
  let stream = null;
  const open = async (deviceId) => {
    const s = await navigator.mediaDevices.getUserMedia({ audio: false,
      video: deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: "environment" } } });
    stream?.getTracks().forEach((tr) => tr.stop());
    stream = s;
    video.srcObject = s;
    await video.play().catch(() => {});
    const id = s.getVideoTracks()[0]?.getSettings?.().deviceId;
    if (deviceId && id) localStorage.setItem(CAM_KEY, id);
    return id;
  };
  video.setAttribute("playsinline", "");
  video.muted = true;
  let current;
  try {
    const saved = localStorage.getItem(CAM_KEY);
    current = await open(saved || null).catch((err) => { if (saved) return open(null); throw err; });
  } catch (err) {
    onError?.(cameraError(err));
    return () => {};
  }
  let cams = [];
  try {   // labels are only filled in once the camera is allowed
    cams = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput" && d.deviceId);
  } catch { /* no list: no switch */ }
  if (!localStorage.getItem(CAM_KEY)) {
    const back = cams.find((c) => BACK.test(c.label));
    if (back && back.deviceId !== current) current = await open(back.deviceId).catch(() => current);
  }
  let busy = false;
  const next = async () => {
    if (busy || cams.length < 2) return;
    busy = true;
    const i = cams.findIndex((c) => c.deviceId === current);
    const cam = cams[(i + 1) % cams.length];
    try { current = await open(cam.deviceId); } catch (err) { onError?.(cameraError(err)); }
    busy = false;
    return cams.find((c) => c.deviceId === current)?.label || "";
  };
  onCameras?.(cams.length, next);
  let detect;
  try {
    detect = await makeDetector();
  } catch {
    stream.getTracks().forEach((tr) => tr.stop());
    onError?.(t("inv_camera_unsupported"));
    return () => {};
  }
  let stopped = false;
  let last = "";
  let lastAt = 0;
  const stop = () => { stopped = true; stream?.getTracks().forEach((tr) => tr.stop()); };
  const tick = async () => {
    if (stopped) return;
    if (!video.isConnected) { stop(); return; }
    if (busy) { setTimeout(tick, 220); return; }
    try {
      if (video.readyState >= 2) {
        const text = await detect(video);
        if (text && (text !== last || Date.now() - lastAt > 3000)) {
          last = text;
          lastAt = Date.now();
          navigator.vibrate?.(60);
          await onCode(text);
        }
      }
    } catch { /* frame not ready */ }
    setTimeout(tick, 220);
  };
  tick();
  return stop;
}

/** Camera + manual field in one block. Returns {html, mount(el, onCode)}. */
export function scannerBlock() {
  const state = cameraState();
  const html = `
    ${state === "ok" ? `<div class="cam"><video></video><div class="frame"></div><div class="cam-msg">${esc(t("inv_point_camera"))}</div>
        <button type="button" class="cam-switch" hidden title="${esc(t("inv_camera_switch"))}" aria-label="${esc(t("inv_camera_switch"))}">${icon("flip")}<span>${esc(t("inv_camera_switch"))}</span></button></div>`
      : `<div class="check info"><span class="dot"></span><span>${esc(t(state === "insecure" ? "inv_camera_insecure" : "inv_camera_unsupported"))}</span></div>`}
    <form class="scanbox" style="margin-top:12px" data-manual>${icon("scan")}<input class="input" name="code" placeholder="${esc(t("inv_scan_input"))}" autocomplete="off" autocapitalize="characters" spellcheck="false"></form>
    <div class="scan-log" data-log></div>`;
  const mount = (el, onCode) => {
    const form = el.querySelector("[data-manual]");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const v = form.code.value.trim();
      if (!v) return;
      form.code.value = "";
      await onCode(v);
      form.code.focus();
    });
    const video = el.querySelector("video");
    if (video) {
      const cam = el.querySelector(".cam");
      startCamera(video, async (text) => {
        cam.classList.remove("flash"); void cam.offsetWidth; cam.classList.add("flash");
        await onCode(text);
      }, (msg) => { el.querySelector(".cam-msg").textContent = msg; }, (n, next) => {
        const b = cam.querySelector(".cam-switch");
        if (n < 2) return;
        b.hidden = false;
        b.addEventListener("click", async () => {
          b.disabled = true;
          const label = await next();
          b.disabled = false;
          if (label) el.querySelector(".cam-msg").textContent = label;
        });
      });
    } else {
      form.code.focus();
    }
  };
  return { html, mount };
}

/** Scanner in a dialog (tablet flow). onCode returns {ok, text, html?} lines for the log. */
export function openScanner({ title, sub, onCode }) {
  const block = scannerBlock();
  return modal(`
    <h2>${esc(title || t("inv_scan"))}</h2>
    ${sub ? `<div class="muted" style="margin-bottom:12px">${esc(sub)}</div>` : ""}
    ${block.html}
    <div class="foot"><button class="btn" data-close>${esc(t("close"))}</button></div>`, {
    onMount: (el) => block.mount(el, async (code) => {
      const res = await onCode(code);
      if (!res) return;
      const log = el.querySelector("[data-log]");
      log.insertAdjacentHTML("afterbegin", `<div>${res.html}</div>`);
    }),
  });
}
