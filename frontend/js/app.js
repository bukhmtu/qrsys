import { BOOT_KEY, api, session } from "./api.js";
import { LANGS, getLang, setLang, t } from "./i18n.js";
import { errText, esc, icon, initials, modal, toast } from "./ui.js";
import { dropdownOpen } from "./select.js";   // also turns every select.input into the styled dropdown
import * as dashboard from "./views/dashboard.js";
import * as documents from "./views/documents.js";
import * as docview from "./views/document.js";
import * as units from "./views/units.js";
import * as stock from "./views/stock.js";
import * as nomenclature from "./views/nomenclature.js";
import * as audit from "./views/audit.js";
import * as importView from "./views/import.js";
import * as inventory from "./views/inventory.js";
import * as assetView from "./views/asset.js";
import * as usersView from "./views/users.js";
import * as reportsView from "./views/reports.js";
import * as systemView from "./views/system.js";
import * as orgsView from "./views/orgs.js";

const BUILD_ID = (import.meta.url.match(/\/assets\/v\/([^/]+)\//) || [])[1] || "dev";   // the deployed version
const app = document.getElementById("app");

// ---------- theme (light by default; dark only when the user picks it)
document.documentElement.dataset.theme = localStorage.getItem("qrsys.theme") || "light";

const ROUTES = [
  [/^\/$/, dashboard, () => ({})],
  [/^\/docs\/(\w+)$/, documents, (m) => ({ type: m[1] })],
  [/^\/doc\/(\d+)$/, docview, (m) => ({ id: +m[1] })],
  [/^\/units$/, units, () => ({})],
  [/^\/units\/(\d+)$/, units, (m) => ({ id: +m[1] })],
  [/^\/stock$/, stock, () => ({})],
  [/^\/nomenclature$/, nomenclature, () => ({})],
  [/^\/audit$/, audit, () => ({})],
  [/^\/import$/, importView, () => ({})],
  [/^\/inventory$/, inventory, () => ({ page: "home" })],
  [/^\/inventory\/s\/(\d+)$/, inventory, (m) => ({ page: "session", id: +m[1] })],
  [/^\/inventory\/new$/, assetView, () => ({ page: "new" })],
  [/^\/a\/([A-Za-z0-9-]{3,40})$/, assetView, (m) => ({ page: "card", inv: m[1].toUpperCase() })],
  [/^\/scan$/, assetView, () => ({ page: "scan" })],
  [/^\/users$/, usersView, () => ({})],
  [/^\/reports$/, reportsView, () => ({})],
  [/^\/system$/, systemView, () => ({})],
  [/^\/orgs$/, orgsView, () => ({})],
];

function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  return { path, query: Object.fromEntries(new URLSearchParams(qs || "")) };
}

// ---------- login
// the sign-in screens: a dark green panel about the system on the left, the form on the right (panel hidden on phones)
const railArt = () => `<svg class="auth-art" viewBox="0 0 760 900" preserveAspectRatio="xMaxYMid slice" fill="none" aria-hidden="true">
  <path d="M-40 760C140 700 220 560 360 520S600 420 820 160" stroke="#7fdcc2" stroke-opacity=".35" stroke-width="18"/>
  <path d="M-40 760C140 700 220 560 360 520S600 420 820 160" stroke="#0f3b38" stroke-width="10" stroke-dasharray="2 22"/>
  <path d="M-40 860C200 820 300 700 470 690S700 640 820 520" stroke="#7fdcc2" stroke-opacity=".18" stroke-width="10"/>
  <circle cx="360" cy="520" r="11" fill="#7fdcc2"/><circle class="auth-pulse" cx="360" cy="520" r="24" stroke="#7fdcc2" stroke-opacity=".4" stroke-width="2"/>
  <circle cx="590" cy="380" r="8" fill="#fff" fill-opacity=".85"/><circle cx="170" cy="690" r="8" fill="#fff" fill-opacity=".85"/><circle cx="470" cy="690" r="6" fill="#fff" fill-opacity=".5"/>
</svg>`;
const brandBlock = () => `<div class="brand"><div class="brand-mark">${qrMark()}</div><div><b>QRSYS</b><small>${esc(t("app_sub"))}</small></div></div>`;
function authShell(inner) {
  const feats = [["doc", "lg_f1"], ["pen", "lg_f2"], ["qr", "lg_f3"]];
  return `
  <div class="auth">
    <section class="auth-hero">
      ${railArt()}
      ${brandBlock()}
      <div class="auth-pitch">
        <div class="auth-kicker">${esc(t("lg_kicker"))}</div>
        <h2>${esc(t("lg_head"))}</h2>
        <p>${esc(t("lg_text"))}</p>
        <ul class="auth-feats">${feats.map(([ic, k]) => `<li><span>${icon(ic)}</span><div><b>${esc(t(k))}</b><small>${esc(t(k + "_s"))}</small></div></li>`).join("")}</ul>
      </div>
      <div class="auth-note">QRSYS · ${esc(t("login_sub"))}</div>
    </section>
    <section class="auth-main">
      <div class="auth-top">${brandBlock()}<div class="auth-tools">${langSeg()}${themeBtn()}</div></div>
      <div class="auth-box">${inner}</div>
      <div class="auth-foot">${esc(t("lg_forgot"))}</div>
    </section>
  </div>`;
}

const arrowRight = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;

function renderLogin(errorMsg = "") {
  const keep = { u: app.querySelector("#u")?.value || "" };
  app.innerHTML = authShell(`
      <h1>${esc(t("welcome"))}</h1>
      <p class="auth-sub">${esc(t("lg_hint"))}</p>
      <form id="login-form" autocomplete="on">
        <div class="field"><label for="u">${esc(t("username"))}</label>
          <div class="ifield">${icon("users")}<input class="input" id="u" name="username" autocomplete="username" value="${esc(keep.u)}" required></div></div>
        <div class="field"><label for="p">${esc(t("password"))}</label>
          <div class="ifield">${icon("lock")}<input class="input" id="p" name="password" type="password" autocomplete="current-password" required>
          <button type="button" class="ifield-eye" data-eye aria-label="${esc(t("lg_show_pw"))}" aria-pressed="false">${icon("eye")}</button></div></div>
        ${errorMsg ? `<div class="check error"><span class="dot"></span><span>${esc(errorMsg)}</span></div>` : ""}
        <button class="btn primary auth-go" type="submit">${esc(t("login"))}${arrowRight}</button>
      </form>`);
  wireCommon(app, () => renderLogin());
  const pw = app.querySelector("#p");
  app.querySelector("[data-eye]").addEventListener("click", (e) => {
    const show = pw.type === "password";
    pw.type = show ? "text" : "password";
    e.currentTarget.innerHTML = icon(show ? "eyeoff" : "eye");
    e.currentTarget.setAttribute("aria-pressed", String(show));
    pw.focus();
  });
  (keep.u ? pw : app.querySelector("#u")).focus();
  app.querySelector("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      const r = await api("/auth/login", { method: "POST", body: { username: f.get("username"), password: f.get("password") } });
      session.token = r.token;
      session.user = null;
      const next = sessionStorage.getItem("qrsys.next");
      sessionStorage.removeItem("qrsys.next");
      location.hash = next && next.startsWith("#/") && next !== "#/login" ? next : "#/";
      route();
    } catch (err) {
      renderLogin(err.status === 401 ? t("invalid_credentials") : err.code === "account_locked" ? t("e_account_locked", err.params) : errText(err));
    }
  });
}

const qrMark = () => `<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M3 3h7v7H3zM5 5v3h3V5zM14 3h7v7h-7zm2 2v3h3V5zM3 14h7v7H3zm2 2v3h3v-3zM14 14h3v3h-3zM18 18h3v3h-3zM18 14h3v2h-3zM14 18h2v3h-2z"/></svg>`;
const langSeg = () => `<div class="seg" role="group" aria-label="${esc(t("lang"))}">${LANGS.map(([k, l]) => `<button data-lang="${k}" class="${getLang() === k ? "on" : ""}">${l}</button>`).join("")}</div>`;
const themeBtn = () => `<button class="iconbtn" data-theme-toggle title="${esc(t("theme"))}">${icon(document.documentElement.dataset.theme === "dark" ? "sun" : "moon")}</button>`;

function wireCommon(root, rerender) {
  root.querySelectorAll("[data-lang]").forEach((b) => b.addEventListener("click", () => { setLang(b.dataset.lang); rerender(); }));
  root.querySelectorAll("[data-theme-toggle]").forEach((b) => b.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("qrsys.theme", next);
    b.innerHTML = icon(next === "dark" ? "sun" : "moon");
  }));
}

// ---------- shell
let queueCount = 0;

function navItem(href, ico, label, active, count) {
  return `<a href="#${href}" class="${active ? "active" : ""}">${icon(ico)}<span>${esc(label)}</span>${count ? `<span class="count">${count}</span>` : ""}</a>`;
}

function renderShell(path) {
  const u = session.user;
  const is = (p) => path === p || (p !== "/" && path.startsWith(p));
  const canAudit = ["admin", "chief_accountant", "director"].includes(u.role);
  const r = u.role;
  const office = ["chief_accountant", "accountant", "director"].includes(r);
  const seesStock = office || r === "storekeeper";
  const station = r === "station_head";
  app.innerHTML = `
  <div class="shell">
    <aside class="sidebar glass" id="sidebar">
      <div class="brand"><div class="brand-mark">${qrMark()}</div><div><b>${esc(session.org?.short_name || "QRSYS")}</b><small>${esc(t("app_sub"))}</small></div></div>
      <nav class="nav">
        ${r === "superadmin" ? `
        <div class="nav-label">${esc(t("nav_admin"))}</div>
        ${navItem("/orgs", "building", t("orgs"), is("/orgs"))}` : r === "admin" ? `
        <div class="nav-label">${esc(t("nav_admin"))}</div>
        ${navItem("/system", "chart", t("system"), is("/system"))}
        ${navItem("/users", "users", t("users"), is("/users"))}
        ${navItem("/units", "train", t("units"), is("/units"))}
        ${importView.canImport(r) ? navItem("/import", "download", t("import_1c"), is("/import")) : ""}
        ${navItem("/audit", "shield", t("audit"), is("/audit"))}` : `
        <div class="nav-label">${esc(t("nav_main"))}</div>
        ${navItem("/", "home", t("dashboard"), path === "/", queueCount)}
        <div class="nav-label">${esc(t("nav_docs"))}</div>
        ${navItem("/docs/requisition", "doc", t("requisitions"), is("/docs/requisition"))}
        ${!station ? navItem("/docs/receipt", "inbox", t("receipts"), is("/docs/receipt")) : ""}
        ${!station ? navItem("/docs/transfer", "arrowout", t("transfers"), is("/docs/transfer")) : ""}
        ${station || office ? navItem("/docs/writeoff", "trash", t("writeoffs"), is("/docs/writeoff")) : ""}
        ${office ? navItem("/docs/invoice", "receipt", t("invoices"), is("/docs/invoice")) : ""}
        ${seesStock ? navItem("/stock", "box", t("stock"), is("/stock")) : ""}
        ${station && u.unit ? navItem(`/units/${u.unit.id}`, "box", t("my_materials"), is(`/units/${u.unit.id}`)) : ""}
        ${navItem("/inventory", "qr", t("inventory"), is("/inventory") || is("/a/") || is("/scan"))}
        ${reportsView.canSeeReports(r) ? navItem("/reports", "chart", t("reports"), is("/reports")) : ""}
        ${!station ? `<div class="nav-label">${esc(t("nav_ref"))}</div>
        ${navItem("/units", "train", t("units"), is("/units"))}
        ${navItem("/nomenclature", "list", t("nomenclature"), is("/nomenclature"))}
        ${importView.canImport(r) ? navItem("/import", "download", t("import_1c"), is("/import")) : ""}
        ${canAudit ? navItem("/audit", "shield", t("audit"), is("/audit")) : ""}` : ""}`}
      </nav>
      <div class="sidebar-foot">
        <div class="userchip glass strong">
          <div class="avatar">${esc(initials(u.full_name))}</div>
          <div class="who"><b>${esc(u.full_name)}</b><small>${esc(t("role_" + u.role))}${u.unit ? " · " + esc(u.unit.short_name) : ""}</small></div>
          <button class="iconbtn" id="chpw" title="${esc(t("pw_title"))}" style="margin-left:auto;width:34px;height:34px">${icon("key")}</button>
          <button class="iconbtn" id="logout" title="${esc(t("logout"))}" style="width:34px;height:34px">${icon("logout")}</button>
        </div>
      </div>
    </aside>
    <div class="scrim" id="scrim"></div>
    <main class="main">
      <header class="topbar glass">
        <button class="iconbtn menu-btn" id="menu">${icon("menu")}</button>
        <div class="crumbs" id="crumbs"></div>
        <div class="spacer"></div>
        <label class="search">${icon("search")}<input id="gsearch" placeholder="${esc(t("search"))}" autocomplete="off"></label>
        ${langSeg()}
        ${themeBtn()}
      </header>
      <section id="view"></section>
    </main>
  </div>`;
  wireCommon(app, () => route());
  app.querySelector("#logout").addEventListener("click", () => { session.token = null; session.user = null; location.hash = "#/login"; });
  app.querySelector("#chpw").addEventListener("click", () => {
    const m = modal(`<h2>${esc(t("pw_title"))}</h2>${passwordForm(false)}`);
    wirePasswordForm(m.el, false, () => { m.close(); toast(t("pw_changed"), "ok"); });
  });
  // phone: the menu slides over the page; a tap outside it (on the dimmed page) or Esc closes it
  const side = app.querySelector("#sidebar");
  app.querySelector("#menu").addEventListener("click", () => side.classList.toggle("open"));
  app.querySelector("#scrim").addEventListener("click", () => side.classList.remove("open"));
  app.querySelectorAll(".nav a").forEach((a) => a.addEventListener("click", () => app.querySelector("#sidebar").classList.remove("open")));
  app.querySelector("#gsearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) location.hash = `#/docs/all?q=${encodeURIComponent(e.target.value.trim())}`;
  });
}

// ---------- password change (forced after a temporary password, or self-service from the user chip)
function passwordForm(forced) {
  return `<form class="pwform" autocomplete="off" style="display:grid;gap:14px;margin-top:14px">
    <input type="text" name="username" value="${esc(session.user?.username || "")}" autocomplete="username" hidden>
    <div class="field"><label>${esc(t(forced ? "pw_old_temp" : "pw_old"))}</label><input class="input" name="old" type="password" autocomplete="current-password" required></div>
    <div class="field"><label>${esc(t("pw_new"))}</label><input class="input" name="new" type="password" autocomplete="new-password" minlength="8" required></div>
    <div class="field"><label>${esc(t("pw_repeat"))}</label><input class="input" name="rep" type="password" autocomplete="new-password" required></div>
    <div class="muted">${esc(t("pw_rules"))}</div>
    <div class="err"></div>
    <div class="${forced ? "" : "foot"}" style="${forced ? "display:grid;gap:10px" : ""}">
      ${forced ? "" : `<button class="btn" type="button" data-close>${esc(t("cancel"))}</button>`}
      <button class="btn primary" type="submit">${icon("key")}${esc(t("pw_change_btn"))}</button>
      ${forced ? `<button class="btn ghost" type="button" data-out>${icon("logout")}${esc(t("logout"))}</button>` : ""}
    </div></form>`;
}

function wirePasswordForm(root, forced, done) {
  const form = root.querySelector(".pwform");
  const showErr = (msg) => { form.querySelector(".err").innerHTML = `<div class="check error"><span class="dot"></span><span>${esc(msg)}</span></div>`; };
  form.querySelector("[data-out]")?.addEventListener("click", () => { session.token = null; session.user = null; location.hash = "#/login"; route(); });
  form.querySelector("[data-close]")?.addEventListener("click", () => root.closest(".modal-back")?.remove());
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    if (f.get("new") !== f.get("rep")) return showErr(t("pw_mismatch"));
    const btn = form.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const r = await api("/auth/change-password", { method: "POST", body: { old_password: f.get("old"), new_password: f.get("new") } });
      session.token = r.token;
      session.user = r.user;
      done();
    } catch (err) { showErr(errText(err)); btn.disabled = false; }
  });
}

function renderForcedChange() {
  const u = session.user;
  app.innerHTML = authShell(`
      <h1>${esc(t("pw_title"))}</h1>
      <p class="auth-sub">${esc(t("pw_forced"))}</p>
      <div class="check info" style="margin-top:14px"><span class="dot"></span><span><b>${esc(u.full_name)}</b> · <span class="code">${esc(u.username)}</span></span></div>
      ${passwordForm(true)}`);
  wireCommon(app, () => renderForcedChange());
  wirePasswordForm(app, true, () => { session.user = null; toast(t("pw_changed"), "ok"); route(); });
}

export function setCrumbs(parts) {
  const el = document.getElementById("crumbs");
  if (el) el.innerHTML = parts.map((p, i) => (i === parts.length - 1 ? `<b>${esc(p)}</b>` : `<span>${esc(p)}</span><span>›</span>`)).join("");
}

export async function refreshQueue() {
  if (["admin", "superadmin"].includes(session.user?.role)) return;
  try {
    const q = await api("/documents?mine=true");
    queueCount = q.length;
    const a = document.querySelector('.nav a[href="#/"]');
    if (a) {
      a.querySelector(".count")?.remove();
      if (queueCount) a.insertAdjacentHTML("beforeend", `<span class="count">${queueCount}</span>`);
    }
  } catch { /* ignore */ }
}

// ---------- leaving a page with unsaved changes: the page sets a guard {dirty(), ask()} (ask resolves true = may leave)
let leaveGuard = null;
let lastHash = location.hash;
export function setLeaveGuard(g) { leaveGuard = g; }
window.addEventListener("beforeunload", (e) => { if (leaveGuard?.dirty()) { e.preventDefault(); e.returnValue = ""; } });
async function onHashChange() {
  if (leaveGuard?.dirty()) {
    const target = location.hash;
    history.replaceState(null, "", lastHash || "#/");         // stay here while asking
    const ok = await leaveGuard.ask();
    if (!ok) return;
    leaveGuard = null;
    location.hash = target;                                    // fires hashchange again, now without a guard
    return;
  }
  lastHash = location.hash;
  route();
}

let navToken = 0;
let rendering = false;
async function route({ silent = false } = {}) {
  const { path, query } = parseHash();
  if (path === "/login" || !session.token) {
    if (path !== "/login" && path !== "/") sessionStorage.setItem("qrsys.next", location.hash);
    renderLogin();
    return;
  }
  if (!session.user) {
    // who I am and the reference data, fetched together. The last answer for this sign-in is kept in the browser:
    // with it the page draws at once and the fresh answer replaces it in the background (one round trip saved).
    const fresh = Promise.all([api("/auth/me"), api("/meta")]);
    let boot = null;
    try { boot = JSON.parse(localStorage.getItem(BOOT_KEY) || "null"); } catch { /* ignore */ }
    const apply = ([me, meta]) => {
      session.user = me.user;
      session.org = me.org;
      session.meta = meta;
      try { localStorage.setItem(BOOT_KEY, JSON.stringify({ token: session.token, build: BUILD_ID, data: [me, meta] })); } catch { /* full */ }
    };
    if (boot?.token === session.token && boot.build === BUILD_ID && boot.data?.[0]?.user && !boot.data[0].user.must_change_password) {
      session.user = boot.data[0].user;
      session.org = boot.data[0].org;
      session.meta = boot.data[1];
      fresh.then((d) => {
        const changed = JSON.stringify(d[0]) !== JSON.stringify(boot.data[0]);
        apply(d);
        if (changed) { session.user = null; route(); }        // role, unit or name changed: rebuild with the new data
      }).catch(() => { /* 401 signs out inside api() */ });
    } else {
      try { apply(await fresh); } catch { renderLogin(); return; }
      if (session.user.must_change_password) { renderForcedChange(); return; }
    }
    queueCount = 0;
    if (!["admin", "superadmin"].includes(session.user.role)) setTimeout(refreshQueue, 0);   // fills the badge
  }
  if (session.user.role === "admin" && path === "/") { location.hash = "#/system"; return; }   // the admin's home
  if (session.user.role === "superadmin" && path !== "/orgs") { location.hash = "#/orgs"; return; }   // nodes only
  const match = ROUTES.map(([re, mod, args]) => [path.match(re), mod, args]).find(([m]) => m);
  if (!match) { location.hash = "#/"; return; }
  const [m, mod, args] = match;
  const my = ++navToken;
  leaveGuard = null;
  const ctx = { isCurrent: () => my === navToken, rerender: () => route() };
  if (silent) {
    // refresh in place: same page, no shell rebuild and no spinner; the page keeps its height while it redraws
    // so the scroll position stays
    const view = document.getElementById("view");
    if (!view) return;
    const y = window.scrollY;
    view.style.minHeight = `${view.offsetHeight}px`;
    rendering = true;
    try {
      await mod.render(view, { ...args(m), query }, ctx);
    } catch (err) { console.error(err); }
    finally {
      rendering = false;
      view.style.minHeight = "";
      window.scrollTo(0, y);
    }
    return;
  }
  renderShell(path);
  const view = document.getElementById("view");
  view.innerHTML = `<div class="spin"></div>`;
  rendering = true;
  try {
    await mod.render(view, { ...args(m), query }, ctx);
  } catch (err) {
    if (my === navToken) view.innerHTML = `<div class="card glass empty">${esc(errText(err))}</div>`;
    console.error(err);
  } finally { if (my === navToken) rendering = false; }
}

// ---------- live updates: the server counts changes per organization; when the count moves, the open page is
// redrawn in place, unless the user is busy with it (a dialog open, typing, a filter set, unsaved changes)
const NO_LIVE = [/^\/scan/, /^\/inventory\/s\//, /^\/import/, /^\/login/, /^\/inventory\/new/];
let seenVersion = null;
function busy() {
  if (rendering || dropdownOpen() || document.getElementById("modal-root")?.children.length) return true;
  if (leaveGuard?.dirty()) return true;
  const view = document.getElementById("view");
  if (!view) return true;
  const a = document.activeElement;
  if (a && view.contains(a) && a.matches("input, textarea, select, [contenteditable]")) return true;
  // a search text or a filter the user set lives only in the page: keep it
  for (const el of view.querySelectorAll("input, textarea")) if (el.type !== "checkbox" && el.value !== el.defaultValue) return true;
  for (const el of view.querySelectorAll("input[type=checkbox]")) if (el.checked !== el.defaultChecked) return true;
  for (const s of view.querySelectorAll("select")) if ([...s.options].some((o) => o.selected !== o.defaultSelected)) return true;
  return false;
}
async function poll() {
  if (document.hidden || !session.token || !session.user || session.user.must_change_password) return;
  let v;
  try { v = (await api("/changes")).v; } catch { return; }
  if (seenVersion === null || v === seenVersion) { seenVersion = v; return; }
  if (NO_LIVE.some((re) => re.test(parseHash().path))) { seenVersion = v; refreshQueue(); return; }
  if (busy()) return;                                          // try again on the next tick
  seenVersion = v;
  refreshQueue();
  await route({ silent: true });
}
setInterval(poll, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });

window.addEventListener("hashchange", onHashChange);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !document.getElementById("modal-root")?.children.length) document.getElementById("sidebar")?.classList.remove("open");
});
route();
