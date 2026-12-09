// Railway nodes on this server (platform administrator only): create a node with its first administrator,
// edit its details, disable / enable it, restore its administrators' access. No node data is shown here.
import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { copyText, dateTime, errText, esc, icon, modal, toast } from "../ui.js";

export async function render(view, _p, ctx) {
  const orgs = await api("/orgs");
  if (!ctx.isCurrent()) return;
  setCrumbs([t("orgs")]);
  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("orgs"))}</h1><div class="sub">${esc(t("orgs_sub"))}</div></div>
      <div class="actions"><button class="btn primary" id="new">${icon("plus")}${esc(t("org_new"))}</button></div>
    </div>
    <div class="card glass"><div class="table-wrap">${orgs.length ? `<table class="t">
      <thead><tr><th>${esc(t("org_name"))}</th><th>${esc(t("org_login_prefix"))}</th><th class="num">${esc(t("units"))}</th>
        <th class="num">${esc(t("users"))}</th><th class="num">${esc(t("documents"))}</th><th>${esc(t("org_admins"))}</th>
        <th>${esc(t("org_last_login"))}</th><th>${esc(t("status"))}</th><th></th></tr></thead>
      <tbody>${orgs.map((o) => `<tr>
        <td><b>${esc(o.short_name)}</b><div class="muted">${esc(o.name)}</div></td>
        <td class="code">${esc(o.login_prefix || "—")}${o.asset_prefix ? ` · ${esc(o.asset_prefix)}` : ""}</td>
        <td class="num">${o.units}</td><td class="num">${o.users}</td><td class="num">${o.documents}</td>
        <td>${o.admins.map((a) => `<div><span class="code">${esc(a.username)}</span>
          <button class="btn sm ghost" data-reset="${o.id}:${a.id}" title="${esc(t("org_reset_admin"))}">${icon("key")}</button></div>`).join("") || "—"}</td>
        <td>${esc(o.last_login_at ? dateTime(o.last_login_at) : "—")}</td>
        <td><span class="badge ${o.is_active ? "st-completed" : "st-rejected"}">${esc(t(o.is_active ? "org_active" : "org_disabled"))}</span></td>
        <td style="white-space:nowrap"><button class="btn sm" data-edit="${o.id}">${icon("pen")}${esc(t("edit"))}</button>
          <button class="btn sm" data-admin="${o.id}">${icon("plus")}${esc(t("org_add_admin"))}</button></td>
      </tr>`).join("")}</tbody></table>` : `<div class="empty">${esc(t("nothing_here"))}</div>`}</div></div>
  </div>`;
  const byId = Object.fromEntries(orgs.map((o) => [o.id, o]));
  view.querySelector("#new").addEventListener("click", () => orgDialog(null, ctx));
  view.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", () => orgDialog(byId[b.dataset.edit], ctx)));
  view.querySelectorAll("[data-admin]").forEach((b) => b.addEventListener("click", async () => {
    try { const r = await api(`/orgs/${b.dataset.admin}/admins`, { method: "POST" }); credentials(r.admin, ctx); }
    catch (e) { toast(errText(e), "err"); }
  }));
  view.querySelectorAll("[data-reset]").forEach((b) => b.addEventListener("click", async () => {
    const [oid, uid] = b.dataset.reset.split(":");
    if (!confirm(t("org_reset_confirm"))) return;
    try { credentials(await api(`/orgs/${oid}/admins/${uid}/reset`, { method: "POST" }), ctx); }
    catch (e) { toast(errText(e), "err"); }
  }));
}

function orgDialog(o, ctx) {
  const v = (k) => esc(o?.[k] ?? "");
  const m = modal(`
    <h2>${esc(o ? `${t("edit")} · ${o.short_name}` : t("org_new"))}</h2>
    <div class="grid g-2" style="gap:14px;margin-top:14px">
      <div class="field" style="grid-column:1/-1"><label>${esc(t("org_full_name"))}</label><input class="input" id="name" value="${v("name")}"></div>
      <div class="field"><label>${esc(t("org_short_name"))}</label><input class="input" id="short" value="${v("short_name")}"></div>
      <div class="field"><label>${esc(t("org_code_1c"))}</label><input class="input" id="code" value="${v("code_1c")}" placeholder="SAMARQAND MTYU"></div>
      <div class="field"><label>${esc(t("inn"))}</label><input class="input" id="inn" value="${v("inn")}" inputmode="numeric"></div>
      <div class="field"><label>${esc(t("org_address"))}</label><input class="input" id="addr" value="${v("address")}"></div>
      <div class="field"><label>${esc(t("org_login_prefix"))}</label><input class="input" id="lp" value="${v("login_prefix")}" placeholder="smq">
        <div class="muted">${esc(t("org_login_prefix_hint"))}</div></div>
      <div class="field"><label>${esc(t("org_asset_prefix"))}</label><input class="input" id="ap" value="${v("asset_prefix")}" placeholder="SM">
        <div class="muted">${esc(t("org_asset_prefix_hint"))}</div></div>
      ${o ? `<label class="toggle" style="align-self:end"><input type="checkbox" id="active" ${o.is_active ? "checked" : ""}>${esc(t("org_active"))}</label>` : ""}
    </div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`, { wide: true });
  const val = (id) => m.el.querySelector(id).value.trim();
  m.el.querySelector("#go").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const body = { name: val("#name"), short_name: val("#short"), code_1c: val("#code") || null, inn: val("#inn") || null,
      address: val("#addr") || null, login_prefix: val("#lp").toLowerCase(), asset_prefix: val("#ap").toUpperCase() || null };
    const bad = [["#name", body.name.length < 3], ["#short", body.short_name.length < 2],
      ["#lp", !/^[a-z][a-z0-9]{1,15}$/.test(body.login_prefix)], ["#inn", body.inn && !/^\d{9}$/.test(body.inn)],
      ["#ap", body.asset_prefix && !/^[A-Z][A-Z0-9]{0,7}$/.test(body.asset_prefix)]];
    bad.forEach(([id, b]) => m.el.querySelector(id).classList.toggle("invalid", !!b));
    if (bad.some(([, b]) => b)) { toast(t("org_need"), "err"); return; }
    if (o) {
      if (o.is_active && !m.el.querySelector("#active").checked && !confirm(t("org_disable_confirm"))) return;
      body.is_active = m.el.querySelector("#active").checked;
    }
    btn.disabled = true;
    try {
      if (o) { await api(`/orgs/${o.id}`, { method: "PATCH", body }); m.close(); toast(t("saved"), "ok"); ctx.rerender(); }
      else { const r = await api("/orgs", { method: "POST", body }); m.close(); credentials(r.admin, ctx); }
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; }
  });
}

// The node administrator's login and password, shown once to hand over.
function credentials(admin, ctx) {
  const text = `${location.origin}\n${t("username")}: ${admin.username}\n${t("password")}: ${admin.password}`;
  const m = modal(`
    <h2>${esc(t("org_admin_credentials"))}</h2>
    <dl class="kv" style="margin-top:12px"><dt>${esc(t("org_site"))}</dt><dd class="code">${esc(location.origin)}</dd>
      <dt>${esc(t("username"))}</dt><dd class="code"><b>${esc(admin.username)}</b></dd>
      <dt>${esc(t("password"))}</dt><dd class="code"><b>${esc(admin.password)}</b></dd></dl>
    <div class="muted" style="margin-top:10px">${esc(t("org_admin_next"))}</div>
    <div class="foot"><button class="btn" id="cp">${icon("copy")}${esc(t("u_copy"))}</button><button class="btn primary" data-close>${esc(t("close"))}</button></div>`);
  m.el.querySelector("#cp").addEventListener("click", async () => {
    const ok = await copyText(text);
    toast(t(ok ? "u_copied" : "u_copy_failed"), ok ? "ok" : "err");
  });
  m.el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => ctx.rerender()));
}

export const isSuperadmin = () => session.user?.role === "superadmin";
