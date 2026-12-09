import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { date, esc, icon, modal, money, qty } from "../ui.js";

export async function render(view, { query }, ctx) {
  const state = { wh: query.warehouse || "" };
  setCrumbs([session.org.short_name, t("stock")]);
  const load = async () => {
    const s = await api(`/stock${state.wh ? `?warehouse_id=${state.wh}` : ""}`);
    if (!ctx.isCurrent()) return;
    view.innerHTML = `
    <div class="page">
      <div class="page-head">
        <div><h1>${esc(t("stock"))}</h1><div class="sub">${esc(t("stock_value"))}: <b>${money(s.total)} ${esc(t("sum"))}</b></div></div>
      </div>
      <div class="toolbar">
        <div class="tabs glass" id="wh">
          <button data-w="" class="${!state.wh ? "on" : ""}">${esc(t("all_warehouses"))}</button>
          ${s.warehouses.map((w) => `<button data-w="${w.id}" class="${String(state.wh) === String(w.id) ? "on" : ""}">${esc(w.name)}</button>`).join("")}
        </div>
      </div>
      <div class="card glass"><div class="table-wrap">
        ${s.rows.length ? `<table class="t">
          <thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_account"))}</th><th>${esc(t("warehouse"))}</th>
            <th class="num">${esc(t("c_qty"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_avg"))}</th><th class="num">${esc(t("c_sum"))}</th><th>${esc(t("c_last"))}</th></tr></thead>
          <tbody>${s.rows.map((r) => `<tr class="click" data-nom="${r.nomenclature.id}" data-wh="${r.warehouse?.id || ""}" data-name="${esc(r.nomenclature.name)}">
            <td>${esc(r.nomenclature.name)}</td><td class="code">${esc(r.nomenclature.code)}</td><td class="code">${esc(r.nomenclature.account)}</td>
            <td>${esc(r.warehouse?.name || "—")}</td><td class="num ${Number(r.qty) <= 0 ? "warn" : ""}"><b>${qty(r.qty)}</b></td><td>${esc(r.nomenclature.unit_name)}</td>
            <td class="num">${money(r.avg_price)}</td><td class="num">${money(r.amount)}</td><td>${esc(date(r.last_move))}</td></tr>`).join("")}</tbody>
          <tfoot><tr><td colspan="7">${esc(t("total"))}</td><td class="num">${money(s.total)}</td><td></td></tr></tfoot>
        </table>` : `<div class="empty">${esc(t("nothing_here"))}</div>`}
      </div></div>
    </div>`;
    view.querySelectorAll("#wh button").forEach((b) => b.addEventListener("click", () => { state.wh = b.dataset.w; load(); }));
    view.querySelectorAll("tr[data-nom]").forEach((tr) => tr.addEventListener("click", () => card(tr.dataset.nom, tr.dataset.wh, tr.dataset.name)));
  };
  await load();
}

async function card(nomId, whId, name) {
  const moves = await api(`/stock/moves?nomenclature_id=${nomId}${whId ? `&warehouse_id=${whId}` : ""}`);
  modal(`
    <h2>${esc(t("stock_card"))}</h2><div class="muted">${esc(name)}</div>
    <div class="table-wrap" style="margin-top:14px"><table class="t">
      <thead><tr><th>${esc(t("date"))}</th><th>${esc(t("documents"))}</th><th>${esc(t("recipient"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_sum"))}</th><th class="num">${esc(t("c_balance"))}</th></tr></thead>
      <tbody>${moves.map((m) => `<tr class="click" data-doc="${m.doc_id}"><td>${esc(date(m.date))}</td><td>${esc(t(m.doc_type))} № ${esc(m.number)}</td>
        <td>${esc(m.unit?.name || "—")}</td><td class="num" style="color:${Number(m.qty) < 0 ? "var(--red)" : "var(--green)"}">${Number(m.qty) > 0 ? "+" : ""}${qty(m.qty)}</td>
        <td class="num">${money(m.amount)}</td><td class="num"><b>${qty(m.balance)}</b></td></tr>`).join("")}</tbody>
    </table></div>
    <div class="foot"><button class="btn" data-close>${icon("x")}${esc(t("close"))}</button></div>
  `, {
    wide: true,
    onMount: (el, close) => el.querySelectorAll("tr[data-doc]").forEach((tr) => tr.addEventListener("click", () => { close(); location.hash = `#/doc/${tr.dataset.doc}`; })),
  });
}
