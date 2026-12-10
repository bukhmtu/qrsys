// QR labels: 50×30 mm thermal labels, printed through the browser's print dialog so that any printer the
// tablet / PC knows (USB, network, Bluetooth-paired portable label printer) works without drivers of our own.
import { api, session } from "./api.js";
import strings from "./i18n-inventory.js";
import { esc } from "./ui.js";

const L = strings.uz;            // physical labels are always printed in one language

export const LABEL_CSS = `
.lbl { width: 50mm; height: 30mm; box-sizing: border-box; padding: 1.5mm 1.8mm 1.2mm; background: #fff; color: #000;
  display: grid; grid-template-columns: 20mm minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) auto; column-gap: 1.8mm;
  font-family: Arial, "Helvetica Neue", sans-serif; overflow: hidden; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.lbl .q { display: flex; flex-direction: column; align-items: center; }
.lbl .q svg, .lbl .q .ph { width: 20mm; height: 20mm; display: block; shape-rendering: crispEdges; }
.lbl .q .ph { background: repeating-linear-gradient(45deg, #000 0 1mm, #fff 1mm 2mm); opacity: .18; }
.lbl .q .code { font: 700 5pt/1 "Consolas", "Courier New", monospace; margin-top: .9mm; white-space: nowrap; letter-spacing: -.15pt; }
.lbl .r { display: flex; flex-direction: column; min-width: 0; }
.lbl .org { font: 700 4.3pt/1.15 Arial, sans-serif; text-transform: uppercase; letter-spacing: .1pt; padding-bottom: .5mm; border-bottom: .25mm solid #000; }
.lbl .inv { font: 700 4.2pt/1 Arial, sans-serif; margin-top: .8mm; letter-spacing: .2pt; }
.lbl .num { font: 800 13pt/1 Arial, sans-serif; letter-spacing: -.2pt; margin: .2mm 0 .5mm; }
.lbl .nm { font: 700 5.2pt/1.15 Arial, sans-serif; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.lbl .meta { font: 4.4pt/1.25 Arial, sans-serif; margin-top: .4mm; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lbl .hint { font: italic 4pt/1.1 Arial, sans-serif; margin-top: auto; }
.lbl .foot { grid-column: 1 / -1; border-top: .25mm solid #000; margin-top: .6mm; padding-top: .4mm;
  font: 700 4pt/1 Arial, sans-serif; text-align: center; text-transform: uppercase; letter-spacing: .15pt; }
`;

// the same label CSS styles the on-screen previews
if (!document.getElementById("lbl-css")) {
  const st = document.createElement("style");
  st.id = "lbl-css";
  st.textContent = LABEL_CSS;
  document.head.appendChild(st);
}

const qrCache = new Map();
export async function qrSvg(invNo) {
  if (!qrCache.has(invNo)) {
    qrCache.set(invNo, fetch(`/api/qr/${encodeURIComponent(invNo)}.svg`).then((r) => {
      if (!r.ok) throw new Error("qr");
      return r.text();
    }).catch((e) => { qrCache.delete(invNo); throw e; }));
  }
  return qrCache.get(invNo);
}

let metaPromise = null;
export function assetMeta(force = false) {
  if (force || !metaPromise) metaPromise = api("/assets/meta").catch((e) => { metaPromise = null; throw e; });
  return metaPromise;
}

/** One label. `qr` is the SVG markup (or null for a placeholder while the number is not assigned yet). */
export function labelHtml(a, qr, meta) {
  const inv = a.inv_no || `${meta?.prefix || "BX"}-${a.account || "0150"}-······`;
  const num = inv.split("-").pop();
  const title = [meta?.label_title, meta?.label_org].filter(Boolean).map(esc).join("<br>");
  return `<div class="lbl">
    <div class="q">${qr || `<div class="ph"></div>`}<div class="code">${esc(inv)}</div></div>
    <div class="r">
      <div class="org">${title}</div>
      <div class="inv">${esc(L.inv_label_inv)}</div>
      <div class="num">${esc(num)}</div>
      <div class="nm">${esc(a.name || a.brand_model || "—")}</div>
      ${a.department ? `<div class="meta">${esc(L.a_department)}: ${esc(a.department)}</div>` : ""}
      <div class="meta">${esc(L.inv_label_year)}: ${esc(a.year_in || "—")} · ${esc(L.inv_label_acc)} ${esc(a.account || "")}${a.location ? ` · ${esc(a.location)}` : ""}</div>
      <div class="hint">${esc(L.inv_label_scan)}</div>
    </div>
    <div class="foot">${esc(L.inv_label_keep)}</div>
  </div>`;
}

/** Print labels for the given assets (each `copies` times). Resolves after the print dialog is closed. */
export async function printLabels(assets, copies = 1) {
  const meta = await assetMeta();
  const svgs = new Map();
  const codes = [...new Set(assets.map((a) => a.inv_no))];
  for (let i = 0; i < codes.length; i += 24) {             // a few requests at a time
    await Promise.all(codes.slice(i, i + 24).map(async (c) => svgs.set(c, await qrSvg(c))));
  }
  const body = assets.flatMap((a) => Array.from({ length: copies }, () => labelHtml(a, svgs.get(a.inv_no), meta))).join("");
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>QR</title><style>
    @page { size: 50mm 30mm; margin: 0; }
    html, body { margin: 0; padding: 0; background: #fff; }
    .lbl { break-after: page; page-break-after: always; }
    .lbl:last-child { break-after: auto; page-break-after: auto; }
    ${LABEL_CSS}</style></head><body>${body}</body></html>`;
  return new Promise((resolve) => {
    const frame = document.createElement("iframe");
    frame.setAttribute("aria-hidden", "true");
    frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
    let done = false;
    const finish = () => { if (done) return; done = true; setTimeout(() => frame.remove(), 500); resolve(); };
    frame.onload = () => {
      const w = frame.contentWindow;
      w.addEventListener("afterprint", finish);
      setTimeout(() => { w.focus(); w.print(); setTimeout(finish, 1000); }, 50);   // print() blocks in most browsers
    };
    frame.srcdoc = html;
    document.body.appendChild(frame);
  });
}

/** Print and record it on the server (single asset: with copies; many: bulk). */
export async function printAndRecord(assets, copies = 1) {
  await printLabels(assets, copies);
  if (assets.length === 1) return api(`/assets/${encodeURIComponent(assets[0].inv_no)}/label`, { method: "POST", body: { copies } });
  return api("/labels/printed", { method: "POST", body: { codes: assets.map((a) => a.inv_no) } });
}

export const canWriteAssets = () => ["chief_accountant", "accountant", "storekeeper", "inventory_officer"].includes(session.user?.role);
// transfer acts between departments are accounting documents: not for the inventory officer
export const canMoveAssets = () => ["chief_accountant", "accountant", "storekeeper"].includes(session.user?.role);
