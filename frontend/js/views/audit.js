import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { dateTime, esc } from "../ui.js";

export async function render(view, _p, ctx) {
  const rows = await api("/audit");
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("audit")]);
  view.innerHTML = `
  <div class="page">
    <div class="page-head"><div><h1>${esc(t("audit"))}</h1></div></div>
    <div class="card glass"><div class="table-wrap"><table class="t">
      <thead><tr><th>${esc(t("when"))}</th><th>${esc(t("who"))}</th><th>${esc(t("action"))}</th><th>${esc(t("object"))}</th><th>${esc(t("ip"))}</th><th></th></tr></thead>
      <tbody>${rows.map((r) => `<tr ${r.entity === "document" && r.entity_id ? `class="click" data-doc="${r.entity_id}"` : ""}>
        <td>${esc(dateTime(r.at))}</td><td>${esc(r.user || "—")}</td><td><span class="badge plain">${esc(r.action)}</span></td>
        <td>${esc(r.entity)}${r.entity_id ? ` #${r.entity_id}` : ""}</td><td class="code">${esc(r.ip || "")}</td>
        <td class="muted">${esc(r.data ? JSON.stringify(r.data).slice(0, 120) : "")}</td></tr>`).join("")}</tbody>
    </table></div></div>
  </div>`;
  view.querySelectorAll("tr[data-doc]").forEach((tr) => tr.addEventListener("click", () => { location.hash = `#/doc/${tr.dataset.doc}`; }));
}
