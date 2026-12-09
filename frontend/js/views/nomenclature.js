import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { debounce, errText, esc, icon, modal, toast } from "../ui.js";

export async function render(view, _p, ctx) {
  setCrumbs([session.org.short_name, t("nomenclature")]);
  const canAdd = ["chief_accountant", "accountant"].includes(session.user.role);
  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("nomenclature"))}</h1></div>
      <div class="actions">${canAdd ? `<button class="btn primary" id="add">${icon("plus")}${esc(t("new_material"))}</button>` : ""}</div>
    </div>
    <div class="toolbar"><label class="search glass">${icon("search")}<input id="q" placeholder="${esc(t("search"))}"></label></div>
    <div class="card glass"><div class="table-wrap" id="list"><div class="spin"></div></div></div>
  </div>`;
  const load = async (q = "") => {
    const items = await api(`/nomenclature?q=${encodeURIComponent(q)}`);
    if (!ctx.isCurrent()) return;
    view.querySelector("#list").innerHTML = `<table class="t">
      <thead><tr><th>${esc(t("c_code"))}</th><th>${esc(t("c_name"))}</th><th>${esc(t("c_unit"))}</th><th>${esc(t("c_account"))}</th><th>${esc(t("category"))}</th><th>${esc(t("ikpu"))}</th><th class="num">${esc(t("wear_months"))}</th></tr></thead>
      <tbody>${items.map((n) => `<tr><td class="code">${esc(n.code)}</td><td>${esc(n.name)}</td><td>${esc(n.unit_name)}${n.unit_code ? ` <span class="muted">(${esc(n.unit_code)})</span>` : ""}</td>
        <td class="code">${esc(n.account)}</td><td>${esc(n.category || "—")}</td><td class="code">${esc(n.ikpu || "—")}</td><td class="num">${n.wear_months ?? "—"}</td></tr>`).join("")}</tbody></table>`;
  };
  view.querySelector("#q").addEventListener("input", debounce((e) => load(e.target.value.trim())));
  view.querySelector("#add")?.addEventListener("click", () => modal(`
    <h2>${esc(t("new_material"))}</h2>
    <form id="nf" class="grid g-2" style="margin-top:14px">
      <div class="field"><label>${esc(t("c_code"))}</label><input class="input" name="code" required></div>
      <div class="field"><label>${esc(t("c_account"))}</label><select class="input" name="account">${session.meta.accounts.map((a) => `<option>${a}</option>`).join("")}</select></div>
      <div class="field" style="grid-column:1/-1"><label>${esc(t("c_name"))}</label><input class="input" name="name" required></div>
      <div class="field"><label>${esc(t("c_unit"))}</label><input class="input" name="unit_name" required placeholder="шт"></div>
      <div class="field"><label>ОКЕИ</label><input class="input" name="unit_code" placeholder="796"></div>
      <div class="field"><label>${esc(t("category"))}</label><input class="input" name="category"></div>
      <div class="field"><label>${esc(t("wear_months"))}</label><input class="input" name="wear_months" type="number" min="1" max="120"></div>
      <div class="field" style="grid-column:1/-1"><label>${esc(t("ikpu"))}</label><input class="input" name="ikpu"></div>
    </form>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="nsave">${esc(t("save"))}</button></div>
  `, {
    onMount: (el, close) => el.querySelector("#nsave").addEventListener("click", async () => {
      const f = Object.fromEntries(new FormData(el.querySelector("#nf")));
      for (const k of Object.keys(f)) if (f[k] === "") f[k] = null;
      if (f.wear_months) f.wear_months = +f.wear_months;
      try { await api("/nomenclature", { method: "POST", body: f }); close(); toast(t("saved"), "ok"); load(); }
      catch (err) { toast(errText(err), "err"); }
    }),
  }));
  await load();
}
