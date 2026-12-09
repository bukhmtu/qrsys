// QR scanning: the device camera through the BarcodeDetector API where the browser has it (Chrome / Edge on
// Android, ChromeOS, macOS; Safari 17+), plus a text field that also takes input from USB / Bluetooth scanners
// (they type the code and press Enter). The phone's own camera app works too: the QR is a link to the card.
import { t } from "./i18n.js";
import { esc, icon, modal } from "./ui.js";

export const cameraState = () => {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) return "insecure";
  if (!("BarcodeDetector" in window)) return "unsupported";
  return "ok";
};

/** Start the camera in <video>; calls onCode(text) for each new code. Stops by itself when the video leaves the page. */
export async function startCamera(video, onCode, onError) {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
  } catch (err) {
    onError?.(err.name === "NotAllowedError" ? t("inv_camera_denied") : (err.message || t("e_generic")));
    return () => {};
  }
  video.srcObject = stream;
  video.setAttribute("playsinline", "");
  video.muted = true;
  await video.play().catch(() => {});
  let detector;
  try {
    const formats = await window.BarcodeDetector.getSupportedFormats?.();
    detector = new window.BarcodeDetector({ formats: formats?.includes("qr_code") ? ["qr_code"] : undefined });
  } catch {
    detector = new window.BarcodeDetector();
  }
  let stopped = false;
  let last = "";
  let lastAt = 0;
  const stop = () => { stopped = true; stream.getTracks().forEach((tr) => tr.stop()); };
  const tick = async () => {
    if (stopped) return;
    if (!video.isConnected) { stop(); return; }
    try {
      if (video.readyState >= 2) {
        const codes = await detector.detect(video);
        const text = codes[0]?.rawValue;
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
    ${state === "ok" ? `<div class="cam"><video></video><div class="frame"></div><div class="cam-msg">${esc(t("inv_point_camera"))}</div></div>`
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
      }, (msg) => { el.querySelector(".cam-msg").textContent = msg; });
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
