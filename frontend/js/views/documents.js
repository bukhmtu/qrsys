import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { TYPE_ICON, badge, date, debounce, errText, esc, icon, money, toast } from "../ui.js";

const STATUSES = {
  requisition: ["draft", "pending", "approved", "released", "completed", "rejected"],
  receipt: ["draft", "pending", "approved", "completed", "rejected"],
  transfer: ["draft", "pending", "approved", "released", "completed", "rejected"],
  writeoff: ["draft", "pending", "completed", "rejected"],
  invoice: ["accepted"],
  all: [],
};
const TITLES = { requisition: "requisitions", receipt: "receipts", transfer: "transfers", writeoff: "writeoffs", invoice: "invoices", all: "documents" };
const NEW_LABEL = { requisition: "new_requisition", receipt: "new_receipt", transfer: "new_transfer", writeoff: "new_writeoff" };

export async function createDoc(type, unitId = null) {
  try {
    // a station only asks for materials; the material accountant chooses the warehouse. A write-off act is about
    // what a station or department holds: no warehouse.
    const wh = session.user.role === "station_head" || type === "writeoff" ? null : (await api("/units?kind=warehouse"))[0];
    const d = await api("/documents", { method: "POST", body: { doc_type: type, warehouse_id: wh?.id, unit_id: unitId || undefined, lines: [] } });
    toast(t("created"), "ok");
    location.hash = `#/doc/${d.id}`;
  } catch (err) { toast(errText(err), "err"); }
}

export async function render(view, { type, query }, ctx) {
  const state = { status: query.status || "", q: query.q || "" };
  const u = session.user;
  // receipts, issues and transfers are made by the material accountant; a station asks for materials
  const canNew = ((type === "requisition" || type === "writeoff") && ["station_head", "accountant"].includes(u.role)) ||
    ((type === "receipt" || type === "transfer") && u.role === "accountant");
  const canUpload = type === "receipt" && u.role === "accountant";
  setCrumbs([session.org.short_name, t(TITLES[type] || "documents")]);

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t(TITLES[type] || "documents"))}</h1><div class="sub">${type !== "all" ? esc(t(type + "_form")) : ""}</div></div>
      <div class="actions">${canUpload ? `<a class="btn" href="#/import?kind=receipt">${icon("upload")}${esc(t("rec_upload"))}</a>` : ""}${canNew ? `<button class="btn primary" id="new">${icon("plus")}${esc(t(NEW_LABEL[type]))}</button>` : ""}</div>
    </div>
    <div class="toolbar">
      ${STATUSES[type]?.length ? `<div class="tabs glass" id="status-tabs">
        <button data-s="" class="${!state.status ? "on" : ""}">${esc(t("all"))}</button>
        ${STATUSES[type].map((s) => `<button data-s="${s}" class="${state.status === s ? "on" : ""}">${esc(t("st_" + s))}</button>`).join("")}
      </div>` : ""}
      <label class="search glass" style="margin-left:auto">${icon("search")}<input id="q" value="${esc(state.q)}" placeholder="${esc(t("search"))}"></label>
    </div>
    <div class="card glass"><div class="table-wrap" id="list"><div class="spin"></div></div></div>
  </div>`;

  const load = async () => {
    const p = new URLSearchParams();
    if (type !== "all") p.set("doc_type", type);
    if (state.status) p.set("status", state.status);
    if (state.q) p.set("q", state.q);
    const docs = await api(`/documents?${p}`);
    if (!ctx.isCurrent()) return;
    const el = view.querySelector("#list");
    if (!docs.length) { el.innerHTML = `<div class="empty">${esc(t("nothing_here"))}</div>`; return; }
    el.innerHTML = `<table class="t">
      <thead><tr><th></th><th>${esc(t("number"))}</th><th>${esc(t("date"))}</th>
        <th>${esc(type === "writeoff" ? t("rep_unit") : type === "requisition" || type === "transfer" ? t("recipient") : type === "all" ? t("recipient") + " / " + t("supplier") : t("supplier"))}</th>
        <th>${esc(t("warehouse"))}</th><th>${esc(t("progress"))}</th><th>${esc(t("status"))}</th><th class="num">${esc(t("amount"))}</th></tr></thead>
      <tbody>${docs.map((d) => `
        <tr class="click" data-id="${d.id}">
          <td style="width:44px"><div class="doc-ico t-${d.doc_type}" style="width:30px;height:30px;border-radius:9px;display:grid;place-items:center;color:#fff">${icon(TYPE_ICON[d.doc_type])}</div></td>
          <td><b>№ ${esc(d.number)}</b>${type === "all" ? `<div class="muted">${esc(t(d.doc_type))}</div>` : ""}</td>
          <td>${esc(date(d.doc_date))}</td>
          <td>${esc((d.counterparty ? d.counterparty.name : d.unit?.name) || "—")}</td>
          <td>${esc(d.warehouse?.name || "—")}</td>
          <td>${d.total_steps ? `<span class="muted">${d.signed_steps}/${d.total_steps}</span>${d.pending_role ? ` · <span class="muted">${esc(t("r_" + d.pending_role))}</span>` : ""}` : "—"}</td>
          <td>${badge(d.status)}</td>
          <td class="num"><b>${money(d.total)}</b></td>
        </tr>`).join("")}
      </tbody></table>`;
    el.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => { location.hash = `#/doc/${tr.dataset.id}`; }));
  };

  view.querySelector("#new")?.addEventListener("click", () => createDoc(type));
  view.querySelectorAll("#status-tabs button").forEach((b) => b.addEventListener("click", () => {
    state.status = b.dataset.s;
    view.querySelectorAll("#status-tabs button").forEach((x) => x.classList.toggle("on", x === b));
    load();
  }));
  view.querySelector("#q").addEventListener("input", debounce((e) => { state.q = e.target.value.trim(); load(); }));
  await load();
}
