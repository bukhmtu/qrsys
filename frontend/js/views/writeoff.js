// A set under one QR (10 chairs, 6 desks): its pieces are counted at a stock-take, and pieces that are broken or
// gone are taken off the books on the spot. A single thing can be taken off the books the same way.
import { api } from "../api.js";
import { t } from "../i18n.js";
import { errText, esc, icon, modal, toast } from "../ui.js";

const REASONS = ["broken", "lost", "worn", "other"];
const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, Math.floor(Number(n)) || 0));
const stepper = (id, value, max) => `<div class="stepper"><button type="button" data-step="-1">−</button><input id="${id}" class="cell" inputmode="numeric" value="${value}" data-max="${max}" style="width:64px;text-align:center"><button type="button" data-step="1">+</button></div>`;

function wireStepper(root, min, onChange) {
  const inp = root.querySelector(".stepper input");
  const set = (n) => { inp.value = clamp(n, min, +inp.dataset.max); onChange?.(+inp.value); };
  root.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => set(+inp.value + +b.dataset.step)));
  inp.addEventListener("change", () => set(inp.value));
  return () => +inp.value;
}

/** Take pieces off the books: how many, why. onDone(asset) gets the card as it is afterwards. */
export function writeOffDialog(a, { qty = 1, onDone } = {}) {
  const have = a.qty || 1;
  const m = modal(`
    <h2>${esc(t("wo_title"))}</h2>
    <div class="muted">${esc(a.name)} · <span class="code">${esc(a.inv_no)}</span>${have > 1 ? ` · ${esc(t("cnt_book", { n: have }))}` : ""}</div>
    ${have > 1 ? `<div class="field" style="margin-top:14px"><label>${esc(t("wo_qty"))}</label>${stepper("woq", clamp(qty, 1, have), have)}</div>` : ""}
    <div class="field" style="margin-top:14px"><label>${esc(t("wo_reason"))}</label>
      <div class="seg wide" id="wor">${REASONS.map((r, i) => `<button type="button" data-r="${r}" class="${i ? "" : "on"}">${esc(t("wo_" + r))}</button>`).join("")}</div></div>
    <div class="field" style="margin-top:14px"><label>${esc(t("wo_note"))}</label><input class="input" id="won" maxlength="500"></div>
    <div class="check warn" id="woh" style="margin-top:14px"><span class="dot"></span><span></span></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn danger" id="go">${icon("trash")}${esc(t("wo_button"))}</button></div>`);
  const el = m.el;
  let reason = "broken";
  const hint = (n) => {
    el.querySelector("#woh span:last-child").textContent = n >= have ? t(have > 1 ? "wo_all_n" : "wo_all", { n }) : t("wo_hint", { n, left: have - n });
  };
  const count = have > 1 ? wireStepper(el, 1, hint) : () => 1;
  hint(count());
  el.querySelectorAll("#wor button").forEach((b) => b.addEventListener("click", () => {
    reason = b.dataset.r;
    el.querySelectorAll("#wor button").forEach((x) => x.classList.toggle("on", x === b));
  }));
  el.querySelector("#go").addEventListener("click", async (e) => {
    e.currentTarget.disabled = true;
    try {
      const n = count();
      const full = await api(`/assets/${encodeURIComponent(a.inv_no)}/writeoff`, { method: "POST",
        body: { qty: n, reason, note: el.querySelector("#won").value.trim() || null } });
      m.close();
      toast(t("wo_done", { n }), "ok");
      onDone?.(full);
    } catch (err) { toast(errText(err), "err"); e.currentTarget.disabled = false; }
  });
}

/** Counting a set in an open stock-take: "on the books 10 · counted [8] · Save"; when fewer were counted,
 *  a button takes the difference off the books. onChange({item, asset}) after each save. */
export function countBlock(host, { item, asset, sid, onChange }) {
  const book = item.expected_qty || asset.qty || 1;
  const paint = () => {
    const counted = item.counted ?? null;
    const left = asset.qty || 1;                       // still on the books (after write-offs during this count)
    const short = counted != null ? Math.max(0, left - counted) : 0;
    host.innerHTML = `<div class="countbox">
      <div class="cb-row"><span class="muted">${esc(left !== book ? t("cnt_book_was", { n: left, was: book }) : t("cnt_book", { n: book }))}</span>
        <span class="cb-label">${esc(t("cnt_counted"))}</span>${stepper("cbn", counted ?? left, 100000)}
        <button type="button" class="btn sm primary" id="cbs">${icon("check")}${esc(t("cnt_save"))}</button></div>
      ${counted == null ? `<div class="muted cb-note">${esc(t("cnt_hint"))}</div>`
        : short ? `<div class="check warn cb-note"><span class="dot"></span><span>${esc(t("cnt_short", { n: short }))}</span>
            <button type="button" class="btn sm danger" id="cbw">${icon("trash")}${esc(t("wo_button_n", { n: short }))}</button></div>`
        : `<div class="check ok cb-note"><span class="dot"></span><span>${esc(t("cnt_ok", { n: counted }))}</span></div>`}
      ${item.written_off ? `<div class="muted cb-note">${esc(t("cnt_written_off", { n: item.written_off }))}</div>` : ""}
    </div>`;
    const value = wireStepper(host, 0);
    host.querySelector("#cbs").addEventListener("click", async (e) => {
      e.currentTarget.disabled = true;
      try {
        const r = await api(`/inventory/sessions/${sid}/items/${item.id}`, { method: "POST", body: { counted: value() } });
        item = r.item;
        asset = r.asset;
        toast(t("inv_saved"), "ok");
        paint();
        onChange?.(r);
      } catch (err) { toast(errText(err), "err"); e.currentTarget.disabled = false; }
    });
    host.querySelector("#cbw")?.addEventListener("click", () => writeOffDialog(asset, { qty: short, onDone: async (full) => {
      asset = full;
      const fresh = await api(`/inventory/sessions/${sid}`).catch(() => null);
      item = fresh?.items.find((x) => x.id === item.id) || { ...item, written_off: (item.written_off || 0) + short };
      paint();
      onChange?.({ item, asset });
    } }));
  };
  paint();
}
