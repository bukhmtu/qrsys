// Styled dropdowns. Every <select class="input"> stays the real control (its value, change events and forms work
// as before) but is hidden; a button in the site's look shows the choice and opens a panel listing the options,
// with a search box for long lists. Selects added later (pages are drawn with innerHTML) are picked up by an observer.

const vDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
const iDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
const SEARCH_FROM = 9;          // options before a search box appears
let open = null;                // { sel, btn, panel, items, active }

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const label = (sel) => sel.options[iDesc.get.call(sel)]?.textContent.trim() || "";

function refresh(sel) {
  const btn = sel._nsel;
  if (!btn) return;
  const opt = sel.options[iDesc.get.call(sel)];
  const text = label(sel);
  btn.querySelector(".nsel-text").textContent = text || " ";
  btn.classList.toggle("placeholder", !opt || opt.value === "");
  btn.disabled = sel.disabled;
  btn.className = btn.className.replace(/\b(invalid|bad)\b/g, "").trim();
  for (const c of ["invalid", "bad"]) if (sel.classList.contains(c)) btn.classList.add(c);
  btn.title = text;
}

function enhance(sel) {
  if (sel._nsel || sel.multiple || sel.size > 1) return;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "input nsel";
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  if (sel.style.cssText) btn.style.cssText = sel.style.cssText;
  btn.innerHTML = `<span class="nsel-text"></span><svg class="nsel-caret" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;
  const lbl = (sel.id ? document.querySelector(`label[for="${CSS.escape(sel.id)}"]`) : null) || sel.closest(".field")?.querySelector("label");
  const name = sel.getAttribute("aria-label") || lbl?.textContent.trim();
  if (name) btn.setAttribute("aria-label", name);
  sel._nsel = btn;
  sel.classList.add("nsel-native");
  sel.tabIndex = -1;
  sel.after(btn);
  // programmatic changes (sel.value = ..., new options, disabled) show on the button too
  Object.defineProperty(sel, "value", { configurable: true, get() { return vDesc.get.call(this); }, set(v) { vDesc.set.call(this, v); refresh(this); } });
  Object.defineProperty(sel, "selectedIndex", { configurable: true, get() { return iDesc.get.call(this); }, set(v) { iDesc.set.call(this, v); refresh(this); } });
  new MutationObserver(() => refresh(sel)).observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled", "class"] });
  sel.addEventListener("change", () => refresh(sel));
  sel.addEventListener("focus", () => btn.focus());
  btn.addEventListener("click", () => (open?.sel === sel ? close() : show(sel)));
  btn.addEventListener("keydown", (e) => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) { e.preventDefault(); show(sel); }
  });
  refresh(sel);
}

function show(sel) {
  close();
  const btn = sel._nsel;
  const panel = document.createElement("div");
  panel.className = "nsel-panel";
  panel.setAttribute("role", "listbox");
  const many = sel.options.length > SEARCH_FROM;
  panel.innerHTML = `${many ? `<label class="nsel-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg><input type="text" autocomplete="off" spellcheck="false"></label>` : ""}<div class="nsel-list"></div>`;
  document.body.appendChild(panel);
  const list = panel.querySelector(".nsel-list");
  const search = panel.querySelector(".nsel-search input");
  open = { sel, btn, panel, items: [], active: -1 };

  const fill = (q = "") => {
    const needle = q.trim().toLowerCase();
    let html = "";
    let lastGroup = null;
    open.items = [];
    [...sel.options].forEach((o, idx) => {
      if (o.hidden) return;
      const text = o.textContent.trim();
      if (needle && !text.toLowerCase().includes(needle)) return;
      const group = o.parentElement.tagName === "OPTGROUP" ? o.parentElement.label : null;
      if (group && group !== lastGroup) html += `<div class="nsel-group">${esc(group)}</div>`;
      lastGroup = group;
      const on = idx === iDesc.get.call(sel);
      html += `<div class="nsel-opt${on ? " on" : ""}${o.disabled ? " off" : ""}${o.value === "" ? " empty" : ""}" role="option" aria-selected="${on}" data-i="${idx}">${esc(text) || "&nbsp;"}</div>`;
      if (!o.disabled) open.items.push(idx);
    });
    list.innerHTML = html || `<div class="nsel-none">—</div>`;
    open.active = Math.max(0, open.items.indexOf(iDesc.get.call(sel)));
    mark();
  };
  const mark = () => {
    list.querySelectorAll(".nsel-opt.act").forEach((el) => el.classList.remove("act"));
    const el = list.querySelector(`[data-i="${open.items[open.active]}"]`);
    if (el) { el.classList.add("act"); el.scrollIntoView({ block: "nearest" }); }
  };
  fill();
  place();
  btn.setAttribute("aria-expanded", "true");
  btn.classList.add("open");
  (search || btn).focus();

  list.addEventListener("mousedown", (e) => e.preventDefault());          // keep focus; the click picks
  list.addEventListener("click", (e) => {
    const el = e.target.closest(".nsel-opt");
    if (el && !el.classList.contains("off")) pick(+el.dataset.i);
  });
  list.addEventListener("mousemove", (e) => {
    const el = e.target.closest(".nsel-opt");
    if (!el) return;
    const at = open.items.indexOf(+el.dataset.i);
    if (at >= 0 && at !== open.active) { open.active = at; mark(); }
  });
  search?.addEventListener("input", () => fill(search.value));
  open.mark = mark;
}

function place() {
  if (!open) return;
  const r = open.btn.getBoundingClientRect();
  const p = open.panel;
  p.style.minWidth = `${Math.max(r.width, 180)}px`;
  p.style.left = `${Math.min(r.left, window.innerWidth - p.offsetWidth - 8)}px`;
  const below = window.innerHeight - r.bottom - 8;
  const h = Math.min(p.scrollHeight, 340);
  if (below < h && r.top > below) { p.style.top = ""; p.style.bottom = `${window.innerHeight - r.top + 4}px`; p.style.maxHeight = `${Math.min(340, r.top - 8)}px`; }
  else { p.style.bottom = ""; p.style.top = `${r.bottom + 4}px`; p.style.maxHeight = `${Math.min(340, below)}px`; }
}

function pick(idx) {
  const { sel, btn } = open;
  const changed = idx !== iDesc.get.call(sel);
  iDesc.set.call(sel, idx);
  close();
  refresh(sel);
  btn.focus();
  if (changed) {
    sel.dispatchEvent(new Event("input", { bubbles: true }));
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  }
}

function close() {
  if (!open) return;
  open.panel.remove();
  open.btn.setAttribute("aria-expanded", "false");
  open.btn.classList.remove("open");
  open = null;
}

export const dropdownOpen = () => !!open;

// keys while open: arrows move, Enter picks, Esc closes (and does not close the dialog underneath), Tab leaves
window.addEventListener("keydown", (e) => {
  if (!open) return;
  if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); const b = open.btn; close(); b.focus(); }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const n = open.items.length;
    if (n) { open.active = (open.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n; open.mark(); }
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (open.items.length) pick(open.items[open.active]);
  } else if (e.key === "Tab") close();
}, true);
document.addEventListener("mousedown", (e) => {
  if (open && !open.panel.contains(e.target) && !open.btn.contains(e.target)) close();
}, true);
window.addEventListener("resize", close);
document.addEventListener("scroll", (e) => { if (open && !open.panel.contains(e.target)) place(); }, true);

const safe = (sel) => { try { enhance(sel); } catch (e) { console.error(e); } };   // one odd select must not stop the rest
const scan = (root) => root.querySelectorAll?.("select.input").forEach(safe);
new MutationObserver((muts) => {
  for (const m of muts) for (const n of m.addedNodes) {
    if (n.nodeType !== 1) continue;
    if (n.matches?.("select.input")) safe(n); else scan(n);
  }
  if (open && !open.btn.isConnected) close();                       // the page was redrawn under the panel
}).observe(document.documentElement, { childList: true, subtree: true });
scan(document);
