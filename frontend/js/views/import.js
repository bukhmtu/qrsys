import { api, cached, session, upload } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { date, errText, esc, icon, money, qty, toast } from "../ui.js";

export const IMPORT_ROLES = {
  receipt: ["accountant"],
  requisition: ["accountant"],
  balances: ["chief_accountant", "accountant"],
  material_report: ["chief_accountant", "accountant"],
  inv_os: ["chief_accountant", "accountant"],
  inv_mbp: ["chief_accountant", "accountant"],
  nomenclature: ["chief_accountant", "accountant"],
  units: ["admin"],
  assets: ["chief_accountant", "accountant", "storekeeper"],
};
export const canImport = (role) => Object.values(IMPORT_ROLES).some((r) => r.includes(role));

export async function render(view, _p, ctx) {
  setCrumbs([session.org.short_name, t("import_1c")]);
  const kinds = Object.keys(IMPORT_ROLES).filter((k) => IMPORT_ROLES[k].includes(session.user.role));
  const asked = _p.query?.kind;
  const state = { kind: kinds.includes(asked) ? asked : kinds[0], file: null, result: null };
  const whs = await cached("/units?kind=warehouse");
  const INV = ["inv_os", "inv_mbp"];               // an inventory list names its department; it can be picked by hand
  const places = INV.some((k) => kinds.includes(k)) ? (await cached("/units")).filter((x) => x.kind !== "warehouse" && x.is_active !== false) : [];
  if (!ctx.isCurrent()) return;

  const paint = () => {
    const r = state.result;
    view.innerHTML = `
    <div class="page">
      <div class="page-head"><div><h1>${esc(t("import_1c"))}</h1><div class="sub">${esc(t("import_sub"))}</div></div></div>
      <div class="tabs glass" id="kinds">${kinds.map((k) => `<button data-k="${k}" class="${state.kind === k ? "on" : ""}">${esc(t("imp_" + k))}</button>`).join("")}</div>
      <div class="card glass">
        <div class="muted" style="margin-bottom:14px">${esc(t("imp_hint_" + state.kind))}</div>
        <label class="drop" id="drop">
          <input type="file" id="file" accept=".xls,.xlsx" hidden>
          <span class="drop-ico">${icon("download")}</span>
          <b>${esc(state.file ? state.file.name : t("imp_choose"))}</b>
          <span class="muted">.xls / .xlsx · ≤ 10 MB</span>
        </label>
        ${state.kind === "balances" ? `<div class="grid g-2" style="margin-top:16px">
          <div class="field"><label>${esc(t("warehouse"))}</label><select class="input" id="wh">${whs.map((w) => `<option value="${w.id}">${esc(w.name)}</option>`).join("")}</select></div>
          <div class="field"><label>${esc(t("date"))}</label><input class="input" type="date" id="odate" value="${new Date().toISOString().slice(0, 10)}"></div>
        </div>` : ""}
        ${INV.includes(state.kind) ? `<div class="field" style="margin-top:16px;max-width:520px"><label>${esc(t("imp_inv_unit"))}</label>
          <select class="input" id="iunit"><option value="">${esc(t("imp_inv_unit_auto"))}</option>${places.map((p) => `<option value="${p.id}" ${String(p.id) === state.unit ? "selected" : ""}>${esc(p.short_name || p.name)}</option>`).join("")}</select></div>` : ""}
        <div style="display:flex;gap:10px;margin-top:16px;justify-content:flex-end">
          <button class="btn" id="check" ${state.file ? "" : "disabled"}>${icon("search")}${esc(t("imp_check"))}</button>
          <button class="btn primary" id="commit" ${r && !r.problems.some((p) => p.level === "error") ? "" : "disabled"}>${icon("check")}${esc(t("imp_commit"))}</button>
        </div>
      </div>
      ${r ? resultHtml(state.kind, r) : ""}
    </div>`;
    wire();
  };

  const send = async (commit) => {
    const fields = { file: state.file, commit: commit ? "true" : "false" };
    if (state.kind === "balances") { fields.warehouse_id = view.querySelector("#wh").value; fields.on_date = view.querySelector("#odate").value; }
    if (INV.includes(state.kind)) { state.unit = view.querySelector("#iunit").value; if (state.unit) fields.unit_id = state.unit; }
    try {
      const res = await upload(`/import/${state.kind}`, fields);
      if (commit) {
        toast(t("imp_done"), "ok");
        if (res.document_id) { location.hash = `#/doc/${res.document_id}`; return; }
        if (state.kind === "assets") { location.hash = "#/inventory"; return; }
        if (INV.includes(state.kind) && res.unit_id) { location.hash = `#/units/${res.unit_id}`; return; }
        state.result = null; state.file = null;
      } else {
        state.result = res;
      }
      paint();
    } catch (err) { toast(t("imp_e_" + err.code) !== "imp_e_" + err.code ? t("imp_e_" + err.code, err.params) : errText(err), "err"); }
  };

  function wire() {
    view.querySelectorAll("#kinds button").forEach((b) => b.addEventListener("click", () => { state.kind = b.dataset.k; state.result = null; paint(); }));
    const inp = view.querySelector("#file");
    inp.addEventListener("change", () => { state.file = inp.files[0] || null; state.result = null; paint(); });
    const drop = view.querySelector("#drop");
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); state.file = e.dataTransfer.files[0] || null; state.result = null; paint(); });
    view.querySelector("#check").addEventListener("click", () => send(false));
    view.querySelector("#commit").addEventListener("click", () => send(true));
  }
  paint();
}

function resultHtml(kind, r) {
  const s = r.summary || {};
  const prob = (p) => {
    const params = { ...(p.params || {}) };
    return `<div class="check ${p.level === "warn" ? "warn" : p.level}"><span class="dot"></span><span>${esc(t("imp_p_" + p.code, params))}</span></div>`;
  };
  const head = Object.entries(s).filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `<dt>${esc(t("imp_s_" + k))}</dt><dd>${esc(k === "total" ? money(v) : k === "doc_date" || k === "on_date" ? date(v) : v)}</dd>`).join("");
  let table = "";
  const rows = r.preview || [];
  if (kind === "requisition" || kind === "receipt") {
    table = `<table class="t lines"><thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_account"))}</th><th>${esc(t("c_unit"))}</th>
      <th class="num">${esc(t(kind === "requisition" ? "c_requested" : "c_doc_qty"))}</th><th class="num">${esc(t("c_price"))}</th>${kind === "receipt" ? `<th class="num">${esc(t("c_vat_rate"))}</th>` : ""}<th class="num">${esc(t("c_sum"))}</th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td>${esc(l.name)}</td><td class="code">${esc(l.code)}</td><td class="code">${esc(l.account || "—")}</td><td>${esc(l.unit)}</td>
      <td class="num">${qty(l.qty_requested)}</td><td class="num">${money(l.price)}</td>${kind === "receipt" ? `<td class="num">${Number(l.vat_rate)}%</td>` : ""}
      <td class="num">${money(Number(l.qty_requested) * Number(l.price))}</td></tr>`).join("")}</tbody></table>`;
  } else if (kind === "material_report") {
    table = `<table class="t lines"><thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_sum"))}</th><th>${esc(t("supplier"))}</th><th>${esc(t("c_received"))}</th><th>${esc(t("c_inn"))}</th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td>${esc(l.name)}</td><td class="code">${esc(l.code)}</td><td>${esc(l.unit)}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.price)}</td><td class="num">${money(l.amount)}</td>
      <td>${esc(l.supplier || "—")}</td><td>${esc(l.received_date ? date(l.received_date) : "—")}</td><td class="code">${esc(l.inn || "—")}</td></tr>`).join("")}</tbody></table>`;
  } else if (kind === "inv_os") {
    table = `<table class="t lines"><thead><tr><th class="num">№</th><th>${esc(t("c_name"))}</th><th>${esc(t("a_category"))}</th><th>${esc(t("bk_year"))}</th><th>${esc(t("bk_inv_1c"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("bk_value"))}</th><th></th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td class="num">${l.no}</td><td>${esc(l.name)}</td><td>${esc(t("cat_" + l.category))} · ${esc(l.account)}</td><td>${esc(l.year || "—")}</td><td class="code">${esc(l.inv || "—")}</td>
      <td class="num">${l.qty}</td><td class="num">${l.value ? money(l.value) : "—"}</td>
      <td><span class="badge ${l.state === "new" ? "st-approved" : "st-draft"}">${esc(t(l.state === "new" ? "imp_new" : "imp_exists"))}</span></td></tr>`).join("")}</tbody></table>`;
  } else if (kind === "inv_mbp") {
    table = `<table class="t lines"><thead><tr><th class="num">№</th><th>${esc(t("c_account"))}</th><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th><th>${esc(t("bk_acquired"))}</th><th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_sum"))}</th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td class="num">${l.no}</td><td class="code">${esc(l.account)}</td><td>${esc(l.name)}</td><td class="code">${esc(l.code || "—")}</td><td>${esc(l.unit)}</td>
      <td>${esc(l.acquired ? date(l.acquired) : "—")}</td><td class="num">${money(l.price)}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.amount)}</td></tr>`).join("")}</tbody></table>`;
  } else if (kind === "balances") {
    table = `<table class="t lines"><thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_avg"))}</th><th class="num">${esc(t("c_sum"))}</th><th></th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td>${esc(l.name)}</td><td class="code">${esc(l.code)}</td><td>${esc(l.unit)}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.price)}</td><td class="num">${money(l.amount)}</td>
      <td>${l.status === "new" ? `<span class="badge st-approved">${esc(t("imp_new"))}</span>` : ""}</td></tr>`).join("")}</tbody></table>`;
  } else if (kind === "assets") {
    table = `<table class="t"><thead><tr><th>${esc(t("a_inv_no"))}</th><th>${esc(t("a_category"))}</th><th>${esc(t("a_department"))}</th><th>${esc(t("a_responsible"))}</th><th>${esc(t("a_brand_model"))}</th><th>${esc(t("a_status"))}</th><th></th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td class="code">${esc(l.inv_no || "—")}</td><td>${esc(t("cat_" + l.category))}</td><td>${esc(l.department || "—")}</td><td>${esc(l.responsible || "—")}</td>
      <td>${esc(l.brand_model || "—")}${l.serial ? `<div class="muted">S/N ${esc(l.serial)}</div>` : ""}</td><td>${esc(t("as_" + l.status))}</td>
      <td><span class="badge ${l.state === "new" ? "st-approved" : "st-draft"}">${esc(t(l.state === "new" ? "imp_new" : "imp_exists"))}</span></td></tr>`).join("")}</tbody></table>`;
  } else {
    table = `<table class="t"><thead><tr><th>${esc(t("code"))}</th><th>${esc(t("c_name"))}</th><th>${esc(t("kind"))}</th><th></th></tr></thead>
      <tbody>${rows.map((l) => `<tr><td class="code">${esc(l.code)}</td><td>${esc(l.name)}</td><td>${esc(l.kind ? t("k_" + l.kind) : (l.unit || ""))}</td>
      <td><span class="badge ${l.status === "new" ? "st-approved" : "st-draft"}">${esc(t(l.status === "new" ? "imp_new" : "imp_exists"))}</span></td></tr>`).join("")}</tbody></table>`;
  }
  return `
    <div class="grid g-2">
      <div class="card glass"><div class="card-head"><h3>${esc(t("imp_result"))}</h3></div><dl class="kv">${head}</dl></div>
      <div class="card glass"><div class="card-head"><h3>${esc(t("checks"))}</h3></div>
        <div class="checks">${(r.problems || []).map(prob).join("") || `<div class="check ok"><span class="dot"></span><span>${esc(t("imp_ok"))}</span></div>`}</div></div>
    </div>
    <div class="card glass"><div class="card-head"><h3>${esc(t("materials"))}</h3><span class="muted">${rows.length}</span></div><div class="table-wrap">${table}</div></div>`;
}
