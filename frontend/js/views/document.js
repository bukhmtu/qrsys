import { api, cached, download, session, upload } from "../api.js";
import { refreshQueue, setCrumbs, setLeaveGuard } from "../app.js";
import { t } from "../i18n.js";
import { askSave, badge, date, dateTime, debounce, errText, esc, icon, modal, money, qty, toast } from "../ui.js";
import * as eimzo from "../eimzo.js";
import { canWriteAssets, printAndRecord } from "../labels.js";

const FIELDS = {
  requisition: ["warehouse_id", "unit_id", "operation_type", "cost_code", "analytic_account", "via_person", "notes"],
  receipt: ["warehouse_id", "counterparty_id", "operation_type", "corr_account", "basis_doc", "contract", "via_person", "notes"],
  opening: ["warehouse_id", "operation_type", "notes"],
  transfer: ["warehouse_id", "unit_id", "operation_type", "notes"],
  writeoff: ["unit_id", "operation_type", "notes"],
};
// a station's or department's starting balance (1C material report) has no warehouse
const fieldsOf = (doc) => (doc.doc_type === "opening" && !doc.warehouse ? ["unit_id", "operation_type", "notes"] : FIELDS[doc.doc_type]);
const LIST_TITLE = { requisition: "requisitions", receipt: "receipts", transfer: "transfers", invoice: "invoices", opening: "receipts", writeoff: "writeoffs" };
const EXPORT = {
  requisition: ["export_xlsx", (n) => `Trebovanie_MFU25_${n}.xlsx`],
  receipt: ["export_m4", (n) => `Prixodnyi_order_${n}.xlsx`],
  opening: ["export_m4", (n) => `Prixodnyi_order_${n}.xlsx`],
  transfer: ["export_transfer", (n) => `Peremeshchenie_${n}.xlsx`],
  writeoff: ["export_act", (n) => `Akt_spisaniya_${n}.xlsx`],
};
const hasForm = (doc) => !(doc.doc_type === "opening" && !doc.warehouse);
const isWo = (doc) => doc.doc_type === "writeoff";
// an act is made from one of the unit's books: materials, fixed assets (QR registry) or low-value items (МБП)
const bookOf = (doc) => (isWo(doc) && doc.book) || "mat";
const lineBody = (l) => ({ nomenclature_id: l.nomenclature.id ?? null, asset_id: l.asset_id ?? null, low_value_id: l.low_value_id ?? null,
  qty_requested: l.qty_requested, price: l.price, vat_rate: l.vat_rate });
const isOut = (doc) => doc.doc_type === "requisition" || doc.doc_type === "transfer";   // stock leaves the warehouse
const fieldLabel = (doc, f) => {
  if (doc.doc_type === "transfer" && (f === "warehouse_id" || f === "unit_id")) return t("f_" + f + "_transfer");
  if (f === "warehouse_id" && doc.doc_type !== "requisition") return t("f_warehouse_id_receipt");
  if (isWo(doc) && (f === "unit_id" || f === "notes")) return t("f_" + f + "_writeoff");
  return t("f_" + f);
};

export async function render(view, { id }, ctx) {
  // the reference lists load alongside the document (an invoice does not use them; they stay cached for later)
  const [d, units, cps] = await Promise.all([api(`/documents/${id}`), cached("/units").catch(() => []),
    cached("/counterparties").catch(() => [])]);
  let doc = d;
  if (!ctx.isCurrent()) return;
  const refs = doc.doc_type !== "invoice" ? { units, cps } : { units: [], cps: [] };
  let draftLines = null;    // working copy of lines while editing a draft
  let dirty = {};

  const paint = () => {
    setCrumbs([session.org.short_name, t(LIST_TITLE[doc.doc_type] || "documents"), "№ " + doc.number]);
    // overlay unsaved header edits so a repaint (e.g. after adding a line) keeps them
    const v = { ...doc };
    for (const [k, val] of Object.entries(dirty)) {
      if (k.endsWith("_id")) v[k.replace(/_id$/, "")] = val ? { id: val, name: "" } : null;
      else v[k] = val;
    }
    view.innerHTML = doc.doc_type === "invoice" ? invoiceHtml(doc) : docHtml(v, refs, draftLines);
    wire();
  };

  const reload = async (d) => { doc = d || (await api(`/documents/${id}`)); draftLines = null; dirty = {}; paint(); refreshQueue(); };

  const isDirty = () => Object.keys(dirty).length > 0 || draftLines !== null;
  // leaving the page with unsaved changes asks first (another page, the browser's back, closing the tab)
  setLeaveGuard({
    dirty: () => isDirty() && view.isConnected,
    ask: async () => {
      const a = await askSave();
      return a === "discard" || (a === "save" && (await save()));
    },
  });

  const save = async () => {
    if (draftLines && !draftLines.length) { toast(t("lines_need"), "err"); return false; }
    if (draftLines?.some((l) => !(Number(l.qty_requested) > 0))) { toast(t("lines_qty"), "err"); return false; }
    const body = { ...dirty };
    if (draftLines) body.lines = draftLines.map(lineBody);
    if (!Object.keys(body).length) return true;
    try {
      await reload(await api(`/documents/${id}`, { method: "PATCH", body }));
      toast(t("saved"), "ok");
      return true;
    } catch (err) { toast(errText(err), "err"); return false; }
  };

  function wire() {
    const $ = (s) => view.querySelector(s);
    $("#export")?.addEventListener("click", () => download(`/documents/${id}/export.xlsx`,
      EXPORT[doc.doc_type][1](doc.number)).catch((e) => toast(errText(e), "err")));
    $("#print")?.addEventListener("click", () => showForm(`${t(doc.doc_type)} № ${doc.number}`, `/documents/${doc.id}/form.html`,
      EXPORT[doc.doc_type] ? [`/documents/${doc.id}/export.xlsx`, EXPORT[doc.doc_type][1](doc.number)] : null));
    $("#qr-labels")?.addEventListener("click", () => receiptLabels(doc));
    $("#save")?.addEventListener("click", save);
    $("#sign")?.addEventListener("click", async () => { if (await save()) signDialog(doc, reload); });
    $("#reject")?.addEventListener("click", () => rejectDialog(doc, reload));
    $("#reopen")?.addEventListener("click", async () => {
      try { await reload(await api(`/documents/${id}/reopen`, { method: "POST" })); } catch (e) { toast(errText(e), "err"); }
    });
    $("#delete")?.addEventListener("click", async () => {
      if (!confirm(t("delete") + "?")) return;
      try { await api(`/documents/${id}`, { method: "DELETE" }); history.back(); } catch (e) { toast(errText(e), "err"); }
    });
    $("#to-receipt")?.addEventListener("click", async () => {
      try { const d = await api(`/documents/${id}/to-receipt`, { method: "POST" }); toast(t("created"), "ok"); location.hash = `#/doc/${d.id}`; }
      catch (e) { toast(errText(e), "err"); }
    });
    view.querySelectorAll("[data-field]").forEach((inp) => inp.addEventListener("input", () => {
      const f = inp.dataset.field;
      let v = inp.value.trim();
      if (f.endsWith("_id")) v = v ? +v : null;
      dirty[f] = v === "" ? null : v;
      $("#save")?.removeAttribute("disabled");
      inp.closest(".field")?.classList.toggle("missing", inp.closest(".field").classList.contains("req") && !v);
    }));
    // draft line editing
    view.querySelectorAll("[data-line-edit]").forEach((inp) => inp.addEventListener("input", () => {
      ensureDraft();
      const ln = draftLines[+inp.dataset.idx];
      ln[inp.dataset.lineEdit] = inp.value.replace(",", ".").replace(/\s/g, "");
      $("#save")?.removeAttribute("disabled");
    }));
    view.querySelectorAll("[data-line-del]").forEach((b) => b.addEventListener("click", () => {
      ensureDraft();
      draftLines.splice(+b.dataset.lineDel, 1);
      paint();
      view.querySelector("#save")?.removeAttribute("disabled");
    }));
    view.querySelectorAll("[data-add-line]").forEach((b) => b.addEventListener("click", () => (isWo(doc) && !(dirty.unit_id ?? doc.unit?.id) ? toast(t("wo_pick_unit"), "err") : pickMaterial({ ...doc, unit: doc.unit || (dirty.unit_id ? { id: dirty.unit_id } : null) }, (nom, q, price, balance, ref) => {
      ensureDraft();
      draftLines.push({ nomenclature: nom, qty_requested: q, price, vat_rate: doc.doc_type === "receipt" ? "12" : "0", ...ref });
      paint();
      view.querySelector("#save")?.removeAttribute("disabled");
    }))));
    view.querySelectorAll("[data-lines-template]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); linesTemplate(); }));
    view.querySelectorAll("[data-import-lines]").forEach((b) => b.addEventListener("click", () => {
      const d = editedDoc();
      if (isWo(d) && !d.unit?.id) { toast(t("wo_pick_unit"), "err"); return; }
      pickExcel((file) => linesFromExcel(file, d, (got) => {
        ensureDraft();
        mergeLines(draftLines, got);
        paint();
        view.querySelector("#save")?.removeAttribute("disabled");
      }));
    }));
  }
  const ensureDraft = () => { if (!draftLines) draftLines = doc.lines_detail.map((l) => ({ ...l })); };
  // the document as being edited: the warehouse / unit picked but not saved yet decide balances and prices
  const editedDoc = () => {
    const pick = (f, cur) => (f in dirty ? refs.units.find((x) => x.id === dirty[f]) || null : cur);
    return { ...doc, warehouse: pick("warehouse_id", doc.warehouse), unit: pick("unit_id", doc.unit) };
  };

  paint();
}

// ------------------------------------------------------------------ QR labels for what a receipt brought

// Once the warehouse has accepted a receipt, every piece (шт, компл …) can get its own inventory number and QR:
// the dialog shows what each line gives, makes the missing pieces and prints one label for each.
async function receiptLabels(doc) {
  let data;
  try { data = await api(`/documents/${doc.id}/assets`); } catch (err) { toast(errText(err), "err"); return; }
  const pick = new Set(data.lines.filter((p) => p.pieces > p.existing).map((p) => p.line_id));
  const m = modal("", { wide: true });
  const unlabeled = () => data.assets.filter((a) => !a.label_printed);
  const toMake = () => data.lines.filter((p) => pick.has(p.line_id)).reduce((s, p) => s + p.pieces - p.existing, 0);
  const state = (p) => p.reason ? `<span class="muted">${esc(t("rq_" + p.reason))}</span>`
    : p.existing >= p.pieces ? `<span class="badge st-completed">${esc(t("rq_done", { n: p.existing }))}</span>`
    : `<b>${esc(t("rq_new", { n: p.pieces - p.existing }))}</b>${p.existing ? ` <span class="muted">· ${esc(t("rq_done", { n: p.existing }))}</span>` : ""}`;
  const paint = () => {
    const n = toMake(), left = unlabeled().length;
    m.el.innerHTML = `
      <h2>${esc(t("rq_title"))}</h2>
      <div class="muted">${esc(t("receipt"))} № ${esc(doc.number)} · ${esc(t("rq_hint"))}</div>
      <div class="table-wrap" style="margin-top:14px;max-height:52vh"><table class="t">
        <thead><tr><th></th><th>${esc(t("c_name"))}</th><th class="num">${esc(t("qty"))}</th><th>${esc(t("c_unit"))}</th><th>QR</th></tr></thead>
        <tbody>${data.lines.map((p) => `<tr>
          <td style="width:36px">${p.pieces > p.existing ? `<input type="checkbox" data-line="${p.line_id}" ${pick.has(p.line_id) ? "checked" : ""}>` : ""}</td>
          <td>${esc(p.name)}<div class="muted code">${esc(p.code)}</div></td>
          <td class="num">${qty(p.qty)}</td><td>${esc(p.unit_name)}</td><td>${state(p)}</td></tr>`).join("")}</tbody>
      </table></div>
      ${n > 100 ? `<div class="check warn" style="margin-top:12px"><span class="dot"></span><span>${esc(t("rq_many", { n }))}</span></div>` : ""}
      <div class="foot">
        ${data.assets.length ? `<a class="btn" href="#/inventory" style="margin-right:auto" data-close>${icon("qr")}${esc(t("rq_all", { n: data.assets.length }))}</a>` : `<span style="margin-right:auto"></span>`}
        <button class="btn" data-close>${esc(t("close"))}</button>
        ${n ? `<button class="btn primary" id="rq-make">${icon("printer")}${esc(t("rq_make", { n }))}</button>`
          : left ? `<button class="btn primary" id="rq-print">${icon("printer")}${esc(t("rq_print_left", { n: left }))}</button>` : ""}
      </div>`;
    m.el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", m.close));
    m.el.querySelectorAll("[data-line]").forEach((c) => c.addEventListener("change", () => {
      if (c.checked) pick.add(+c.dataset.line); else pick.delete(+c.dataset.line);
      paint();
    }));
    m.el.querySelector("#rq-make")?.addEventListener("click", async (e) => {
      e.currentTarget.disabled = true;
      try {
        const r = await api(`/documents/${doc.id}/assets`, { method: "POST", body: { lines: [...pick] } });
        data = r;
        pick.clear();
        toast(t("rq_made", { n: r.created.length }), "ok");
        if (r.created.length) await printAndRecord(r.created);      // one label per piece, each its own QR
        data = await api(`/documents/${doc.id}/assets`);
        paint();
      } catch (err) { toast(errText(err), "err"); paint(); }
    });
    m.el.querySelector("#rq-print")?.addEventListener("click", async () => {
      try { await printAndRecord(unlabeled()); data = await api(`/documents/${doc.id}/assets`); paint(); }
      catch (err) { toast(errText(err), "err"); }
    });
  };
  paint();
}

// ------------------------------------------------------------------ materials from Excel

// The lines of a document can be filled from a spreadsheet: the template (/import/lines/template.xlsx), any table
// with a header row (number or name, quantity, price), or a 1C print form. The server matches them to the
// nomenclature; materials it does not know are listed for the user, never created.
function pickExcel(onFile) {
  const inp = document.createElement("input");
  inp.type = "file";
  inp.accept = ".xls,.xlsx";
  inp.addEventListener("change", () => { if (inp.files[0]) onFile(inp.files[0]); });
  inp.click();
}

const linesTemplate = () => download("/import/lines/template.xlsx", "materiallar_shablon.xlsx").catch((e) => toast(errText(e), "err"));

// balance and average price per material where the lines will come from: the warehouse for an issue or transfer,
// the unit for a write-off act. null when unknown (no warehouse chosen yet, or the user may not see stock).
async function stockOf(doc) {
  if (isWo(doc) && doc.unit?.id) {
    const per = {};
    for (const r of (await api(`/units/${doc.unit.id}`)).balance) {
      const x = (per[r.nomenclature.id] ||= { qty: 0, amount: 0 });
      x.qty += Number(r.qty); x.amount += Number(r.amount);
    }
    for (const x of Object.values(per)) x.avg_price = x.qty ? (x.amount / x.qty).toFixed(2) : "0";
    return per;
  }
  if (isOut(doc) && doc.warehouse?.id) {
    const rows = (await api(`/stock?warehouse_id=${doc.warehouse.id}`)).rows;
    return Object.fromEntries(rows.map((r) => [r.nomenclature.id, { qty: Number(r.qty), avg_price: r.avg_price }]));
  }
  return null;
}

function mergeLines(target, incoming) {
  for (const l of incoming) {
    const have = target.find((x) => x.nomenclature.id === l.nomenclature.id);
    if (have) have.qty_requested = String(+(Number(have.qty_requested) + Number(l.qty_requested)).toFixed(3));
    else target.push(l);
  }
}

async function linesFromExcel(file, doc, add) {
  let res;
  try { res = await upload("/import/lines", { file, doc_type: doc.doc_type }); }
  catch (err) { toast(t("imp_e_" + err.code) !== "imp_e_" + err.code ? t("imp_e_" + err.code, err.params) : errText(err), "err"); return; }
  const stock = await stockOf(doc).catch(() => null);
  const lines = res.lines.map((l) => {
    const s = stock?.[l.nomenclature.id];
    return { nomenclature: l.nomenclature, qty_requested: l.qty, price: l.price ?? s?.avg_price ?? "0",
      vat_rate: doc.doc_type === "receipt" ? l.vat_rate ?? "12" : "0", qty_actual: null,
      balance: stock ? s?.qty ?? 0 : undefined };
  });
  if (lines.length) { add(lines); toast(t("imp_lines_added", { n: lines.length }), "ok"); }
  if (res.missing.length) missingDialog(res.missing, !lines.length);
}

function missingDialog(missing, none) {
  modal(`
    <h2>${esc(t(none ? "imp_lines_none" : "imp_lines_missing"))}</h2>
    <div class="muted">${esc(t("imp_lines_missing_hint"))}</div>
    <div class="table-wrap" style="margin-top:14px;max-height:50vh"><table class="t">
      <thead><tr><th class="num">${esc(t("imp_row"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_name"))}</th><th class="num">${esc(t("qty"))}</th></tr></thead>
      <tbody>${missing.map((m) => `<tr><td class="num">${m.row ?? "—"}</td><td class="code">${esc(m.code || "—")}</td><td>${esc(m.name || "—")}</td><td class="num">${qty(m.qty)}</td></tr>`).join("")}</tbody>
    </table></div>
    <div class="foot"><button class="btn" id="tpl" style="margin-right:auto">${icon("download")}${esc(t("imp_lines_template"))}</button>
      <button class="btn primary" data-close>${esc(t("close"))}</button></div>
  `, { wide: true, onMount: (el) => el.querySelector("#tpl").addEventListener("click", linesTemplate) });
}

// ------------------------------------------------------------------ requisition / receipt

function fieldsBlock(doc, refs) {
  const editable = new Set(doc.permissions.edit_fields);
  const canField = (f) => editable.has("*") || editable.has(f);
  const missing = new Set(doc.pending_step?.missing || []);
  const requiredNow = new Set(doc.steps.filter((s) => s.status !== "signed").flatMap((s) => s.requires));
  const fieldHtml = (f) => {
    const req = requiredNow.has(f);
    const cls = `field ${req ? "req" : ""} ${missing.has(f) ? "missing" : ""}`;
    const label = `<label>${esc(fieldLabel(doc, f))}</label>`;
    if (canField(f)) return `<div class="${cls}">${label}${inputFor(f, doc, refs)}</div>`;
    let v = doc[f];
    if (f === "warehouse_id") v = doc.warehouse?.name;
    if (f === "unit_id") v = doc.unit?.name;
    if (f === "counterparty_id") v = doc.counterparty?.name;
    return `<div class="${cls}">${label}<div class="val ${v ? "" : "empty"}">${esc(v || (req ? t("choose") : "—"))}</div></div>`;
  };
  return `<div class="card glass">
      <div class="card-head"><h3>${esc(t("details"))}</h3>${requiredNow.size ? `<span class="muted"><span style="color:var(--red)">•</span> ${esc(t("required"))}</span>` : ""}</div>
      <div class="fields">${fieldsOf(doc).map(fieldHtml).join("")}</div>
    </div>`;
}

function linesBlock(doc, draftLines) {
  const isReq = isOut(doc) || isWo(doc);       // no VAT; a balance column (warehouse, or the unit for an act)
  const wo = isWo(doc);
  const matBook = bookOf(doc) === "mat";
  const lines = draftLines || doc.lines_detail;
  const editLines = doc.permissions.edit_lines;
  const showActual = doc.lines_detail.some((l) => l.qty_actual !== null);
  const total = lines.reduce((a, l) => a + Number(l.qty_actual ?? l.qty_requested) * Number(l.price), 0);
  const vatTotal = lines.reduce((a, l) => a + Math.round(Number(l.qty_actual ?? l.qty_requested) * Number(l.price) * Number(l.vat_rate || 0)) / 100, 0);
  const rows = lines.map((l, i) => {
    const short = isReq && l.balance !== null && l.balance !== undefined && Number(l.qty_requested) > Number(l.balance) && !["released", "completed"].includes(doc.status);
    const sum = Number(l.qty_actual ?? l.qty_requested) * Number(l.price);
    return `<tr>
      <td>${esc(l.nomenclature.name)}${l.note ? `<div class="muted">${esc(l.note)}</div>` : ""}</td>
      <td class="code">${esc(l.nomenclature.account)}</td>
      <td class="code">${esc(l.nomenclature.code)}</td>
      <td>${esc(l.nomenclature.unit_name)}</td>
      <td class="num">${editLines ? `<input class="cell" data-line-edit="qty_requested" data-idx="${i}" value="${esc(qty(l.qty_requested).replace(/ /g, ""))}">` : qty(l.qty_requested)}</td>
      <td class="num">${showActual ? qty(l.qty_actual) : "—"}</td>
      ${isReq ? `<td class="num ${short ? "warn" : ""}">${qty(l.balance)}</td>` : ""}
      <td class="num">${editLines ? `<input class="cell" style="width:120px" data-line-edit="price" data-idx="${i}" value="${esc(String(l.price).replace(".", ","))}">` : money(l.price)}</td>
      <td class="num">${money(sum)}</td>
      ${!isReq ? `<td class="num">${Number(l.vat_rate)}%</td><td class="num">${money(sum + Math.round(sum * Number(l.vat_rate)) / 100)}</td>` : ""}
      ${editLines ? `<td><button class="iconbtn" style="width:30px;height:30px" data-line-del="${i}" title="${esc(t("delete"))}">${icon("x")}</button></td>` : ""}
    </tr>`;
  }).join("");
  // an empty editable list invites the first line with a big button: a document cannot be saved without lines
  const empty = editLines
    ? `<tr><td colspan="11" class="lines-empty"><div>${esc(t("lines_need"))}</div>
        <div class="lines-empty-btns"><button class="btn primary add-line-big" data-add-line>${icon("plus")}${esc(t("add_line"))}</button>
          ${matBook ? `<button class="btn add-line-big" data-import-lines>${icon("upload")}${esc(t("rec_upload"))}</button>` : ""}</div>
        ${matBook ? `<a href="#" class="lines-tpl" data-lines-template>${esc(t("imp_lines_template"))}</a>` : ""}</td></tr>`
    : `<tr><td colspan="11" class="empty">${esc(t("nothing_here"))}</td></tr>`;
  return `<div class="card glass lines-card">
        <div class="card-head"><h3>${esc(t(wo ? "bk_" + bookOf(doc) : "materials"))} (${lines.length})</h3>
          ${editLines ? `<div class="lines-btns">${matBook ? `<button class="btn" data-import-lines title="${esc(t("imp_lines_hint"))}">${icon("upload")}${esc(t("rec_upload"))}</button>` : ""}
            <button class="btn primary add-line" data-add-line>${icon("plus")}${esc(t("add_line"))}</button></div>` : ""}</div>
        <div class="table-wrap">
          <table class="t lines">
            <thead><tr>
              <th>${esc(t("c_name"))}</th><th>${esc(t("c_account"))}</th><th>${esc(t("c_code"))}</th><th>${esc(t("c_unit"))}</th>
              <th class="num">${esc(t(wo ? "c_writeoff_qty" : isReq ? "c_requested" : "c_doc_qty"))}</th><th class="num">${esc(t(wo ? "c_written_off" : isReq ? "c_released" : "c_accepted"))}</th>
              ${isReq ? `<th class="num">${esc(t(wo ? "c_held" : "c_balance"))}</th>` : ""}
              <th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_sum"))}</th>
              ${!isReq ? `<th class="num">${esc(t("c_vat_rate"))}</th><th class="num">${esc(t("total_vat"))}</th>` : ""}
              ${editLines ? "<th></th>" : ""}
            </tr></thead>
            <tbody>${rows || empty}</tbody>
            <tfoot><tr>
              <td colspan="${isReq ? 8 : 7}">${esc(t("total"))}</td>
              <td class="num">${money(total)}</td>
              ${!isReq ? `<td class="num muted">${esc(t("vat"))} ${money(vatTotal)}</td><td class="num">${money(total + vatTotal)}</td>` : ""}
              ${editLines ? "<td></td>" : ""}
            </tr></tfoot>
          </table>
        </div>
      </div>`;
}

// The signing chain: signed steps green, the step whose turn it is yellow, the rest grey.
function chainBlock(doc) {
  return `<div class="card glass">
      <div class="card-head"><h3>${esc(t("sign_chain"))}</h3></div>
      <div class="chain">${doc.steps.map((s) => `
        <div class="step ${s.status}">
          <div class="bar"></div>
          <div class="s-title">${s.step_no}. ${esc(t("a_" + s.action))}</div>
          <div class="s-who">${esc(s.user || t("r_" + s.role))}</div>
          <div class="s-meta">${esc(t("ss_" + s.status))}${s.signed_at ? " · " + esc(dateTime(s.signed_at)) : ""}</div>
          ${s.verified ? `<span class="badge st-completed" title="${esc([s.signer_info?.name, s.signer_info?.tin, s.signer_info?.serial].filter(Boolean).join(" · "))}">${esc(t("eimzo_verified"))}</span>` : ""}
          ${s.sign_hash ? `<div class="hash" title="${esc(s.sign_hash)}">#${esc(s.sign_hash.slice(0, 12))}</div>` : ""}
        </div>`).join("")}
      </div>
    </div>`;
}

function docHtml(doc, refs, draftLines) {
  const p = doc.permissions;
  const anyEdit = p.edit_fields.length > 0 || p.edit_lines;
  const actions = `
    ${EXPORT[doc.doc_type] ? `<button class="btn" id="export">${icon("download")}${esc(t(EXPORT[doc.doc_type][0]))}</button>` : ""}
    ${hasForm(doc) ? `<button class="btn" id="print">${icon("printer")}${esc(t("print_form"))}</button>` : ""}
    ${doc.doc_type === "receipt" && doc.status === "completed" && canWriteAssets() ? `<button class="btn primary" id="qr-labels">${icon("qr")}${esc(t("rq_button"))}</button>` : ""}
    ${anyEdit ? `<button class="btn" id="save" disabled>${icon("check")}${esc(t("save"))}</button>` : ""}
    ${doc.status === "draft" && p.edit_lines && !doc.steps.some((s) => s.status === "signed") ? `<button class="btn danger" id="delete">${icon("trash")}${esc(t("delete"))}</button>` : ""}
    ${p.reopen ? `<button class="btn" id="reopen">${icon("undo")}${esc(t("reopen"))}</button>` : ""}
    ${p.reject ? `<button class="btn danger" id="reject">${icon("x")}${esc(t("reject"))}</button>` : ""}
    ${p.sign ? `<button class="btn primary lens" id="sign">${icon("pen")}${esc(t("sign"))}</button>` : ""}`;

  return `
  <div class="page">
    <div class="page-head">
      <div>
        <div class="muted">${esc(t(LIST_TITLE[doc.doc_type] || "documents"))} › № ${esc(doc.number)}</div>
        <h1>${esc(t(doc.doc_type))} № ${esc(doc.number)}</h1>
        <div class="sub">${badge(doc.status)}<span>${esc(t(doc.doc_type + "_form"))} · ${esc(date(doc.doc_date))}</span>
          ${doc.source_id ? `<a class="badge plain st-accepted" href="#/doc/${doc.source_id}">${esc(t("source_invoice"))}</a>` : ""}</div>
      </div>
      <div class="actions">${actions}</div>
    </div>

    ${doc.status === "rejected" ? `<div class="check error glass"><span class="dot"></span><div><b>${esc(t("reject_reason_label"))}:</b> ${esc(doc.reject_reason)}</div></div>` : ""}

    ${chainBlock(doc)}
    ${fieldsBlock(doc, refs)}

    <div class="grid">
      ${linesBlock(doc, draftLines)}
      <div class="grid g-2">
        ${checksCard(doc)}
        <div class="card glass">
          <dl class="kv">
            <dt>${esc(t("author"))}</dt><dd>${esc(doc.author?.full_name || "—")}</dd>
            <dt>${esc(t("date"))}</dt><dd>${esc(dateTime(doc.created_at))}</dd>
          </dl>
        </div>
      </div>
    </div>
  </div>`;
}

function inputFor(f, doc, refs) {
  const v = doc[f] ?? "";
  if (f === "warehouse_id") {
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${refs.units.filter((u) => u.kind === "warehouse").map((u) => `<option value="${u.id}" ${u.id === doc.warehouse?.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select>`;
  }
  if (f === "unit_id" && isWo(doc)) {
    const groups = ["station", "department", "facility"];
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${groups.map((g) => `<optgroup label="${esc(t("k_" + g))}">${refs.units.filter((u) => u.kind === g).map((u) => `<option value="${u.id}" ${u.id === doc.unit?.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</optgroup>`).join("")}</select>`;
  }
  if (f === "unit_id" && doc.doc_type === "transfer") {
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${refs.units.filter((u) => u.kind === "warehouse" && u.id !== doc.warehouse?.id).map((u) => `<option value="${u.id}" ${u.id === doc.unit?.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select>`;
  }
  if (f === "unit_id") {
    const groups = ["station", "department", "facility", "warehouse"];
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${groups.map((g) => `<optgroup label="${esc(t("k_" + g))}">${refs.units.filter((u) => u.kind === g).map((u) => `<option value="${u.id}" ${u.id === doc.unit?.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</optgroup>`).join("")}</select>`;
  }
  if (f === "counterparty_id") {
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${refs.cps.map((c) => `<option value="${c.id}" ${c.id === doc.counterparty?.id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>`;
  }
  if (f === "operation_type") {
    const allowed = isWo(doc) ? session.meta.writeoff_operations?.[bookOf(doc)] : null;
    const opts = [...new Set([...(allowed || session.meta.operation_types[doc.doc_type] || []), ...(v ? [v] : [])])];
    return `<select class="input" data-field="${f}"><option value="">${esc(t("choose"))}</option>${opts.map((o) => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (f === "notes") return `<input class="input" data-field="${f}" value="${esc(v)}">`;
  return `<input class="input" data-field="${f}" value="${esc(v)}" placeholder="${esc(t("choose"))}">`;
}

function checksCard(doc) {
  const roleName = (r) => t("r_" + r);
  const text = (c) => {
    const p = { ...c.params };
    if (p.fields) p.fields = p.fields.map((f) => fieldLabel(doc, f)).join(", ");
    if (p.role) p.role = roleName(p.role);
    if (p.total) p.total = money(p.total);
    for (const k of ["need", "have", "doc", "got"]) if (p[k] !== undefined) p[k] = qty(p[k]);
    if (p.date) p.date = date(p.date);
    return t("chk_" + c.code, p);
  };
  return `<div class="card glass">
    <div class="card-head"><span style="color:var(--accent);display:grid">${icon("sparkle")}</span><h3>${esc(t("checks"))}</h3></div>
    <div class="checks">${doc.checks.map((c) => `<div class="check ${c.level}"><span class="dot"></span><span>${esc(text(c))}</span></div>`).join("") || `<div class="muted">—</div>`}</div>
  </div>`;
}

// ------------------------------------------------------------------ invoice

function invoiceHtml(doc) {
  const x = doc.extra || {};
  const c = doc.counterparty || {};
  const total = Number(doc.amount), vat = Number(doc.vat);
  return `
  <div class="page">
    <div class="page-head">
      <div>
        <div class="muted">${esc(t("invoices"))} › № ${esc(doc.number)}</div>
        <h1>${esc(t("invoice"))} № ${esc(doc.number)}</h1>
        <div class="sub">${badge(doc.status)}<span>${esc(t("invoice_form"))} · ${esc(date(doc.doc_date))}</span>
          ${x.risk ? `<span class="badge st-completed">${esc(t("risk"))}: ${esc(x.risk)}</span>` : ""}</div>
      </div>
      <div class="actions">
        <button class="btn" id="print">${icon("printer")}${esc(t("print_form"))}</button>
        ${doc.permissions.to_receipt ? `<button class="btn primary lens" id="to-receipt">${icon("inbox")}${esc(t("to_receipt"))}</button>` : ""}
      </div>
    </div>
    <div class="grid g-2">
      <div class="card glass"><div class="card-head"><h3>${esc(t("seller"))}</h3></div>
        <dl class="kv"><dt>${esc(t("supplier"))}</dt><dd>${esc(c.name)}</dd><dt>${esc(t("inn"))}</dt><dd>${esc(c.inn || "—")}</dd>
        <dt>QQS kod</dt><dd>${esc(c.vat_code || "—")}</dd><dt>Bank / MFO</dt><dd>${esc(c.bank_account || "—")} / ${esc(c.mfo || "—")}</dd>
        <dt>Manzil</dt><dd>${esc(c.address || "—")}</dd><dt>Rahbar</dt><dd>${esc(c.director || "—")}</dd></dl></div>
      <div class="card glass"><div class="card-head"><h3>${esc(t("buyer"))}</h3></div>
        <dl class="kv"><dt>${esc(t("buyer"))}</dt><dd>${esc(session.org.name)}</dd><dt>${esc(t("inn"))}</dt><dd>${esc(session.org.inn)}</dd>
        <dt>${esc(t("contract"))}</dt><dd>${esc(doc.contract || "—")}</dd><dt>${esc(t("lot"))}</dt><dd>${esc(x.lot_id || "—")}</dd>
        <dt>${esc(t("f_via_person"))}</dt><dd>${esc(doc.via_person || "—")}</dd><dt>ID</dt><dd class="hash">${esc(doc.external_id || "—")}</dd></dl></div>
    </div>
    <div class="card glass">
      <div class="card-head"><h3>${esc(t("materials"))}</h3></div>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("ikpu"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t("c_qty"))}</th>
          <th class="num">${esc(t("c_price"))}</th><th class="num">${esc(t("c_sum"))}</th><th class="num">${esc(t("c_vat_rate"))}</th><th class="num">${esc(t("vat"))}</th><th class="num">${esc(t("total_vat"))}</th></tr></thead>
        <tbody>${doc.lines_detail.map((l) => `<tr><td>${esc(l.nomenclature.name)}</td><td class="code">${esc(l.note || l.nomenclature.ikpu || "—")}</td>
          <td>${esc(l.nomenclature.unit_name)}</td><td class="num">${qty(l.qty_requested)}</td><td class="num">${money(l.price)}</td>
          <td class="num">${money(l.amount)}</td><td class="num">${Number(l.vat_rate)}%</td><td class="num">${money(l.vat)}</td><td class="num"><b>${money(l.total)}</b></td></tr>`).join("")}</tbody>
        <tfoot><tr><td colspan="5">${esc(t("total"))}</td><td class="num">${money(total)}</td><td></td><td class="num">${money(vat)}</td><td class="num">${money(total + vat)}</td></tr></tfoot>
      </table></div>
    </div>
    <div class="grid g-2">
      ${x.sent ? `<div class="stamp glass"><span class="muted">№ ${esc(x.sent.no)} · ${esc(dateTime(x.sent.at))}</span><b>${esc(t("e_sent"))}</b>${esc(x.sent.by)}</div>` : ""}
      ${x.accepted ? `<div class="stamp ok glass"><span class="muted">№ ${esc(x.accepted.no)} · ${esc(dateTime(x.accepted.at))}</span><b>${esc(t("e_accepted"))}</b>${esc(x.accepted.by)}</div>` : ""}
    </div>
  </div>`;
}

// ------------------------------------------------------------------ dialogs

// A printed form in its 1C layout (Приходный ордер, МФУ-25, Материальный отчет; invoices in the Soliq layout):
// view, print, Excel. `xlsx` is [url, file name] or null.
export async function showForm(title, htmlUrl, xlsx) {
  let page;
  try { page = await (await api(htmlUrl, { raw: true })).text(); }
  catch (e) { toast(errText(e), "err"); return; }
  const m = modal(`
    <div class="form-bar"><h2>${esc(t("print_form"))} · ${esc(title)}</h2>
      <div class="actions">
        ${xlsx ? `<button class="btn" id="f-xlsx">${icon("download")}Excel</button>` : ""}
        <button class="btn primary" id="f-print">${icon("printer")}${esc(t("print"))}</button>
        <button class="btn icon-only" data-close aria-label="${esc(t("close"))}">${icon("x")}</button>
      </div></div>
    <div class="paper"><iframe id="f-frame" title="${esc(t("print_form"))}"></iframe></div>`, { wide: true });
  m.el.classList.add("form-modal");
  const frame = m.el.querySelector("#f-frame");
  const fit = () => {
    const d = frame.contentDocument;
    if (!d?.body) return;
    d.body.style.zoom = "";
    const w = d.documentElement.scrollWidth;
    const scale = Math.min(1, (frame.clientWidth - 2) / w);
    d.body.style.zoom = String(scale);
    frame.style.height = `${d.documentElement.scrollHeight * (CSS.supports("zoom", "1") ? 1 : scale) + 4}px`;
  };
  frame.addEventListener("load", fit);
  frame.srcdoc = page;
  m.el.querySelector("#f-print").addEventListener("click", () => {
    const d = frame.contentDocument;
    d.body.style.zoom = "";          // print at real size: the page CSS fits it on A4
    frame.contentWindow.focus();
    frame.contentWindow.print();
    setTimeout(fit, 300);
  });
  m.el.querySelector("#f-xlsx")?.addEventListener("click", () => download(xlsx[0], xlsx[1]).catch((e) => toast(errText(e), "err")));
}

function signDialog(doc, reload) {
  const step = doc.pending_step;
  const spec = doc.steps.find((s) => s.step_no === step.step_no);
  const fills = spec.fills_actual;
  const isReq = isOut(doc);
  const rows = fills ? doc.lines_detail.map((l) => {
    const def = isReq ? Math.min(Number(l.qty_requested), Number(l.balance ?? 0)) : Number(l.qty_requested);
    return `<tr><td>${esc(l.nomenclature.name)}</td><td>${esc(l.nomenclature.unit_name)}</td><td class="num">${qty(l.qty_requested)}</td>
      ${isReq ? `<td class="num">${qty(l.balance)}</td>` : ""}
      <td class="num"><input class="cell" data-actual="${l.id}" data-max="${isReq ? Math.min(Number(l.qty_requested), Number(l.balance ?? 0)) : l.qty_requested}" value="${def}"></td></tr>`;
  }).join("") : "";
  const sig = session.meta.signature || { mode: "internal" };
  const useEimzo = sig.mode === "eimzo";
  let certs = [];
  modal(`
    <h2>${esc(t("sign_title"))}</h2>
    <div class="muted">${esc(t(doc.doc_type))} № ${esc(doc.number)} · ${esc(t("a_" + step.action))}</div>
    <div class="sep"></div>
    ${fills ? `<p><b>${esc(t("fill_actual"))}</b></p>
      <div class="table-wrap"><table class="t"><thead><tr><th>${esc(t("c_name"))}</th><th>${esc(t("c_unit"))}</th><th class="num">${esc(t(isReq ? "c_requested" : "c_doc_qty"))}</th>
      ${isReq ? `<th class="num">${esc(t("c_balance"))}</th>` : ""}<th class="num">${esc(t(isReq ? "c_released" : "c_accepted"))}</th></tr></thead><tbody>${rows}</tbody></table></div><div class="sep"></div>` : ""}
    <div class="check info"><span class="dot"></span><span>${esc(t("sign_text"))}</span></div>
    ${useEimzo ? `<div class="field" style="margin-top:14px"><label>${esc(t("eimzo_cert"))}</label>
      <select class="input" id="cert"><option value="">${esc(t("eimzo_loading"))}</option></select></div>` : ""}
    <div class="field" style="margin-top:14px"><label>${esc(t("f_notes"))}</label><input class="input" id="sign-comment"></div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn success" id="do-sign">${icon("pen")}${esc(t("confirm"))}</button></div>
  `, {
    wide: fills,
    onMount: (el, close) => {
      el.querySelectorAll("[data-actual]").forEach((inp) => inp.addEventListener("input", () => {
        const v = Number(inp.value.replace(",", "."));
        inp.classList.toggle("bad", isNaN(v) || v < 0 || v > Number(inp.dataset.max));
      }));
      if (useEimzo) {
        const sel = el.querySelector("#cert");
        eimzo.listCertificates(sig.api_keys).then((list) => {
          certs = list.filter((c) => !c.info.validTo || c.info.validTo > new Date());
          sel.innerHTML = certs.length
            ? certs.map((c, i) => `<option value="${i}">${esc(c.info.cn)}${c.info.tin ? " · " + esc(c.info.tin) : ""}${c.info.validTo ? " · " + esc(date(c.info.validTo.toISOString())) : ""}</option>`).join("")
            : `<option value="">${esc(t("eimzo_no_certs"))}</option>`;
        }).catch((e) => {
          const why = String(e.message || "").startsWith("eimzo_") ? e.message : "eimzo_not_running";
          sel.innerHTML = `<option value="">${esc(t(why))}</option>`; console.warn(e);
        });
      }
      el.querySelector("#do-sign").addEventListener("click", async (ev) => {
        const btn = ev.currentTarget;
        const body = { comment: el.querySelector("#sign-comment").value || null };
        if (fills) {
          body.actual = {};
          el.querySelectorAll("[data-actual]").forEach((inp) => { body.actual[inp.dataset.actual] = inp.value.replace(",", ".").trim() || "0"; });
        }
        btn.setAttribute("disabled", "");
        try {
          if (useEimzo) {
            const cert = certs[+el.querySelector("#cert").value];
            if (!cert) { toast(t("eimzo_pick_cert"), "err"); btn.removeAttribute("disabled"); return; }
            const { payload } = await api(`/documents/${doc.id}/sign-payload`, { method: "POST", body: { actual: body.actual } });
            body.pkcs7 = await eimzo.signText(cert, payload, sig.api_keys);
          }
          const d = await api(`/documents/${doc.id}/sign`, { method: "POST", body });
          close();
          toast(t("signed_ok"), "ok");
          reload(d);
        } catch (err) {
          btn.removeAttribute("disabled");
          toast(String(err.message || "").startsWith("eimzo_") ? t(err.message) : errText(err), "err");
        }
      });
    },
  });
}

function rejectDialog(doc, reload) {
  modal(`
    <h2>${esc(t("reject_title"))}</h2>
    <div class="muted">${esc(t(doc.doc_type))} № ${esc(doc.number)}</div>
    <div class="field" style="margin-top:16px"><label>${esc(t("reject_reason"))}</label><textarea class="input" id="reason" maxlength="2000"></textarea></div>
    <div class="muted" style="margin-top:8px">${esc(t("reject_hint"))}</div>
    <div class="foot"><button class="btn" data-close>${esc(t("cancel"))}</button><button class="btn danger" id="do-reject">${icon("x")}${esc(t("reject"))}</button></div>
  `, {
    onMount: (el, close) => el.querySelector("#do-reject").addEventListener("click", async () => {
      const reason = el.querySelector("#reason").value.trim();
      if (reason.length < 5) { toast(t("e_reason_required"), "err"); return; }
      try { const d = await api(`/documents/${doc.id}/reject`, { method: "POST", body: { reason } }); close(); toast(t("rejected_ok"), "ok"); reload(d); }
      catch (err) { toast(errText(err), "err"); }
    }),
  });
}

// An act of the fixed-asset or МБП book lists only that book of its unit: the line takes off that very asset / row.
function pickBookItem(doc, onPick) {
  const fixed = bookOf(doc) === "fixed";
  modal(`
    <h2>${esc(t(fixed ? "pick_fixed" : "pick_mbp"))}</h2>
    <label class="search" style="margin-top:12px">${icon("search")}<input id="pq" placeholder="${esc(t("search"))}"></label>
    <div class="picker-list" id="plist"><div class="spin"></div></div>
    <div class="sep"></div>
    <div class="grid g-3" style="align-items:end">
      <div class="field"><label>${esc(t("qty"))}</label><input class="input" id="pqty" value="1"></div>
      <div class="field"><label>${esc(t("price"))}</label><input class="input" id="pprice" value="0" readonly></div>
      <button class="btn primary" id="padd" disabled>${icon("plus")}${esc(t("add"))}</button>
    </div>`, {
    wide: true,
    onMount: async (el, close) => {
      let u;
      try { u = await api(`/units/${doc.unit.id}`); } catch (e) { toast(errText(e), "err"); close(); return; }
      const items = fixed
        ? (u.fixed_assets || []).map((x) => ({ ref: { asset_id: x.id }, have: x.qty, sub: x.inv_no,
          price: x.value ? (Number(x.value) / x.qty).toFixed(2) : "0",
          nom: { id: null, name: x.name, code: x.ext_inv_no || x.inv_no, unit_name: "шт", account: x.account } }))
        : (u.low_value || []).map((x) => ({ ref: { low_value_id: x.id }, have: Number(x.qty), sub: x.acquired ? date(x.acquired) : "",
          price: x.price ?? (Number(x.qty) ? (Number(x.amount) / Number(x.qty)).toFixed(2) : "0"),
          nom: { id: null, name: x.name, code: x.code || "", unit_name: x.unit_name || "", account: x.account } }));
      let chosen = null;
      const load = (q = "") => {
        const ql = q.toLowerCase();
        const list = items.filter((x) => !ql || [x.nom.name, x.nom.code, x.sub].some((v) => (v || "").toLowerCase().includes(ql)));
        el.querySelector("#plist").innerHTML = list.length ? `<table class="t"><tbody>${list.map((x) => `
          <tr class="click" data-i="${items.indexOf(x)}"><td>${esc(x.nom.name)}</td><td class="code">${esc(x.nom.code || "—")}</td>
          <td class="code">${esc(x.sub || "")}</td><td>${esc(x.nom.unit_name)}</td><td class="num">${qty(x.have)}</td></tr>`).join("")}</tbody></table>`
          : `<div class="empty">${esc(t(fixed ? "bk_fixed_empty" : "bk_mbp_empty"))}</div>`;
        el.querySelectorAll("tr[data-i]").forEach((tr) => tr.addEventListener("click", () => {
          el.querySelectorAll("tr[data-i]").forEach((r) => r.style.background = "");
          tr.style.background = "color-mix(in srgb, var(--accent) 14%, transparent)";
          chosen = items[+tr.dataset.i];
          el.querySelector("#pprice").value = chosen.price;
          el.querySelector("#pqty").value = fixed ? String(chosen.have) : "1";
          el.querySelector("#padd").removeAttribute("disabled");
        }));
      };
      el.querySelector("#pq").addEventListener("input", debounce((e) => load(e.target.value)));
      el.querySelector("#padd").addEventListener("click", () => {
        const q = el.querySelector("#pqty").value.replace(",", ".").trim();
        if (!(Number(q) > 0) || Number(q) > chosen.have || (fixed && !Number.isInteger(Number(q)))) { toast(t("wo_qty_bad"), "err"); return; }
        onPick(chosen.nom, q, chosen.price, chosen.have, chosen.ref);
        close();
      });
      load();
    },
  });
}

function pickMaterial(doc, onPick) {
  if (isWo(doc) && bookOf(doc) !== "mat") { pickBookItem(doc, onPick); return; }
  modal(`
    <h2>${esc(t("pick_material"))}</h2>
    <label class="search" style="margin-top:12px">${icon("search")}<input id="pq" placeholder="${esc(t("search"))}"></label>
    <div class="picker-list" id="plist"><div class="spin"></div></div>
    <div class="sep"></div>
    <div class="grid g-3" style="align-items:end">
      <div class="field"><label>${esc(t("qty"))}</label><input class="input" id="pqty" value="1"></div>
      <div class="field"><label>${esc(t("price"))}</label><input class="input" id="pprice" value="0"></div>
      <button class="btn primary" id="padd" disabled>${icon("plus")}${esc(t("add"))}</button>
    </div>
  `, {
    wide: true,
    onMount: async (el, close) => {
      let chosen = null;
      let stock = isOut(doc) ? (await api(`/stock?warehouse_id=${doc.warehouse?.id || ""}`)).rows : [];
      if (isWo(doc)) {                   // an act lists only what the unit holds, at its average cost
        const per = {};
        for (const r of (await api(`/units/${doc.unit.id}`)).balance) {
          const x = (per[r.nomenclature.id] ||= { nomenclature: r.nomenclature, qty: 0, amount: 0 });
          x.qty += Number(r.qty); x.amount += Number(r.amount);
        }
        stock = Object.values(per).map((x) => ({ ...x, avg_price: x.qty ? (x.amount / x.qty).toFixed(2) : "0" }));
      }
      const avg = Object.fromEntries(stock.map((r) => [r.nomenclature.id, r]));
      const load = async (q = "") => {
        const ql = q.toLowerCase();
        const items = isWo(doc) ? stock.map((r) => r.nomenclature).filter((n) => !ql || n.name.toLowerCase().includes(ql) || n.code.toLowerCase().includes(ql))
          : await api(`/nomenclature?q=${encodeURIComponent(q)}`);
        el.querySelector("#plist").innerHTML = `<table class="t"><tbody>${items.map((n) => `
          <tr class="click" data-nom='${esc(JSON.stringify(n))}'><td>${esc(n.name)}</td><td class="code">${esc(n.code)}</td><td>${esc(n.unit_name)}</td>
          <td class="num">${avg[n.id] ? qty(avg[n.id].qty) : ""}</td></tr>`).join("")}</tbody></table>`;
        el.querySelectorAll("tr[data-nom]").forEach((tr) => tr.addEventListener("click", () => {
          el.querySelectorAll("tr[data-nom]").forEach((x) => x.style.background = "");
          tr.style.background = "color-mix(in srgb, var(--accent) 14%, transparent)";
          chosen = JSON.parse(tr.dataset.nom);
          if (avg[chosen.id]) el.querySelector("#pprice").value = avg[chosen.id].avg_price;
          el.querySelector("#padd").removeAttribute("disabled");
        }));
      };
      el.querySelector("#pq").addEventListener("input", debounce((e) => load(e.target.value)));
      el.querySelector("#padd").addEventListener("click", () => {
        const q = el.querySelector("#pqty").value.replace(",", ".").trim();
        const pr = el.querySelector("#pprice").value.replace(",", ".").replace(/\s/g, "");
        if (!(Number(q) > 0) || !(Number(pr) >= 0)) return;
        onPick(chosen, q, pr, avg[chosen.id]?.qty);
        close();
      });
      load();
    },
  });
}

// ------------------------------------------------------------------ new document (dialog)

// A new document is filled in a dialog and exists only after "Save", with at least one material line: no empty
// drafts. Closing the dialog (Esc, a click outside, Cancel) after filling something asks whether to save it.
const STATION_TYPES = new Set(["requisition", "writeoff"]);

export async function newDocDialog(type, { unitId = null, file = null, book = "mat" } = {}) {
  const u = session.user;
  let units, cps;
  try { [units, cps] = await Promise.all([cached("/units"), type === "receipt" ? cached("/counterparties") : []]); }
  catch (e) { toast(errText(e), "err"); return; }
  const refs = { units, cps };
  const byId = (id) => units.find((x) => x.id === +id) || null;
  // a station only asks; the material accountant chooses the warehouse. An act has no warehouse.
  const wh = u.role === "station_head" || type === "writeoff" ? null : units.find((x) => x.kind === "warehouse") || null;
  const ownUnit = STATION_TYPES.has(type) && u.role === "station_head" && u.unit?.id ? byId(u.unit.id) : null;
  const vals = { warehouse_id: wh?.id ?? null, unit_id: (unitId ? +unitId : ownUnit?.id) ?? null };
  const lines = [];
  let touched = false;
  // the chain as it will be: the first (station) step drops when the author is not the station head
  let chain = (session.meta.chains[type] || []);
  if (STATION_TYPES.has(type) && u.role !== "station_head") chain = chain.slice(1);
  const steps = chain.map((s, i) => ({ step_no: i + 1, role: s.role, action: s.action, requires: s.requires || [], status: "waiting" }));
  const locked = ownUnit ? ["unit_id"] : [];               // a station head writes only for the own station

  const pseudo = () => {
    const d = { doc_type: type, book: type === "writeoff" ? book : null, status: "draft", steps, lines_detail: [], checks: [], pending_step: null,
      permissions: { edit_fields: FIELDS[type].filter((f) => !locked.includes(f)), edit_lines: true } };
    for (const f of FIELDS[type]) d[f] = vals[f] ?? null;
    d.warehouse = byId(vals.warehouse_id);
    d.unit = byId(vals.unit_id);
    d.counterparty = cps.find((c) => c.id === vals.counterparty_id) || null;
    return d;
  };

  const save = async () => {
    if (type === "writeoff" && !vals.unit_id) { toast(t("wo_pick_unit"), "err"); return false; }
    if (!lines.length) {
      toast(t("lines_need"), "err");
      m.el.querySelector(".lines-card")?.classList.add("need");
      return false;
    }
    if (lines.some((l) => !(Number(l.qty_requested) > 0))) { toast(t("lines_qty"), "err"); return false; }
    const body = { doc_type: type, lines: lines.map(lineBody) };
    if (type === "writeoff") body.book = book;
    for (const [k, v] of Object.entries(vals)) if (v !== null && v !== "") body[k] = v;
    const btn = m.el.querySelector("#nd-save");
    btn.disabled = true;
    try {
      const d = await api("/documents", { method: "POST", body });
      m.close();
      toast(t("saved"), "ok");
      refreshQueue();
      location.hash = `#/doc/${d.id}`;
      return true;
    } catch (err) { toast(errText(err), "err"); btn.disabled = false; return false; }
  };

  const body = () => `
    <div class="nd-head">
      <div><div class="muted">${esc(t(type + "_form"))}</div><h2>${esc(t(NEW_TITLE[type] || type))}${type === "writeoff" ? ` · ${esc(t("bk_" + book))}` : ""}</h2></div>
      <button class="iconbtn" data-close title="${esc(t("close"))}">${icon("x")}</button>
    </div>
    <div class="nd-body">${fieldsBlock(pseudo(), refs)}${linesBlock(pseudo(), lines)}</div>
    <div class="foot"><span class="muted" style="margin-right:auto">${esc(t("nd_hint"))}</span>
      <button class="btn" data-close>${esc(t("cancel"))}</button>
      <button class="btn primary" id="nd-save">${icon("check")}${esc(t("save"))}</button></div>`;

  const paint = () => {
    const scroll = m.el.querySelector(".nd-body")?.scrollTop || 0;
    m.el.innerHTML = body();
    m.el.querySelector(".nd-body").scrollTop = scroll;
    wire();
  };

  const fromExcel = (f) => linesFromExcel(f, pseudo(), (got) => { mergeLines(lines, got); touched = true; paint(); });

  function wire() {
    const el = m.el;
    el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => m.tryClose()));
    el.querySelector("#nd-save").addEventListener("click", save);
    el.querySelectorAll("[data-field]").forEach((inp) => inp.addEventListener("input", () => {
      const f = inp.dataset.field;
      let v = inp.value.trim();
      if (f.endsWith("_id")) v = v ? +v : null;
      vals[f] = v === "" ? null : v;
      touched = true;
      // the act's unit decides which materials can be listed: changing it empties the list
      if (f === "unit_id" && type === "writeoff" && lines.length) { lines.length = 0; paint(); }
      if (f === "warehouse_id" && isOut({ doc_type: type })) lines.forEach((l) => { l.balance = undefined; });
    }));
    el.querySelectorAll("[data-line-edit]").forEach((inp) => inp.addEventListener("input", () => {
      lines[+inp.dataset.idx][inp.dataset.lineEdit] = inp.value.replace(",", ".").replace(/\s/g, "");
      touched = true;
    }));
    el.querySelectorAll("[data-line-del]").forEach((b) => b.addEventListener("click", () => {
      lines.splice(+b.dataset.lineDel, 1);
      paint();
    }));
    el.querySelectorAll("[data-import-lines]").forEach((b) => b.addEventListener("click", () => {
      if (type === "writeoff" && !vals.unit_id) { toast(t("wo_pick_unit"), "err"); return; }
      pickExcel(fromExcel);
    }));
    el.querySelectorAll("[data-lines-template]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); linesTemplate(); }));
    el.querySelectorAll("[data-add-line]").forEach((b) => b.addEventListener("click", () => {
      if (type === "writeoff" && !vals.unit_id) { toast(t("wo_pick_unit"), "err"); return; }
      pickMaterial(pseudo(), (nom, q, price, balance, ref) => {
        lines.push({ nomenclature: nom, qty_requested: q, price, vat_rate: type === "receipt" ? "12" : "0", qty_actual: null, balance, ...ref });
        touched = true;
        paint();
      });
    }));
  }

  const m = modal("", {
    cls: "nd-modal",
    guard: async () => {
      if (!touched && !lines.length) return true;
      const a = await askSave(t("nd_unsaved"));
      if (a === "discard") return true;
      if (a === "save") await save();          // on success save() has closed the dialog itself
      return false;
    },
  });
  // the [data-close] buttons are re-created on every repaint, so they call the guarded close here
  m.tryClose = () => m.el.closest(".modal-back").dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  paint();
  m.el.querySelector("select, input")?.focus();
  if (file) {                                  // opened by "Load from Excel" on a list page: the file is picked
    if (type === "writeoff" && !vals.unit_id) toast(t("wo_pick_unit"), "err");
    else fromExcel(file);
  }
}

// "Load from Excel" on a list page: pick the file first (the browser allows a file dialog only right after a click),
// then open the new-document dialog filled with its lines
export const newDocFromExcel = (type) => pickExcel((file) => newDocDialog(type, { file }));

const NEW_TITLE = { requisition: "new_requisition", receipt: "new_receipt", transfer: "new_transfer", writeoff: "new_writeoff" };
