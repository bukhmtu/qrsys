import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { KIND_ICON, date, debounce, errText, esc, icon, modal, money, qty, shortMoney, toast } from "../ui.js";
import { docRow } from "./dashboard.js";
import { newDocDialog, showForm } from "./document.js";

const KINDS = ["station", "warehouse", "department", "facility"];

export async function render(view, { id, query }, ctx) {
  if (id) return renderOne(view, id, ctx, query.book);
  const all = await api("/units");
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("units")]);
  const state = { kind: query.kind || "station", q: "" };
  const count = (k) => all.filter((u) => u.kind === k).length;

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("units"))}</h1><div class="sub">${all.length} · ${esc(session.org.short_name)}</div></div>
      ${isAdmin() ? `<div class="actions"><button class="btn primary" id="newunit">${icon("plus")}${esc(t("unit_new"))}</button></div>` : ""}
    </div>
    <div class="toolbar">
      <div class="tabs glass" id="kinds">${KINDS.map((k) => `<button data-k="${k}" class="${state.kind === k ? "on" : ""}">${esc(t("k_" + k))}<span class="n">${count(k)}</span></button>`).join("")}</div>
      <label class="search glass" style="margin-left:auto">${icon("search")}<input id="q" placeholder="${esc(t("search"))}"></label>
    </div>
    <div class="ugrid" id="grid"></div>
  </div>`;

  const paint = () => {
    const q = state.q.toLowerCase();
    const list = all.filter((u) => u.kind === state.kind && (!q || u.name.toLowerCase().includes(q) || u.code.toLowerCase().includes(q)));
    view.querySelector("#grid").innerHTML = list.map((u) => `
      <a class="ucard glass" href="#/units/${u.id}">
        <div class="uhead"><div class="uico k-${u.kind}">${icon(KIND_ICON[u.kind])}</div>
          <div><b>${esc(u.short_name)}</b><div class="muted code">${esc(u.code)}</div></div></div>
        <div class="ustats"><span><b>${u.requisitions}</b> ${esc(t("requisitions_n"))}</span><span>${esc(t("issued"))}: <b>${shortMoney(u.issued_total)}</b></span></div>
      </a>`).join("") || `<div class="card glass empty" style="grid-column:1/-1">${esc(t("nothing_here"))}</div>`;
  };
  view.querySelectorAll("#kinds button").forEach((b) => b.addEventListener("click", () => {
    state.kind = b.dataset.k;
    view.querySelectorAll("#kinds button").forEach((x) => x.classList.toggle("on", x === b));
    paint();
  }));
  view.querySelector("#q").addEventListener("input", debounce((e) => { state.q = e.target.value.trim(); paint(); }, 120));
  view.querySelector("#newunit")?.addEventListener("click", () => unitDialog(null, state.kind, ctx));
  paint();
}

const isAdmin = () => session.user.role === "admin";

// New unit (admin): station, warehouse, department or enterprise; or edit an existing one.
function unitDialog(u, kind, ctx) {
  const v = (k) => esc(u?.[k] ?? "");
  const m = modal(`
    <h2>${esc(u ? `${t("unit_edit")} · ${u.short_name}` : t("unit_new"))}</h2>
    <div class="grid g-2" style="gap:14px;margin-top:14px">
      <div class="field"><label>${esc(t("unit_kind"))}</label><select class="input" id="kind" ${u ? "disabled" : ""}>${KINDS.map((k) => `<option value="${k}" ${(u?.kind || kind) === k ? "selected" : ""}>${esc(t("k_" + k))}</option>`).join("")}</select></div>
      <div class="field"><label>${esc(t("unit_code"))}</label><input class="input" id="code" value="${v("code")}" ${u ? "disabled" : ""}></div>
      <div class="field" style="grid-column:1/-1"><label>${esc(t("unit_name"))}</label><input class="input" id="name" value="${v("name")}"></div>
      <div class="field"><label>${esc(t("unit_short"))}</label><input class="input" id="short" value="${v("short_name")}"></div>
      <div class="field"><label>${esc(t("unit_responsible"))}</label><input class="input" id="resp" value="${v("responsible")}"></div>
      <div class="field"><label>${esc(t("unit_phone"))}</label><input class="input" id="phone" value="${v("phone")}"></div>
      ${u ? `<label class="toggle" style="align-self:end"><input type="checkbox" id="active" ${u.is_active !== false ? "checked" : ""}>${esc(t("unit_active"))}</label>` : ""}
    </div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`, { wide: true });
  const val = (id) => m.el.querySelector(id).value.trim();
  m.el.querySelector("#go").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const missing = ["#code", "#name"].filter((id) => !u && val(id).length < (id === "#name" ? 2 : 1));
    m.el.querySelectorAll("#code, #name").forEach((el) => el.classList.toggle("invalid", missing.includes("#" + el.id)));
    if (missing.length) { toast(t("unit_need"), "err"); m.el.querySelector(missing[0]).focus(); return; }
    btn.disabled = true;
    try {
      if (u) {
        await api(`/units/${u.id}`, { method: "PATCH", body: { name: val("#name") || u.name, short_name: val("#short") || u.short_name,
          responsible: val("#resp") || null, phone: val("#phone") || null, is_active: m.el.querySelector("#active").checked } });
        toast(t("unit_saved"), "ok");
      } else {
        await api("/units", { method: "POST", body: { kind: val("#kind"), code: val("#code"), name: val("#name"),
          short_name: val("#short") || null, responsible: val("#resp") || null, phone: val("#phone") || null } });
        toast(t("unit_created"), "ok");
      }
      m.close();
      ctx.rerender();
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; }
  });
}

// A unit's three books, as 1C keeps them: fixed assets (ИНВ-1), low-value items in use (МБП, ИНВ-3) and materials
// (материальный отчёт). Each opens in its own tab with its total.
const BOOKS = ["all", "fixed", "mbp", "mat"];        // "all" shows the three books one under another
let lastBook = null;

function paintBooks(box, u, asked = null) {
  const sum = (list, k) => list.reduce((a, x) => a + Number(x[k] || 0), 0);
  const fixed = u.fixed_assets || [], low = u.low_value || [], mat = u.balance || [];
  const info = {
    fixed: { n: fixed.length, total: sum(fixed, "value") },
    mbp: { n: low.length, total: sum(low, "amount") },
    mat: { n: mat.length, total: Number(u.balance_total || 0) },
  };
  info.all = { n: info.fixed.n + info.mbp.n + info.mat.n, total: info.fixed.total + info.mbp.total + info.mat.total };
  // a book named in the address (?book=) wins, then the one last opened, then the first not empty
  let tab = BOOKS.includes(asked) ? asked : lastBook && info[lastBook] ? lastBook : "all";
  const tables = {
    fixed: () => fixed.length ? `<div class="table-wrap"><table class="t">
      <thead><tr><th class="num">№</th><th>${esc(t("c_name"))}</th><th>${esc(t("bk_year"))}</th><th>${esc(t("bk_inv_1c"))}</th><th>${esc(t("bk_qr"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("bk_value"))}</th></tr></thead>
      <tbody>${fixed.map((a, i) => `<tr class="click" data-inv="${esc(a.inv_no)}"><td class="num">${i + 1}</td><td>${esc(a.name)}<div class="muted">${esc(t("cat_" + a.category))} · ${esc(a.account)}</div></td>
        <td>${esc(a.year_in || "—")}</td><td class="code">${esc(a.ext_inv_no || "—")}</td>
        <td class="code">${esc(a.inv_no)}${a.label_printed ? "" : ` <span class="badge st-draft">${esc(t("bk_no_label"))}</span>`}</td>
        <td class="num">${a.qty}</td><td class="num">${a.value != null ? money(a.value) : "—"}</td></tr>`).join("")}</tbody>
      <tfoot><tr><td></td><td><b>${esc(t("bk_total"))}</b></td><td colspan="3"></td><td class="num"><b>${sum(fixed, "qty")}</b></td><td class="num"><b>${money(info.fixed.total)}</b></td></tr></tfoot>
    </table></div>` : `<div class="empty">${esc(t("bk_fixed_empty"))}</div>`,
    mbp: () => low.length ? `<div class="table-wrap"><table class="t">
      <thead><tr><th class="num">№</th><th>${esc(t("c_account"))}</th><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th><th>${esc(t("bk_acquired"))}</th><th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_sum"))}</th></tr></thead>
      <tbody>${low.map((x) => `<tr><td class="num">${x.no}</td><td class="code">${esc(x.account)}</td><td>${esc(x.name)}</td><td class="code">${esc(x.code || "—")}</td><td>${esc(x.unit_name || "—")}</td>
        <td>${esc(x.acquired ? date(x.acquired) : "—")}</td><td class="num">${x.price != null ? money(x.price) : "—"}</td><td class="num">${qty(x.qty)}</td><td class="num">${money(x.amount)}</td></tr>`).join("")}</tbody>
      <tfoot><tr><td></td><td></td><td><b>${esc(t("bk_total"))}</b></td><td colspan="4"></td><td class="num"><b>${qty(sum(low, "qty"))}</b></td><td class="num"><b>${money(info.mbp.total)}</b></td></tr></tfoot>
    </table></div>${low[0]?.source ? `<div class="muted" style="margin-top:8px">${esc(t("bk_source"))}: ${esc(low[0].source)}</div>` : ""}` : `<div class="empty">${esc(t("bk_mbp_empty"))}</div>`,
    mat: () => mat.length ? `<div class="table-wrap"><table class="t">
      <thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_sum"))}</th><th>${esc(t("supplier"))}</th><th>${esc(t("c_received"))}</th></tr></thead>
      <tbody>${mat.map((r) => `<tr><td>${esc(r.nomenclature.name)}</td><td class="code">${esc(r.nomenclature.code)}</td><td>${esc(r.nomenclature.unit_name)}</td>
        <td class="num">${qty(r.qty)}</td><td class="num">${money(r.price)}</td><td class="num">${money(r.amount)}</td>
        <td>${esc(r.batch?.supplier || "—")}</td><td>${esc(r.batch?.received_date ? date(r.batch.received_date) : "—")}</td></tr>`).join("")}</tbody>
      <tfoot><tr><td><b>${esc(t("bk_total"))}</b></td><td colspan="2"></td><td class="num"><b>${qty(sum(mat, "qty"))}</b></td><td></td><td class="num"><b>${money(info.mat.total)}</b></td><td colspan="2"></td></tr></tfoot>
    </table></div>` : `<div class="empty">${esc(t("balance_empty"))}</div>`,
  };
  tables.all = () => ["fixed", "mbp", "mat"].map((b) => `<div class="book-part">
      <div class="book-part-head"><h4>${esc(t("bk_" + b))} <span class="muted">· ${info[b].n}</span></h4>
        <span class="muted">${esc(t("bk_total"))}: <b>${money(info[b].total)}</b> ${esc(t("sum"))}</span></div>
      ${tables[b]()}</div>`).join("");
  const paint = () => {
    box.dataset.tab = tab;                   // "New act" makes the act from the book on screen
    box.innerHTML = `
      <div class="card-head" style="flex-wrap:wrap;gap:10px">
        <div class="tabs glass books-tabs">${BOOKS.map((b) => `<button data-b="${b}" class="${tab === b ? "on" : ""}">${esc(t("bk_" + b))} <span class="n">${info[b].n}</span></button>`).join("")}</div>
        <span class="muted" style="margin-left:auto">${esc(t("bk_total"))}: <b>${money(info[tab].total)}</b> ${esc(t("sum"))}</span>
      </div>
      ${tables[tab]()}`;
    box.querySelectorAll("[data-b]").forEach((b) => b.addEventListener("click", () => {
      tab = lastBook = b.dataset.b;
      paint();
    }));
    box.querySelectorAll("tr[data-inv]").forEach((tr) => tr.addEventListener("click", () => { location.hash = `#/a/${tr.dataset.inv}`; }));
  };
  paint();
}

async function renderOne(view, id, ctx, book = null) {
  const u = await api(`/units/${id}`);
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("units"), u.short_name]);
  const role = session.user.role;
  const canAct = u.kind !== "warehouse" && ["station_head", "accountant"].includes(role);
  const canReport = role !== "admin" && (u.kind !== "warehouse" || role !== "station_head");
  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div style="display:flex;gap:16px;align-items:center">
        <div class="uico k-${u.kind}" style="width:56px;height:56px;border-radius:18px;display:grid;place-items:center;color:#fff">${icon(KIND_ICON[u.kind])}</div>
        <div><div class="muted">${esc(t("k_" + u.kind))} · <span class="code">${esc(u.code)}</span></div><h1>${esc(u.name)}</h1></div>
      </div>
      ${isAdmin() ? `<div class="actions"><a class="btn" href="#/users">${icon("users")}${esc(t("users"))}</a><button class="btn primary" id="editunit">${icon("pen")}${esc(t("unit_edit"))}</button></div>` : `<div class="actions">
        ${canReport ? `<input class="input" type="month" id="mr-month" value="${new Date().toISOString().slice(0, 7)}" style="width:auto" aria-label="${esc(t("mr_month"))}">
        <button class="btn" id="mr">${icon("doc")}${esc(t("material_report"))}</button>` : ""}
        ${canAct ? `<button class="btn primary" id="wo">${icon("plus")}${esc(t("new_writeoff"))}</button>` : ""}</div>`}
    </div>
    <div class="card glass" id="books"></div>
    <div class="grid g-main">
      <div class="card glass">
        <div class="card-head"><h3>${esc(t("documents"))}</h3><span class="muted">${u.documents.length}</span></div>
        <div class="rows">${u.documents.map(docRow).join("") || `<div class="empty">${esc(t("nothing_here"))}</div>`}</div>
        <div class="sep"></div>
        <dl class="kv"><dt>${esc(t("responsible"))}</dt><dd>${esc(u.responsible || "—")}</dd>${u.phone ? `<dt>${esc(t("unit_phone"))}</dt><dd>${esc(u.phone)}</dd>` : ""}</dl>
      </div>
    </div>
  </div>`;
  paintBooks(view.querySelector("#books"), u, book);
  view.querySelector("#editunit")?.addEventListener("click", () => unitDialog(u, u.kind, ctx));
  // the act is made from the book on screen; on "all" the book is asked first
  view.querySelector("#wo")?.addEventListener("click", () => {
    const tab = view.querySelector("#books").dataset.tab;
    if (tab !== "all") { newDocDialog("writeoff", { unitId: u.id, book: tab }); return; }
    modal(`<h2>${esc(t("wo_book_pick"))}</h2><div class="muted">${esc(t("wo_book_hint"))}</div>
      <div class="book-pick">${["fixed", "mbp", "mat"].map((b) => `<button class="btn" data-pick="${b}">${esc(t("bk_" + b))}</button>`).join("")}</div>`, {
      onMount: (el, close) => el.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => {
        close(); newDocDialog("writeoff", { unitId: u.id, book: b.dataset.pick });
      })),
    });
  });
  view.querySelector("#mr")?.addEventListener("click", () => {
    const month = view.querySelector("#mr-month").value;
    if (!/^\d{4}-\d{2}$/.test(month)) { toast(t("e_bad_month"), "err"); return; }
    const base = `/units/${u.id}/material-report?month=${month}`;
    showForm(`${t("material_report")} · ${u.short_name} · ${month}`, `${base}&format=html`,
      [`${base}&format=xlsx`, `Materialnyi_otchet_${u.id}_${month}.xlsx`]);
  });
}
