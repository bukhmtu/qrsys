"""Import from 1C Excel exports (.xls / .xlsx).

Supported:
  units         — list of warehouses / units ("цехлар.xls": Основной | Наименование | Код | Тип склада ...)
  nomenclature  — item list with a header row (Код / Номенклатурный номер, Наименование, Ед., Счет)
  balances      — stock balances with a header row (Код, Наименование, Количество, Сумма) into one warehouse
  requisition   — printed form "Требование-накладная" (МФУ-25) as exported by 1C
  receipt       — printed form "Приходный ордер" (М-4) as exported by 1C
  material_report — "Материальный отчет" of one warehouse, station or department: its closing balance becomes the
                  unit's starting balance in QRSYS, lot by lot (supplier, date of receipt, INN)
  inv_os        — "Инвентаризационная опись основных средств" (ИНВ-1) of one department: every line becomes a
                  fixed asset of that unit in the QR registry (1C inventory number, year, book value)
  inv_mbp       — "Инвентаризационная опись товарно-материальных ценностей" (ИНВ-3) of low-value items (МБП,
                  account 014.x): the unit's list of МБП in use

Every import runs as a dry run first (preview + problems) and is committed only on confirmation.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

import xlrd
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import stock
from . import workflow as wf
from .models import (Asset, Counterparty, Document, DocumentLine, LowValueItem, Nomenclature, StockMove, Unit,
                     UnitMove, User)

CODE_RE = re.compile(r"^[A-ZА-ЯЁ]{1,4}-?\d{3,}$|^\d{6,}$")
RU_MONTHS = {m: i for i, m in enumerate(["январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр",
                                          "октябр", "ноябр", "декабр"], start=1)}


class ImportError_(Exception):
    def __init__(self, code: str, params: dict | None = None):
        super().__init__(code)
        self.code, self.params = code, params or {}


# ------------------------------------------------------------------ reading

def _xls_rows(sh) -> list[list[str]]:
    rows: list[list[str]] = []
    for r in range(sh.nrows):
        row = []
        for c in range(sh.ncols):
            cell = sh.cell(r, c)
            if cell.ctype == xlrd.XL_CELL_DATE:
                v = xlrd.xldate_as_datetime(cell.value, sh.book.datemode).strftime("%d.%m.%Y")
            elif cell.ctype == xlrd.XL_CELL_NUMBER:
                v = repr(cell.value).removesuffix(".0") if cell.value == int(cell.value) else repr(cell.value)
            else:
                v = str(cell.value)
            row.append(v.strip())
        rows.append(row)
    return rows


def _xlsx_rows(ws) -> list[list[str]]:
    rows: list[list[str]] = []
    for r in ws.iter_rows(values_only=True):
        out = []
        for v in r:
            if isinstance(v, (datetime, date)):
                out.append(v.strftime("%d.%m.%Y"))
            elif isinstance(v, float) and v == int(v):
                out.append(str(int(v)))
            else:
                out.append("" if v is None else str(v).strip())
        rows.append(out)
    return rows


def read_sheets(filename: str, data: bytes) -> list[tuple[str, list[list[str]]]]:
    """Every sheet of the workbook as (title, rows of strings)."""
    name = filename.lower()
    if name.endswith(".xls"):
        book = xlrd.open_workbook(file_contents=data)
        return [(sh.name, _xls_rows(sh)) for sh in book.sheets()]
    if name.endswith((".xlsx", ".xlsm")):
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
        return [(ws.title, _xlsx_rows(ws)) for ws in wb.worksheets]
    raise ImportError_("unsupported_file")


def read_rows(filename: str, data: bytes) -> list[list[str]]:
    """Rows of the first sheet."""
    sheets = read_sheets(filename, data)
    return sheets[0][1] if sheets else []


def compact(row: list[str]) -> list[str]:
    return [c for c in row if c]


def num(s: str) -> Decimal | None:
    s = (s or "").replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    if not s or not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def parse_date(text: str) -> date | None:
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    m = re.search(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", text.lower())
    if m:
        for stem, month in sorted(RU_MONTHS.items(), key=lambda x: -len(x[0])):
            if m[2].startswith(stem):
                return date(int(m[3]), month, int(m[1]))
    return None


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().replace("ё", "е")).strip()


def find_header(rows: list[list[str]], must: list[tuple[str, ...]]) -> tuple[int, dict[str, int]] | None:
    """Find the first row whose cells contain every group of keywords; return column index per group key."""
    for i, row in enumerate(rows[:40]):
        cols: dict[str, int] = {}
        for key in must:
            for j, cell in enumerate(row):
                c = norm(cell)
                if any(k in c for k in key):
                    cols[key[0]] = j
                    break
        if len(cols) == len(must):
            return i, cols
    return None


# ------------------------------------------------------------------ helpers shared by importers

class Ctx:
    def __init__(self, db: Session, user: User):
        self.db, self.user = db, user
        self.units = db.scalars(select(Unit).where(Unit.org_id == user.org_id)).all()
        self.units_by_name = {norm(u.name): u for u in self.units}
        self.noms = {n.code: n for n in db.scalars(select(Nomenclature).where(Nomenclature.org_id == user.org_id))}
        self.problems: list[dict] = []
        self.created_noms: list[str] = []

    def find_unit(self, text: str) -> Unit | None:
        # 1C prints units as "ORG | Name" (e.g. "BUXORO MTYU | Склад МТС")
        if "|" in text:
            text = text.split("|", 1)[1]
        return self.units_by_name.get(norm(text))

    def nomenclature(self, code: str, name: str, unit_name: str, account: str | None, okei: str | None,
                     commit: bool) -> Nomenclature | None:
        n = self.noms.get(code)
        if n:
            if norm(n.name) != norm(name):
                self.problems.append({"level": "info", "code": "name_differs", "params": {"code": code}})
            return n
        self.created_noms.append(code)
        if not commit:
            return None
        n = Nomenclature(org_id=self.user.org_id, code=code, name=name.strip(), unit_name=unit_name or "шт",
                         unit_code=okei, account=account or "1010")
        self.db.add(n)
        self.db.flush()
        self.noms[code] = n
        return n


# ------------------------------------------------------------------ units

def default_short_name(name: str, kind: str) -> str:
    """The short name 1C's own name gives a unit: a station without its "ст." prefix, anything else as it is."""
    return re.sub(r"^(ст|Ст|СТ)\.?\s+", "", name) if kind == "station" else name


def import_units(ctx: Ctx, rows: list[list[str]], commit: bool) -> dict:
    hdr = find_header(rows, [("наименование",), ("код",)])
    if not hdr:
        raise ImportError_("header_not_found", {"need": "Наименование, Код"})
    start, cols = hdr
    classify = _classify
    new = upd = 0
    preview = []
    existing = {u.code: u for u in ctx.units}
    for row in rows[start + 1:]:
        raw, code = row[cols["наименование"]], row[cols["код"]]
        if not raw or not code:
            continue
        name = raw.split("|", 1)[1].strip() if "|" in raw else raw.strip()
        name = re.sub(r"\s+", " ", name)
        kind = classify(name)
        u = existing.get(code)
        preview.append({"code": code, "name": name, "kind": kind, "status": "update" if u else "new"})
        if u:
            upd += 1
            if commit:
                renamed = u.short_name and u.short_name != default_short_name(u.name, u.kind)   # set by hand: keep it
                u.name, u.kind = name, kind
                if not renamed:
                    u.short_name = default_short_name(name, kind)
        else:
            new += 1
            if commit:
                ctx.db.add(Unit(org_id=ctx.user.org_id, code=code, name=name, kind=kind,
                                short_name=default_short_name(name, kind)))
    return {"summary": {"new": new, "updated": upd}, "preview": preview[:300]}


def _classify(name: str) -> str:
    n = name.lower().strip()
    if re.match(r"^ст\.?\s", n) or "разъезд" in n:
        return "station"
    if n.startswith("склад"):
        return "warehouse"
    if n.startswith("ржу") or "отдел" in n or n.startswith("спец"):
        return "department"
    return "facility"


# ------------------------------------------------------------------ nomenclature list

def import_nomenclature(ctx: Ctx, rows: list[list[str]], commit: bool) -> dict:
    hdr = find_header(rows, [("код", "номенклатурный", "артикул"), ("наименование", "номенклатура"),
                             ("ед", "единица")])
    if not hdr:
        raise ImportError_("header_not_found", {"need": "Код, Наименование, Ед. изм."})
    start, cols = hdr
    acc_col = next((j for j, c in enumerate(rows[start]) if "счет" in norm(c) or "счёт" in norm(c)), None)
    preview, new, same = [], 0, 0
    for row in rows[start + 1:]:
        code, name = row[cols["код"]].strip(), row[cols["наименование"]].strip()
        if not code or not name:
            continue
        unit = row[cols["ед"]].strip() or "шт"
        acc = row[acc_col].strip() if acc_col is not None else None
        exists = code in ctx.noms
        preview.append({"code": code, "name": name, "unit": unit, "account": acc, "status": "exists" if exists else "new"})
        if exists:
            same += 1
            continue
        new += 1
        ctx.nomenclature(code, name, unit, acc if acc and re.fullmatch(r"\d{4}", acc) else None, None, commit)
    return {"summary": {"new": new, "existing": same}, "preview": preview[:300]}


# ------------------------------------------------------------------ balances

def import_balances(ctx: Ctx, rows: list[list[str]], commit: bool, warehouse_id: int | None,
                    on_date: date | None) -> dict:
    wh = ctx.db.get(Unit, warehouse_id) if warehouse_id else None
    if not wh or wh.org_id != ctx.user.org_id or wh.kind != "warehouse":
        raise ImportError_("warehouse_required")
    hdr = find_header(rows, [("код", "номенклатурный"), ("наименование", "номенклатура"),
                             ("количество", "кол-во", "кол."), ("сумма", "стоимость")])
    if not hdr:
        raise ImportError_("header_not_found", {"need": "Код, Наименование, Количество, Сумма"})
    start, cols = hdr
    unit_col = next((j for j, c in enumerate(rows[start]) if norm(c).startswith("ед")), None)
    acc_col = next((j for j, c in enumerate(rows[start]) if "счет" in norm(c)), None)
    lines, total = [], Decimal(0)
    for row in rows[start + 1:]:
        code, name = row[cols["код"]].strip(), row[cols["наименование"]].strip()
        q, a = num(row[cols["количество"]]), num(row[cols["сумма"]])
        if not code or not name or q is None or a is None or q <= 0:
            continue
        unit = row[unit_col].strip() if unit_col is not None else "шт"
        acc = row[acc_col].strip() if acc_col is not None else None
        if code not in ctx.noms and not commit:
            ctx.created_noms.append(code)
        lines.append({"code": code, "name": name, "unit": unit, "account": acc, "qty": str(q), "amount": str(a),
                      "price": str(wf.q2(a / q)), "status": "exists" if code in ctx.noms else "new"})
        total += a
    if not lines:
        raise ImportError_("no_rows")
    if commit:
        d = on_date or date.today()
        doc = Document(org_id=ctx.user.org_id, doc_type="opening", number=f"OB-{d:%Y%m%d}-{wh.code}", doc_date=d,
                       status="completed", warehouse_id=wh.id, created_by=ctx.user.id,
                       operation_type="Boshlang'ich qoldiq (1C import)")
        ctx.db.add(doc)
        ctx.db.flush()
        for i, ln in enumerate(lines, start=1):
            n = ctx.nomenclature(ln["code"], ln["name"], ln["unit"],
                                 ln["account"] if ln["account"] and re.fullmatch(r"\d{4}", ln["account"]) else None,
                                 None, True)
            dl = DocumentLine(document_id=doc.id, line_no=i, nomenclature_id=n.id, qty_requested=Decimal(ln["qty"]),
                              qty_actual=Decimal(ln["qty"]), price=Decimal(ln["price"]))
            ctx.db.add(dl)
            ctx.db.flush()
            b = stock.new_batch(ctx.db, ctx.user.org_id, n.id, Decimal(ln["price"]), d, document_id=doc.id)
            ctx.db.add(StockMove(org_id=ctx.user.org_id, document_id=doc.id, line_id=dl.id, warehouse_id=wh.id,
                                 nomenclature_id=n.id, batch_id=b.id, qty=Decimal(ln["qty"]),
                                 amount=Decimal(ln["amount"]), move_date=d))
    return {"summary": {"lines": len(lines), "total": str(total), "warehouse": wh.name}, "preview": lines[:300]}


# ------------------------------------------------------------------ material report (Материальный отчет)

def import_material_report(ctx: Ctx, rows: list[list[str]], commit: bool) -> dict:
    """The unit named in "По складу ..." gets the report's closing balance ("Остаток на <date>"), one lot per line,
    dated the day before that date."""
    flat = [" ".join(compact(r)) for r in rows]
    if not any("материальный отчет" in norm(t) for t in flat[:15]):
        raise ImportError_("not_material_report")
    place = next((t for t in flat[:15] if norm(t).startswith("по складу")), "")
    place = re.sub(r"^\s*по складу\s*", "", place, flags=re.I).strip()
    unit = ctx.find_unit(place) if place else None
    if not unit:
        raise ImportError_("unit_not_found", {"name": place})
    h = next((i for i, r in enumerate(rows[:30]) if any(norm(c).startswith("наименование") for c in r)), None)
    if h is None:
        raise ImportError_("header_not_found", {"need": "Наименование, Код, Цена, Остаток"})
    hdr = [norm(c) for c in rows[h]]

    def col(*keys):
        return next((j for j, c in enumerate(hdr) if any(c.startswith(k) for k in keys)), None)
    rest = [j for j, c in enumerate(hdr) if c.startswith("остаток")]
    c_code, c_name, c_price = col("код"), col("наименование"), col("цена")
    if c_code is None or c_name is None or not rest:
        raise ImportError_("header_not_found", {"need": "Наименование, Код, Цена, Остаток"})
    c_acc, c_unit, c_sup, c_date, c_inn = col("счет"), col("ед"), col("поставщик"), col("дата поступ"), col("инн")
    cq = rest[-1]                                   # closing balance: quantity, then sum in the next column
    closing = parse_date(rows[h][cq])
    if not closing:
        raise ImportError_("no_date")
    on = closing - timedelta(days=1)

    def cell(r, j):
        return r[j].strip() if j is not None and j < len(r) else ""
    lines, total, totals_row = [], Decimal(0), None
    for r in rows[h + 1:]:
        if any(norm(c).startswith("итого") for c in r):
            totals_row = r
            break
        code, name = cell(r, c_code), cell(r, c_name)
        q, a = num(cell(r, cq)), num(cell(r, cq + 1))
        if not code or not name or not q or q <= 0 or a is None:
            continue
        acc = cell(r, c_acc)
        price = num(cell(r, c_price)) or wf.q2(a / q)
        lines.append({"code": code, "name": name, "unit": cell(r, c_unit) or "шт",
                      "account": acc if re.fullmatch(r"\d{4}", acc) else None, "qty": str(q), "amount": str(a),
                      "price": str(price), "supplier": cell(r, c_sup) or None,
                      "received_date": str(parse_date(cell(r, c_date)) or "") or None,
                      "inn": cell(r, c_inn) or None, "status": "exists" if code in ctx.noms else "new"})
        total += a
    problems = ctx.problems
    if not lines:
        problems.append({"level": "error", "code": "no_rows"})
    if totals_row is not None:
        t = num(cell(totals_row, cq + 1))
        if t is not None and abs(t - total) > Decimal("0.05"):
            problems.append({"level": "warn", "code": "total_differs", "params": {"file": str(t), "rows": str(total)}})
    number = f"МО-{unit.code}-{closing:%m.%Y}"
    dup = ctx.db.scalar(select(Document.id).where(Document.org_id == ctx.user.org_id, Document.doc_type == "opening",
                                                  Document.number == number))
    if dup:
        problems.append({"level": "error", "code": "already_imported", "params": {"id": dup}})
    model, holder = stock.ledger(unit)
    if ctx.db.scalar(select(model.id).where(holder == unit.id).limit(1)):
        problems.append({"level": "warn", "code": "unit_has_balance", "params": {"unit": unit.name}})
    for ln in lines:
        if ln["code"] not in ctx.noms:
            problems.append({"level": "info", "code": "new_nomenclature",
                             "params": {"code": ln["code"], "name": ln["name"]}})
    result = {"summary": {"unit": unit.name, "number": number, "on_date": str(on), "lines": len(lines),
                          "total": str(total)}, "preview": lines[:300], "problems": problems}
    if commit:
        if any(p["level"] == "error" for p in problems):
            raise ImportError_("has_errors")
        wh = stock.is_warehouse(unit)
        doc = Document(org_id=ctx.user.org_id, doc_type="opening", number=number, doc_date=on, status="completed",
                       warehouse_id=unit.id if wh else None, unit_id=None if wh else unit.id, created_by=ctx.user.id,
                       operation_type="Boshlang'ich qoldiq (1C materialniy otchyot)")
        ctx.db.add(doc)
        ctx.db.flush()
        for i, ln in enumerate(lines, start=1):
            n = ctx.nomenclature(ln["code"], ln["name"], ln["unit"], ln["account"], None, True)
            q, a = Decimal(ln["qty"]), Decimal(ln["amount"])
            dl = DocumentLine(document_id=doc.id, line_no=i, nomenclature_id=n.id, qty_requested=q, qty_actual=q,
                              price=Decimal(ln["price"]))
            ctx.db.add(dl)
            ctx.db.flush()
            got = date.fromisoformat(ln["received_date"]) if ln["received_date"] else on
            b = stock.new_batch(ctx.db, ctx.user.org_id, n.id, Decimal(ln["price"]), got, ln["supplier"], ln["inn"],
                                doc.id)
            if wh:
                ctx.db.add(StockMove(org_id=ctx.user.org_id, document_id=doc.id, line_id=dl.id, warehouse_id=unit.id,
                                     nomenclature_id=n.id, batch_id=b.id, qty=q, amount=a, move_date=on))
            else:
                ctx.db.add(UnitMove(org_id=ctx.user.org_id, unit_id=unit.id, nomenclature_id=n.id, batch_id=b.id,
                                    document_id=doc.id, line_id=dl.id, qty=q, amount=a, move_date=on))
        ctx.db.flush()
        result["document_id"] = doc.id
    return result


# ------------------------------------------------------------------ inventory lists (ИНВ-1, ИНВ-3)

def _fold(s: str) -> str:
    return re.sub(r"[\s'`‘’ʻ]+", " ", norm(s)).strip()


def _inv_head(ctx: Ctx, rows: list[list[str]], title_word: str, unit_id: int | None = None
              ) -> tuple[Unit, str, date | None]:
    """The department (the line above "структурное подразделение"), number and date of an inventory list."""
    flat = [" ".join(compact(r)) for r in rows[:30]]
    if not any("инвентаризационная опись" in norm(t) for t in flat) or not any(title_word in norm(t) for t in flat):
        raise ImportError_("not_inventory_list")
    place = ""
    for i, r in enumerate(rows[:30]):
        if any("структурное подразделение" in norm(c) for c in r):
            same = [c for c in r if c and "структурное подразделение" not in norm(c)]
            above = compact(rows[i - 1]) if i else []
            place = (above or same or [""])[0]      # the name is written above its caption
            break
    key = _fold(place)
    chosen = next((u for u in ctx.units if u.id == unit_id), None) if unit_id else None
    unit = chosen or next((u for u in ctx.units if key and key in (_fold(u.name), _fold(u.short_name or ""))), None) or next(
        (u for u in ctx.units if key and len(key) > 8 and _fold(u.short_name or "").startswith(key)), None)
    if not unit:
        raise ImportError_("unit_not_found", {"name": place})
    number, on = "", None
    for r in rows[:30]:
        if any("инвентаризационная опись" in norm(c) for c in r):
            rest = [c for c in compact(r) if "опись" not in norm(c)]
            number = next((c for c in rest if not parse_date(c)), "")
            on = next((parse_date(c) for c in rest if parse_date(c)), None)
            break
    return unit, number, on


def _inv_cols(rows: list[list[str]]) -> tuple[int, int, int, int] | None:
    """Header row (the one with "По данным бухгалтерского учета"), the sub-header under it, and the book quantity and
    sum columns: the first "количество" and "сумма / стоимость" at or after that heading."""
    for i, r in enumerate(rows[:80]):
        book = next((j for j, c in enumerate(r) if "по данным бухгалтерского" in norm(c)), None)
        if book is None or i + 1 >= len(rows):
            continue
        sub = rows[i + 1]
        q = next((j for j in range(book, len(sub)) if norm(sub[j]).startswith("количество")), None)
        s = next((j for j in range(book, len(sub)) if norm(sub[j]).startswith(("сумма", "стоимость"))), None)
        if q is not None and s is not None:
            return i, q, s, book
    return None


def _inv_lines(rows: list[list[str]], start: int, no_col: int):
    """Data rows: a running number in `no_col`; page headers, column numbers and totals in between are skipped."""
    for r in rows[start:]:
        no = r[no_col].strip() if no_col < len(r) else ""
        if re.fullmatch(r"\d+", no) and any(c for j, c in enumerate(r) if j > no_col + 1 and c and not re.fullmatch(r"\d+", c)):
            yield int(no), r


def _people(rows: list[list[str]]) -> str | None:
    """Who answers for the things: the names signed under "ответственное(ые) лицо(а)"."""
    for i, r in enumerate(rows[:40]):
        if any("ответственн" in norm(c) and "лиц" in norm(c) for c in r):
            names = []
            for rr in rows[i:i + 8]:
                for c in rr:
                    if re.fullmatch(r"[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё'ʻ`\-]+\s+[A-ZА-ЯЁ]\.\s?[A-ZА-ЯЁ]\.?", c.strip()):
                        names.append(c.strip())
            return ", ".join(dict.fromkeys(names)) or None
    return None


def import_inv_os(ctx: Ctx, rows: list[list[str]], commit: bool, unit_id: int | None = None) -> dict:
    """ИНВ-1: each line is one fixed asset of the department, by the books (1C inventory number, year, value)."""
    from .assets import CATEGORIES, event, guess_category, make_inv_no, next_seq, org_prefix
    unit, number, on = _inv_head(ctx, rows, "основных средств", unit_id)
    cols = _inv_cols(rows)
    if not cols:
        raise ImportError_("header_not_found", {"need": "Наименование, Номер инвентарный, По данным бухгалтерского учета"})
    h, cq, cs, _ = cols
    head, sub = [norm(c) for c in rows[h]], [norm(c) for c in rows[h + 1]]
    c_name = next((j for j, c in enumerate(head) if c.startswith("наименование")), 2)
    c_year = next((j for j, c in enumerate(head) if c.startswith("год")), None)
    c_inv = next((j for j, c in enumerate(sub) if c.startswith("инвен")), None)
    c_serial = next((j for j, c in enumerate(sub) if c.startswith("заводск")), None)
    cell = lambda r, j: r[j].strip() if j is not None and j < len(r) else ""  # noqa: E731
    have = {a.ext_inv_no for a in ctx.db.scalars(select(Asset).where(Asset.org_id == ctx.user.org_id,
                                                                      Asset.unit_id == unit.id)) if a.ext_inv_no}
    people = _people(rows)
    lines, total, problems = [], Decimal(0), ctx.problems
    for no, r in _inv_lines(rows, h + 2, 0):
        name, inv = cell(r, c_name), cell(r, c_inv)
        q, value = num(cell(r, cq)) or Decimal(1), num(cell(r, cs))
        year = cell(r, c_year)
        cat = guess_category(name)
        lines.append({"no": no, "name": name, "inv": inv or None, "serial": cell(r, c_serial) or None,
                      "year": int(year) if re.fullmatch(r"\d{4}", year) else None, "qty": int(q),
                      "value": str(value) if value is not None else None, "category": cat,
                      "account": CATEGORIES[cat], "state": "exists" if inv and inv in have else "new"})
        total += value or 0
    if not lines:
        problems.append({"level": "error", "code": "no_rows"})
    old = sum(1 for ln in lines if ln["state"] == "exists")
    if old:
        problems.append({"level": "info", "code": "assets_exist", "params": {"n": old}})
    result = {"summary": {"unit": unit.name, "number": number, "on_date": str(on) if on else None, "lines": len(lines),
                          "total": str(total), "responsible": people}, "preview": lines, "problems": problems}
    if commit:
        if any(p["level"] == "error" for p in problems):
            raise ImportError_("has_errors")
        prefix, seq, made = org_prefix(ctx.db, ctx.user.org_id), next_seq(ctx.db, ctx.user.org_id), 0
        src = f"ИНВ-1 № {number}" + (f" от {on:%d.%m.%Y}" if on else "")
        for ln in lines:
            if ln["state"] == "exists":
                continue
            value = Decimal(ln["value"]) if ln["value"] else None
            a = Asset(org_id=ctx.user.org_id, seq=seq, inv_no=make_inv_no(ln["account"], seq, prefix),
                      ext_inv_no=ln["inv"], category=ln["category"], name=ln["name"][:300], serial=ln["serial"],
                      department=unit.short_name or unit.name, unit_id=unit.id, responsible=people,
                      account=ln["account"], year_in=ln["year"], initial_value=value, qty=max(ln["qty"], 1),
                      source_ref=f"{src}#{ln['no']}"[:120], created_by=ctx.user.id)
            ctx.db.add(a)
            ctx.db.flush()
            event(ctx.db, ctx.user, a, "imported", {"source": src})
            seq += 1
            made += 1
        result["created"], result["unit_id"] = made, unit.id
    return result


def import_inv_mbp(ctx: Ctx, rows: list[list[str]], commit: bool, unit_id: int | None = None) -> dict:
    """ИНВ-3 of low-value items (МБП): the department's list, by the books, replacing an earlier load of the same
    list."""
    unit, number, on = _inv_head(ctx, rows, "товарно-материальных", unit_id)
    cols = _inv_cols(rows)
    if not cols:
        raise ImportError_("header_not_found", {"need": "Наименование, Код, Цена, По данным бухгалтерского учета"})
    h, cq, cs, _ = cols
    head, sub = [norm(c) for c in rows[h]], [norm(c) for c in rows[h + 1]]
    c_no = next((j for j, c in enumerate(head) if c.startswith("номер по")), 1)
    c_acc = next((j for j, c in enumerate(head) if c.startswith("счет")), None)
    c_name = next((j for j, c in enumerate(sub) if c.startswith("наименование, характ")), None)
    c_code = next((j for j, c in enumerate(sub) if c.startswith("код (номенкл")), None)
    c_unit = next((j for j, c in enumerate(sub) if c.startswith("наиме")), None)
    if c_unit == c_name:
        c_unit = next((j for j, c in enumerate(sub) if c.startswith("наиме") and j != c_name), None)
    c_date = next((j for j, c in enumerate(head) if c.startswith("дата приоб")), None)
    c_price = next((j for j, c in enumerate(head) if c.startswith("цена")), None)
    c_inv = next((j for j, c in enumerate(sub) if c.startswith("инвен")), None)
    if c_name is None:
        raise ImportError_("header_not_found", {"need": "наименование, характеристика"})
    cell = lambda r, j: r[j].strip() if j is not None and j < len(r) else ""  # noqa: E731
    lines, total, problems = [], Decimal(0), ctx.problems
    for no, r in _inv_lines(rows, h + 2, c_no):
        q, a = num(cell(r, cq)), num(cell(r, cs))
        if not q or a is None:
            continue
        acc = cell(r, c_acc)
        lines.append({"no": no, "account": acc or "014.3", "code": cell(r, c_code) or None, "name": cell(r, c_name),
                      "unit": cell(r, c_unit) or "шт", "acquired": str(parse_date(cell(r, c_date)) or "") or None,
                      "price": str(num(cell(r, c_price)) or wf.q2(a / q)), "qty": str(q), "amount": str(a),
                      "inv": cell(r, c_inv) or None})
        total += a
    if not lines:
        problems.append({"level": "error", "code": "no_rows"})
    src = f"ИНВ-3 № {number}" + (f" от {on:%d.%m.%Y}" if on else "")
    old = ctx.db.scalars(select(LowValueItem).where(LowValueItem.org_id == ctx.user.org_id,
                                                    LowValueItem.unit_id == unit.id)).all()
    if old:
        problems.append({"level": "warn", "code": "mbp_replaced", "params": {"n": len(old), "unit": unit.name}})
    result = {"summary": {"unit": unit.name, "number": number, "on_date": str(on) if on else None,
                          "lines": len(lines), "total": str(total)}, "preview": lines, "problems": problems}
    if commit:
        if any(p["level"] == "error" for p in problems):
            raise ImportError_("has_errors")
        for o in old:
            ctx.db.delete(o)
        for ln in lines:
            ctx.db.add(LowValueItem(org_id=ctx.user.org_id, unit_id=unit.id, line_no=ln["no"], account=ln["account"][:20],
                                    code=ln["code"], name=ln["name"][:300], unit_name=ln["unit"][:30],
                                    acquired=date.fromisoformat(ln["acquired"]) if ln["acquired"] else None,
                                    price=Decimal(ln["price"]), qty=Decimal(ln["qty"]), amount=Decimal(ln["amount"]),
                                    inv_no=ln["inv"], source=src[:120], created_by=ctx.user.id))
        ctx.db.flush()
        result["created"], result["unit_id"] = len(lines), unit.id
    return result


# ------------------------------------------------------------------ printed forms

def _lines_from_form(ctx: Ctx, rows: list[list[str]], kind: str) -> list[dict]:
    out = []
    for row in rows:
        cells = compact(row)
        idx = next((i for i, c in enumerate(cells) if CODE_RE.match(c.replace(" ", ""))), None)
        if idx is None or idx == 0:
            continue
        nums_after = [num(c) for c in cells[idx + 1:]]
        if sum(1 for n in nums_after if n is not None) < 3:
            continue
        code = cells[idx]
        before = cells[:idx]
        account = before[-1] if len(before) > 1 and re.fullmatch(r"\d{4}", before[-1]) else None
        name = " ".join(before[:-1] if account else before)
        rest = cells[idx + 1:]
        okei = None
        if kind == "receipt" and rest and re.fullmatch(r"\d{3,4}", rest[0]):
            okei, rest = rest[0], rest[1:]
        unit = rest[0] if rest and num(rest[0]) is None else ""
        values = [num(c) for c in (rest[1:] if unit else rest)]
        values = [v for v in values if v is not None]
        def product(q, p, s) -> bool:       # q × p = s (tolerates 1C rounding)
            return abs(q * p - s) <= max(Decimal("0.05"), abs(s) * Decimal("0.0005"))

        if kind == "requisition":           # затребовано, отпущено, цена, сумма (отпущено empty until released)
            if len(values) >= 4:
                q_req, q_rel, price = values[0], values[1], values[2]
            elif len(values) == 3 and product(values[0], values[1], values[2]):
                q_req, q_rel, price = values[0], None, values[1]
            else:
                continue
            vat = Decimal(0)
        else:                                # по документу, принято, цена, сумма без НДС, НДС, всего
            if len(values) == 5 and product(values[0], values[1], values[2]):
                values.insert(1, None)       # принято empty until the warehouse accepted it
            if len(values) < 4:
                continue
            q_req, q_rel, price = values[0], values[1], values[2]
            amount = values[3]
            vat_amount = values[4] if len(values) > 4 else Decimal(0)
            vat = wf.q2(vat_amount / amount * 100) if amount else Decimal(0)
            vat = Decimal(round(vat))       # 12.00 / 6.00 / 0
        out.append({"code": code, "name": name.strip(), "account": account, "unit": unit, "okei": okei,
                    "qty_requested": str(q_req), "qty_actual": None if q_rel is None else str(q_rel), "price": str(price), "vat_rate": str(vat)})
    return out


def import_form(ctx: Ctx, rows: list[list[str]], kind: str, commit: bool) -> dict:
    flat = [" ".join(compact(r)) for r in rows]
    number = None
    for text in flat[:12]:
        m = re.search(r"(?:треб|требование|ордер)[^№]*№\s*\|?\s*([\w\-/]+)", text, re.I)
        if m:
            number = m[1]
            break
    if not number:
        for r in rows[:12]:
            c = compact(r)
            for i, cell in enumerate(c):
                if cell.endswith("№") and i + 1 < len(c):
                    number = c[i + 1]
    doc_date = next((d for d in (parse_date(t) for t in flat[:15]) if d), None)
    warehouse = recipient = None
    for r in rows[:15]:
        for cell in compact(r):
            u = ctx.find_unit(cell)
            if u and u.kind == "warehouse" and not warehouse:
                warehouse = u
            elif u and u.kind != "warehouse" and not recipient:
                recipient = u
    lines = _lines_from_form(ctx, rows, kind)
    counterparty = None
    extra: dict = {}
    if kind == "receipt":
        for r in rows[:15]:
            c = compact(r)
            if c and parse_date(c[0]) and len(c) >= 4:
                # Дата | Код вида операции | Склад | Поставщик | код аналитики | корр. счет | номер документа
                sup = next((x for x in c[1:] if ("\"" in x or "korxona" in x.lower() or "ооо" in x.lower()
                                                 or " xk" in x.lower() or "мчж" in x.lower())), None)
                code_1c = next((x for x in c if re.fullmatch(r"[A-ZА-Я]{2}-\d{4,}", x)), None)
                corr = next((x for x in c if re.fullmatch(r"\d{4}", x)), None)
                basis = next((x for x in c if " от " in x), None)
                extra = {"supplier": sup, "supplier_code": code_1c, "corr_account": corr, "basis_doc": basis}
                break
        if extra.get("supplier_code"):
            counterparty = ctx.db.scalar(select(Counterparty).where(
                Counterparty.org_id == ctx.user.org_id, Counterparty.code_1c == extra["supplier_code"]))
        if not counterparty and extra.get("supplier"):
            for cp in ctx.db.scalars(select(Counterparty).where(Counterparty.org_id == ctx.user.org_id)):
                if norm(cp.name).replace(" ", "") == norm(extra["supplier"]).replace(" ", ""):
                    counterparty = cp
    problems = ctx.problems
    if not number:
        problems.append({"level": "error", "code": "no_number"})
    if not doc_date:
        problems.append({"level": "error", "code": "no_date"})
    if not warehouse:
        problems.append({"level": "warn", "code": "warehouse_not_found"})
    if kind == "requisition" and not recipient:
        problems.append({"level": "warn", "code": "recipient_not_found"})
    if not lines:
        problems.append({"level": "error", "code": "no_rows"})
    dup = None
    if number and doc_date:
        dup = ctx.db.scalar(select(Document.id).where(Document.org_id == ctx.user.org_id, Document.doc_type == kind,
                                                      Document.number == number, Document.doc_date == doc_date))
        if dup:
            problems.append({"level": "error", "code": "already_imported", "params": {"id": dup}})
    for ln in lines:
        if ln["code"] not in ctx.noms:
            problems.append({"level": "info", "code": "new_nomenclature", "params": {"code": ln["code"], "name": ln["name"]}})
    head = {"number": number, "doc_date": str(doc_date) if doc_date else None,
            "warehouse": warehouse.name if warehouse else None, "recipient": recipient.name if recipient else None,
            "counterparty": counterparty.name if counterparty else extra.get("supplier"), **extra}
    result = {"summary": head, "preview": lines, "problems": problems}
    if commit:
        if any(p["level"] == "error" for p in problems):
            raise ImportError_("has_errors")
        if kind == "receipt" and not counterparty and extra.get("supplier"):
            counterparty = Counterparty(org_id=ctx.user.org_id, name=extra["supplier"].strip(),
                                        code_1c=extra.get("supplier_code"))
            ctx.db.add(counterparty)
            ctx.db.flush()
        doc = Document(org_id=ctx.user.org_id, doc_type=kind, number=number, doc_date=doc_date, status="draft",
                       warehouse_id=warehouse.id if warehouse else None,
                       unit_id=recipient.id if (recipient and kind == "requisition") else None,
                       counterparty_id=counterparty.id if counterparty else None,
                       corr_account=extra.get("corr_account"), basis_doc=extra.get("basis_doc"),
                       created_by=ctx.user.id, notes="1C dan import qilingan")
        for i, ln in enumerate(lines, start=1):
            n = ctx.nomenclature(ln["code"], ln["name"], ln["unit"], ln["account"], ln["okei"], True)
            doc.lines.append(DocumentLine(line_no=i, nomenclature_id=n.id, qty_requested=Decimal(ln["qty_requested"]),
                                          price=Decimal(ln["price"]), vat_rate=Decimal(ln["vat_rate"])))
        has_head = bool(doc.unit_id and ctx.db.scalar(select(User.id).where(
            User.unit_id == doc.unit_id, User.role == "station_head", User.is_active.is_(True)).limit(1)))
        wf.create_steps(doc, ctx.user.role, has_head)
        ctx.db.add(doc)
        ctx.db.flush()
        result["document_id"] = doc.id
    return result


def run_import(db: Session, user: User, kind: str, filename: str, data: bytes, commit: bool,
               warehouse_id: int | None = None, on_date: date | None = None, unit_id: int | None = None) -> dict:
    if kind == "assets":
        from .assets import import_assets
        return import_assets(db, user, read_sheets(filename, data), commit)
    if kind == "users":
        from .users import import_users
        return import_users(db, user, read_rows(filename, data), commit)
    rows = read_rows(filename, data)
    ctx = Ctx(db, user)
    if kind == "units":
        res = import_units(ctx, rows, commit)
    elif kind == "nomenclature":
        res = import_nomenclature(ctx, rows, commit)
    elif kind == "balances":
        res = import_balances(ctx, rows, commit, warehouse_id, on_date)
    elif kind in ("requisition", "receipt"):
        res = import_form(ctx, rows, kind, commit)
    elif kind == "material_report":
        res = import_material_report(ctx, rows, commit)
    elif kind == "inv_os":
        res = import_inv_os(ctx, rows, commit, unit_id)
    elif kind == "inv_mbp":
        res = import_inv_mbp(ctx, rows, commit, unit_id)
    else:
        raise ImportError_("unknown_kind")
    res.setdefault("problems", ctx.problems)
    res["new_nomenclature"] = sorted(set(ctx.created_noms))
    return res


# ------------------------------------------------------------------ material lines for a document form

# Header words of a plain table of materials (Uzbek, Russian, English); a cell counts for the first column it fits.
# Code before name: "Номенклатурный номер" names the code column, "Номенклатура" alone the name column.
_LINE_COLS = (
    ("code", lambda c: any(k in c for k in ("код", "kod", "code", "шифр"))
     or (("номенкл" in c or "nomenkl" in c) and any(k in c for k in ("номер", "№", "raqam", "number")))),
    ("name", lambda c: any(k in c for k in ("наимен", "nomi", "name", "материал", "material", "номенкл", "nomenkl"))),
    ("unit", lambda c: any(k in c for k in ("ед.", "ед ", "изм", "o'lch", "о'лч", "birlik", "unit"))),
    ("qty", lambda c: any(k in c for k in ("кол", "miqdor", "soni", "qty", "quantity", "затреб", "talab", "по документу"))),
    ("price", lambda c: any(k in c for k in ("цена", "narx", "price"))),
    ("vat", lambda c: any(k in c for k in ("ндс", "qqs", "vat")) and any(k in c for k in ("%", "ставк", "stavka", "rate"))),
)
_TOTAL_WORDS = ("итого", "всего", "jami", "total")


def _head_text(cell: str) -> str:
    return norm(cell).replace("‘", "'").replace("’", "'").replace("ʻ", "'").replace("`", "'")


def _table_lines(rows: list[list[str]]) -> list[dict] | None:
    """A plain table with a header row (e.g. the template from /import/lines/template.xlsx)."""
    for i, row in enumerate(rows[:40]):
        cols: dict[str, int] = {}
        for j, cell in enumerate(row):
            c = _head_text(cell)
            if not c or len(c) > 60:
                continue
            key = next((k for k, fits in _LINE_COLS if k not in cols and fits(c)), None)
            if key:
                cols[key] = j
        if "qty" not in cols or not ("code" in cols or "name" in cols):
            continue
        out = []
        for r_no, r in enumerate(rows[i + 1:], start=i + 2):
            get = lambda k: (r[cols[k]].strip() if k in cols and cols[k] < len(r) else "")
            code, name, q = get("code").replace(" ", ""), get("name"), num(get("qty"))
            if any(w in norm(" ".join(r[:3])) for w in _TOTAL_WORDS):
                continue
            if not (code or name) or q is None or q <= 0:
                continue
            vat = num(get("vat").replace("%", ""))
            out.append({"row": r_no, "code": code, "name": name, "unit": get("unit"), "qty": q,
                        "price": num(get("price")), "vat_rate": vat if vat is not None and vat <= 100 else None})
        return out
    return None


def parse_lines(db: Session, user: User, filename: str, data: bytes, doc_type: str) -> dict:
    """Material lines from a spreadsheet, for filling a document form: a plain table with a header row, or a 1C
    print form (Требование-накладная, Приходный ордер). Each line is matched to the nomenclature by its number,
    else by its name; lines that match nothing are listed, not created. Nothing is written."""
    rows = read_rows(filename, data)
    lines, source = _table_lines(rows), "table"
    if not lines:
        ctx = Ctx(db, user)
        first = "receipt" if doc_type == "receipt" else "requisition"
        for kind in (first, "requisition" if first == "receipt" else "receipt"):
            found = _lines_from_form(ctx, rows, kind)
            if found:
                lines, source = [{"row": None, "code": ln["code"].replace(" ", ""), "name": ln["name"],
                                  "unit": ln["unit"], "qty": Decimal(ln["qty_requested"]),
                                  "price": Decimal(ln["price"]),
                                  "vat_rate": Decimal(ln["vat_rate"]) if kind == "receipt" else None}
                                 for ln in found], "1c"
                break
    if not lines:
        raise ImportError_("no_rows")
    noms = db.scalars(select(Nomenclature).where(Nomenclature.org_id == user.org_id,
                                                 Nomenclature.is_active.is_not(False))).all()
    by_code = {n.code.replace(" ", "").upper(): n for n in noms}
    by_name: dict[str, Nomenclature] = {}
    for n in noms:
        by_name.setdefault(norm(n.name), n)
    found, missing = [], []
    for ln in lines:
        n = (by_code.get(ln["code"].upper()) if ln["code"] else None) or by_name.get(norm(ln["name"]))
        if n:
            found.append({**ln, "nomenclature": n})
        else:
            missing.append({"row": ln["row"], "code": ln["code"], "name": ln["name"], "qty": str(ln["qty"])})
    return {"source": source, "lines": found, "missing": missing}
