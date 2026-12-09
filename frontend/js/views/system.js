// System status for the administrator: server, data size, backups, accounts, warnings, recent logins.
import { api, session } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { dateTime, errText, esc, icon, toast } from "../ui.js";

const size = (b) => {
  if (b == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = b;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
};
const uptime = (min) => (min >= 1440 ? `${Math.floor(min / 1440)} ${t("sys_days")} ` : "") + `${Math.floor((min % 1440) / 60)} ${t("sys_hours")} ${min % 60} ${t("sys_min")}`;

export async function render(view, _p, ctx) {
  const s = await api("/system/status");
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("sys_title")]);
  const kv = (k, v) => `<dt>${esc(k)}</dt><dd>${v}</dd>`;
  const kpi = (label, value, small, ico, grad) => `<div class="kpi glass"><div class="label"><span class="ico" style="background:${grad}">${icon(ico)}</span>${esc(label)}</div>
    <div class="value">${esc(value)}${small ? `<small>${esc(small)}</small>` : ""}</div></div>`;
  const b = s.backups;
  const level = { error: "error", warn: "warn", info: "info" };

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div><h1>${esc(t("sys_title"))}</h1><div class="sub">${esc(t("sys_sub"))}</div></div>
      <div class="actions">
        <a class="btn" href="#/units">${icon("train")}${esc(t("units"))}</a>
        <a class="btn primary" href="#/users">${icon("users")}${esc(t("users"))}</a>
      </div>
    </div>
    <div class="grid g-4">
      ${kpi(t("sys_server"), t("sys_ok"), "", "check", "linear-gradient(140deg,#34d399,#059669)")}
      ${kpi(t("sys_users_active"), s.users.active, `/ ${s.users.total}`, "users", "linear-gradient(140deg,#5a8dff,#2f6bff)")}
      ${kpi(t("sys_stations_profiles"), s.stations_with_profile, `/ ${s.stations}`, "train", "linear-gradient(140deg,#2dd4bf,#0d9488)")}
      ${kpi(t("sys_last_backup"), b.age_hours == null ? "—" : b.age_hours < 1 ? t("sys_just_now") : `${Math.round(b.age_hours)} ${t("sys_hours_ago")}`, "", "download", b.age_hours != null && b.age_hours <= 48 ? "linear-gradient(140deg,#a78bfa,#7c3aed)" : "linear-gradient(140deg,#f87171,#dc2626)")}
    </div>
    <div class="grid g-main">
      <div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_attention"))}</h3><span class="muted">${s.warnings.length}</span></div>
          <div class="checks">${s.warnings.map((w) => `<div class="check ${level[w.level]}"><span class="dot"></span><span>${esc(t("sys_w_" + w.code, w.params || {}))}</span></div>`).join("") || `<div class="check ok"><span class="dot"></span><span>${esc(t("sys_all_good"))}</span></div>`}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_locked"))}</h3><span class="muted">${s.users.locked.length}</span></div>
          ${s.users.locked.length ? `<div class="rows">${s.users.locked.map((u) => `<div class="row"><div class="grow"><b>${esc(u.full_name)}</b><small class="code">${esc(u.username)}</small></div>
            <button class="btn sm" data-unlock="${u.id}">${icon("lock")}${esc(t("sys_unlock"))}</button></div>`).join("")}</div>` : `<div class="empty">${esc(t("sys_none_locked"))}</div>`}
          <div class="muted" style="margin-top:8px">${esc(t("sys_logins_24h", { n: s.users.logins_24h, f: s.users.failed_24h }))}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_recent_logins"))}</h3></div>
          <div class="table-wrap"><table class="t"><thead><tr><th>${esc(t("date"))}</th><th>${esc(t("sys_user"))}</th><th>${esc(t("sys_role"))}</th><th>IP</th></tr></thead>
            <tbody>${s.recent_logins.map((r) => `<tr><td>${esc(dateTime(r.at))}</td><td>${esc(r.user)}</td><td>${esc(t("role_" + r.role))}</td><td class="code">${esc(r.ip || "—")}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">—</td></tr>`}</tbody></table></div>
        </div>
      </div>
      <div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_server"))}</h3></div>
          <dl class="kv">
            ${kv(t("sys_uptime"), esc(uptime(s.uptime_minutes)))}
            ${kv(t("sys_database"), `${esc(s.server.database)} · ${size(s.server.db_size)}`)}
            ${kv(t("sys_files"), size(s.server.data_size))}
            ${kv(t("sys_disk"), `${size(s.server.disk_free)} / ${size(s.server.disk_total)}`)}
            ${kv(t("sys_signature"), esc(s.server.signature_mode))}
            ${kv("PUBLIC_URL", esc(s.server.public_url || "—"))}
            ${kv("Python", esc(s.server.python))}
          </dl>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_backups"))}</h3></div>
          <dl class="kv">
            ${kv(t("sys_last_backup"), b.last_at ? `${esc(dateTime(b.last_at))} · ${size(b.last_size)}` : esc(t("sys_never")))}
            ${kv(t("sys_backup_count"), esc(b.count))}
            ${kv(t("sys_backup_folder"), `<span class="code">${esc(b.folder)}</span>`)}
          </dl>
          <div class="muted" style="margin-top:8px">${esc(t("sys_backup_hint"))}</div>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("sys_data"))}</h3></div>
          <dl class="kv">
            ${Object.entries(s.users.by_role).map(([r, n]) => kv(t("role_" + r), esc(n))).join("")}
            ${["station", "warehouse", "department", "facility"].map((k) => kv(t("k_" + k), esc(s.units[k] || 0))).join("")}
            ${kv(t("documents"), esc(s.documents.total))}
            ${kv(t("inventory"), esc(s.assets))}
          </dl>
        </div>
      </div>
    </div>
  </div>`;
  view.querySelectorAll("[data-unlock]").forEach((btn) => btn.addEventListener("click", async () => {
    try { await api(`/users/${btn.dataset.unlock}/unlock`, { method: "POST" }); toast(t("sys_unlocked"), "ok"); ctx.rerender(); }
    catch (err) { toast(errText(err), "err"); }
  }));
}
