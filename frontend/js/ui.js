import { t } from "./i18n.js";

export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// 11876145.83 -> "11 876 145,83"
export function money(v, digits = 2) {
  const n = Number(v || 0);
  const [i, f] = Math.abs(n).toFixed(digits).split(".");
  const grouped = i.replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return (n < 0 ? "−" : "") + grouped + (digits ? "," + f : "");
}
export function qty(v) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isInteger(n) ? money(n, 0) : money(n, 3).replace(/0+$/, "").replace(/,$/, "");
}
export function shortMoney(v) {
  const n = Number(v || 0);
  if (Math.abs(n) >= 1e9) return money(n / 1e9, 2) + " " + "mlrd";
  if (Math.abs(n) >= 1e6) return money(n / 1e6, 1) + " " + "mln";
  return money(n, 0);
}
export function date(v) {
  if (!v) return "—";
  const d = new Date(v.length === 10 ? v + "T00:00:00" : v);
  return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
}
export function dateTime(v) {
  if (!v) return "—";
  const d = new Date(v);
  return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) + " " + d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
}
export const initials = (name) => (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

export const badge = (status) => `<span class="badge st-${esc(status)}">${esc(t("st_" + status))}</span>`;

const P = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  doc: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M8 13h8M8 17h5"/>',
  inbox: '<path d="M3 13h5l2 3h4l2-3h5"/><path d="M5 5h14l2 8v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6z"/>',
  receipt: '<path d="M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
  box: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
  train: '<rect x="5" y="3" width="14" height="14" rx="3"/><path d="M5 11h14M9 21l-2-4M15 21l2-4M8.5 14h.01M15.5 14h.01"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  shield: '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  logout: '<path d="M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 17l5-5-5-5M15 12H3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  pen: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m14 6 4 4"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="m5 12 5 5L20 7"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
  printer: '<path d="M6 9V3h12v6M6 18H4a1 1 0 0 1-1-1v-6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v6a1 1 0 0 1-1 1h-2"/><rect x="6" y="14" width="12" height="7"/>',
  sparkle: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
  wallet: '<path d="M3 7a2 2 0 0 1 2-2h13v4"/><path d="M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2z"/><path d="M16 14h.01"/>',
  arrowout: '<path d="M7 17 17 7M8 7h9v9"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  building: '<path d="M4 21V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v16M15 9h4a1 1 0 0 1 1 1v11M3 21h18M8 8h3M8 12h3M8 16h3"/>',
  warehouse: '<path d="M3 21V9l9-6 9 6v12"/><path d="M7 21v-8h10v8M7 17h10"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M5 7l1 13h12l1-13M9 7V4h6v3"/>',
  qr: '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4z"/><path d="M14 14h2v2h-2zM18 14h2M14 18v2M18 18h2v2h-2zM16 16h2v2"/>',
  scan: '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M7 12h10"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>',
  monitor: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
  laptop: '<path d="M5 5h14a1 1 0 0 1 1 1v9H4V6a1 1 0 0 1 1-1zM2 18h20l-1 1H3z"/>',
  aio: '<rect x="3" y="3" width="18" height="13" rx="1.5"/><path d="M3 13h18M9 21l1-5h4l1 5M8 21h8"/>',
  pin: '<path d="M12 21s7-6.2 7-12a7 7 0 0 0-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="9" r="2.5"/>',
  tag: '<path d="M3 12V4a1 1 0 0 1 1-1h8l9 9-9 9z"/><circle cx="8" cy="8" r="1.5"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  wifi: '<path d="M2 9a15 15 0 0 1 20 0M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01"/>',
  chair: '<path d="M7 3h10v9H7zM5 12h14v3H5zM7 15v6M17 15v6"/>',
  battery: '<rect x="2" y="7" width="18" height="10" rx="2"/><path d="M22 11v2M6 10v4M10 10v4"/>',
  phone: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeoff: '<path d="M3 3l18 18M10.6 5.1A10.7 10.7 0 0 1 12 5c6.4 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.1M6.6 6.6C3.7 8.5 2 12 2 12s3.6 7 10 7c1.8 0 3.4-.5 4.8-1.3M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m10.8 12.2 9.2-9.2M16 7l3 3M18 5l2 2"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3.5 6"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  upload: '<path d="M12 21V9M7 14l5-5 5 5M5 3h14"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  arrowleft: '<path d="M15 6l-6 6 6 6"/>',
  undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
  flip: '<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><path d="M9 12.5a3 3 0 0 1 5.2-1.5M15 14a3 3 0 0 1-5.2 1.4"/><path d="M14.5 9.5v1.8h-1.8M9.5 17v-1.8h1.8"/>',
};
export const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${P[name] || ""}</svg>`;

export const KIND_ICON = { station: "train", warehouse: "warehouse", department: "building", facility: "box" };
export const CAT_ICON = { computer: "monitor", laptop: "laptop", monoblock: "aio", printer: "printer", monitor: "monitor",
  network: "wifi", ups: "battery", phone: "phone", furniture: "chair", other: "box" };
export const TYPE_ICON = { requisition: "doc", receipt: "inbox", invoice: "receipt", opening: "box", transfer: "arrowout", writeoff: "trash" };

// ---------- toast
// Copy text. navigator.clipboard exists only on HTTPS or localhost; on the office network (http://10.x.x.x:8000)
// the page falls back to a hidden text field and the copy command. Resolves true when the text was copied.
export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* fall back below */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;";
  const host = document.activeElement?.closest("dialog, .modal") || document.body;
  host.appendChild(ta);
  const prev = document.activeElement;
  ta.focus();
  ta.select();
  ta.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  prev?.focus?.();
  return ok;
}

export function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast glass strong ${kind}`;
  el.innerHTML = `<span class="dot"></span><span>${esc(msg)}</span>`;
  document.getElementById("toast-root").appendChild(el);
  setTimeout(() => { el.style.transition = "opacity .4s, transform .4s"; el.style.opacity = "0"; el.style.transform = "translateY(8px)"; }, 3600);
  setTimeout(() => el.remove(), 4100);
}

export function errText(err) {
  if (!err) return t("e_generic");
  if (err.code === "missing_fields" && err.params?.fields) {
    return t("e_missing_fields", { fields: err.params.fields.map((f) => t("f_" + f)).join(", ") });
  }
  const key = "e_" + err.code;
  const s = t(key, err.params);
  return s === key ? (err.message || t("e_generic")) : s;
}

// ---------- modal: returns {el, close}; onMount wires listeners. `guard` (async, true = may close) runs when the
// user closes it (Esc, a click outside, a [data-close] button), e.g. to ask whether to save; close() itself does not.
// onClose runs once however it closes (e.g. to stop a camera).
export function modal(html, { wide = false, onMount, onClose, sticky = false, guard = null, cls = "" } = {}) {
  const root = document.getElementById("modal-root");
  const back = document.createElement("div");
  back.className = "modal-back";
  back.innerHTML = `<div class="modal glass strong ${wide ? "wide" : ""} ${cls}" role="dialog" aria-modal="true">${html}</div>`;
  root.appendChild(back);
  let closed = false;
  const close = () => {
    back.remove(); document.removeEventListener("keydown", onKey);
    if (!closed) { closed = true; onClose?.(); }
  };
  let asking = false;
  const userClose = async () => {
    if (sticky || asking) return;
    if (guard) { asking = true; const ok = await guard().catch(() => false); asking = false; if (!ok) return; }
    close();
  };
  const onKey = (e) => {
    // only the top dialog reacts
    if (e.key === "Escape" && root.lastElementChild === back) { e.stopImmediatePropagation(); userClose(); }
  };
  document.addEventListener("keydown", onKey);
  back.addEventListener("mousedown", (e) => { if (e.target === back) userClose(); });
  back.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", userClose));
  const el = back.querySelector(".modal");
  // every dialog that may be closed gets a × in its corner (kept when the dialog repaints its content), unless it
  // already has its own close button in a header
  const addX = () => {
    if (sticky || el.querySelector(".modal-x, .iconbtn[data-close], .icon-only[data-close]")) return;
    const x = document.createElement("button");
    x.type = "button"; x.className = "iconbtn modal-x"; x.title = t("close"); x.setAttribute("aria-label", t("close"));
    x.innerHTML = icon("x");
    x.addEventListener("click", userClose);
    el.prepend(x);
  };
  addX();
  new MutationObserver(addX).observe(el, { childList: true });
  onMount?.(el, close);
  el.querySelector("input, textarea, select")?.focus();
  return { el, close };
}

/** "Save the changes?" with three answers: resolves "save", "discard" or "cancel" (stay). */
export function askSave(text = t("unsaved_text")) {
  return new Promise((resolve) => {
    let answer = "cancel";
    const m = modal(`
      <h2>${esc(t("unsaved_title"))}</h2>
      <div class="muted" style="margin-top:6px">${esc(text)}</div>
      <div class="foot"><button class="btn" data-a="cancel">${esc(t("unsaved_stay"))}</button>
        <button class="btn danger" data-a="discard">${esc(t("unsaved_discard"))}</button>
        <button class="btn primary" data-a="save">${icon("check")}${esc(t("save"))}</button></div>`, {
      guard: async () => { resolve(answer); return true; },
      onMount: (el, close) => el.querySelectorAll("[data-a]").forEach((b) => b.addEventListener("click", () => {
        answer = b.dataset.a; close(); resolve(answer);
      })),
    });
    m.el.querySelector('[data-a="save"]').focus();
  });
}

export function debounce(fn, ms = 250) {
  let h;
  return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); };
}
