// QR inventory: asset register, stock-take list, and the tablet screen of one stock-take.
import { api, download, session, upload } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { assetMeta, canMoveAssets, canWriteAssets, printAndRecord } from "../labels.js";
import { openScanner, photoButtons, wirePhoto } from "../scanner.js";
import { shrink } from "./asset.js";
import { countBlock } from "./writeoff.js";
import { CAT_ICON, date, dateTime, debounce, errText, esc, icon, modal, toast } from "../ui.js";

const RESULTS_ORDER = ["found", "labeled", "moved", "new", "pending", "missing"];
const PAGE = 150;

export const resBadge = (r) => `<span class="badge rs-${esc(r)}">${esc(t("res_" + r))}</span>`;
export const statusBadge = (s) => `<span class="badge as-${esc(s)}">${esc(t("as_" + s))}</span>`;
export const devCell = (a) => `<div class="dev"><span class="cell-ico">${icon(CAT_ICON[a.category] || "box")}</span>
  <div><b>${esc(a.name)}</b>${a.qty > 1 ? ` <span class="qty-tag">× ${a.qty}</span>` : ""}<small>${esc([t("cat_" + a.category), a.serial ? "S/N " + a.serial : a.spec || "", a.ext_inv_no ? "1C " + a.ext_inv_no : ""].filter(Boolean).join(" · "))}</small></div></div>`;

export async function render(view, params, ctx) {
  if (params.page === "session") return renderSession(view, params, ctx);
  return renderHome(view, params, ctx);
}

// ------------------------------------------------------------------ register + stock-takes

async function renderHome(view, { query }, ctx) {
  const [meta, assets, sessions, moves] = await Promise.all([assetMeta(true), api("/assets"), api("/inventory/sessions"),
    api("/fixed/moves")]);
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("inventory")]);
  const write = canWriteAssets();
  const canMerge = session.user.role === "chief_accountant";
  const canLink = ["chief_accountant", "accountant"].includes(session.user.role);
  const total = assets.filter((a) => a.status !== "written_off").length;
  const labeled = assets.filter((a) => a.label_printed).length;
  const open = sessions.filter((s) => s.status === "open");
  const officer = session.user.role === "inventory_officer";       // has these tabs in the sidebar
  const st = { tab: ["sessions", "moves"].includes(query.tab) ? query.tab : "registry", q: query.q || "", category: "", department: query.department || "",
    status: "", unlabeled: false, shown: PAGE, sel: new Set() };

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(officer ? t({ registry: "inv_registry", sessions: "inv_sessions", moves: "mv_tab" }[st.tab]) : t("inventory"))}</h1><div class="sub">${esc(t("inv_sub"))}</div></div>
      <div class="actions">
        ${write ? `<button class="btn" id="recheck">${icon("undo")}${esc(t("rc_button"))}</button>` : ""}
        <a class="btn" href="#/scan">${icon("scan")}${esc(t("inv_scan"))}</a>
        ${write ? `<a class="btn primary" href="#/inventory/new">${icon("plus")}${esc(t("inv_new_asset"))}</a>` : ""}
      </div>
    </div>
    <div class="grid g-4">
      ${kpi("box", "linear-gradient(140deg,#5a8dff,#2f6bff)", t("inv_total"), total)}
      ${kpi("tag", "linear-gradient(140deg,#34d399,#059669)", t("inv_labeled"), labeled, `/ ${assets.length}`)}
      ${kpi("qr", "linear-gradient(140deg,#fbbf24,#d97706)", t("inv_unlabeled"), assets.length - labeled)}
      ${kpi("clock", "linear-gradient(140deg,#a78bfa,#6a5cff)", t("inv_open_sessions"), open.length)}
    </div>
    <div class="toolbar" ${officer ? 'style="display:none"' : ""}>
      <div class="tabs glass" id="tabs">
        <button data-t="registry">${esc(t("inv_registry"))}<span class="n">${assets.length}</span></button>
        <button data-t="sessions">${esc(t("inv_sessions"))}<span class="n">${sessions.length}</span></button>
        <button data-t="moves">${esc(t("mv_tab"))}<span class="n">${moves.length}</span></button>
      </div>
    </div>
    <div id="pane"></div>
  </div>`;

  const pane = view.querySelector("#pane");
  const filtered = () => {
    const q = st.q.toLowerCase();
    return assets.filter((a) => (!st.category || a.category === st.category) && (!st.department || a.department === st.department)
      && (!st.status || a.status === st.status) && (!st.unlabeled || !a.label_printed)
      && (!q || [a.inv_no, a.name, a.serial, a.responsible, a.department, a.location, a.ext_inv_no].some((v) => (v || "").toLowerCase().includes(q))));
  };

  const paintRegistry = () => {
    pane.innerHTML = `
    <div class="card glass">
      <div class="filters">
        <label class="search">${icon("search")}<input id="q" value="${esc(st.q)}" placeholder="${esc(t("search"))}" autocomplete="off"></label>
        <select class="input" id="fcat"><option value="">${esc(t("inv_category_all"))}</option>${Object.keys(meta.categories).filter((c) => meta.counts[c]).map((c) => `<option value="${c}" ${st.category === c ? "selected" : ""}>${esc(t("cat_" + c))} · ${meta.counts[c]}</option>`).join("")}</select>
        ${meta.departments.length > 1 && session.user.role !== "station_head" ? `<select class="input" id="fdep"><option value="">${esc(t("inv_department_all"))}</option>${meta.departments.map((d) => `<option ${st.department === d ? "selected" : ""}>${esc(d)}</option>`).join("")}</select>` : ""}
        <select class="input" id="fst"><option value="">${esc(t("inv_status_all"))}</option>${meta.statuses.map((s) => `<option value="${s}" ${st.status === s ? "selected" : ""}>${esc(t("as_" + s))}</option>`).join("")}</select>
        <label class="toggle"><input type="checkbox" id="funl" ${st.unlabeled ? "checked" : ""}>${esc(t("inv_unlabeled"))}</label>
      </div>
      <div class="toolbar" style="margin-bottom:6px">
        <span class="muted" id="cnt"></span>
        <div style="margin-left:auto;display:flex;gap:8px;flex-wrap:wrap">
          ${canLink ? `<button class="btn sm" id="links">${icon("pin")}${esc(t("dl_title"))}</button>` : ""}
          ${canMerge ? `<button class="btn sm" id="merge">${icon("building")}${esc(t("inv_merge_deps"))}</button>` : ""}
          ${canMoveAssets() ? `<button class="btn sm" id="move" disabled>${icon("arrowout")}<span></span></button>` : ""}
          ${write ? `<button class="btn sm primary" id="print" disabled>${icon("printer")}<span></span></button>` : ""}
        </div>
      </div>
      <div class="table-wrap"><table class="t">
        <thead><tr>${write ? `<th><input type="checkbox" id="all" title="${esc(t("inv_select_all"))}"></th>` : ""}<th>${esc(t("a_inv_no"))}</th><th>${esc(t("a_name"))}</th><th>${esc(t("a_department"))}</th><th>${esc(t("a_responsible"))}</th><th>${esc(t("a_status"))}</th><th>${esc(t("rc_last"))}</th><th>QR</th></tr></thead>
        <tbody id="rows"></tbody>
      </table></div>
      <div id="more" style="text-align:center;margin-top:12px"></div>
    </div>`;
    const rows = pane.querySelector("#rows");
    const paintRows = () => {
      const list = filtered();
      pane.querySelector("#cnt").textContent = `${list.length} ${t("inv_items")}`;
      rows.innerHTML = list.slice(0, st.shown).map((a) => `
        <tr class="click ${st.sel.has(a.inv_no) ? "sel" : ""}" data-inv="${esc(a.inv_no)}">
          ${write ? `<td><input type="checkbox" data-sel ${st.sel.has(a.inv_no) ? "checked" : ""}></td>` : ""}
          <td class="code">${esc(a.inv_no)}</td><td>${devCell(a)}</td>
          <td>${esc(a.department || "—")}${a.location ? `<div class="muted">${icon("pin").replace("<svg", '<svg width="11" height="11"')} ${esc(a.location)}</div>` : ""}</td>
          <td>${esc(a.responsible || "—")}</td><td>${statusBadge(a.status)}</td>
          <td>${a.last_seen_at ? esc(date(a.last_seen_at)) : `<span class="muted">—</span>`}</td>
          <td>${a.label_printed ? `<span class="badge rs-found plain">${icon("check").replace("<svg", '<svg width="12" height="12"')}</span>` : `<span class="muted">—</span>`}</td>
        </tr>`).join("") || `<tr><td colspan="8" class="empty">${esc(t("nothing_here"))}</td></tr>`;
      const rest = list.length - st.shown;
      pane.querySelector("#more").innerHTML = rest > 0 ? `<button class="btn sm" id="showmore">${esc(t("inv_show_more", { n: rest }))}</button>` : "";
      pane.querySelector("#showmore")?.addEventListener("click", () => { st.shown += PAGE; paintRows(); });
      const pb = pane.querySelector("#print");
      if (pb) { pb.disabled = !st.sel.size; pb.querySelector("span").textContent = t("inv_print_selected", { n: st.sel.size }); }
      const mb = pane.querySelector("#move");
      if (mb) { mb.disabled = !st.sel.size; mb.querySelector("span").textContent = t("mv_selected", { n: st.sel.size }); }
      const all = pane.querySelector("#all");
      if (all) all.checked = list.length > 0 && list.every((a) => st.sel.has(a.inv_no));
    };
    rows.addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-inv]");
      if (!tr) return;
      if (e.target.matches("[data-sel]")) {
        e.target.checked ? st.sel.add(tr.dataset.inv) : st.sel.delete(tr.dataset.inv);
        paintRows();
        return;
      }
      if (e.target.closest("td")?.querySelector("[data-sel]")) return;
      location.hash = `#/a/${tr.dataset.inv}`;
    });
    pane.querySelector("#all")?.addEventListener("change", (e) => {
      for (const a of filtered()) e.target.checked ? st.sel.add(a.inv_no) : st.sel.delete(a.inv_no);
      paintRows();
    });
    pane.querySelector("#q").addEventListener("input", debounce((e) => { st.q = e.target.value.trim(); st.shown = PAGE; paintRows(); }, 150));
    const onSel = (id, key) => pane.querySelector(id)?.addEventListener("change", (e) => { st[key] = e.target.type === "checkbox" ? e.target.checked : e.target.value; st.shown = PAGE; paintRows(); });
    onSel("#fcat", "category"); onSel("#fdep", "department"); onSel("#fst", "status"); onSel("#funl", "unlabeled");
    pane.querySelector("#print")?.addEventListener("click", () => {
      const list = assets.filter((a) => st.sel.has(a.inv_no));
      const m = modal(`<h2>${esc(t("inv_print_selected", { n: list.length }))}</h2>
        <div class="muted">${esc(t("inv_print_confirm", { n: list.length }))} · ${esc(t("inv_label_size"))}</div>
        <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("printer")}${esc(t("confirm"))}</button></div>`);
      m.el.querySelector("#go").addEventListener("click", async (e) => {
        e.target.disabled = true;
        e.target.lastChild.textContent = t("inv_printing");
        try {
          await printAndRecord(list);
          m.close();
          list.forEach((a) => { a.label_printed = true; });
          st.sel.clear();
          paintRows();
        } catch (err) { toast(errText(err), "err"); e.target.disabled = false; }
      });
    });
    pane.querySelector("#merge")?.addEventListener("click", () => mergeDialog(meta, ctx));
    pane.querySelector("#links")?.addEventListener("click", () => linksDialog(ctx));
    pane.querySelector("#move")?.addEventListener("click", () => moveDialog(assets.filter((a) => st.sel.has(a.inv_no)), meta, ctx));
    paintRows();
  };

  const paintSessions = () => {
    pane.innerHTML = `
    <div class="card glass">
      <div class="card-head"><h3>${esc(t("inv_sessions"))}</h3>
        ${write ? `<button class="btn sm primary" id="newsess" style="margin-left:auto">${icon("plus")}${esc(t("inv_new_session"))}</button>` : ""}</div>
      <div>${sessions.map(sessionRow).join("") || `<div class="empty">${esc(t("inv_sessions_empty"))}</div>`}</div>
    </div>`;
    pane.querySelectorAll(".sess").forEach((r) => r.addEventListener("click", () => { location.hash = `#/inventory/s/${r.dataset.id}`; }));
    pane.querySelector("#newsess")?.addEventListener("click", () => newSessionDialog(meta));
  };

  const paintMoves = () => {
    pane.innerHTML = `
    <div class="card glass">
      <div class="card-head"><h3>${esc(t("mv_tab"))}</h3><span class="muted" style="margin-left:auto">${esc(t("mv_hint"))}</span></div>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>№</th><th>${esc(t("date"))}</th><th>${esc(t("mv_from"))}</th><th>${esc(t("mv_to"))}</th><th class="num">${esc(t("inv_items"))}</th><th>${esc(t("mv_reason"))}</th><th></th></tr></thead>
        <tbody>${moves.map((m) => `<tr>
          <td class="code">${esc(m.number)}</td><td>${esc(date(m.on_date))}</td>
          <td>${esc(m.from_departments.join(", "))}</td>
          <td>${esc([m.to_department, m.to_location].filter(Boolean).join(" / ") || "—")}${m.to_responsible ? `<div class="muted">${esc(m.to_responsible)}</div>` : ""}</td>
          <td class="num">${m.count}</td><td>${esc(m.reason || "—")}<div class="muted">${esc(m.author || "")}</div></td>
          <td><button class="btn sm" data-act="${m.id}" data-num="${esc(m.number)}">${icon("download")}OS-2</button></td>
        </tr>`).join("") || `<tr><td colspan="7" class="empty">${esc(t("mv_empty"))}</td></tr>`}</tbody>
      </table></div>
    </div>`;
    pane.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => downloadAct(b.dataset.act, b.dataset.num)));
  };

  const paint = () => {
    view.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === st.tab));
    st.tab === "sessions" ? paintSessions() : st.tab === "moves" ? paintMoves() : paintRegistry();
  };
  view.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => { st.tab = b.dataset.t; paint(); }));
  view.querySelector("#recheck")?.addEventListener("click", () => recheckDialog(meta, assets));
  paint();
}

// ------------------------------------------------------------------ choosing a place

const PLACE_ICON = { station: "train", department: "users", facility: "building", warehouse: "warehouse" };
const PLACE_KINDS = ["station", "department", "facility", "warehouse"];
const PREVIEW = 6;              // places per group on the "all" tab; the rest behind "N more"
const CYR = { а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "yo", ж: "j", з: "z", и: "i", й: "y", к: "k", л: "l", м: "m",
  н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f", х: "x", ц: "ts", ч: "ch", ш: "sh", щ: "sh", ъ: "", ы: "i",
  ь: "", э: "e", ю: "yu", я: "ya", ў: "o", қ: "q", ғ: "g", ҳ: "h" };
// One spelling for search: Cyrillic to Latin, without apostrophes, so "Bux" finds "Бухоро" and "yol" finds "Yo'l".
const fold = (s) => String(s || "").toLowerCase().replace(/[а-яёўқғҳ]/g, (c) => CYR[c] ?? c).replace(/['ʻʼ‘’`]/g, "").replace(/\s+/g, " ").trim();

// Stations, departments, enterprises and warehouses in tabs with a search; each place shows how much equipment
// it has and when it was last checked. Picking one folds the panel into a card with a "change" button.
// allowNew lets a name that is not on the list be typed and used.
function placePicker(host, meta, { onPick, allowNew = false } = {}) {
  const places = meta.places || meta.departments.map((d) => ({ name: d, kind: "department", n: meta.dep_counts?.[d] || 0, last: meta.last_counts?.[d] || null }));
  const kinds = PLACE_KINDS.filter((k) => places.some((p) => p.kind === k));
  const st = { tab: "all", q: "", picked: null };
  const byName = new Map(places.map((p) => [p.name, p]));
  const sub = (p) => p.n ? `${t("inv_dep_n", { n: p.n })}${p.last ? " · " + date(p.last) : ""}` : t("pl_empty");
  const card = (p) => `<button type="button" class="place${p.n ? "" : " empty"}" data-name="${esc(p.name)}" title="${esc(p.name)}">
      <span class="place-ico k-${esc(p.kind)}">${icon(PLACE_ICON[p.kind] || "pin")}</span>
      <span class="place-txt"><b>${esc(p.name)}</b><small>${esc(sub(p))}</small></span></button>`;
  const order = (a, b) => (b.n > 0) - (a.n > 0);         // places with equipment first, then by name (already sorted)
  host.innerHTML = `<div class="pp">
      <div class="pp-chosen" hidden></div>
      <div class="pp-open">
        <label class="search pp-q">${icon("search")}<input placeholder="${esc(t("pl_search"))}" autocomplete="off"></label>
        <div class="pp-tabs">${["all", ...kinds].map((k) => `<button type="button" data-k="${k}">${esc(t("pl_" + k))}<span class="n">${k === "all" ? places.length : places.filter((p) => p.kind === k).length}</span></button>`).join("")}</div>
        <div class="pp-list"></div>
      </div></div>`;
  const $ = (s) => host.querySelector(s);
  const paint = () => {
    host.querySelectorAll(".pp-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.k === st.tab));
    const q = fold(st.q);
    const hit = places.filter((p) => !q || fold(p.name).includes(q));
    const groups = (st.tab === "all" ? kinds : [st.tab]).map((k) => [k, hit.filter((p) => p.kind === k).sort(order)]).filter(([, l]) => l.length);
    const exact = places.some((p) => fold(p.name) === q);
    let html = groups.map(([k, l]) => {
      const cut = st.tab === "all" && !q && l.length > PREVIEW;
      return `<div class="pp-group">${st.tab === "all" ? `<div class="pp-h">${icon(PLACE_ICON[k])}${esc(t("pl_" + k))}<span>${l.length}</span></div>` : ""}
        <div class="pp-grid">${(cut ? l.slice(0, PREVIEW) : l).map(card).join("")}</div>
        ${cut ? `<button type="button" class="pp-more" data-k="${k}">${esc(t("pl_more", { n: l.length - PREVIEW }))} →</button>` : ""}</div>`;
    }).join("");
    if (allowNew && q && !exact) html += `<button type="button" class="place pp-new" data-new="1">${icon("plus")}<span class="place-txt"><b>${esc(t("pl_use", { q: st.q.trim() }))}</b><small>${esc(t("pl_use_hint"))}</small></span></button>`;
    $(".pp-list").innerHTML = html || `<div class="pp-none">${esc(t("pl_nothing"))}</div>`;
  };
  const pick = (name) => {
    const p = byName.get(name) || { name, kind: "department", n: 0, last: null };
    st.picked = p;
    $(".pp-open").hidden = true;
    const c = $(".pp-chosen");
    c.hidden = false;
    c.innerHTML = `<span class="place-ico k-${esc(p.kind)}">${icon(PLACE_ICON[p.kind] || "pin")}</span>
      <span class="place-txt"><small>${esc(t("pl_" + p.kind + "_one"))}</small><b>${esc(p.name)}</b><small>${esc(sub(p))}</small></span>
      <button type="button" class="btn sm">${icon("pen")}${esc(t("pl_change"))}</button>`;
    c.querySelector("button").addEventListener("click", () => { st.picked = null; c.hidden = true; $(".pp-open").hidden = false; onPick?.(null); $(".pp-q input").focus(); });
    onPick?.(p);
  };
  $(".pp-tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { st.tab = b.dataset.k; paint(); } });
  $(".pp-list").addEventListener("click", (e) => {
    const more = e.target.closest(".pp-more");
    if (more) { st.tab = more.dataset.k; paint(); return; }
    const b = e.target.closest(".place");
    if (b) pick(b.dataset.new ? st.q.trim() : b.dataset.name);
  });
  $(".pp-q input").addEventListener("input", (e) => { st.q = e.target.value; paint(); });
  $(".pp-q input").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const first = $(".pp-list .place");
    if (first) first.click();
  });
  paint();
  return { value: () => st.picked?.name || "", place: () => st.picked };
}

// ------------------------------------------------------------------ re-check a place (a year later)

// Pick a station, enterprise or department: its equipment is listed; starting opens (or continues) a check of it,
// where tapping a thing opens the camera, and the scan shows its photo and marks it found.
function recheckDialog(meta, assets) {
  const last = meta.last_counts || {};
  const live = assets.filter((a) => a.status !== "written_off");
  const m = modal(`
    <h2>${esc(t("rc_title"))}</h2>
    <div class="muted">${esc(t("rc_hint"))}</div>
    <div id="pp" style="margin-top:14px"></div>
    <div id="rcinfo" style="margin-top:12px"></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go" disabled>${icon("scan")}${esc(t("rc_start"))}</button></div>`, { wide: true });
  const el = m.el;
  let list = [];
  let dep = "";
  const go = el.querySelector("#go");
  const sync = (p) => {
    dep = p?.name || "";
    list = live.filter((a) => a.department === dep).sort((x, y) => x.inv_no.localeCompare(y.inv_no));
    go.disabled = !dep;
    go.innerHTML = dep && !list.length ? `${icon("camera")}${esc(t("rc_start_initial"))}` : `${icon("scan")}${esc(t("rc_start"))}`;
    el.querySelector("#rcinfo").innerHTML = !dep ? "" : !list.length
      ? `<div class="check warn"><span class="dot"></span><span>${esc(t("rc_none"))}</span></div>`
      : `<div class="check info"><span class="dot"></span><span>${esc(t("rc_found", { n: list.length, d: last[dep] ? date(last[dep]) : t("rc_never") }))}</span></div>
        <div class="table-wrap" style="margin-top:10px;max-height:44vh"><table class="t">
          <thead><tr><th>${esc(t("a_inv_no"))}</th><th>${esc(t("a_name"))}</th><th>${esc(t("a_location"))}</th><th>${esc(t("rc_last"))}</th></tr></thead>
          <tbody>${list.map((a) => `<tr class="click" data-inv="${esc(a.inv_no)}"><td class="code">${esc(a.inv_no)}</td><td>${devCell(a)}</td>
            <td>${esc(a.location || "—")}</td><td>${a.last_seen_at ? esc(date(a.last_seen_at)) : `<span class="muted">—</span>`}</td></tr>`).join("")}</tbody>
        </table></div>`;
    el.querySelectorAll("#rcinfo tr[data-inv]").forEach((tr) => tr.addEventListener("click", () => start(tr.dataset.inv)));
  };
  const start = async (inv) => {
    go.disabled = true;
    try {
      const s = await api("/inventory/sessions", { method: "POST", body: { kind: list.length ? "check" : "initial", reuse_open: true,
        department: dep, commission: session.user.full_name } });
      m.close();
      toast(s.reused ? t("rc_continued", { n: s.number }) : t("inv_session_created", { n: s.number }), "ok");
      location.hash = `#/inventory/s/${s.id}${inv ? `?scan=${encodeURIComponent(inv)}` : ""}`;   // tapped a thing: scan it now
    } catch (err) { toast(errText(err), "err"); go.disabled = false; }
  };
  placePicker(el.querySelector("#pp"), meta, { onPick: sync });
  go.addEventListener("click", () => start(null));
}

// What a scan found: its photo and details, marked found; the dates of every stock-take that saw it.
function foundDialog(r, wanted, sid, onPhoto) {
  const a = r.asset;
  const other = wanted && wanted.asset.inv_no !== a.inv_no;
  const write = canWriteAssets();
  const m = modal(`
    <div class="found-card">
      <div class="found-photo" id="fph">${icon(CAT_ICON[a.category] || "box")}</div>
      <div class="found-body">
        <div>${resBadge(r.item.result)} ${r.already ? `<span class="muted">${esc(t("inv_already"))}</span>` : ""}</div>
        <h2 style="margin:8px 0 2px">${esc(a.name)}</h2>
        <div class="code muted">${esc(a.inv_no)}${a.serial ? ` · S/N ${esc(a.serial)}` : ""}</div>
        <dl class="kv" style="margin-top:12px">
          <dt>${esc(t("a_department"))}</dt><dd>${esc(a.department || "—")}</dd>
          <dt>${esc(t("a_location"))}</dt><dd>${esc(r.item.found_location || a.location || "—")}</dd>
          <dt>${esc(t("a_responsible"))}</dt><dd>${esc(a.responsible || "—")}</dd>
          <dt>${esc(t("a_status"))}</dt><dd>${statusBadge(a.status)}</dd>
          <dt>${esc(t("rc_dates"))}</dt><dd>${(a.inventories || []).map((x) => `${esc(date(x.on_date))} <span class="muted">№ ${esc(x.number)}</span>`).join("<br>") || "—"}</dd>
        </dl>
      </div>
    </div>
    ${write && sid && r.item.session_id && (a.qty > 1 || (r.item.expected_qty || 1) > 1) ? `<div id="fcount" style="margin-top:12px"></div>` : ""}
    ${other ? `<div class="check warn" style="margin-top:12px"><span class="dot"></span><span>${esc(t("rc_other", { want: `${wanted.asset.name} (${wanted.asset.inv_no})` }))}</span></div>` : ""}
    <div class="foot">
      ${write && !a.has_photo ? `<span id="phb" style="margin-right:auto">${photoButtons()}</span>` : `<span style="margin-right:auto"></span>`}
      <a class="btn" href="#/a/${esc(a.inv_no)}?s=${sid}" data-close>${esc(t("inv_open_card"))}</a>
      <button class="btn primary" data-close>${icon("check")}${esc(t("rc_next"))}</button>
    </div>`, { wide: true });
  const cbox = m.el.querySelector("#fcount");
  if (cbox) countBlock(cbox, { item: r.item, asset: a, sid, onChange: () => onPhoto?.() });
  const box = m.el.querySelector("#fph");
  const show = (blob) => { box.style.backgroundImage = `url(${URL.createObjectURL(blob)})`; box.classList.add("has"); box.innerHTML = ""; };
  if (a.has_photo) api(`/assets/${encodeURIComponent(a.inv_no)}/photo`, { raw: true }).then((x) => x.blob()).then(show).catch(() => {});
  const phb = m.el.querySelector("#phb");
  if (phb) wirePhoto(phb, async (f) => {
    try {
      const file = await shrink(f);
      await upload(`/assets/${encodeURIComponent(a.inv_no)}/photo`, { file });
      show(file);
      phb.replaceChildren();
      onPhoto?.();
      toast(t("inv_saved"), "ok");
    } catch (err) { toast(errText(err), "err"); }
  });
}

function kpi(ico, bg, label, value, small = "") {
  return `<div class="kpi glass"><div class="label"><span class="ico" style="background:${bg}">${icon(ico)}</span>${esc(label)}</div>
    <div class="value">${esc(value)}${small ? `<small>${esc(small)}</small>` : ""}</div></div>`;
}

function progressBar(c) {
  const tot = c.total || 1;
  return `<div class="prog">${RESULTS_ORDER.filter((r) => r !== "pending" && c[r]).map((r) => `<span class="rs-${r}" style="width:${(c[r] / tot) * 100}%"></span>`).join("")}</div>`;
}

function sessionRow(s) {
  const c = s.counts;
  const pct = c.total ? Math.round((c.checked / c.total) * 100) : 0;
  return `<div class="sess" data-id="${s.id}">
    <span class="cell-ico">${icon("qr")}</span>
    <div><div class="num">№ ${esc(s.number)} · ${esc(s.department || t("inv_scope_all"))}</div>
      <div class="muted">${esc(date(s.on_date))}${s.category ? " · " + esc(t("cat_" + s.category)) : ""} · ${c.total} ${esc(t("inv_items"))}${c.missing ? ` · <span style="color:var(--red)">${esc(t("res_missing"))}: ${c.missing}</span>` : ""}</div></div>
    <div class="prog-col"><div class="muted" style="margin-bottom:6px">${esc(t("inv_checked"))} ${c.checked}/${c.total} · ${pct}%</div>${progressBar(c)}</div>
    <span class="badge ${s.status === "open" ? "st-pending" : "st-completed"}">${esc(t(s.status === "open" ? "inv_open" : "inv_closed"))}</span>
  </div>`;
}

// Two kinds of visit: the first one registers a department's equipment (photo, new QR stuck on each thing);
// every later one scans the QR codes and compares them with the list, whatever is not scanned is missing.
function newSessionDialog(meta) {
  const today = new Date().toISOString().slice(0, 10);
  const counts = meta.dep_counts || {};
  const last = meta.last_counts || {};
  const m = modal(`
    <h2>${esc(t("inv_new_session"))}</h2>
    <div class="kind-pick" id="kind" style="margin-top:14px">
      <label><input type="radio" name="kind" value="initial"><span><b>${icon("camera")}${esc(t("inv_kind_initial"))}</b><small>${esc(t("inv_kind_initial_hint"))}</small></span></label>
      <label><input type="radio" name="kind" value="check" checked><span><b>${icon("scan")}${esc(t("inv_kind_check"))}</b><small>${esc(t("inv_kind_check_hint"))}</small></span></label>
    </div>
    <div class="grid" style="gap:14px;margin-top:14px">
      <div class="field"><label>${esc(t("inv_dep_or_unit"))}</label>
        <div id="pp"></div>
        <div class="muted" id="dephint" style="margin-top:6px;font-size:13px"></div></div>
      <div class="grid g-2" style="gap:14px">
        <div class="field" id="catf"><label>${esc(t("a_category"))}</label><select class="input" id="cat"><option value="">${esc(t("inv_category_all"))}</option>${Object.keys(meta.categories).filter((c) => meta.counts[c]).map((c) => `<option value="${c}">${esc(t("cat_" + c))}</option>`).join("")}</select></div>
        <div class="field"><label>${esc(t("inv_on_date"))}</label><input class="input" type="date" id="dt" value="${today}"></div>
      </div>
      <div class="field"><label>${esc(t("inv_commission"))} <span class="muted">· ${esc(t("inv_commission_hint"))}</span></label><textarea class="input" id="com" rows="3">${esc(session.user.full_name)}</textarea></div>
    </div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("confirm"))}</button></div>`, { wide: true });
  const el = m.el;
  const kind = () => el.querySelector('[name="kind"]:checked').value;
  let picker = null;
  const sync = () => {
    const dep = picker?.value() || "";
    const n = counts[dep] || 0;
    el.querySelector("#catf").style.display = kind() === "initial" ? "none" : "";
    el.querySelector("#dephint").textContent = !dep ? (kind() === "initial" ? t("inv_initial_needs_dep") : t("inv_scope_all"))
      : n ? t("inv_dep_has", { n, d: last[dep] ? date(last[dep]) : "—" }) : t("inv_dep_none");
  };
  picker = placePicker(el.querySelector("#pp"), meta, { allowNew: true, onPick: (p) => {
    if (p) el.querySelector(`[name="kind"][value="${p.n ? "check" : "initial"}"]`).checked = true;   // suggest the kind
    sync();
  } });
  el.querySelectorAll('[name="kind"]').forEach((r) => r.addEventListener("change", sync));
  sync();
  el.querySelector("#go").addEventListener("click", async () => {
    try {
      const initial = kind() === "initial";
      const s = await api("/inventory/sessions", { method: "POST", body: { kind: kind(),
        department: picker.value() || null, category: initial ? null : el.querySelector("#cat").value || null,
        on_date: m.el.querySelector("#dt").value || null, commission: m.el.querySelector("#com").value } });
      m.close();
      toast(t("inv_session_created", { n: s.number }), "ok");
      location.hash = `#/inventory/s/${s.id}`;
    } catch (err) { toast(errText(err), "err"); }
  });
}

function mergeDialog(meta, ctx) {
  const m = modal(`
    <h2>${esc(t("inv_merge_deps"))}</h2>
    <div class="muted">${esc(t("inv_merge_pick"))}</div>
    <label class="search" style="margin-top:14px">${icon("search")}<input id="mq" placeholder="${esc(t("search"))}"></label>
    <div class="picker-list" id="ml">${meta.departments.map((d) => `<label class="toggle" style="display:flex;padding:7px 4px"><input type="checkbox" value="${esc(d)}">${esc(d)}</label>`).join("")}</div>
    <div class="field" style="margin-top:12px"><label>${esc(t("inv_merge_to"))}</label><input class="input" id="mto"></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go" disabled>${icon("check")}${esc(t("confirm"))}</button></div>`);
  const el = m.el;
  const picked = () => [...el.querySelectorAll("#ml input:checked")].map((i) => i.value);
  const sync = () => { el.querySelector("#go").disabled = picked().length < 1 || el.querySelector("#mto").value.trim().length < 2; };
  el.querySelector("#ml").addEventListener("change", () => {
    const p = picked();
    if (p.length && !el.querySelector("#mto").dataset.touched) el.querySelector("#mto").value = p[0];
    sync();
  });
  el.querySelector("#mto").addEventListener("input", (e) => { e.target.dataset.touched = "1"; sync(); });
  el.querySelector("#mq").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    el.querySelectorAll("#ml label").forEach((l) => { l.style.display = l.textContent.toLowerCase().includes(q) ? "flex" : "none"; });
  });
  el.querySelector("#go").addEventListener("click", async () => {
    try {
      const r = await api("/assets/departments/merge", { method: "POST", body: { names: picked(), to: el.querySelector("#mto").value.trim() } });
      m.close();
      toast(t("inv_merged", { n: r.assets }), "ok");
      ctx.rerender();
    } catch (err) { toast(errText(err), "err"); }
  });
}

const downloadAct = (id, number) => download(`/fixed/moves/${id}/act.xlsx`, `OS-2_${String(number).replace("/", "-")}.xlsx`)
  .catch((e) => toast(errText(e), "err"));

// Act of an internal move (OS-2) for the assets selected in the register.
function moveDialog(list, meta, ctx) {
  const today = new Date().toISOString().slice(0, 10);
  const from = [...new Set(list.map((a) => a.department || "—"))];
  const m = modal(`
    <h2>${esc(t("mv_new"))}</h2>
    <div class="muted">${esc(t("mv_assets", { n: list.length }))} · ${esc(t("mv_from"))}: ${esc(from.slice(0, 3).join(", "))}${from.length > 3 ? " …" : ""}</div>
    <div class="picker-list" style="max-height:140px">${list.map((a) => `<div class="muted" style="padding:3px 0"><span class="code">${esc(a.inv_no)}</span> · ${esc(a.name)}${a.location ? " · " + esc(a.location) : ""}</div>`).join("")}</div>
    <div class="grid g-2" style="gap:14px;margin-top:14px">
      <div class="field" style="grid-column:1/-1"><label>${esc(t("mv_to_department"))}</label><input class="input" id="dep" list="mvdeps" placeholder="${esc(t("mv_keep"))}"><datalist id="mvdeps">${meta.departments.map((d) => `<option value="${esc(d)}">`).join("")}</datalist></div>
      <div class="field"><label>${esc(t("mv_to_location"))}</label><input class="input" id="loc" placeholder="${esc(t("mv_keep"))}"></div>
      <div class="field"><label>${esc(t("mv_to_responsible"))}</label><input class="input" id="resp" placeholder="${esc(t("mv_keep"))}"></div>
      <div class="field"><label>${esc(t("inv_on_date"))}</label><input class="input" type="date" id="dt" value="${today}"></div>
      <div class="field"><label>${esc(t("mv_reason"))}</label><input class="input" id="why" placeholder="${esc(t("mv_reason_ph"))}"></div>
    </div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go" disabled>${icon("check")}${esc(t("mv_create"))}</button></div>`, { wide: true });
  const el = m.el;
  const v = (id) => el.querySelector(id).value.trim();
  const sync = () => { el.querySelector("#go").disabled = !(v("#dep") || v("#loc") || v("#resp")); };
  ["#dep", "#loc", "#resp"].forEach((id) => el.querySelector(id).addEventListener("input", sync));
  el.querySelector("#go").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const mv = await api("/fixed/moves", { method: "POST", body: {
        codes: list.map((a) => a.inv_no), on_date: v("#dt") || null, to_department: v("#dep") || null,
        to_location: v("#loc") || null, to_responsible: v("#resp") || null, reason: v("#why") || null } });
      m.close();
      toast(t("mv_created", { n: mv.number }), "ok");
      await downloadAct(mv.id, mv.number);
      location.hash = "#/inventory?tab=moves";
      ctx.rerender();
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; }
  });
}

// Link the free-text departments of the register to structural units (stations, departments, facilities).
async function linksDialog(ctx) {
  let data;
  try { data = await api("/fixed/departments"); } catch (err) { toast(errText(err), "err"); return; }
  const kinds = ["station", "department", "facility", "warehouse"];
  const opts = (sel) => `<option value="">${esc(t("dl_none"))}</option>${kinds.map((k) => {
    const us = data.units.filter((u) => u.kind === k);
    return us.length ? `<optgroup label="${esc(t("k_" + k))}">${us.map((u) => `<option value="${u.id}" ${u.id === sel ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</optgroup>` : "";
  }).join("")}`;
  const linked = data.rows.filter((r) => r.unit).length;
  const m = modal(`
    <h2>${esc(t("dl_title"))}</h2>
    <div class="muted">${esc(t("dl_hint"))} · ${esc(t("dl_linked", { n: linked, total: data.rows.length }))}</div>
    <label class="search" style="margin-top:14px">${icon("search")}<input id="dq" placeholder="${esc(t("search"))}"></label>
    <div class="picker-list" style="max-height:52vh"><table class="t">
      <thead><tr><th>${esc(t("a_department"))}</th><th class="num">${esc(t("inv_items"))}</th><th>${esc(t("a_unit"))}</th></tr></thead>
      <tbody id="dl">${data.rows.map((r, i) => {
        const pick = r.unit?.id ?? r.suggest?.id ?? null;
        return `<tr data-i="${i}"><td>${esc(r.department)}${r.partial ? ` <span class="muted">· ${esc(t("dl_partial"))}</span>` : ""}</td>
          <td class="num">${r.count}</td>
          <td><select class="input" data-dep="${esc(r.department)}" data-was="${r.unit?.id ?? ""}" ${data.can_edit ? "" : "disabled"}>${opts(pick)}</select>
            ${!r.unit && r.suggest ? `<div class="muted" style="font-size:12px">★ ${esc(t("dl_suggested"))}</div>` : ""}</td></tr>`;
      }).join("")}</tbody></table></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button>${data.can_edit ? `<button class="btn primary" id="go">${icon("check")}<span></span></button>` : ""}</div>`, { wide: true });
  const el = m.el;
  const changed = () => [...el.querySelectorAll("select[data-dep]")].filter((s) => s.value !== s.dataset.was)
    .map((s) => ({ department: s.dataset.dep, unit_id: s.value ? +s.value : null }));
  const sync = () => {
    const b = el.querySelector("#go");
    if (!b) return;
    const n = changed().length;
    b.disabled = !n;
    b.querySelector("span").textContent = t("dl_save", { n });
  };
  el.querySelector("#dl").addEventListener("change", sync);
  el.querySelector("#dq").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    el.querySelectorAll("#dl tr").forEach((tr) => { tr.style.display = tr.textContent.toLowerCase().includes(q) ? "" : "none"; });
  });
  el.querySelector("#go")?.addEventListener("click", async () => {
    try {
      const r = await api("/fixed/departments", { method: "POST", body: { links: changed() } });
      m.close();
      toast(t("dl_saved", { n: Object.values(r.linked).reduce((s, x) => s + x.assets, 0) }), "ok");
      ctx.rerender();
    } catch (err) { toast(errText(err), "err"); }
  });
  sync();
}

// ------------------------------------------------------------------ one stock-take (tablet screen)

async function renderSession(view, { id, query = {} }, ctx) {
  const s = await api(`/inventory/sessions/${id}`);
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("inventory"), `№ ${s.number}`]);
  const write = canWriteAssets() && s.status === "open";
  const initial = s.kind === "initial";
  const roomKey = `qrsys.room.${s.id}`;
  const st = { filter: "", q: "", shown: PAGE, last: null };
  const byId = new Map(s.items.map((it) => [it.id, it]));

  const counts = () => {
    const c = Object.fromEntries(RESULTS_ORDER.map((r) => [r, 0]));
    for (const it of byId.values()) c[it.result] = (c[it.result] || 0) + 1;
    c.total = byId.size;
    c.checked = c.total - c.pending - c.missing;
    return c;
  };

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div>
        <div class="muted"><a href="#/inventory?tab=sessions">${esc(t("inv_sessions"))}</a> · № ${esc(s.number)} · ${esc(date(s.on_date))}${s.commission ? ` · ${esc(t("inv_commission"))}: ${esc(s.commission.split("\n").filter(Boolean).join(", "))}` : ""}</div>
        <h1>${esc(s.department || t("inv_scope_all"))}</h1>
        <div class="sub"><span class="badge ${s.status === "open" ? "st-pending" : "st-completed"}">${esc(t(s.status === "open" ? "inv_open" : "inv_closed"))}</span><span class="badge plain">${icon(initial ? "camera" : "scan")}${esc(t(initial ? "inv_kind_initial" : "inv_kind_check"))}</span>${s.category ? esc(t("cat_" + s.category)) : ""}</div>
      </div>
      <div class="actions">
        <button class="btn" id="act">${icon("download")}${esc(t("inv_act"))}</button>
      </div>
    </div>
    <div class="card glass" id="progress"></div>
    <div class="card glass">
      <div class="toolbar" style="margin-bottom:10px">
        <label class="search" style="flex:1;max-width:420px">${icon("search")}<input id="q" placeholder="${esc(t("search"))}" autocomplete="off"></label>
        <span class="muted" id="cnt" style="margin-left:auto"></span>
      </div>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>${esc(t("a_inv_no"))}</th><th>${esc(t("a_name"))}</th><th>${esc(t("a_location"))}</th><th>${esc(t("a_responsible"))}</th><th>${esc(t("a_status"))}</th><th></th></tr></thead>
        <tbody id="rows"></tbody>
      </table></div>
      <div id="more" style="text-align:center;margin-top:12px"></div>
    </div>
    ${write ? `<div class="card glass foot-note">
      <span class="muted">${icon("clock").replace("<svg", '<svg width="14" height="14" style="vertical-align:-2px"')} ${esc(t("inv_finish_note"))}</span>
      <button class="btn success" id="finish">${icon("check")}${esc(t("inv_finish"))}</button>
    </div>` : ""}
  </div>`;

  const place = (it) => {
    const exp = [it.expected_location].filter(Boolean).join(" ");
    const now = it.found_location;
    const deptMoved = it.found_department && it.expected_department && it.found_department !== it.expected_department;
    if (it.result === "moved" && (now || deptMoved)) {
      return `<span class="place">${esc(exp || it.expected_department || "—")}<span class="arrow">→</span>${esc(now || it.found_department)}</span>${deptMoved ? `<div class="muted">${esc(it.expected_department)}</div>` : ""}`;
    }
    return esc(now || exp || "—");
  };

  const paintProgress = () => {
    const c = counts();
    const pct = c.total ? Math.round((c.checked / c.total) * 100) : 0;
    const room = sessionStorage.getItem(roomKey) || "";
    const box = view.querySelector("#progress");
    box.innerHTML = `
      ${initial && c.total === c.new
        ? `<div class="prog-head"><span class="muted">${esc(t("inv_registered_count"))}</span><b>${c.new}</b></div>`
        : `<div class="prog-head"><span class="muted">${esc(t("inv_checked"))}</span><b>${c.checked} / ${c.total}</b><span class="pct">${pct}%</span></div>`}
      ${progressBar(c)}
      <div class="chips">${RESULTS_ORDER.filter((r) => c[r] || r === "pending").map((r) => `<button class="chip rs-${r} ${st.filter === r ? "on" : ""}" data-f="${r}">${esc(t("res_" + r))} <b>${c[r]}</b></button>`).join("")}</div>
      ${write ? `<div class="scanrow">
        <div class="field"><label>${icon("pin").replace("<svg", '<svg width="12" height="12"')} ${esc(t("inv_current_room"))}</label><input class="input" id="room" value="${esc(room)}" placeholder="205" title="${esc(t("inv_current_room_hint"))}"></div>
        <form class="scanbox" id="wedge">${icon("scan")}<input class="input" name="code" placeholder="${esc(t("inv_scan_input"))}" autocomplete="off" spellcheck="false"></form>
        ${initial ? `<a class="btn primary" href="#/inventory/new?session=${s.id}">${icon("plus")}${esc(t("inv_new_asset_qr"))}</a>
        <button class="btn" id="cam">${icon("camera")}${esc(t("inv_scan"))}</button>`
        : `<button class="btn primary" id="cam">${icon("camera")}${esc(t("inv_scan"))}</button>
        <a class="btn" href="#/inventory/new?session=${s.id}">${icon("plus")}${esc(t("inv_new_asset_qr"))}</a>`}
      </div>
      <div class="check info" style="margin-top:12px"><span class="dot"></span><span>${esc(t(initial ? "inv_initial_steps" : "inv_check_steps"))}</span></div>` : ""}
      <div id="last"></div>`;
    box.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => { st.filter = st.filter === b.dataset.f ? "" : b.dataset.f; st.shown = PAGE; paintProgress(); paintRows(); }));
    if (write) {
      box.querySelector("#room").addEventListener("input", (e) => sessionStorage.setItem(roomKey, e.target.value.trim()));
      const wedge = box.querySelector("#wedge");
      wedge.addEventListener("submit", async (e) => {
        e.preventDefault();
        const v = wedge.code.value.trim();
        wedge.code.value = "";
        if (v) await doScan(v);
        box.querySelector("#wedge input")?.focus();
      });
      box.querySelector("#cam").addEventListener("click", () => openScanner({
        title: `${t("inv_scan")} · № ${s.number}`, sub: room() ? `${t("inv_current_room")}: ${room()}` : t("inv_current_room_hint"),
        onCode: async (code) => {
          const r = await doScan(code, true);
          if (!r) return { html: `<span class="badge rs-missing">${esc(t("e_asset_not_found"))}</span><code>${esc(code.slice(-40))}</code>` };
          return { html: `${resBadge(r.item.result)}<code>${esc(r.asset.inv_no)}</code><span>${esc(r.asset.name)}</span>${r.already ? `<span class="muted">${esc(t("inv_already"))}</span>` : ""}` };
        },
      }));
    }
    paintLast();
  };
  const room = () => sessionStorage.getItem(roomKey) || "";

  const paintLast = () => {
    const box = view.querySelector("#last");
    if (!box) return;
    const r = st.last;
    if (!r) { box.innerHTML = ""; return; }
    const it = r.item;
    const a = r.asset;
    const roomMoved = it.found_location && a.location && it.found_location.toLowerCase() !== a.location.toLowerCase();
    const deptMoved = it.found_department && a.department && it.found_department !== a.department;
    const showUpdate = write && it.found_location && (roomMoved || deptMoved || !a.location);
    box.innerHTML = `<div class="lastscan rs-${esc(it.result)}">
      <span class="ico">${icon(CAT_ICON[a.category] || "box")}</span>
      <div><div><b>${esc(a.name)}</b> · <span class="code">${esc(a.inv_no)}</span></div>
        <div class="muted">${resBadge(it.result)} ${r.already ? esc(t("inv_already")) : ""}
        ${roomMoved || deptMoved ? ` · ${esc(t("inv_expected"))}: <b>${esc([it.expected_department !== it.found_department ? it.expected_department : "", a.location].filter(Boolean).join(" · ") || "—")}</b> · ${esc(t("inv_now"))}: <b>${esc(it.found_location || it.found_department || "—")}</b>` : ""}</div></div>
      <div class="acts">
        ${showUpdate ? `<button class="btn sm" id="apply">${icon("pin")}${esc(t(roomMoved || deptMoved ? "inv_found_update" : "inv_set_room", { room: it.found_location }))}</button>` : ""}
        ${write && !a.label_printed ? `<button class="btn sm" id="lbl">${icon("printer")}${esc(t("inv_reprint"))}</button>` : ""}
        <a class="btn sm" href="#/a/${esc(a.inv_no)}?s=${s.id}">${esc(t("inv_open_card"))}</a>
      </div></div>${write && (a.qty > 1 || (it.expected_qty || 1) > 1) ? `<div id="lcount" style="margin-top:10px"></div>` : ""}`;
    const lc = box.querySelector("#lcount");
    if (lc) countBlock(lc, { item: it, asset: a, sid: s.id, onChange: (x) => { byId.set(x.item.id, x.item); st.last = { ...st.last, item: x.item, asset: { ...a, ...x.asset } }; paintRows(); } });
    box.querySelector("#apply")?.addEventListener("click", async () => {
      try {
        st.last = await api(`/inventory/sessions/${s.id}/items/${it.id}`, { method: "POST", body: { apply_location: true } });
        byId.set(st.last.item.id, st.last.item);
        toast(t("inv_saved"), "ok");
        paintLast(); paintRows();
      } catch (err) { toast(errText(err), "err"); }
    });
    box.querySelector("#lbl")?.addEventListener("click", () => printOne(a));
  };

  const printOne = async (a) => {
    try {
      const full = await printAndRecord([a]);
      await refreshItem(full.inv_no);
    } catch (err) { toast(errText(err), "err"); }
  };
  const refreshItem = async () => {
    const fresh = await api(`/inventory/sessions/${s.id}`);
    byId.clear();
    fresh.items.forEach((x) => byId.set(x.id, x));
    if (st.last) {
      const it = [...byId.values()].find((x) => x.asset.inv_no === st.last.asset.inv_no);
      if (it) st.last = { ...st.last, item: it, asset: { ...st.last.asset, ...it.asset } };
    }
    paintProgress(); paintRows();
  };

  const doScan = async (code, quiet = false) => {
    try {
      const r = await api(`/inventory/sessions/${s.id}/scan`, { method: "POST", body: { code, location: room() || null } });
      byId.set(r.item.id, r.item);
      st.last = r;
      if (!quiet) toast(r.already ? t("inv_already") : t("inv_scanned", { inv: r.asset.inv_no, res: t("res_" + r.item.result) }), r.already ? "" : "ok");
      paintProgress(); paintRows();
      return r;
    } catch (err) {
      if (!quiet) toast(err.code === "asset_not_found" ? t("inv_not_found", { code: code.slice(-40) }) : errText(err), "err");
      return null;
    }
  };

  // tap a thing in the list: the camera opens; the scan shows the thing with its photo and marks it found
  const scanFor = (it) => {
    let sc = null;
    sc = openScanner({ title: t("rc_scan_title"), sub: `${it.asset.name} · ${it.asset.inv_no}`,
      onCode: async (code) => {
        const r = await doScan(code, true);
        if (!r) return { html: `<span class="badge rs-missing">${esc(t("e_asset_not_found"))}</span><code>${esc(code.slice(-40))}</code>` };
        sc?.close();
        foundDialog(r, it, s.id, () => refreshItem());
        return null;
      } });
  };

  const paintRows = () => {
    const q = st.q.toLowerCase();
    const list = [...byId.values()].filter((it) => (!st.filter || it.result === st.filter) && (!q || [it.asset.inv_no, it.asset.name,
      it.asset.serial, it.asset.responsible, it.asset.location, it.found_location].some((v) => (v || "").toLowerCase().includes(q))));
    list.sort((x, y) => (x.result === "pending") - (y.result === "pending") || (y.scanned_at || "").localeCompare(x.scanned_at || "") || x.asset.inv_no.localeCompare(y.asset.inv_no));
    view.querySelector("#cnt").textContent = `${list.length} ${t("inv_items")}`;
    view.querySelector("#rows").innerHTML = list.slice(0, st.shown).map((it) => `
      <tr class="click" data-id="${it.id}" data-inv="${esc(it.asset.inv_no)}">
        <td class="code">${esc(it.asset.inv_no)}</td><td>${devCell(it.asset)}</td><td>${place(it)}</td>
        <td>${esc(it.asset.responsible || "—")}</td>
        <td>${resBadge(it.result)}${(it.expected_qty || 1) > 1 ? ` <span class="qty-tag${it.counted != null && it.counted < it.expected_qty ? " short" : ""}">${it.counted ?? "?"} / ${it.expected_qty}</span>` : ""}${it.written_off ? ` <span class="qty-tag short">−${it.written_off}</span>` : ""}${it.scanned_at ? `<div class="muted">${esc(dateTime(it.scanned_at))}</div>` : ""}</td>
        <td style="text-align:right;white-space:nowrap">${write ? (it.result === "pending"
          ? `<button class="btn sm" data-found>${icon("check")}${esc(t("inv_mark_found"))}</button>`
          : ["found", "moved", "labeled"].includes(it.result) ? `<button class="btn sm ghost" data-undo title="${esc(t("inv_undo"))}">${icon("undo")}</button>` : "") : ""}
          ${write && !it.asset.label_printed ? `<button class="btn sm ghost" data-print title="${esc(t("inv_reprint"))}">${icon("printer")}</button>` : ""}</td>
      </tr>`).join("") || `<tr><td colspan="6" class="empty">${esc(t("nothing_here"))}</td></tr>`;
    const rest = list.length - st.shown;
    view.querySelector("#more").innerHTML = rest > 0 ? `<button class="btn sm" id="showmore">${esc(t("inv_show_more", { n: rest }))}</button>` : "";
    view.querySelector("#showmore")?.addEventListener("click", () => { st.shown += PAGE; paintRows(); });
  };

  view.querySelector("#rows").addEventListener("click", async (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const it = byId.get(+tr.dataset.id);
    const btn = e.target.closest("button");
    if (!btn) { if (write) scanFor(it); else location.hash = `#/a/${tr.dataset.inv}?s=${s.id}`; return; }
    try {
      if (btn.hasAttribute("data-print")) { await printOne(it.asset); return; }
      const body = btn.hasAttribute("data-found") ? { result: "found", found_location: room() || it.expected_location || null } : { result: "pending" };
      const r = await api(`/inventory/sessions/${s.id}/items/${it.id}`, { method: "POST", body });
      byId.set(r.item.id, r.item);
      paintProgress(); paintRows();
    } catch (err) { toast(errText(err), "err"); }
  });
  view.querySelector("#q").addEventListener("input", debounce((e) => { st.q = e.target.value.trim(); st.shown = PAGE; paintRows(); }, 150));
  view.querySelector("#act").addEventListener("click", () => download(`/inventory/sessions/${s.id}/act.xlsx`, `INV-1_${s.number.replace("/", "-")}.xlsx`).catch((err) => toast(errText(err), "err")));
  view.querySelector("#finish")?.addEventListener("click", () => {
    const c = counts();
    const m = modal(`<h2>${esc(t("inv_finish"))}</h2><div style="margin-top:8px">${esc(t("inv_finish_confirm", { n: c.pending }))}</div>
      <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn success" id="go">${icon("check")}${esc(t("confirm"))}</button></div>`);
    m.el.querySelector("#go").addEventListener("click", async () => {
      try {
        await api(`/inventory/sessions/${s.id}/close`, { method: "POST" });
        m.close();
        await download(`/inventory/sessions/${s.id}/act.xlsx`, `INV-1_${s.number.replace("/", "-")}.xlsx`);
        ctx.rerender();
      } catch (err) { toast(errText(err), "err"); }
    });
  });
  paintProgress();
  paintRows();
  view.querySelector("#wedge input")?.focus();
  const asked = write && query.scan && [...byId.values()].find((x) => x.asset.inv_no === query.scan);
  if (asked) {                     // came from the re-check dialog by tapping a thing: scan it now, once
    history.replaceState(null, "", `#/inventory/s/${s.id}`);
    scanFor(asked);
  }
}
