// Reports: turnover statement (aylanma vedomost), MOL report, issues per station, fixed-asset depreciation —
// each with Excel export.
import { api, download, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { date, errText, esc, icon, money, qty, toast } from "../ui.js";

const TABS = ["turnover", "mol", "consumption", "depreciation"];
const DOC_TITLE = { receipt: "receipt", requisition: "requisition", transfer: "transfer", opening: "opening" };

export const canSeeReports = (role) => ["chief_accountant", "accountant", "director", "storekeeper"].includes(role);

export async function render(view, { query }, ctx) {
  const stock = await api("/stock");
  if (!ctx.isCurrent()) return;
  const whs = stock.warehouses;
  const today = new Date();
  const iso = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const st = {
    tab: TABS.includes(query.tab) ? query.tab : "turnover",
    from: query.from || iso(new Date(today.getFullYear(), today.getMonth(), 1)),
    to: query.to || iso(today),
    warehouse: query.warehouse || (session.user.unit?.kind === "warehouse" ? String(session.user.unit.id) : ""),
    account: query.account || "",
    kind: query.kind || "station",
    dep: query.dep || "",
    cat: query.cat || "",
    openUnit: null,
  };
  let assetMeta = null;      // departments and categories for the depreciation filters, loaded on first use
  setCrumbs([session.org.short_name, t("reports")]);

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("reports"))}</h1><div class="sub">${esc(t("reports_sub"))}</div></div>
      <div class="actions"><button class="btn primary" id="xlsx">${icon("download")}Excel</button></div>
    </div>
    <div class="toolbar">
      <div class="tabs glass" id="tabs">${TABS.map((k) => `<button data-tab="${k}" class="${st.tab === k ? "on" : ""}">${esc(t("rep_" + k))}</button>`).join("")}</div>
    </div>
    <div class="card glass">
      <div class="filters" id="filters"></div>
      <div id="out" style="margin-top:12px"><div class="spin"></div></div>
    </div>
  </div>`;
  const $ = (s) => view.querySelector(s);

  const params = () => {
    if (st.tab === "depreciation") {
      const p = new URLSearchParams({ on_date: st.to });
      if (st.dep) p.set("department", st.dep);
      if (st.cat) p.set("category", st.cat);
      return p;
    }
    const p = new URLSearchParams({ date_from: st.from, date_to: st.to });
    if (st.tab !== "consumption" && st.warehouse) p.set("warehouse_id", st.warehouse);
    if (st.tab === "turnover" && st.account) p.set("account", st.account);
    if (st.tab === "consumption" && st.kind) p.set("kind", st.kind);
    return p;
  };

  const paintFilters = () => {
    const whOpts = (allowAll) => `${allowAll ? `<option value="">${esc(t("rep_all_warehouses"))}</option>` : ""}${whs.map((w) => `<option value="${w.id}" ${String(w.id) === st.warehouse ? "selected" : ""}>${esc(w.name)}</option>`).join("")}`;
    if (st.tab === "depreciation") {
      const m = assetMeta || { departments: [], categories: {}, counts: {} };
      $("#filters").innerHTML = `
        <label class="field inline"><span>${esc(t("rep_on_date"))}</span><input class="input" type="date" id="to" value="${st.to}"></label>
        <select class="input" id="dep"><option value="">${esc(t("inv_department_all"))}</option>${m.departments.map((d) => `<option ${d === st.dep ? "selected" : ""}>${esc(d)}</option>`).join("")}</select>
        <select class="input" id="cat"><option value="">${esc(t("inv_category_all"))}</option>${Object.keys(m.categories).filter((c) => m.counts[c]).map((c) => `<option value="${c}" ${c === st.cat ? "selected" : ""}>${esc(t("cat_" + c))}</option>`).join("")}</select>`;
      const bindD = (id, key) => $(id)?.addEventListener("change", (e) => { st[key] = e.target.value; load(); });
      bindD("#to", "to"); bindD("#dep", "dep"); bindD("#cat", "cat");
      return;
    }
    $("#filters").innerHTML = `
      <label class="field inline"><span>${esc(t("rep_from"))}</span><input class="input" type="date" id="from" value="${st.from}"></label>
      <label class="field inline"><span>${esc(t("rep_to"))}</span><input class="input" type="date" id="to" value="${st.to}"></label>
      ${st.tab !== "consumption" ? `<select class="input" id="wh">${whOpts(st.tab === "turnover")}</select>` : ""}
      ${st.tab === "turnover" ? `<select class="input" id="acc"><option value="">${esc(t("rep_all_accounts"))}</option>${session.meta.accounts.map((a) => `<option ${a === st.account ? "selected" : ""}>${a}</option>`).join("")}</select>` : ""}
      ${st.tab === "consumption" ? `<select class="input" id="kind"><option value="">${esc(t("rep_all_units"))}</option>${["station", "department", "facility"].map((k) => `<option value="${k}" ${k === st.kind ? "selected" : ""}>${esc(t("k_" + k))}</option>`).join("")}</select>` : ""}
      <span class="seg" style="margin-left:auto">${[["month", t("rep_this_month")], ["quarter", t("rep_this_quarter")], ["year", t("rep_this_year")]].map(([k, l]) => `<button data-range="${k}">${esc(l)}</button>`).join("")}</span>`;
    const bind = (id, key) => $(id)?.addEventListener("change", (e) => { st[key] = e.target.value; load(); });
    bind("#from", "from"); bind("#to", "to"); bind("#wh", "warehouse"); bind("#acc", "account"); bind("#kind", "kind");
    view.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => {
      const y = today.getFullYear(), m = today.getMonth();
      const start = b.dataset.range === "month" ? new Date(y, m, 1) : b.dataset.range === "quarter" ? new Date(y, m - (m % 3), 1) : new Date(y, 0, 1);
      st.from = iso(start); st.to = iso(today); paintFilters(); load();
    }));
  };

  const load = async () => {
    history.replaceState(null, "", `#/reports?${new URLSearchParams({ tab: st.tab, from: st.from, to: st.to, warehouse: st.warehouse, account: st.account, kind: st.kind, dep: st.dep, cat: st.cat })}`);
    const out = $("#out");
    if (st.tab === "depreciation" && !assetMeta) {
      assetMeta = await api("/assets/meta").catch(() => null);
      if (!ctx.isCurrent()) return;
      paintFilters();
    }
    if (st.tab === "mol" && !st.warehouse) {
      if (!whs.length) { out.innerHTML = `<div class="empty">${esc(t("nothing_here"))}</div>`; return; }
      st.warehouse = String(whs[0].id); paintFilters();
    }
    out.innerHTML = `<div class="spin"></div>`;
    try {
      const extra = st.tab === "consumption" && st.openUnit ? `&unit_id=${st.openUnit}` : "";
      const data = await api(st.tab === "depreciation" ? `/fixed/depreciation?${params()}` : `/reports/${st.tab}?${params()}${extra}`);
      if (!ctx.isCurrent()) return;
      out.innerHTML = st.tab === "turnover" ? turnoverHtml(data) : st.tab === "mol" ? molHtml(data)
        : st.tab === "depreciation" ? depreciationHtml(data) : consumptionHtml(data, st.openUnit);
      out.querySelectorAll("tr[data-inv]").forEach((tr) => tr.addEventListener("click", () => { location.hash = `#/a/${tr.dataset.inv}`; }));
      out.querySelectorAll("tr[data-doc]").forEach((tr) => tr.addEventListener("click", () => { location.hash = `#/doc/${tr.dataset.doc}`; }));
      out.querySelectorAll("tr[data-unit]").forEach((tr) => tr.addEventListener("click", () => {
        st.openUnit = st.openUnit === +tr.dataset.unit ? null : +tr.dataset.unit;
        load();
      }));
    } catch (err) { out.innerHTML = `<div class="empty">${esc(errText(err))}</div>`; }
  };

  $("#tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-tab]");
    if (!b) return;
    st.tab = b.dataset.tab; st.openUnit = null;
    view.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("on", x === b));
    paintFilters(); load();
  });
  $("#xlsx").addEventListener("click", () => {
    const names = { turnover: "Aylanma_vedomost", mol: "MOL_hisoboti", consumption: "Bekatlar_sarfi" };
    const req = st.tab === "depreciation"
      ? download(`/fixed/depreciation.xlsx?${params()}`, `Amortizatsiya_${st.to}.xlsx`)
      : download(`/reports/${st.tab}.xlsx?${params()}`, `${names[st.tab]}_${st.from}_${st.to}.xlsx`);
    req.catch((e) => toast(errText(e), "err"));
  });
  paintFilters();
  await load();
}

const num = (v) => `<td class="num">${v}</td>`;

function turnoverHtml(d) {
  if (!d.rows.length) return `<div class="empty">${esc(t("rep_no_moves"))}</div>`;
  const tot = d.totals;
  return `<div class="table-wrap"><table class="t report">
    <thead>
      <tr><th rowspan="2">${esc(t("c_account"))}</th><th rowspan="2">${esc(t("c_name"))}</th><th rowspan="2">${esc(t("c_unit"))}</th>
        <th colspan="2" class="grp">${esc(t("rep_opening"))}</th><th colspan="2" class="grp">${esc(t("rep_in"))}</th>
        <th colspan="2" class="grp">${esc(t("rep_out"))}</th><th colspan="2" class="grp">${esc(t("rep_closing"))}</th></tr>
      <tr>${[1, 2, 3, 4].map(() => `<th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("c_sum"))}</th>`).join("")}</tr>
    </thead>
    <tbody>${d.rows.map((r) => `<tr>
      <td class="code">${esc(r.nomenclature.account)}</td>
      <td>${esc(r.nomenclature.name)}<div class="muted code">${esc(r.nomenclature.code)}</div></td>
      <td>${esc(r.nomenclature.unit_name)}</td>
      ${num(qty(r.open_q))}${num(money(r.open_a))}${num(qty(r.in_q))}${num(money(r.in_a))}
      ${num(qty(r.out_q))}${num(money(r.out_a))}${num(`<b>${qty(r.close_q)}</b>`)}${num(`<b>${money(r.close_a)}</b>`)}
    </tr>`).join("")}</tbody>
    <tfoot><tr><td colspan="3">${esc(t("total"))}</td><td></td>${num(money(tot.open_a))}<td></td>${num(money(tot.in_a))}<td></td>${num(money(tot.out_a))}<td></td>${num(money(tot.close_a))}</tr></tfoot>
  </table></div>`;
}

function molHtml(d) {
  const docRows = (list) => list.map((x) => `<tr class="click" data-doc="${x.doc_id}"><td>${esc(date(x.date))}</td>
    <td>${esc(t(DOC_TITLE[x.doc_type] || x.doc_type))} № ${esc(x.number)}</td><td>${esc(x.party || "—")}</td>
    <td class="num">${x.lines}</td><td class="num">${money(x.amount)}</td></tr>`).join("")
    || `<tr><td colspan="5" class="muted">—</td></tr>`;
  return `
    <div class="grid g-4" style="margin-bottom:14px">
      ${[["rep_opening", d.opening], ["rep_in", d.total_in], ["rep_out", d.total_out], ["rep_closing", d.closing]].map(([k, v]) => `
        <div class="kpi glass"><div class="label">${esc(t(k))}</div><div class="value" style="font-size:22px">${money(v)}</div></div>`).join("")}
    </div>
    <div class="muted" style="margin-bottom:8px">${esc(d.warehouse.name)} · ${esc(t("rep_mol"))}: <b>${esc(d.mol || "—")}</b></div>
    <div class="table-wrap"><table class="t">
      <thead><tr><th>${esc(t("date"))}</th><th>${esc(t("rep_document"))}</th><th>${esc(t("rep_party"))}</th><th class="num">${esc(t("rep_lines"))}</th><th class="num">${esc(t("amount"))}</th></tr></thead>
      <tbody><tr class="grp-row"><td colspan="5"><b>${esc(t("rep_in"))}</b></td></tr>${docRows(d.incoming)}
        <tr class="grp-row"><td colspan="5"><b>${esc(t("rep_out"))}</b></td></tr>${docRows(d.outgoing)}</tbody>
    </table></div>`;
}

function depreciationHtml(d) {
  const tot = d.totals;
  const kpis = `<div class="grid g-4" style="margin-bottom:14px">
    ${[["dep_initial", tot.initial], ["dep_this_year", tot.period], ["dep_accumulated", tot.accumulated], ["dep_net", tot.net]].map(([k, v]) => `
      <div class="kpi glass"><div class="label">${esc(t(k))}</div><div class="value" style="font-size:22px">${money(v)}</div></div>`).join("")}
  </div>
  <div class="muted" style="margin-bottom:8px">${esc(t("dep_method"))}${d.no_value ? ` · <span style="color:var(--amber, #d97706)">${esc(t("dep_no_value", { n: d.no_value }))}</span>` : ""}</div>`;
  if (!d.rows.length) return `${kpis}<div class="empty">${esc(t("dep_empty"))}</div>`;
  return `${kpis}<div class="table-wrap"><table class="t">
    <thead><tr><th>${esc(t("a_inv_no"))}</th><th>${esc(t("a_name"))}</th><th>${esc(t("a_year_in"))}</th><th class="num">${esc(t("dep_life"))}</th>
      <th class="num">${esc(t("dep_initial"))}</th><th class="num">${esc(t("dep_monthly"))}</th><th class="num">${esc(t("dep_months"))}</th>
      <th class="num">${esc(t("dep_accumulated"))}</th><th class="num">${esc(t("dep_net"))}</th></tr></thead>
    <tbody>${d.rows.map((r) => `<tr class="click" data-inv="${esc(r.inv_no)}">
      <td class="code">${esc(r.inv_no)}</td>
      <td>${esc(r.name)}<div class="muted">${esc(r.department || "—")}</div></td>
      <td>${esc(r.year_in)}</td><td class="num">${r.life_years} · ${r.rate}%</td>
      ${num(money(r.initial))}${num(money(r.monthly))}${num(`${r.months}/${r.months_total}`)}
      ${num(money(r.accumulated))}${num(r.fully ? `<span class="badge st-completed">${esc(t("dep_fully"))}</span>` : `<b>${money(r.net)}</b>`)}
    </tr>`).join("")}</tbody>
    <tfoot><tr><td colspan="4">${esc(t("total"))}</td>${num(money(tot.initial))}${num(money(tot.monthly))}<td></td>${num(money(tot.accumulated))}${num(money(tot.net))}</tr></tfoot>
  </table></div>`;
}

function consumptionHtml(d, openUnit) {
  if (!d.units.length) return `<div class="empty">${esc(t("rep_no_moves"))}</div>`;
  const max = Math.max(...d.units.map((u) => Number(u.amount)), 1);
  return `<div class="table-wrap"><table class="t">
    <thead><tr><th>${esc(t("rep_unit"))}</th><th class="num">${esc(t("rep_docs"))}</th><th class="num">${esc(t("rep_items"))}</th><th class="num">${esc(t("amount"))}</th><th style="width:28%"></th></tr></thead>
    <tbody>${d.units.map((u) => `
      <tr class="click" data-unit="${u.unit.id}"><td><b>${esc(u.unit.short_name)}</b> <span class="muted">${esc(t("k_" + u.unit.kind))}</span></td>
        <td class="num">${u.documents}</td><td class="num">${u.items}</td><td class="num"><b>${money(u.amount)}</b></td>
        <td><div class="bar-h"><span style="width:${(Number(u.amount) / max * 100).toFixed(1)}%"></span></div></td></tr>
      ${openUnit === u.unit.id && d.detail ? `<tr><td colspan="5" style="padding:0 0 10px 24px"><table class="t inner">
        <thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_qty"))}</th><th class="num">${esc(t("amount"))}</th></tr></thead>
        <tbody>${d.detail.map((x) => `<tr><td>${esc(x.nomenclature.name)}</td><td>${esc(x.nomenclature.unit_name)}</td><td class="num">${qty(x.qty)}</td><td class="num">${money(x.amount)}</td></tr>`).join("")}</tbody></table></td></tr>` : ""}`).join("")}
    </tbody>
    <tfoot><tr><td colspan="3">${esc(t("total"))}</td><td class="num">${money(d.total)}</td><td></td></tr></tfoot>
  </table></div>`;
}
