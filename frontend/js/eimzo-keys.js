// "My E-IMZO keys": what this computer's E-IMZO offers this site — the program, the site's API key and the keys
// (ERI certificates) with their owner, organisation, TIN and validity. Nothing leaves the browser.
import { session } from "./api.js";
import { t } from "./i18n.js";
import { date, esc, icon, modal } from "./ui.js";
import * as eimzo from "./eimzo.js";

export function eimzoKeysDialog() {
  modal(`<h2>${esc(t("ek_title"))}</h2><div class="muted">${esc(t("ek_sub"))}</div><div id="ek-body" style="margin-top:14px"><div class="spin"></div></div>`, {
    wide: true,
    onMount: async (el, close) => {
      const sig = session.meta?.signature || {};
      const st = await eimzo.status(sig.api_keys);
      const row = (ok, title, text) => `<div class="check ${ok === true ? "ok" : ok === false ? "error" : "warn"}"><span class="dot"></span>
        <span><b>${esc(title)}</b> — ${esc(text)}</span></div>`;
      const now = new Date();
      const certs = st.certs.map((c) => ({ ...c, ok: !c.info.validTo || c.info.validTo > now }));
      el.querySelector("#ek-body").innerHTML = `
        <div class="ek-checks">
          ${row(st.running, t("ek_program"), st.running ? t("ek_running", { v: st.version || "?" }) : t("ek_not_running"))}
          ${st.running ? row(st.apikey, t("ek_apikey"), st.apikey ? t("ek_apikey_ok", { d: location.hostname }) : st.apikey === false ? t("ek_apikey_missing", { d: location.hostname }) : t("ek_apikey_unknown", { e: st.error || "" })) : ""}
          ${st.apikey ? row(certs.some((c) => c.ok) ? true : false, t("ek_keys"), certs.length ? t("ek_keys_n", { n: certs.length, ok: certs.filter((c) => c.ok).length }) : t("ek_keys_none")) : ""}
        </div>
        ${certs.length ? `<div class="table-wrap" style="margin-top:14px"><table class="t"><thead><tr><th>${esc(t("ek_owner"))}</th><th>${esc(t("ek_org"))}</th>
          <th>${esc(t("ek_tin"))}</th><th>${esc(t("ek_pinfl"))}</th><th>${esc(t("ek_valid"))}</th><th>${esc(t("ek_where"))}</th><th></th></tr></thead>
          <tbody>${certs.map((c) => `<tr><td><b>${esc(c.info.cn || "—")}</b></td><td>${esc(c.info.org || "—")}</td><td class="code">${esc(c.info.tin || "—")}</td>
            <td class="code">${esc(c.info.pinfl || "—")}</td><td>${c.info.validTo ? esc(date(c.info.validTo.toISOString())) : "—"}</td>
            <td class="code">${esc((c.disk || "") + (c.path ? c.path + "\\\\" : "") + (c.name || ""))}</td>
            <td><span class="badge ${c.ok ? "st-approved" : "st-rejected"}">${esc(t(c.ok ? "ek_ok" : "ek_expired"))}</span></td></tr>`).join("")}</tbody></table></div>` : ""}
        ${!st.running ? `<div class="muted" style="margin-top:12px">${esc(t("ek_install"))} <a href="https://e-imzo.uz" target="_blank" rel="noopener">e-imzo.uz</a></div>` : ""}
        ${st.apikey === false ? `<div class="muted" style="margin-top:12px">${esc(t("ek_apikey_how"))}</div>` : ""}
        <div class="foot"><button class="btn" id="ek-again">${icon("key")}${esc(t("ek_again"))}</button><button class="btn primary" data-close>${esc(t("close"))}</button></div>`;
      el.querySelector("#ek-again").addEventListener("click", () => { close(); eimzoKeysDialog(); });
      el.querySelector("[data-close]").addEventListener("click", close);
    },
  });
}
