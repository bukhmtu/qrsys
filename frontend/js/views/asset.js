// Asset card (what a scan opens), new-asset form with live label preview, and the scan page.
import { api, session, upload } from "../api.js";
import { setCrumbs } from "../app.js";
import { t } from "../i18n.js";
import { assetMeta, canWriteAssets, labelHtml, printAndRecord, qrSvg } from "../labels.js";
import { photoButtons, scannerBlock, wirePhoto } from "../scanner.js";
import { dateTime, errText, esc, icon, modal, money, toast } from "../ui.js";
import { resBadge, statusBadge } from "./inventory.js";
import { writeOffDialog } from "./writeoff.js";

const SPEC_ORDER = ["cpu", "ram_gb", "storage_gb", "screen", "battery", "os", "printer_type", "connection", "ip", "mac", "internet", "internet_type"];

export async function render(view, params, ctx) {
  if (params.page === "new") return renderNew(view, params, ctx);
  if (params.page === "scan") return renderScan(view, params, ctx);
  return renderCard(view, params, ctx);
}

// ------------------------------------------------------------------ card

async function renderCard(view, { inv, query }, ctx) {
  let a;
  try {
    a = await api(`/assets/${encodeURIComponent(inv)}`);
  } catch (err) {
    if (err.code !== "asset_not_found") throw err;
    setCrumbs([session.org.short_name, t("inventory"), inv]);
    view.innerHTML = `<div class="page"><div class="card glass empty">${esc(t("inv_not_found", { code: inv }))}
      ${canWriteAssets() ? `<div style="margin-top:16px"><a class="btn primary" href="#/inventory/new">${icon("plus")}${esc(t("inv_new_asset"))}</a></div>` : ""}</div></div>`;
    return;
  }
  if (!ctx.isCurrent()) return;
  const meta = await assetMeta();
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("inventory"), a.inv_no]);
  const write = canWriteAssets();
  const sid = query.s || a.open_item?.session_id;
  const it = a.open_item;
  const deptMoved = !!(it && it.found_department && a.department && it.found_department !== a.department);
  const moved = deptMoved || !!(it && it.found_location && a.location && it.found_location.toLowerCase() !== a.location.toLowerCase());
  const setRoom = !moved && !!(it && it.found_location && !a.location);
  const newPlace = it ? (it.found_location || it.found_department) : "";

  view.innerHTML = `
  <div class="page">
    ${query.s ? `<div><a class="btn sm ghost" href="#/inventory/s/${esc(query.s)}">${icon("arrowleft")}${esc(t("inv_go_session"))}</a></div>` : ""}
    <div class="card glass hero">
      <div class="qr"><img src="/api/qr/${encodeURIComponent(a.inv_no)}.svg" alt="QR ${esc(a.inv_no)}"></div>
      <div>
        <div class="code">${esc(a.inv_no)}</div>
        <h1>${esc(a.name)}</h1>
        <div class="muted">${esc([t("cat_" + a.category), a.brand_model && a.brand_model !== a.name ? a.brand_model : "", a.serial ? "S/N " + a.serial : ""].filter(Boolean).join(" · "))}</div>
        <div class="where">${icon("pin").replace("<svg", '<svg width="15" height="15"')}
          <span>${esc(t("inv_expected"))}: <b>${esc([a.department, a.location].filter(Boolean).join(" · ") || "—")}</b></span>
          ${moved ? `<span class="now">· ${esc(t("inv_now"))}: <b>${esc([deptMoved ? it.found_department : "", it.found_location].filter(Boolean).join(" · "))}</b></span>` : ""}
        </div>
        <div class="badges">${statusBadge(a.status)}${a.label_printed ? `<span class="badge st-accepted">${esc(t("inv_labeled"))}</span>` : `<span class="badge st-draft">${esc(t("inv_unlabeled"))}</span>`}</div>
      </div>
      <div></div>
    </div>
    ${it ? `<div class="banner rs-${esc(it.result)}">
      <span class="cell-ico">${icon("qr")}</span>
      <div class="grow"><b>${esc(t("inv_in_session", { n: it.session_number }))}</b> ${resBadge(it.result)}
        <small>${esc(it.session_department || t("inv_scope_all"))}${it.scanned_at ? ` · ${esc(dateTime(it.scanned_at))}${it.scanned_by ? " · " + esc(it.scanned_by) : ""}` : ""}</small>
        ${moved ? `<small>${esc(t("inv_location_hint"))}</small>` : ""}</div>
      ${write && it.result === "pending" ? `<button class="btn success" id="found">${icon("check")}${esc(t("inv_mark_found"))}</button>` : ""}
      ${write && (moved || setRoom) ? `<button class="btn primary" id="apply">${icon("pin")}${esc(t(moved ? "inv_found_update" : "inv_set_room", { room: newPlace }))}</button>` : ""}
    </div>` : ""}
    <div class="grid g-main">
      <div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("a_specs"))}</h3>${write ? `<button class="btn sm" id="edit" style="margin-left:auto">${icon("pen")}${esc(t("inv_edit"))}</button>` : ""}</div>
          <dl class="kv">
            ${a.qty > 1 ? kv(t("a_qty"), t("pcs", { n: a.qty })) : ""}${kv(t("a_department"), a.department)}${a.unit ? kv(t("a_unit"), a.unit.name) : ""}${kv(t("a_location"), a.location)}${kv(t("a_responsible"), a.responsible)}
            ${kv(t("a_year_in"), a.year_in)}${kv(t("a_receipt_doc"), a.receipt_doc)}
            ${kv(t("a_account"), a.account ? `${a.account} — ${t("acc_" + a.account) !== "acc_" + a.account ? t("acc_" + a.account) : ""}` : "")}
            ${kv(t("a_initial_value"), a.initial_value != null ? money(a.initial_value) : "")}${kv(t("a_residual_value"), a.residual_value != null ? money(a.residual_value) : "")}
            ${a.depreciation ? kv(t("dep_title"), `${t("dep_life_n", { n: a.depreciation.life_years, r: a.depreciation.rate })} · ${t("dep_accumulated")}: ${money(a.depreciation.accumulated)} · ${t("dep_net")}: ${money(a.depreciation.net)}${a.depreciation.fully ? " · " + t("dep_fully") : ""}`) : ""}
            ${kv(t("a_serial"), a.serial)}${kv(t("a_ext_inv_no"), a.ext_inv_no)}
            ${kv(t("a_last_inventory"), a.last_inventory ? `№ ${a.last_inventory.number} · ${dateTime(a.last_inventory.at)} · ${t("res_" + a.last_inventory.result)}` : "")}
            ${(a.inventories || []).length > 1 ? `<dt>${esc(t("rc_dates"))}</dt><dd>${a.inventories.map((x) => `${esc(dateTime(x.at))} <span class="muted">№ ${esc(x.number)} · ${esc(t("res_" + x.result))}</span>`).join("<br>")}</dd>` : ""}
            ${SPEC_ORDER.filter((k) => a.specs[k]).map((k) => kv(t("spec_" + k), a.specs[k])).join("")}
            ${a.notes ? kv(t("a_notes"), a.notes) : ""}
          </dl>
        </div>
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("inv_history"))}</h3><span class="muted">${a.events.length}</span></div>
          <ul class="timeline">${a.events.map(eventLi).join("")}</ul>
        </div>
      </div>
      <div class="grid">
        ${write ? `<div class="card glass"><div class="actlist">
          <button class="btn" id="status">${icon("sparkle")}${esc(t("inv_change_status"))}</button>
          <button class="btn" id="print">${icon("printer")}${esc(t("inv_reprint"))}</button>
          ${photoButtons()}
          <button class="btn" id="note">${icon("chat")}${esc(t("inv_add_note"))}</button>
          ${a.status !== "written_off" ? `<button class="btn danger" id="writeoff">${icon("trash")}${esc(t("wo_button"))}</button>` : ""}
        </div></div>` : ""}
        <div class="card glass"><div class="photo" id="ph">${a.has_photo ? `<div class="spin"></div>` : `${icon("image").replace("<svg", '<svg width="32" height="32"')}`}</div></div>
        <div class="card glass"><div class="card-head"><h3>${esc(t("inv_label_preview"))}</h3><span class="muted">50×30</span></div>
          <div class="lbl-stage sm" id="lbl"></div></div>
      </div>
    </div>
  </div>`;

  qrSvg(a.inv_no).then((svg) => { const el = view.querySelector("#lbl"); if (el) el.innerHTML = labelHtml(a, svg, meta); }).catch(() => {});
  if (a.has_photo) {
    api(`/assets/${encodeURIComponent(a.inv_no)}/photo`, { raw: true }).then((r) => r.blob()).then((b) => {
      const el = view.querySelector("#ph");
      if (el) el.innerHTML = `<img alt="" src="${URL.createObjectURL(b)}">`;
    }).catch(() => {});
  }
  const reload = () => ctx.rerender();
  const run = async (fn) => { try { await fn(); reload(); } catch (err) { toast(errText(err), "err"); } };
  view.querySelector("#found")?.addEventListener("click", () => run(() => api(`/inventory/sessions/${it.session_id}/items/${it.id}`, { method: "POST", body: { result: "found" } })));
  view.querySelector("#apply")?.addEventListener("click", () => run(() => api(`/inventory/sessions/${it.session_id}/items/${it.id}`, { method: "POST", body: { apply_location: true } })));
  view.querySelector("#print")?.addEventListener("click", () => {
    // one label: every piece has its own number and QR, so a label is never printed for two things
    const m = modal(`<h2>${esc(t("inv_reprint"))}</h2><div class="muted">${esc(t("inv_label_size"))}</div>
      <div class="lbl-stage" style="margin-top:14px" id="pv"></div>
      <div class="check info" style="margin-top:14px"><span class="dot"></span><span>${esc(t("inv_one_label"))}</span></div>
      <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("printer")}${esc(t("confirm"))}</button></div>`);
    qrSvg(a.inv_no).then((svg) => { m.el.querySelector("#pv").innerHTML = labelHtml(a, svg, meta); });
    m.el.querySelector("#go").addEventListener("click", () => { m.close(); run(() => printAndRecord([a])); });
  });
  view.querySelector("#writeoff")?.addEventListener("click", () => writeOffDialog(a, { onDone: () => reload() }));
  view.querySelector("#status")?.addEventListener("click", () => {
    const m = modal(`<h2>${esc(t("inv_change_status"))}</h2>
      <div class="seg wide" id="sg" style="margin-top:14px">${meta.statuses.map((s) => `<button data-s="${s}" class="${a.status === s ? "on" : ""}">${esc(t("as_" + s))}</button>`).join("")}</div>
      <div class="field" style="margin-top:14px"><label>${esc(t("a_notes"))}</label><input class="input" id="sn"></div>
      <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`);
    let val = a.status;
    m.el.querySelectorAll("#sg button").forEach((b) => b.addEventListener("click", () => { val = b.dataset.s; m.el.querySelectorAll("#sg button").forEach((x) => x.classList.toggle("on", x === b)); }));
    m.el.querySelector("#go").addEventListener("click", () => {
      const note = m.el.querySelector("#sn").value.trim();
      m.close();
      run(async () => {
        await api(`/assets/${encodeURIComponent(a.inv_no)}`, { method: "PATCH", body: { status: val } });
        if (note) await api(`/assets/${encodeURIComponent(a.inv_no)}/note`, { method: "POST", body: { text: note } });
      });
    });
  });
  view.querySelector("#note")?.addEventListener("click", () => {
    const m = modal(`<h2>${esc(t("inv_add_note"))}</h2><textarea class="input" id="tx" rows="4" style="margin-top:12px"></textarea>
      <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`);
    m.el.querySelector("#go").addEventListener("click", () => {
      const text = m.el.querySelector("#tx").value.trim();
      if (!text) return;
      m.close();
      run(() => api(`/assets/${encodeURIComponent(a.inv_no)}/note`, { method: "POST", body: { text } }));
    });
  });
  const pb = view.querySelector(".actlist .photo-btns");
  if (pb) wirePhoto(pb, (f) => run(async () => upload(`/assets/${encodeURIComponent(a.inv_no)}/photo`, { file: await shrink(f) })));
  view.querySelector("#edit")?.addEventListener("click", () => {
    const m = modal(`<h2>${esc(t("inv_edit"))} · <span class="code">${esc(a.inv_no)}</span></h2>
      <div style="margin-top:14px">${formFields(a, meta)}</div>
      <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn primary" id="go">${icon("check")}${esc(t("save"))}</button></div>`, { wide: true });
    m.el.querySelector("#go").addEventListener("click", async () => {
      try {
        await api(`/assets/${encodeURIComponent(a.inv_no)}`, { method: "PATCH", body: readForm(m.el, a) });
        m.close();
        toast(t("inv_saved"), "ok");
        reload();
      } catch (err) { toast(errText(err), "err"); }
    });
  });
  if (sid) view.dataset.session = sid;
}

const kv = (k, v) => `<dt>${esc(k)}</dt><dd>${v === null || v === undefined || v === "" ? `<span class="muted">—</span>` : esc(v)}</dd>`;

function eventLi(e) {
  const d = e.data || {};
  let what = "";
  const ch = (x) => `${x.from || "—"} → ${x.to || "—"}`;
  if (e.kind === "moved") what = Object.entries(d).filter(([k]) => k !== "act").map(([k, v]) => `${t("a_" + k)}: ${ch(v)}`).concat(d.act ? [t("mv_act_n", { n: d.act })] : []).join("; ");
  else if (e.kind === "status") what = `${t("as_" + d.from)} → ${t("as_" + d.to)}`;
  else if (e.kind === "updated") what = Object.entries(d).map(([k, v]) => `${t("a_" + k) !== "a_" + k ? t("a_" + k) : k}: ${ch(v)}`).join("; ");
  else if (e.kind === "found") what = [d.session ? `№ ${d.session}` : "", d.result ? t("res_" + d.result) : "", d.location || ""].filter(Boolean).join(" · ");
  else if (e.kind === "note") what = d.text;
  else if (e.kind === "label") what = `${t("inv_copies")}: ${d.copies || 1}`;
  else if (e.kind === "missing") what = d.session ? `№ ${d.session}` : "";
  else if (e.kind === "imported") what = d.source || "";
  else if (e.kind === "counted") what = [d.session ? `№ ${d.session}` : "", t("cnt_of", { n: d.counted, of: d.expected })].filter(Boolean).join(" · ");
  else if (e.kind === "written_off") what = [t("pcs", { n: d.qty }), d.reason ? t("wo_" + d.reason) : "", d.left ? t("wo_left", { n: d.left }) : "",
    d.session ? `№ ${d.session}` : "", d.note || ""].filter(Boolean).join(" · ");
  return `<li class="ev-${esc(e.kind)}"><div><b>${esc(t("inv_ev_" + e.kind))}</b></div>
    <div class="when">${esc(dateTime(e.at))}${e.user ? " · " + esc(e.user) : ""}</div>${what ? `<div class="what">${esc(what)}</div>` : ""}</li>`;
}

// ------------------------------------------------------------------ form (new + edit)

function formFields(a, meta) {
  const v = (k) => esc(a[k] ?? "");
  const cats = Object.keys(meta.categories);
  return `
  <div class="grid g-2" style="gap:14px 18px">
    <div class="field" style="grid-column:1/-1"><label>${esc(t("a_name"))}</label><input class="input" name="name" value="${v("name")}" placeholder="HP ProDesk 400 G7" required></div>
    <div class="field"><label>${esc(t("a_category"))}</label><select class="input" name="category">${cats.map((c) => `<option value="${c}" ${a.category === c ? "selected" : ""}>${esc(t("cat_" + c))}</option>`).join("")}</select></div>
    <div class="field"><label>${esc(t("a_serial"))}</label><input class="input" name="serial" value="${v("serial")}" autocapitalize="characters"></div>
    <div class="field"><label>${esc(t("a_department"))}</label><input class="input" name="department" value="${v("department")}" list="deps"><datalist id="deps">${meta.departments.map((d) => `<option value="${esc(d)}">`).join("")}</datalist></div>
    <div class="field"><label>${esc(t("a_location"))}</label><input class="input" name="location" value="${v("location")}" placeholder="205"></div>
    <div class="field"><label>${esc(t("a_year_in"))}</label><input class="input" name="year_in" type="number" min="1950" max="2100" value="${v("year_in")}"></div>
    <div class="field"><label>${esc(t("a_receipt_doc"))}</label><input class="input" name="receipt_doc" value="${v("receipt_doc")}" placeholder="M-4 № 1608"></div>
    <div class="field"><label>${esc(t("a_initial_value"))}</label><input class="input" name="initial_value" inputmode="decimal" value="${v("initial_value")}"></div>
    <div class="field"><label>${esc(t("a_useful_life"))}</label><input class="input" name="useful_life" type="number" min="1" max="100" value="${v("useful_life")}" placeholder="${esc(t("a_useful_life_default", { n: a.life_years || 5 }))}"></div>
    <div class="field"><label>${esc(t("a_account"))}</label><select class="input" name="account">${meta.accounts.map((c) => `<option value="${c}" ${(a.account || meta.categories[a.category || "computer"]) === c ? "selected" : ""}>${c} — ${esc(t("acc_" + c))}</option>`).join("")}</select></div>
    <div class="field"><label>${esc(t("a_responsible"))}</label><input class="input" name="responsible" value="${v("responsible")}"></div>
    <div class="field"><label>${esc(t("a_brand_model"))}</label><input class="input" name="brand_model" value="${v("brand_model")}"></div>
    <div class="field" style="grid-column:1/-1"><label>${esc(t("a_status"))}</label>
      <div class="seg wide" data-status>${meta.statuses.filter((s) => s !== "written_off" || a.status === "written_off").map((s) => `<button type="button" data-s="${s}" class="${(a.status || "working") === s ? "on" : ""}">${esc(t("as_" + s))}</button>`).join("")}</div></div>
  </div>`;
}

function readForm(el, base = {}) {
  const val = (n) => el.querySelector(`[name="${n}"]`).value.trim();
  const out = {};
  for (const n of ["name", "category", "serial", "department", "location", "receipt_doc", "account", "responsible", "brand_model"]) out[n] = val(n) || null;
  out.year_in = val("year_in") ? +val("year_in") : null;
  out.useful_life = val("useful_life") ? +val("useful_life") : null;
  const iv = val("initial_value").replace(/\s/g, "").replace(",", ".");
  out.initial_value = iv ? iv : null;
  out.status = el.querySelector("[data-status] .on")?.dataset.s || base.status || "working";
  if (base.inv_no) {             // edit: send only what changed
    for (const k of Object.keys(out)) if (String(out[k] ?? "") === String(base[k] ?? "")) delete out[k];
  }
  return out;
}

function wireStatusSeg(el, onChange) {
  el.querySelectorAll("[data-status] button").forEach((b) => b.addEventListener("click", () => {
    el.querySelectorAll("[data-status] button").forEach((x) => x.classList.toggle("on", x === b));
    onChange?.();
  }));
}

/** Downscale a camera photo before upload (phones produce 4–12 MB images). */
export async function shrink(file, max = 1600) {
  if (!file.type.startsWith("image/") || file.size < 600 * 1024) return file;
  try {
    const bmp = await createImageBitmap(file);
    const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * k);
    c.height = Math.round(bmp.height * k);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.85));
    return blob ? new File([blob], "photo.jpg", { type: "image/jpeg" }) : file;
  } catch { return file; }
}

// ------------------------------------------------------------------ new asset (tablet form B)

async function renderNew(view, { query }, ctx) {
  const meta = await assetMeta(true);
  const sess = query.session ? await api(`/inventory/sessions/${query.session}`).catch(() => null) : null;
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("inventory"), t("inv_new_asset")]);
  if (!canWriteAssets()) { view.innerHTML = `<div class="card glass empty">${esc(t("e_forbidden") !== "e_forbidden" ? t("e_forbidden") : "403")}</div>`; return; }
  const room = sess ? sessionStorage.getItem(`qrsys.room.${sess.id}`) || "" : "";
  const draft = { category: "computer", status: "working", department: sess?.department || "", location: room, year_in: new Date().getFullYear() };
  let count = 1;                 // identical pieces: each gets its own inventory number and QR
  let photo = null;

  view.innerHTML = `
  <div class="page">
    <div class="page-head">
      <div>${sess ? `<div class="muted"><a href="#/inventory/s/${sess.id}">${esc(t("inv_in_session", { n: sess.number }))}</a></div>` : ""}<h1>${esc(t("inv_new_asset"))}</h1>
        <div class="sub">${esc(sess ? t("inv_registered_in", { n: sess.number }) : t("inv_auto_no"))}</div></div>
    </div>
    <div class="grid g-main">
      <form class="card glass" id="f" autocomplete="off">
        <div class="photo-pick" style="margin-bottom:18px">
          <button type="button" class="thumb" id="thumb" data-photo-cam title="${esc(t("ph_take"))}">${icon("camera")}</button>
          <div><b>${esc(t("a_photo"))}</b><div class="muted">${esc(t("inv_take_photo"))}</div><div style="margin-top:8px">${photoButtons("sm")}</div></div>
        </div>
        ${formFields(draft, meta)}
      </form>
      <div class="grid">
        <div class="card glass">
          <div class="card-head"><h3>${esc(t("inv_label_preview"))}</h3><span class="muted">50×30 mm</span></div>
          <div class="lbl-stage" id="pv"></div>
          <div class="muted" style="margin-top:12px">${esc(t("inv_label_size"))}</div>
          <div style="display:flex;align-items:center;gap:12px;margin-top:14px"><span>${esc(t("inv_qty"))}</span>
            <div class="stepper"><button type="button" data-d="-1">−</button><input id="cp" class="cell" inputmode="numeric" value="1" style="width:64px;text-align:center"><button type="button" data-d="1">+</button></div></div>
          <label class="toggle" id="olw" style="display:none;margin-top:10px"><input type="checkbox" id="ol"> <span>${esc(t("set_one_label"))}</span></label>
          <div class="muted" id="qh" style="margin-top:8px;font-size:13px">${esc(t("inv_qty_hint"))}</div>
          <div class="sep"></div>
          <div class="actlist">
            <button class="btn primary" id="saveprint" style="justify-content:center">${icon("printer")}${esc(t("inv_save_print"))}</button>
            <button class="btn" id="save" style="justify-content:center">${icon("check")}${esc(t("inv_save_only"))}</button>
          </div>
          <div class="check info" style="margin-top:14px"><span class="dot"></span><span>${esc(t("inv_auto_no"))}</span></div>
        </div>
      </div>
    </div>
  </div>`;

  const form = view.querySelector("#f");
  const preview = () => {
    const d = readForm(form);
    view.querySelector("#pv").innerHTML = labelHtml({ ...d, name: d.name || d.brand_model || "—" }, null, meta);
  };
  form.addEventListener("input", preview);
  form.querySelector('[name="category"]').addEventListener("change", (e) => {
    form.querySelector('[name="account"]').value = meta.categories[e.target.value] || "0190";
    preview();
  });
  wireStatusSeg(form, preview);
  const cp = view.querySelector("#cp");
  const ol = view.querySelector("#ol");
  const syncOne = () => {           // several pieces: one QR for all (chairs, desks) or one QR each
    view.querySelector("#olw").style.display = count > 1 ? "" : "none";
    view.querySelector("#qh").textContent = count > 1 && ol.checked ? t("set_one_label_hint", { n: count }) : t("inv_qty_hint");
  };
  ol.checked = form.querySelector('[name="category"]').value === "furniture";
  ol.addEventListener("change", syncOne);
  form.querySelector('[name="category"]').addEventListener("change", (e) => { ol.checked = e.target.value === "furniture"; syncOne(); });
  const setCount = (n) => { count = Math.min(500, Math.max(1, Math.floor(n) || 1)); cp.value = count; syncOne(); };
  view.querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => setCount(count + +b.dataset.d)));
  cp.addEventListener("change", () => setCount(Number(cp.value)));
  wirePhoto(view.querySelector(".photo-pick"), async (f) => {
    photo = await shrink(f);
    const th = view.querySelector("#thumb");
    th.style.backgroundImage = `url(${URL.createObjectURL(photo)})`;
    th.querySelector("svg")?.remove();
  });
  const save = async (andPrint, btn) => {
    const body = readForm(form);
    if (!body.name && !body.brand_model) { toast(t("e_name_required"), "err"); form.querySelector('[name="name"]').focus(); return; }
    setCount(Number(cp.value));
    const one = count > 1 && ol.checked;
    if (count > 1 && !one && body.serial) { toast(t("e_serial_with_quantity"), "err"); form.querySelector('[name="serial"]').focus(); return; }
    btn.disabled = true;
    try {
      let a = await api("/assets", { method: "POST", body: { ...body, quantity: count, one_label: one, session_id: sess?.id || null } });
      const all = a.batch || [a];
      if (photo) for (const x of all) await upload(`/assets/${encodeURIComponent(x.inv_no)}/photo`, { file: photo }).catch(() => null);
      if (andPrint) await printAndRecord(all);          // one label per piece, each with its own QR
      toast(all.length > 1 ? t("inv_saved_many", { n: all.length, from: all[0].inv_no, to: all[all.length - 1].inv_no })
        : `${t("inv_saved")}: ${a.inv_no}${a.qty > 1 ? ` (${t("pcs", { n: a.qty })})` : ""}`, "ok");
      location.hash = sess ? `#/inventory/s/${sess.id}` : all.length > 1 ? "#/inventory" : `#/a/${a.inv_no}`;
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; }
  };
  view.querySelector("#saveprint").addEventListener("click", (e) => save(true, e.currentTarget));
  view.querySelector("#save").addEventListener("click", (e) => save(false, e.currentTarget));
  form.addEventListener("submit", (e) => e.preventDefault());
  preview();
  form.querySelector('[name="name"]').focus();
}

// ------------------------------------------------------------------ scan page (phone)

async function renderScan(view, { query }, ctx) {
  const sessions = (await api("/inventory/sessions")).filter((s) => s.status === "open");
  if (!ctx.isCurrent()) return;
  setCrumbs([session.org.short_name, t("inventory"), t("inv_scan")]);
  const write = canWriteAssets();
  let sid = query.session || (write && sessions.length === 1 ? String(sessions[0].id) : "");
  const block = scannerBlock();
  view.innerHTML = `
  <div class="page" style="max-width:720px;margin:0 auto;width:100%">
    <div class="page-head"><div><h1>${esc(t("inv_scan"))}</h1></div></div>
    <div class="card glass">
      ${write && sessions.length ? `<div class="field" style="margin-bottom:14px"><label>${esc(t("inv_session"))}</label>
        <select class="input" id="sess"><option value="">${esc(t("inv_scan_outside"))}</option>${sessions.map((s) => `<option value="${s.id}" ${String(s.id) === sid ? "selected" : ""}>№ ${esc(s.number)} · ${esc(s.department || t("inv_scope_all"))}</option>`).join("")}</select></div>` : ""}
      ${block.html}
    </div>
  </div>`;
  view.querySelector("#sess")?.addEventListener("change", (e) => { sid = e.target.value; });
  let busy = false;
  block.mount(view, async (code) => {
    if (busy) return;
    busy = true;
    try {
      if (sid) {
        const room = sessionStorage.getItem(`qrsys.room.${sid}`) || null;
        const r = await api(`/inventory/sessions/${sid}/scan`, { method: "POST", body: { code, location: room } });
        toast(r.already ? t("inv_already") : t("inv_scanned", { inv: r.asset.inv_no, res: t("res_" + r.item.result) }), "ok");
        location.hash = `#/a/${r.asset.inv_no}?s=${sid}`;
      } else {
        const m = code.match(/#\/a\/([^/?#\s]+)/);
        const inv = (m ? m[1] : code).trim().toUpperCase();
        await api(`/assets/${encodeURIComponent(inv)}`);
        location.hash = `#/a/${inv}`;
      }
    } catch (err) {
      toast(err.code === "asset_not_found" ? t("inv_not_found", { code: code.slice(-40) }) : errText(err), "err");
    } finally { setTimeout(() => { busy = false; }, 800); }
  });
}
