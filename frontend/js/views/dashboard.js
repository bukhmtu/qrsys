import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { getLang, t } from "../i18n.js";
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

// one line per document for the home page's narrow columns: the status goes under the title, the amount stays right
function miniRow(d) {
  const who = d.doc_type === "requisition" ? d.unit?.name : d.counterparty?.name;
  return `<a class="row dash-row" href="#/doc/${d.id}">
    <div class="doc-ico t-${d.doc_type}">${icon(TYPE_ICON[d.doc_type])}</div>
    <div class="grow"><b>${esc(t(d.doc_type))} № ${esc(d.number)}</b><small>${badge(d.status)}<span>${esc(date(d.doc_date))} · ${esc(who || "—")}</span></small></div>
    <div class="amt">${money(d.total)}</div>
  </a>`;
}

// the banner's picture: a QR code drawn from a fixed seed, so it looks the same on every visit
let qrDeco = "";
function bannerQr() {
  if (qrDeco) return qrDeco;
  const N = 21, M = 8;
  let seed = 4242;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  const fin = (r, c) => (r < 7 && c < 7) || (r < 7 && c >= N - 7) || (r >= N - 7 && c < 7);
  let d = "";
  for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) if (!fin(r, c) && rnd() < 0.46) d += `M${c * M + 1} ${r * M + 1}h6v6h-6z`;
  const f = (r, c) => `<rect x="${c * M + 4}" y="${r * M + 4}" width="${6 * M - 0}" height="${6 * M}" rx="9" stroke-width="8"/><rect x="${c * M + 17}" y="${r * M + 17}" width="22" height="22" rx="5" fill="#fff" stroke="none"/>`;
  qrDeco = `<svg class="dash-qr" viewBox="0 0 168 168" fill="none" aria-hidden="true"><path class="dash-qr-m" d="${d}" fill="#7fdcc2"/><g stroke="#fff">${f(0, 0)}${f(0, N - 7)}${f(N - 7, 0)}</g></svg>`;
  return qrDeco;
}

const QUEUE_SHOWN = 5;
// browsers often lack Uzbek date names, so they are spelled out here; Russian comes from the browser
const UZ_DAYS = ["yakshanba", "dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba"];
const UZ_MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];
function todayText(now = new Date()) {
  if (getLang() === "ru") return now.toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" });
  return `${UZ_DAYS[now.getDay()]}, ${now.getDate()}-${UZ_MONTHS[now.getMonth()]}`;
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
  const name = u.full_name.split(" ").slice(-1)[0];
  const hour = new Date().getHours();
  const greet = t(hour < 11 ? "greet_morning" : hour < 18 ? "greet_day" : "greet_evening");
  const today = todayText();
  const q = d.my_queue;
  const inv = station ? [] : d.invoices_waiting;
  const lead = [q.length ? t("dash_waiting", { n: `<b>${q.length}</b>` }) : esc(t("all_done")), inv.length ? esc(t("dash_inv", { n: inv.length })) : ""].filter(Boolean).join(" · ");
  const totalUnits = Object.values(d.units).reduce((a, b) => a + b, 0);
  const tile = (ico, label, value, unit) => `<div class="dash-tile"><div class="l">${icon(ico)}${esc(label)}</div><div class="v">${value}${unit ? `<small>${esc(unit)}</small>` : ""}</div></div>`;
  const tiles = [
    seesStock ? tile("wallet", t("stock_value"), shortMoney(d.stock_value), t("sum")) : "",
    tile("arrowout", t("issued_month"), shortMoney(d.issued_this_month), t("sum")),
    tile("clock", t("pending_sign"), q.length, ""),
    !station ? tile("train", t("stations_count"), d.units.station || 0, `/ ${totalUnits}`) : "",
  ].filter(Boolean);
  const unitTiles = [["station", "train"], ["warehouse", "warehouse"], ["department", "building"], ["facility", "box"]].map(([k, ic]) => `
    <a class="dash-unit" href="#/units?kind=${k}"><span class="doc-ico k-${k}">${icon(ic)}</span><div><b>${d.units[k] || 0}</b><small>${esc(t("k_" + k))}</small></div></a>`).join("");

  view.innerHTML = `
  <div class="page">
    <section class="dash-hero">
      ${bannerQr()}
      <div class="dash-hero-top">
        <div>
          <div class="dash-date">${esc(today)}</div>
          <h1>${esc(greet)}, ${esc(name)}</h1>
          <div class="dash-lead">${lead}</div>
        </div>
        <div class="dash-actions">
          ${canReq ? `<button class="btn dash-main" data-new="requisition">${icon("plus")}${esc(t("new_requisition"))}</button>` : ""}
          ${canRec ? `<a class="btn dash-ghost" href="#/import?kind=receipt">${icon("upload")}${esc(t("rec_upload"))}</a><button class="btn dash-ghost" data-new="receipt">${icon("plus")}${esc(t("new_receipt"))}</button>` : ""}
          ${station && u.unit ? `<a class="btn dash-ghost" href="#/units/${u.unit.id}">${icon("box")}${esc(t("my_materials"))}</a>` : ""}
        </div>
      </div>
      <div class="dash-tiles n${tiles.length}">${tiles.join("")}</div>
      <div class="dash-org">${esc(session.org.name)}</div>
    </section>

    <div class="dash-cols${station ? " two" : ""}">
      <div class="card glass">
        <div class="card-head"><h3>${esc(t("my_queue"))}</h3>${q.length ? `<span class="dash-count">${q.length}</span>` : ""}</div>
        <div class="rows" id="dash-queue">${q.length ? q.slice(0, QUEUE_SHOWN).map(miniRow).join("") : `<div class="empty">${icon("check")}<div>${esc(t("all_done"))}</div></div>`}</div>
        ${q.length > QUEUE_SHOWN ? `<button class="dash-more" id="dash-more">${esc(t("dash_more", { n: q.length - QUEUE_SHOWN }))}</button>` : ""}
      </div>
      <div class="card glass">
        <div class="card-head"><h3>${esc(t("recent"))}</h3></div>
        <div class="rows">${d.recent.slice(0, 6).map(miniRow).join("") || `<div class="empty">${esc(t("nothing_here"))}</div>`}</div>
      </div>
      ${station ? "" : `<div class="dash-side">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("invoices_waiting"))}</h3>${inv.length ? `<span class="dash-count warn">${inv.length}</span>` : ""}</div>
          <div class="rows">${inv.map(miniRow).join("") || `<div class="empty">${esc(t("nothing_here"))}</div>`}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("units"))}</h3><span class="muted">${totalUnits}</span></div>
          <div class="dash-units">${unitTiles}</div>
        </div>
      </div>`}
    </div>
  </div>`;
  view.querySelectorAll("[data-new]").forEach((b) => b.addEventListener("click", () => createDoc(b.dataset.new)));
  view.querySelector("#dash-more")?.addEventListener("click", (e) => {
    view.querySelector("#dash-queue").insertAdjacentHTML("beforeend", q.slice(QUEUE_SHOWN).map(miniRow).join(""));
    e.currentTarget.remove();
  });
}
