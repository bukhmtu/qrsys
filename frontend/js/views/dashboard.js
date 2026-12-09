import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { TYPE_ICON, badge, date, esc, icon, money, shortMoney } from "../ui.js";
import { createDoc } from "./documents.js";

export function docRow(d) {
  const who = d.doc_type === "requisition" ? d.unit?.name : d.counterparty?.name;
  return `<a class="row" href="#/doc/${d.id}">
    <div class="doc-ico t-${d.doc_type}">${icon(TYPE_ICON[d.doc_type])}</div>
    <div class="grow"><b>${esc(t(d.doc_type))} № ${esc(d.number)}</b><small>${esc(date(d.doc_date))} · ${esc(who || "—")}</small></div>
    ${badge(d.status)}
    <div class="amt">${money(d.total)}</div>
  </a>`;
}

export async function render(view, _params, ctx) {
  const d = await api("/dashboard");
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("dashboard")]);
  const u = session.user;
  const canReq = ["station_head", "accountant"].includes(u.role);
  const canRec = u.role === "accountant";
  const station = u.role === "station_head";
  const seesStock = ["chief_accountant", "accountant", "storekeeper", "director"].includes(u.role);
  const kpi = (label, value, unit, ico, grad) => `
    <div class="kpi glass">
      <div class="label"><span class="ico" style="background:${grad}">${icon(ico)}</span>${esc(label)}</div>
      <div class="value">${value}${unit ? `<small>${esc(unit)}</small>` : ""}</div>
    </div>`;

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div>
        <h1>${esc(t("welcome"))}, ${esc(u.full_name.split(" ").slice(-1)[0])}</h1>
        <div class="sub">${esc(session.org.name)}</div>
      </div>
      <div class="actions">
        ${canReq ? `<button class="btn primary" data-new="requisition">${icon("plus")}${esc(t("new_requisition"))}</button>` : ""}
        ${canRec ? `<a class="btn" href="#/import?kind=receipt">${icon("upload")}${esc(t("rec_upload"))}</a><button class="btn primary" data-new="receipt">${icon("plus")}${esc(t("new_receipt"))}</button>` : ""}
        ${station && u.unit ? `<a class="btn" href="#/units/${u.unit.id}">${icon("box")}${esc(t("my_materials"))}</a>` : ""}
      </div>
    </div>

    <div class="grid g-4">
      ${seesStock ? kpi(t("stock_value"), shortMoney(d.stock_value), t("sum"), "wallet", "linear-gradient(140deg,#5a8dff,#2f6bff)") : ""}
      ${kpi(t("issued_month"), shortMoney(d.issued_this_month), t("sum"), "arrowout", "linear-gradient(140deg,#a78bfa,#7c3aed)")}
      ${kpi(t("pending_sign"), d.my_queue.length, "", "clock", "linear-gradient(140deg,#fbbf24,#d97706)")}
      ${!station ? kpi(t("stations_count"), d.units.station || 0, `/ ${Object.values(d.units).reduce((a, b) => a + b, 0)}`, "train", "linear-gradient(140deg,#2dd4bf,#0d9488)") : ""}
    </div>

    <div class="grid g-main">
      <div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("my_queue"))}</h3><span class="muted">${d.my_queue.length}</span></div>
          <div class="rows">${d.my_queue.length ? d.my_queue.map(docRow).join("") : `<div class="empty">${icon("check")}<div>${esc(t("all_done"))}</div></div>`}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("recent"))}</h3></div>
          <div class="rows">${d.recent.map(docRow).join("") || `<div class="empty">${esc(t("nothing_here"))}</div>`}</div>
        </div>
      </div>
      ${station ? "" : `<div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("invoices_waiting"))}</h3></div>
          <div class="rows">${d.invoices_waiting.map(docRow).join("") || `<div class="empty">${esc(t("nothing_here"))}</div>`}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("units"))}</h3></div>
          <div class="rows">
            ${["station", "warehouse", "department", "facility"].map((k) => `
              <a class="row" href="#/units?kind=${k}">
                <div class="doc-ico k-${k}">${icon({ station: "train", warehouse: "warehouse", department: "building", facility: "box" }[k])}</div>
                <div class="grow"><b>${esc(t("k_" + k))}</b></div>
                <div class="amt">${d.units[k] || 0}</div>
              </a>`).join("")}
          </div>
        </div>
      </div>`}
    </div>
  </div>`;
  view.querySelectorAll("[data-new]").forEach((b) => b.addEventListener("click", () => createDoc(b.dataset.new)));
}
