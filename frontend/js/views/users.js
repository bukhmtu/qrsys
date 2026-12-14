// User administration (admin): personal accounts, temporary passwords, bulk logins for stations, Excel import.
import { api, download, session, upload } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { assetMeta } from "../labels.js";
import { copyText, dateTime, debounce, errText, esc, icon, modal, toast } from "../ui.js";

const ROLES = ["chief_accountant", "accountant", "storekeeper", "station_head", "director", "inventory_officer", "admin"];
const KINDS = ["station", "warehouse", "department", "facility"];

const roleBadge = (r) => `<span class="badge plain role-${esc(r)}">${esc(t("role_" + r))}</span>`;
function statusBadge(u) {
  if (!u.is_active) return `<span class="badge st-draft">${esc(t("us_inactive"))}</span>`;
  if (u.locked) return `<span class="badge st-rejected">${esc(t("us_locked"))}</span>`;
  if (u.must_change_password) return `<span class="badge st-pending">${esc(t("us_temp"))}</span>`;
  return `<span class="badge st-completed">${esc(t("us_active"))}</span>`;
}

export async function render(view, _p, ctx) {
  const [users, units] = await Promise.all([api("/users"), api("/units")]);
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("users")]);
  // tabs: who the account belongs to: the management (no unit), or a unit of a kind (stations, warehouses ...)
  const group = (u) => (u.unit ? u.unit.kind : "mgmt");
  const TABS = ["all", "mgmt", ...KINDS].filter((k) => k === "all" || users.some((u) => group(u) === k));
  const saved = sessionStorage.getItem("users.tab");
  const st = { tab: TABS.includes(saved) ? saved : "all", q: "", role: "", unit: "", status: "" };
  const pw = {};                // id -> password, filled on demand (every lookup is written to the audit log)
  const shown = new Set();
  let allShown = false;
  let filtered = users;
  const count = (f) => users.filter(f).length;

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("users"))}</h1><div class="sub">${esc(t("users_sub"))}</div></div>
      <div class="actions">
        <button class="btn" id="tpl">${icon("download")}${esc(t("u_template"))}</button>
        <button class="btn" id="imp">${icon("upload")}${esc(t("u_import"))}</button>
        <button class="btn" id="bulk">${icon("train")}${esc(t("u_bulk"))}</button>
        <button class="btn primary" id="new">${icon("plus")}${esc(t("u_new"))}</button>
      </div>
    </div>
    <div class="grid g-4">
      ${kpi("users", "linear-gradient(140deg,#5a8dff,#2f6bff)", t("u_total"), users.length)}
      ${kpi("check", "linear-gradient(140deg,#34d399,#059669)", t("us_active"), count((u) => u.is_active && !u.must_change_password && !u.locked))}
      ${kpi("key", "linear-gradient(140deg,#fbbf24,#d97706)", t("us_temp"), count((u) => u.is_active && u.must_change_password))}
      ${kpi("lock", "linear-gradient(140deg,#fb7185,#e5484d)", `${t("us_locked")} / ${t("us_inactive")}`, count((u) => u.locked || !u.is_active))}
    </div>
    <div class="tabs glass" id="utabs">${TABS.map((k) => `<button data-k="${k}" class="${st.tab === k ? "on" : ""}">${esc(t(k === "all" ? "u_tab_all" : k === "mgmt" ? "u_tab_mgmt" : "k_" + k))}<span class="n">${k === "all" ? users.length : count((u) => group(u) === k)}</span></button>`).join("")}</div>
    <div class="card glass">
      <div class="filters">
        <label class="search">${icon("search")}<input id="q" placeholder="${esc(t("search"))}" autocomplete="off"></label>
        <select class="input" id="frole"><option value="">${esc(t("u_all_roles"))}</option>${ROLES.map((r) => `<option value="${r}">${esc(t("role_" + r))} · ${count((u) => u.role === r)}</option>`).join("")}</select>
        <select class="input" id="funit"></select>
        <select class="input" id="fst"><option value="">${esc(t("u_all_status"))}</option>${["active", "temp", "locked", "inactive"].map((s) => `<option value="${s}">${esc(t("us_" + s))}</option>`).join("")}</select>
        <span class="muted" id="cnt"></span>
        <span style="margin-left:auto;display:flex;gap:8px">
          <button class="btn sm" id="pwall">${icon("eye")}<span>${esc(t("u_pw_show_all"))}</span></button>
          <button class="btn sm" id="pwcsv">${icon("download")}${esc(t("u_pw_export"))}</button>
        </span>
      </div>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>${esc(t("u_full_name"))}</th><th>${esc(t("u_role"))}</th><th>${esc(t("u_unit"))}</th><th>${esc(t("u_username"))}</th><th>${esc(t("password"))}</th><th>${esc(t("u_status"))}</th><th>${esc(t("u_last_login"))}</th><th></th></tr></thead>
        <tbody id="rows"></tbody>
      </table></div>
    </div>
  </div>`;

  const pwCell = (u) => {
    if (!u.password_viewable) return `<span class="muted">—</span>`;
    if (shown.has(u.id)) return `<span class="code"><b>${esc(pw[u.id])}</b></span>
      <button class="btn sm ghost" data-copy title="${esc(t("u_copy"))}">${icon("copy")}</button>
      <button class="btn sm ghost" data-pw title="${esc(t("u_pw_hide"))}">${icon("eyeoff")}</button>`;
    return `<span class="muted">••••••</span> <button class="btn sm ghost" data-pw title="${esc(t("u_pw_show"))}">${icon("eye")}</button>`;
  };
  const paint = () => {
    const q = st.q.toLowerCase();
    const list = users.filter((u) => (st.tab === "all" || group(u) === st.tab) && (!st.role || u.role === st.role) && (!st.unit || String(u.unit?.id) === st.unit)
      && (!st.status || (st.status === "inactive" ? !u.is_active : st.status === "locked" ? u.locked && u.is_active
        : st.status === "temp" ? u.is_active && u.must_change_password : u.is_active && !u.locked && !u.must_change_password))
      && (!q || [u.username, u.full_name, u.position, u.pinfl, u.unit?.name].some((v) => (v || "").toLowerCase().includes(q))));
    filtered = list;
    view.querySelector("#cnt").textContent = `${list.length}`;
    view.querySelector("#rows").innerHTML = list.slice(0, 400).map((u) => `
      <tr data-id="${u.id}">
        <td><b>${esc(u.full_name)}</b>${u.position ? `<div class="muted">${esc(u.position)}</div>` : ""}</td>
        <td>${roleBadge(u.role)}</td>
        <td>${u.unit ? esc(u.unit.short_name) : `<span class="muted">—</span>`}</td>
        <td class="code" style="white-space:nowrap"><span class="sel">${esc(u.username)}</span><button class="btn sm ghost" data-copy-login title="${esc(t("u_copy"))}">${icon("copy")}</button></td>
        <td style="white-space:nowrap">${pwCell(u)}</td>
        <td>${statusBadge(u)}</td>
        <td>${u.last_login_at ? esc(dateTime(u.last_login_at)) : `<span class="muted">${esc(t("u_never"))}</span>`}</td>
        <td style="text-align:right;white-space:nowrap">
          ${u.locked ? `<button class="btn sm ghost" data-unlock title="${esc(t("u_unlock"))}">${icon("lock")}</button>` : ""}
          <button class="btn sm ghost" data-reset title="${esc(t("u_reset"))}">${icon("key")}</button>
          <button class="btn sm" data-edit title="${esc(t("u_edit"))}">${icon("pen")}${esc(t("u_edit_btn"))}</button>
        </td>
      </tr>`).join("") || `<tr><td colspan="8" class="empty">${esc(t("nothing_here"))}</td></tr>`;
  };
  view.querySelector("#rows").addEventListener("click", async (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const u = users.find((x) => x.id === +tr.dataset.id);
    if (e.target.closest("[data-reset]")) return resetDialog(u, ctx);
    if (e.target.closest("[data-pw]")) {
      if (shown.has(u.id)) shown.delete(u.id);
      else {
        try { if (pw[u.id] === undefined) pw[u.id] = (await api(`/users/${u.id}/password`)).password; shown.add(u.id); } catch (err) { toast(errText(err), "err"); }
      }
      return paint();
    }
    if (e.target.closest("[data-copy]")) {
      if (await copyText(pw[u.id])) toast(t("u_copied"), "ok"); else toast(t("u_copy_failed"), "err");
      return;
    }
    if (e.target.closest("[data-unlock]")) {
      try { await api(`/users/${u.id}/unlock`, { method: "POST" }); ctx.rerender(); } catch (err) { toast(errText(err), "err"); }
      return;
    }
    if (e.target.closest("[data-copy-login]")) {
      if (await copyText(u.username)) toast(t("u_copied"), "ok"); else toast(t("u_copy_failed"), "err");
      return;
    }
    // only the button opens the form: clicking the row selects text (a login to copy), it does not edit
    if (e.target.closest("[data-edit]")) userDialog(u, units, ctx);
  });
  const unitSelect = () => {
    const sel = view.querySelector("#funit");
    const kinds = st.tab === "all" ? units : st.tab === "mgmt" ? [] : units.filter((x) => x.kind === st.tab);
    sel.innerHTML = `<option value="">${esc(t("u_all_units"))}</option>${unitOptions(kinds, st.unit)}`;
    sel.disabled = st.tab === "mgmt";
  };
  unitSelect();
  view.querySelectorAll("#utabs button").forEach((b) => b.addEventListener("click", () => {
    st.tab = b.dataset.k;
    sessionStorage.setItem("users.tab", st.tab);
    view.querySelectorAll("#utabs button").forEach((x) => x.classList.toggle("on", x === b));
    if (st.unit && !units.some((x) => String(x.id) === st.unit && (st.tab === "all" || x.kind === st.tab))) st.unit = "";
    unitSelect();
    paint();
  }));
  view.querySelector("#q").addEventListener("input", debounce((e) => { st.q = e.target.value.trim(); paint(); }, 150));
  for (const [id, key] of [["#frole", "role"], ["#funit", "unit"], ["#fst", "status"]]) {
    view.querySelector(id).addEventListener("change", (e) => { st[key] = e.target.value; paint(); });
  }
  const loadAll = async () => { Object.assign(pw, await api("/users-passwords")); };
  view.querySelector("#pwall").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    try {
      if (!allShown) { await loadAll(); users.forEach((u) => pw[u.id] !== undefined && shown.add(u.id)); } else shown.clear();
      allShown = !allShown;
      btn.innerHTML = `${icon(allShown ? "eyeoff" : "eye")}<span>${esc(t(allShown ? "u_pw_hide_all" : "u_pw_show_all"))}</span>`;
      paint();
    } catch (err) { toast(errText(err), "err"); }
  });
  view.querySelector("#pwcsv").addEventListener("click", async () => {
    try {
      await loadAll();
      credentialsCsv(filtered.filter((u) => pw[u.id] !== undefined).map((u) => ({ ...u, password: pw[u.id] })));
    } catch (err) { toast(errText(err), "err"); }
  });
  view.querySelector("#new").addEventListener("click", () => userDialog(null, units, ctx));
  view.querySelector("#bulk").addEventListener("click", () => bulkDialog(ctx));
  view.querySelector("#imp").addEventListener("click", () => importDialog(ctx));
  view.querySelector("#tpl").addEventListener("click", () => download("/users/template.xlsx", "QRSYS_foydalanuvchilar.xlsx").catch((err) => toast(errText(err), "err")));
  paint();
}

function kpi(ico, bg, label, value) {
  return `<div class="kpi glass"><div class="label"><span class="ico" style="background:${bg}">${icon(ico)}</span>${esc(label)}</div><div class="value">${esc(value)}</div></div>`;
}

function unitOptions(units, selected) {
  return KINDS.map((k) => {
    const list = units.filter((u) => u.kind === k);
    return list.length ? `<optgroup label="${esc(t("k_" + k))}">${list.map((u) => `<option value="${u.id}" ${String(selected) === String(u.id) ? "selected" : ""}>${esc(u.short_name)}</option>`).join("")}</optgroup>` : "";
  }).join("");
}

// ------------------------------------------------------------------ create / edit

function userDialog(u, units, ctx) {
  const isNew = !u;
  const v = (k) => esc(u?.[k] ?? "");
  const m = modal(`
    <h2>${esc(isNew ? t("u_new") : t("u_edit"))}${u ? ` · <span class="code">${esc(u.username)}</span>` : ""}</h2>
    <div class="grid g-2" style="gap:14px 18px;margin-top:16px">
      <div class="field" style="grid-column:1/-1"><label>${esc(t("u_full_name"))}</label><input class="input" name="full_name" value="${v("full_name")}" required></div>
      ${isNew ? `<div class="field"><label>${esc(t("u_username"))}</label><input class="input" name="username" placeholder="${esc(t("u_username_auto"))}" autocapitalize="off" spellcheck="false"></div>` : ""}
      <div class="field"><label>${esc(t("u_position"))}</label><input class="input" name="position" value="${v("position")}"></div>
      <div class="field"><label>${esc(t("u_role"))}</label><select class="input" name="role">${ROLES.map((r) => `<option value="${r}" ${(u?.role || "station_head") === r ? "selected" : ""}>${esc(t("role_" + r))}</option>`).join("")}</select></div>
      <div class="field"><label>${esc(t("u_unit"))}</label><select class="input" name="unit_id"><option value="">${esc(t("u_no_unit"))}</option>${unitOptions(units, u?.unit?.id ?? "")}</select></div>
      <div class="field"><label>${esc(t("u_pinfl"))}</label><input class="input" name="pinfl" value="${v("pinfl")}" inputmode="numeric" maxlength="14" placeholder="14 raqam" title="${esc(t("u_pinfl_hint"))}"></div>
      <div class="field"><label>${esc(t("u_phone"))}</label><input class="input" name="phone" value="${v("phone")}" inputmode="tel" placeholder="+998"></div>
      <div class="field"><label>${esc(t("u_locale"))}</label><select class="input" name="locale">${[["uz", "O'zbekcha"], ["ru", "Русский"]].map(([k, l]) => `<option value="${k}" ${(u?.locale || "uz") === k ? "selected" : ""}>${l}</option>`).join("")}</select></div>
      ${isNew ? "" : `<div class="field"><label>${esc(t("u_status"))}</label><label class="toggle" style="height:44px"><input type="checkbox" name="is_active" ${u.is_active ? "checked" : ""}>${esc(t("u_active"))}</label></div>`}
    </div>
    ${isNew ? "" : `<div class="muted" style="margin-top:10px">${esc(t("u_deactivate_hint"))}</div>`}
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`, { wide: true });
  m.el.querySelector("#go").addEventListener("click", async () => {
    const f = (n) => m.el.querySelector(`[name="${n}"]`);
    const body = { full_name: f("full_name").value.trim(), position: f("position").value.trim() || null, role: f("role").value,
      unit_id: f("unit_id").value ? +f("unit_id").value : null, pinfl: f("pinfl").value.replace(/\D/g, "") || null,
      phone: f("phone").value.trim() || null, locale: f("locale").value };
    try {
      if (isNew) {
        body.username = f("username").value.trim().toLowerCase() || null;
        const r = await api("/users", { method: "POST", body });
        m.close();
        credentialsDialog([{ ...r.user, unit: r.user.unit, password: r.password }], ctx);
      } else {
        body.is_active = f("is_active").checked;
        for (const k of Object.keys(body)) {
          const cur = k === "unit_id" ? (u.unit?.id ?? null) : u[k] ?? null;
          if (String(cur ?? "") === String(body[k] ?? "")) delete body[k];
        }
        if (Object.keys(body).length) await api(`/users/${u.id}`, { method: "PATCH", body });
        m.close();
        toast(t("inv_saved"), "ok");
        ctx.rerender();
      }
    } catch (err) { toast(errText(err), "err"); }
  });
}

function resetDialog(u, ctx) {
  const m = modal(`<h2>${esc(t("u_reset"))}</h2><div style="margin-top:8px">${esc(t("u_reset_confirm", { user: `${u.full_name} (${u.username})` }))}</div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("key")}${esc(t("confirm"))}</button></div>`);
  m.el.querySelector("#go").addEventListener("click", async () => {
    try {
      const r = await api(`/users/${u.id}/reset-password`, { method: "POST" });
      m.close();
      credentialsDialog([{ ...r.user, password: r.password }], ctx);
    } catch (err) { toast(errText(err), "err"); }
  });
}

// ------------------------------------------------------------------ bulk logins for stations

function bulkDialog(ctx) {
  const m = modal(`
    <h2>${esc(t("u_bulk"))}</h2>
    <div class="muted">${esc(t("u_bulk_sub"))}</div>
    <div class="grid g-2" style="gap:18px;margin-top:16px">
      <div class="field"><label>${esc(t("u_bulk_kinds"))}</label>${KINDS.map((k) => `<label class="toggle" style="padding:5px 0"><input type="checkbox" name="kind" value="${k}" ${k === "station" ? "checked" : ""}>${esc(t("k_" + k))}</label>`).join("")}</div>
      <div class="field"><label>${esc(t("u_bulk_roles"))}</label>${["station_head", "storekeeper"].map((r) => `<label class="toggle" style="padding:5px 0"><input type="checkbox" name="role" value="${r}" ${r === "station_head" ? "checked" : ""}>${esc(t("role_" + r))}</label>`).join("")}</div>
    </div>
    <div id="pv" style="margin-top:14px"></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button>
      <button class="btn" id="check">${icon("search")}${esc(t("u_bulk_check"))}</button>
      <button class="btn primary" id="go" disabled>${icon("check")}<span>${esc(t("u_bulk_create", { n: 0 }))}</span></button></div>`, { wide: true });
  const el = m.el;
  const body = () => ({ kinds: [...el.querySelectorAll("[name=kind]:checked")].map((i) => i.value),
    roles: [...el.querySelectorAll("[name=role]:checked")].map((i) => i.value) });
  el.addEventListener("change", () => { el.querySelector("#go").disabled = true; el.querySelector("#pv").innerHTML = ""; });
  el.querySelector("#check").addEventListener("click", async () => {
    try {
      const r = await api("/users/bulk", { method: "POST", body: { ...body(), dry_run: true } });
      el.querySelector("#pv").innerHTML = `
        <div class="check ${r.rows.length ? "info" : "ok"}"><span class="dot"></span><span>${esc(r.rows.length ? t("u_bulk_preview", { n: r.rows.length, skipped: r.skipped }) : t("u_bulk_nothing"))}</span></div>
        ${r.rows.length ? `<div class="table-wrap picker-list" style="margin-top:10px"><table class="t"><thead><tr><th>${esc(t("u_unit"))}</th><th>${esc(t("u_role"))}</th><th>${esc(t("u_username"))}</th></tr></thead>
          <tbody>${r.rows.map((x) => `<tr><td>${esc(x.unit.short_name)}</td><td>${esc(t("role_" + x.role))}</td><td class="code">${esc(x.username)}</td></tr>`).join("")}</tbody></table></div>
          <div class="muted" style="margin-top:8px">${esc(t("u_bulk_after"))}</div>` : ""}`;
      const go = el.querySelector("#go");
      go.disabled = !r.rows.length;
      go.querySelector("span").textContent = t("u_bulk_create", { n: r.rows.length });
    } catch (err) { toast(errText(err), "err"); }
  });
  el.querySelector("#go").addEventListener("click", async (e) => {
    const btn = e.currentTarget, label = btn.querySelector("span").textContent;
    btn.disabled = true;
    btn.querySelector("span").textContent = t("u_working");
    try {
      const r = await api("/users/bulk", { method: "POST", body: { ...body(), dry_run: false } });
      m.close();
      credentialsDialog(r.rows, ctx);
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; btn.querySelector("span").textContent = label; }
  });
}

// ------------------------------------------------------------------ Excel import

function importDialog(ctx) {
  let file = null;
  const m = modal(`
    <h2>${esc(t("u_import"))}</h2>
    <div class="muted">${esc(t("u_import_sub"))}</div>
    <label class="drop" style="margin-top:14px"><input type="file" id="file" accept=".xls,.xlsx" hidden><span class="drop-ico">${icon("upload")}</span><b id="fname">${esc(t("imp_choose"))}</b><span class="muted">.xls / .xlsx</span></label>
    <div id="pv" style="margin-top:14px"></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button>
      <button class="btn" id="check" disabled>${icon("search")}${esc(t("u_import_check"))}</button>
      <button class="btn primary" id="go" disabled>${icon("check")}<span>${esc(t("u_import_commit", { n: 0 }))}</span></button></div>`, { wide: true });
  const el = m.el;
  const send = (commit) => upload("/import/users", { file, commit: commit ? "true" : "false" });
  el.querySelector("#file").addEventListener("change", (e) => {
    file = e.target.files[0] || null;
    el.querySelector("#fname").textContent = file ? file.name : t("imp_choose");
    el.querySelector("#check").disabled = !file;
    el.querySelector("#go").disabled = true;
    el.querySelector("#pv").innerHTML = "";
  });
  el.querySelector("#check").addEventListener("click", async () => {
    try {
      const r = await send(false);
      const errors = r.problems.filter((p) => p.level === "error");
      el.querySelector("#pv").innerHTML = `
        <div class="checks">${errors.map((p) => `<div class="check error"><span class="dot"></span><span>${esc(problemText(p))}</span></div>`).join("")
          || `<div class="check ok"><span class="dot"></span><span>${esc(t("imp_ok"))}</span></div>`}</div>
        <div class="table-wrap picker-list" style="margin-top:10px"><table class="t"><thead><tr><th>${esc(t("u_row"))}</th><th>${esc(t("u_full_name"))}</th><th>${esc(t("u_role"))}</th><th>${esc(t("u_unit"))}</th><th>${esc(t("u_username"))}</th><th></th></tr></thead>
        <tbody>${r.preview.map((x) => `<tr><td>${x.row}</td><td>${esc(x.full_name)}</td><td>${x.role ? esc(t("role_" + x.role)) : "—"}</td><td>${esc(x.unit || "—")}</td><td class="code">${esc(x.username || "—")}</td>
          <td><span class="badge ${x.state === "new" ? "st-approved" : x.state === "error" ? "st-rejected" : "st-draft"}">${esc(t("st_" + x.state + "_user"))}</span></td></tr>`).join("")}</tbody></table></div>`;
      const go = el.querySelector("#go");
      go.disabled = errors.length > 0;
      go.querySelector("span").textContent = t("u_import_commit", { n: r.summary.new || 0 });
    } catch (err) { toast(errText(err), "err"); }
  });
  el.querySelector("#go").addEventListener("click", async (e) => {
    const btn = e.currentTarget, label = btn.querySelector("span").textContent;
    btn.disabled = true;
    btn.querySelector("span").textContent = t("u_working");
    try {
      const r = await send(true);
      m.close();
      credentialsDialog(r.preview.filter((x) => x.password).map((x) => ({ ...x, unit: x.unit ? { short_name: x.unit } : null })), ctx);
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; btn.querySelector("span").textContent = label; }
  });
}

function problemText(p) {
  const params = { ...(p.params || {}) };
  if (params.error) {
    const k = params.error;
    params.error = t(k) !== k ? t(k) : t("e_" + k) !== "e_" + k ? t("e_" + k) : k;
  }
  return t("imp_p_" + p.code, params);
}

// ------------------------------------------------------------------ credentials (shown once)

function credentialsDialog(rows, ctx) {
  const m = modal(`
    <h2>${esc(t("u_creds_title"))} · ${rows.length}</h2>
    <div class="check warn" style="margin-top:10px"><span class="dot"></span><span>${esc(t("u_creds_once"))}</span></div>
    <div class="table-wrap picker-list" style="margin-top:12px"><table class="t">
      <thead><tr><th>${esc(t("u_unit"))}</th><th>${esc(t("u_full_name"))}</th><th>${esc(t("u_role"))}</th><th>${esc(t("u_username"))}</th><th>${esc(t("password"))}</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(r.unit?.short_name || "—")}</td><td>${esc(r.full_name)}</td><td>${esc(t("role_" + r.role))}</td><td class="code">${esc(r.username)}</td><td class="code"><b>${esc(r.password)}</b></td></tr>`).join("")}</tbody>
    </table></div>
    <div class="foot">
      ${rows.length === 1 ? `<button class="btn" id="copy">${icon("copy")}${esc(t("u_copy"))}</button>` : ""}
      <button class="btn" id="csv">${icon("download")}${esc(t("u_download_csv"))}</button>
      <button class="btn" id="print">${icon("printer")}${esc(t("u_print_slips"))}</button>
      <button class="btn primary" data-close>${esc(t("close"))}</button></div>`, { wide: true, sticky: true });
  const back = m.el.parentElement;
  new MutationObserver((_, obs) => { if (!back.isConnected) { obs.disconnect(); ctx.rerender(); } }).observe(document.getElementById("modal-root"), { childList: true });
  m.el.querySelector("#copy")?.addEventListener("click", async () => {
    if (await copyText(`${t("u_username")}: ${rows[0].username}\n${t("password")}: ${rows[0].password}`)) toast(t("u_copied"), "ok"); else toast(t("u_copy_failed"), "err");
  });
  m.el.querySelector("#csv").addEventListener("click", () => credentialsCsv(rows));
  m.el.querySelector("#print").addEventListener("click", () => printSlips(rows));
}

function credentialsCsv(rows) {
  const q = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const lines = [[t("u_unit"), t("u_full_name"), t("u_role"), t("u_username"), t("password")].map(q).join(";"),
    ...rows.map((r) => [r.unit?.short_name, r.full_name, t("role_" + r.role), r.username, r.password].map(q).join(";"))];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" }));
  a.download = `QRSYS_loginlar_${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

async function printSlips(rows) {
  let url = location.origin;
  try { url = (await assetMeta()).public_url || url; } catch { /* default */ }
  const slip = (r) => `<div class="slip">
    <div class="top"><b>QRSYS</b><span>${esc(session.org?.short_name || "")}</span></div>
    <div class="ttl">${esc(t("u_slip_title"))}</div>
    <div class="who">${esc(r.full_name)}</div>
    <div class="meta">${esc(t("role_" + r.role))}${r.unit?.short_name ? " · " + esc(r.unit.short_name) : ""}</div>
    <table><tr><td>${esc(t("u_slip_url"))}</td><td>${esc(url)}</td></tr>
      <tr><td>${esc(t("u_username"))}</td><td class="mono">${esc(r.username)}</td></tr>
      <tr><td>${esc(t("password"))}</td><td class="mono big">${esc(r.password)}</td></tr></table>
    <div class="note">${esc(t("u_slip_note"))}</div></div>`;
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>QRSYS</title><style>
    @page { size: A4; margin: 10mm; }
    body { margin: 0; font-family: Arial, sans-serif; color: #000; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0; }
    .slip { border: .3mm dashed #777; padding: 4mm 5mm; height: 54mm; box-sizing: border-box; break-inside: avoid; display: flex; flex-direction: column; }
    .top { display: flex; justify-content: space-between; font-size: 8pt; color: #333; } .top b { letter-spacing: .5pt; }
    .ttl { font-size: 8pt; text-transform: uppercase; letter-spacing: .4pt; margin-top: 1.5mm; color: #555; }
    .who { font-size: 11pt; font-weight: 700; margin-top: 1mm; } .meta { font-size: 8.5pt; color: #333; }
    table { border-collapse: collapse; margin-top: 2mm; font-size: 9pt; width: 100%; }
    td { padding: .6mm 0; vertical-align: baseline; } td:first-child { color: #555; width: 20mm; }
    .mono { font-family: Consolas, "Courier New", monospace; font-weight: 700; } .big { font-size: 13pt; letter-spacing: .5pt; }
    .note { margin-top: auto; font-size: 7.5pt; color: #333; border-top: .2mm solid #bbb; padding-top: 1mm; }
  </style></head><body><div class="grid">${rows.map(slip).join("")}</div></body></html>`;
  const frame = document.createElement("iframe");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
  frame.onload = () => { setTimeout(() => { frame.contentWindow.focus(); frame.contentWindow.print(); setTimeout(() => frame.remove(), 1500); }, 50); };
  frame.srcdoc = html;
  document.body.appendChild(frame);
}
