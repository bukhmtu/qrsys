"""Printed forms in exactly the layout of the 1C printouts the accountants use.

The original 1C files (backend/app/forms/*.xls) are the templates: their column widths, row heights, merged
cells, fonts and borders are read once, the document's values are put into the same cells, the line row is
repeated for every line, and the result is written out either as .xlsx (download) or as HTML (print preview,
"save as PDF" in the browser). Invoices have no 1C template: their form follows the Soliq/Didox printout. The
write-off act (Акт списания) has no 1C template either; it is laid out in code in the same style.
"""
from __future__ import annotations

import copy
import html
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import xlrd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from .models import Document, Organization
from .workflow import doc_totals, line_values

FORMS = Path(__file__).parent / "forms"
RU_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
             "октября", "ноября", "декабря"]
RU_MONTHS_NOM = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
                 "Ноябрь", "Декабрь"]
UZ_MONTHS = ["январ", "феврал", "март", "апрел", "май", "июн", "июл", "август", "сентябр", "октябр", "ноябр",
             "декабр"]

# ------------------------------------------------------------------ template model

# xls border line styles -> (openpyxl style, css width/style)
LINE = {1: ("thin", "1px solid"), 2: ("medium", "2px solid"), 3: ("dashed", "1px dashed"),
        4: ("dotted", "1px dotted"), 5: ("thick", "3px solid"), 6: ("double", "3px double"),
        7: ("hair", "1px solid"), 8: ("mediumDashed", "2px dashed")}
H_ALIGN = {1: "left", 2: "center", 3: "right", 4: "fill", 5: "justify", 6: "centerContinuous"}
V_ALIGN = {0: "top", 1: "center", 2: "bottom", 3: "justify"}


@dataclass(frozen=True)
class Style:
    font: str = "Arial"
    size: float = 8.0
    bold: bool = False
    italic: bool = False
    underline: bool = False
    h: str | None = None
    v: str = "bottom"
    wrap: bool = False
    borders: tuple = (0, 0, 0, 0)  # left, right, top, bottom (xls line style codes)
    fill: str | None = None
    num: str = "General"

    def replace(self, **kw) -> "Style":
        return Style(**{**self.__dict__, **kw})


@dataclass
class Row:
    height: float                      # points
    cells: dict[int, list] = field(default_factory=dict)   # col -> [value, Style]
    merges: list[tuple[int, int, int]] = field(default_factory=list)  # (c1, c2, rowspan) starting here


@dataclass
class Sheet:
    widths: list[float]                # characters
    rows: list[Row]
    landscape: bool = True


def _colour(book, idx) -> str | None:
    rgb = book.colour_map.get(idx)
    if not rgb or idx in (64, 65) or rgb == (255, 255, 255):
        return None
    return "%02X%02X%02X" % rgb


@lru_cache(maxsize=None)
def _template(name: str) -> Sheet:
    book = xlrd.open_workbook(str(FORMS / name), formatting_info=True)
    sh = book.sheet_by_index(0)
    styles: dict[int, Style] = {}

    def style(xf_i: int) -> Style:
        if xf_i not in styles:
            xf = book.xf_list[xf_i]
            f = book.font_list[xf.font_index]
            b, a = xf.border, xf.alignment
            fill = _colour(book, xf.background.pattern_colour_index) if xf.background.fill_pattern else None
            styles[xf_i] = Style(font=f.name if f.name != "Dummy Font" else "Arial", size=f.height / 20,
                                 bold=bool(f.bold), italic=bool(f.italic), underline=bool(f.underline_type),
                                 h=H_ALIGN.get(a.hor_align), v=V_ALIGN.get(a.vert_align, "bottom"),
                                 wrap=bool(a.text_wrapped),
                                 borders=(b.left_line_style, b.right_line_style, b.top_line_style,
                                          b.bottom_line_style), fill=fill)
        return styles[xf_i]

    ncols = max(sh.ncols, max(sh.colinfo_map, default=0) + 1)
    default_w = sh.defcolwidth * 256 if sh.defcolwidth else 2340
    widths = [(sh.colinfo_map[c].width if c in sh.colinfo_map else default_w) / 256 for c in range(ncols)]
    nrows = max(sh.nrows, max(sh.rowinfo_map, default=0) + 1)
    rows = []
    for r in range(nrows):
        h = sh.rowinfo_map[r].height / 20 if r in sh.rowinfo_map else 12.75
        row = Row(height=h)
        if r < sh.nrows:
            for c in range(sh.ncols):
                xf_i = sh.cell_xf_index(r, c)
                v = sh.cell_value(r, c)
                row.cells[c] = [v if v != "" else None, style(xf_i)]
        rows.append(row)
    for r1, r2, c1, c2 in sh.merged_cells:
        rows[r1].merges.append((c1, c2 - 1, r2 - r1))
    return Sheet(widths=widths, rows=rows)


class Form:
    """A template copy being filled. Cells are always addressed by the template's (0-based) row and column,
    also after lines() has repeated the line row."""

    def __init__(self, template: str | Sheet):
        self.sheet = copy.deepcopy(template if isinstance(template, Sheet) else _template(template))
        self.shift = 0
        self.line_row: int | None = None

    def row(self, r: int) -> Row:
        if self.line_row is not None and r > self.line_row:
            r += self.shift
        return self.sheet.rows[r]

    def put(self, r: int, c: int, value, **style) -> None:
        cell = self.row(r).cells.setdefault(c, [None, Style()])
        cell[0] = value
        if style:
            cell[1] = cell[1].replace(**style)

    def clear(self, r: int, c: int) -> None:
        cell = self.row(r).cells.get(c)
        if cell:
            cell[0] = None

    def lines(self, proto: int, drop: range, values: list[dict[int, object]], name_col: int | None = None,
              num: dict[int, str] | None = None) -> None:
        """Repeat template row `proto` for every line (dropping the template's sample rows `drop`)."""
        rows = self.sheet.rows
        base = rows[proto]
        for c in base.cells:
            base.cells[c][0] = None
        new = []
        for vals in values:
            row = copy.deepcopy(base)
            for c, v in vals.items():
                cell = row.cells.setdefault(c, [None, Style()])
                cell[0] = v
                if num and c in num and isinstance(v, (int, float, Decimal)):
                    cell[1] = cell[1].replace(num=num[c])
            if name_col is not None:
                row.height = max(base.height, _fit_height(self, row, name_col))
            new.append(row)
        if not new:
            new = [copy.deepcopy(base)]
        removed = {proto, *drop}
        first = min(removed)
        kept_before = rows[:first]
        kept_after = [x for i, x in enumerate(rows[first:], start=first) if i not in removed]
        self.sheet.rows = kept_before + new + kept_after
        # template rows below the block move by this much (the dropped sample rows sit right after proto)
        self.line_row = proto
        self.shift = len(new) - 1 - len([i for i in drop if i > proto])


def _fit_height(form: Form, row: Row, col: int) -> float:
    text = row.cells.get(col, [None])[0]
    if not text:
        return 0
    span = next(((c1, c2) for c1, c2, _ in row.merges if c1 == col), (col, col))
    chars = sum(form.sheet.widths[c] for c in range(span[0], span[1] + 1)) * 1.15
    size = row.cells[col][1].size
    lines = max(1, math.ceil(len(str(text)) / max(chars * 8 / size, 1)))
    return lines * size * 1.45 + 3


# ------------------------------------------------------------------ writers

def _side(code: int) -> Side:
    return Side(style=LINE[code][0], color="000000") if code in LINE else Side()


def to_xlsx(form: Form, title: str) -> bytes:
    sh = form.sheet
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.sheet_view.showGridLines = False
    for i, w in enumerate(sh.widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = round(w + 0.0, 2)
    cache: dict[Style, tuple] = {}
    for r, row in enumerate(sh.rows, start=1):
        ws.row_dimensions[r].height = row.height
        for c, (value, st) in row.cells.items():
            cell = ws.cell(row=r, column=c + 1)
            if value is not None:
                cell.value = float(value) if isinstance(value, Decimal) else value
            if st not in cache:
                cache[st] = (Font(name=st.font, size=st.size, bold=st.bold, italic=st.italic,
                                  underline="single" if st.underline else None),
                             Alignment(horizontal=st.h, vertical=st.v, wrap_text=st.wrap),
                             Border(left=_side(st.borders[0]), right=_side(st.borders[1]), top=_side(st.borders[2]),
                                    bottom=_side(st.borders[3])),
                             PatternFill("solid", fgColor=st.fill) if st.fill else None)
            font, align, border, fill = cache[st]
            cell.font, cell.alignment, cell.border = font, align, border
            if fill:
                cell.fill = fill
            if st.num != "General":
                cell.number_format = st.num
    for r, row in enumerate(sh.rows, start=1):
        for c1, c2, span in row.merges:
            if c2 > c1 or span > 1:
                ws.merge_cells(start_row=r, start_column=c1 + 1, end_row=r + span - 1, end_column=c2 + 1)
    ps = ws.page_setup
    ps.orientation = "landscape" if sh.landscape else "portrait"
    ps.paperSize = ws.PAPERSIZE_A4
    ps.fitToWidth, ps.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def fmt_num(v, num: str) -> str:
    """Numbers the way 1C prints them: 4 642 857,14 (space for thousands, comma for decimals)."""
    if isinstance(v, str):
        return v
    d = Decimal(str(v))
    if "0.00" in num:
        s = f"{d:,.2f}"
    else:
        s = f"{d.normalize():,f}" if d != d.to_integral() else f"{int(d):,}"
    return s.replace(",", " ").replace(".", ",")


def to_html(form: Form) -> str:
    sh = form.sheet
    px = [max(1, round(w * 7 + 1)) for w in sh.widths]
    covered: set[tuple[int, int]] = set()
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    for r, row in enumerate(sh.rows):
        for c1, c2, span in row.merges:
            spans[(r, c1)] = (c2 - c1 + 1, span)
            for rr in range(r, r + span):
                for cc in range(c1, c2 + 1):
                    if (rr, cc) != (r, c1):
                        covered.add((rr, cc))
    out = [f'<table class="xf" style="width:{sum(px)}px"><colgroup>',
           "".join(f'<col style="width:{w}px">' for w in px), "</colgroup>"]
    ncols = len(px)
    for r, row in enumerate(sh.rows):
        out.append(f'<tr style="height:{round(row.height * 4 / 3)}px">')
        for c in range(ncols):
            if (r, c) in covered:
                continue
            value, st = row.cells.get(c, [None, Style()])
            cs, rs = spans.get((r, c), (1, 1))
            # a merged block takes its right/bottom borders from its edge cells, like Excel does
            right = row.cells.get(c + cs - 1, [None, st])[1].borders[1] if cs > 1 else st.borders[1]
            last = sh.rows[r + rs - 1] if rs > 1 else row
            bottom = last.cells.get(c, [None, st])[1].borders[3] if rs > 1 else st.borders[3]
            css = [f"font-size:{st.size:g}pt"]
            if st.bold:
                css.append("font-weight:700")
            if st.italic:
                css.append("font-style:italic")
            if st.underline:
                css.append("text-decoration:underline")
            is_num = isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
            h = st.h or ("right" if is_num else "left")
            css.append(f"text-align:{'center' if h == 'centerContinuous' else h}")
            css.append(f"vertical-align:{'middle' if st.v == 'center' else st.v}")
            css.append("white-space:pre-wrap" if st.wrap else "white-space:pre")
            for side, code in zip(("left", "right", "top", "bottom"), (st.borders[0], right, st.borders[2], bottom)):
                if code in LINE:
                    css.append(f"border-{side}:{LINE[code][1]} #000")
            if st.fill:
                css.append(f"background:#{st.fill}")
            text = "" if value is None else fmt_num(value, st.num) if is_num else str(value)
            attrs = (f' colspan="{cs}"' if cs > 1 else "") + (f' rowspan="{rs}"' if rs > 1 else "")
            out.append(f'<td{attrs} style="{";".join(css)}">{html.escape(text)}</td>')
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


# ------------------------------------------------------------------ document data helpers

def _q(v) -> float | None:
    return None if v is None else float(Decimal(v))


def _signer(doc: Document, *actions: str):
    return next((s for s in doc.steps if s.action in actions and s.status == "signed" and s.user), None)


def _name(doc: Document, *actions: str) -> str:
    s = _signer(doc, *actions)
    return s.user.full_name if s else ""


def _position(doc: Document, *actions: str) -> str:
    s = _signer(doc, *actions)
    return (s.user.position or "") if s else ""


def _ru_date(d: date) -> str:
    return f"{d.day} {RU_MONTHS[d.month - 1]} {d.year} г."


def _org_line(org: Organization) -> str:
    region = next((p.strip() for p in (org.address or "").split(",") if "вилоят" in p.lower()), "")
    return ", ".join(x for x in (org.short_name.upper(), f"ИНН {org.inn}" if org.inn else "", region) if x)


def _place(org: Organization, unit) -> str:
    if not unit:
        return ""
    return f"{org.code_1c} | {unit.name}" if org.code_1c else unit.name


QTY = "#,##0.###"
MONEY = "#,##0.00"


# ------------------------------------------------------------------ forms

def receipt_form(doc: Document, org: Organization) -> Form:
    """Приходный ордер (M-4), as printed by 1C."""
    f = Form("m4_prixodnyi_order.xls")
    cp = doc.counterparty
    f.put(2, 10, doc.number)
    f.put(3, 5, _org_line(org))
    f.put(5, 5, doc.warehouse.short_name if doc.warehouse and doc.warehouse.short_name else None)
    f.put(9, 1, doc.doc_date.strftime("%d.%m.%Y"))
    f.put(9, 2, None)
    f.put(9, 3, _place(org, doc.warehouse))
    f.put(9, 8, cp.name if cp else None)
    f.put(9, 14, cp.code_1c if cp else None)
    f.put(9, 22, doc.corr_account)
    f.put(9, 24, doc.analytic_account)
    f.put(9, 28, doc.basis_doc)
    f.put(9, 31, doc.payment_doc)
    rows = []
    for ln in doc.lines:
        v = line_values(ln)
        n = ln.nomenclature
        rows.append({1: n.name, 6: n.code, 7: n.unit_code, 9: n.unit_name, 13: _q(ln.qty_requested),
                     15: _q(ln.qty_actual), 18: _q(ln.price), 21: _q(v["amount"]), 23: _q(v["vat"]),
                     26: _q(v["total"])})
    f.lines(14, range(0), rows, name_col=1, num={13: QTY, 15: QTY, 18: MONEY, 21: MONEY, 23: MONEY, 26: MONEY})
    t = doc_totals(doc)
    accepted = sum((Decimal(ln.qty_actual) for ln in doc.lines if ln.qty_actual is not None), Decimal(0))
    for c, v, num in ((15, _q(accepted) if any(ln.qty_actual is not None for ln in doc.lines) else None, QTY),
                      (21, _q(t["amount"]), MONEY), (23, _q(t["vat"]), MONEY), (26, _q(t["total"]), MONEY)):
        f.put(15, c, v, num=num)
    # Принял (storekeeper) / Сдал (supplier's representative)
    f.put(18, 4, _position(doc, "accepted") or None)
    f.put(18, 20, _name(doc, "accepted") or None)
    f.put(22, 20, doc.via_person)
    return f


def requisition_form(doc: Document, org: Organization, transfer: bool = False) -> Form:
    """Требование-накладная, форма МФУ №25 (also used for warehouse-to-warehouse transfers)."""
    f = Form("mfu25_trebovanie.xls")
    f.put(0, 2, org.short_name.upper())
    f.put(1, 10, f"{'накл' if transfer else 'треб'} № {doc.number}")
    f.put(2, 3, _ru_date(doc.doc_date))
    f.put(4, 2, doc.via_person)
    if transfer:
        f.put(5, 2, _name(doc, "prepared"))
        f.put(7, 2, _name(doc, "verified"))
    else:
        f.put(5, 2, _name(doc, "requested") or _name(doc, "checked"))
        f.put(7, 2, _name(doc, "verified"))
    f.put(9, 2, _name(doc, "approved"))
    f.put(11, 2, _name(doc, "released"))
    f.put(9, 7, _place(org, doc.warehouse))
    f.put(9, 8, doc.operation_type or ("Внутреннее перемещение" if transfer else None))
    f.put(9, 9, _place(org, doc.unit))
    f.put(9, 11, doc.cost_code)
    f.put(9, 12, doc.analytic_account)
    rows = []
    total_qty = Decimal(0)
    total = Decimal(0)
    for ln in doc.lines:
        n = ln.nomenclature
        q = Decimal(ln.qty_actual) if ln.qty_actual is not None else None
        amount = (q if q is not None else Decimal(ln.qty_requested)) * Decimal(ln.price)
        total_qty += q if q is not None else Decimal(ln.qty_requested)
        total += amount
        rows.append({3: n.name, 4: n.account, 5: n.code, 6: n.unit_name,
                     8: _q(ln.qty_requested), 9: _q(q), 10: _q(ln.price), 11: float(amount.quantize(Decimal("0.01")))})
    f.lines(14, range(15, 20), rows, name_col=3, num={8: QTY, 9: QTY, 10: MONEY, 11: MONEY})
    f.put(20, 0, f"Всего: {fmt_num(float(total_qty), QTY)}")
    f.put(20, 11, float(total.quantize(Decimal("0.01"))), num=MONEY)
    released = _name(doc, "released")
    received = _name(doc, "accepted" if transfer else "received")
    f.put(22, 0, f"Отпустил  {released}" if released else "Отпустил___________________")
    f.put(22, 6, f"Принял  {received}" if received else "Принял  ___________________")
    return f


def material_report_form(rep: dict, org: Organization) -> Form:
    """Материальный отчет of one unit for a period, in the layout of the 1C report (one line per material and lot)."""
    f = Form("material_report.xls")
    d1, d2 = rep["d1"], rep["d2"]
    month = f"{RU_MONTHS_NOM[d1.month - 1]} {d1.year} г." if d1.day == 1 and (d2 + timedelta(days=1)).day == 1 \
        and d1.month == d2.month else f"период {d1:%d.%m.%Y} - {d2:%d.%m.%Y}"
    f.put(6, 0, f"За {month}")
    f.put(7, 0, f"По складу {_place(org, rep['unit'])}")
    f.put(9, 6, f"Остаток на {d1:%d.%m.%Y}")
    f.put(9, 12, f"Остаток на {d2 + timedelta(days=1):%d.%m.%Y}")

    def v(x):
        return float(x) if x else None
    rows = []
    for i, r in enumerate(rep["rows"], start=1):
        n, b = r["nomenclature"], r["batch"]
        rows.append({0: str(i), 1: n.account, 2: n.name, 3: n.code, 4: n.unit_name, 5: float(r["price"]),
                     6: v(r["opening_qty"]), 7: v(r["opening_amount"]), 8: v(r["in_qty"]), 9: v(r["in_amount"]),
                     10: v(r["out_qty"]), 11: v(r["out_amount"]), 12: v(r["closing_qty"]),
                     13: v(r["closing_amount"]), 14: b.supplier if b else None,
                     15: f"{b.received_date:%d.%m.%Y}" if b and b.received_date else None,
                     16: b.supplier_inn if b else None})
    f.lines(11, range(12, 39), rows, name_col=2)
    t = rep["totals"]
    for c, k in ((6, "opening_qty"), (7, "opening_amount"), (8, "in_qty"), (9, "in_amount"), (10, "out_qty"),
                 (11, "out_amount"), (12, "closing_qty"), (13, "closing_amount")):
        f.put(39, c, v(t[k]))
    return f


def _act_sheet() -> Sheet:
    """Акт списания материалов: the same fonts, borders and widths as the 1C forms."""
    base, thin = Style(), (1, 1, 1, 1)
    widths = [5.0, 8.0, 42.0, 14.0, 8.0, 11.0, 13.0, 15.0, 26.0, 12.0]
    rows = [Row(12.75) for _ in range(21)]

    def put(r, c, text=None, c2=None, **kw):
        rows[r].cells[c] = [text, base.replace(**kw)]
        if c2 is not None:
            rows[r].merges.append((c, c2, 1))
            for cc in range(c + 1, c2 + 1):
                rows[r].cells[cc] = [None, base.replace(**kw)]
    put(0, 0, None, 5)
    put(0, 7, "УТВЕРЖДАЮ", 9, h="center", bold=True)
    put(1, 7, None, 9, h="center")
    put(2, 7, '"_____" _______________ 20_____ г.', 9, h="center")
    put(4, 0, None, 9, h="center", bold=True, size=11.0)
    rows[4].height = 16.5
    put(5, 0, None, 9, h="center")
    put(7, 0, None, 9)
    put(8, 0, None, 9)
    put(9, 0, None, 9, wrap=True)
    heads = ["№", "Счет", "Наименование", "Код", "Ед. изм.", "Количество", "Цена", "Сумма", "Поставщик",
             "Дата поступления"]
    for c, text in enumerate(heads):
        put(11, c, text, h="center", v="center", wrap=True, borders=thin)
    rows[11].height = 24.0
    for c in range(10):
        put(12, c, None, h="right" if c in (5, 6, 7) else "center" if c in (0, 4, 9) else None, v="top",
            wrap=c in (2, 8), borders=thin)
    for c in range(10):
        put(13, c, "Итого:" if c == 2 else None, h="right" if c in (5, 7) else None, bold=c in (2, 5, 7),
            borders=thin)
    for r, label in ((15, "Составил"), (16, "Проверил (материальный бухгалтер)"), (17, "Главный бухгалтер"),
                     (18, "Утвердил")):
        put(r, 0, label, 2)
        put(r, 3, None, 5, borders=(0, 0, 0, 1))
        put(r, 6, None, 8)
        rows[r].height = 18.0
    return Sheet(widths=widths, rows=rows, landscape=True)


def _act_parts(doc: Document):
    """What each line of the act takes, lot by lot: the posted moves, or (before posting) today's FIFO."""
    from sqlalchemy import select
    from sqlalchemy.orm import object_session
    from . import stock
    from .models import Batch, UnitMove
    db = object_session(doc)
    out = []
    for ln in doc.lines:
        moves = db.scalars(select(UnitMove).where(UnitMove.line_id == ln.id, UnitMove.document_id == doc.id)).all()
        if moves:
            parts = [stock.Lot(m.batch_id, -Decimal(m.qty), -Decimal(m.amount)) for m in moves]
        elif doc.unit and doc.status not in ("completed", "rejected"):
            parts = stock.take(stock.lots(db, doc.unit, ln.nomenclature_id), Decimal(ln.qty_requested), ln.price)
        else:
            parts = [stock.Lot(None, Decimal(ln.qty_requested), Decimal(ln.qty_requested) * Decimal(ln.price))]
        for p in parts:
            out.append((ln, p, db.get(Batch, p.batch_id) if p.batch_id else None))
    return out


def writeoff_form(doc: Document, org: Organization) -> Form:
    f = Form(_act_sheet())
    f.put(0, 0, _org_line(org))
    f.put(1, 7, f"Руководитель ____________ {_name(doc, 'approved')}".rstrip())
    f.put(4, 0, f"АКТ СПИСАНИЯ МАТЕРИАЛОВ № {doc.number}")
    f.put(5, 0, f"от {_ru_date(doc.doc_date)}")
    f.put(7, 0, f"Подразделение: {_place(org, doc.unit)}")
    f.put(8, 0, f"Основание: {doc.operation_type or ''}")
    f.put(9, 0, f"Причина списания: {doc.notes or ''}")
    rows, tq, ta = [], Decimal(0), Decimal(0)
    for i, (ln, p, b) in enumerate(_act_parts(doc), start=1):
        n = ln.nomenclature
        amount = Decimal(p.amount).quantize(Decimal("0.01"))
        price = (amount / p.qty).quantize(Decimal("0.01")) if p.qty else Decimal(ln.price)
        tq, ta = tq + p.qty, ta + amount
        rows.append({0: i, 1: n.account, 2: n.name, 3: n.code, 4: n.unit_name, 5: float(p.qty), 6: float(price),
                     7: float(amount), 8: b.supplier if b else None,
                     9: f"{b.received_date:%d.%m.%Y}" if b and b.received_date else None})
    f.lines(12, range(0), rows, name_col=2, num={5: QTY, 6: MONEY, 7: MONEY})
    f.put(13, 5, float(tq), num=QTY)
    f.put(13, 7, float(ta), num=MONEY)
    for r, actions in ((15, ("prepared",)), (16, ("checked",)), (17, ("verified",)), (18, ("approved",))):
        f.put(r, 6, _name(doc, *actions))
    return f


def build(doc: Document, org: Organization) -> tuple[Form, str, str] | None:
    """(form, sheet title, download name) for documents that have a 1C printed form."""
    if doc.doc_type == "writeoff":
        return writeoff_form(doc, org), "Акт списания", f"Akt_spisaniya_{doc.number}.xlsx"
    if doc.doc_type == "opening" and not doc.warehouse_id:
        return None                                 # a station's starting balance: see its material report
    if doc.doc_type == "receipt" or doc.doc_type == "opening":
        return receipt_form(doc, org), "Приходный ордер", f"Prixodnyi_order_{doc.number}.xlsx"
    if doc.doc_type == "requisition":
        return requisition_form(doc, org), "МФУ-25", f"Trebovanie_MFU25_{doc.number}.xlsx"
    if doc.doc_type == "transfer":
        return requisition_form(doc, org, transfer=True), "МФУ-25", f"Peremeshchenie_{doc.number}.xlsx"
    return None


# ------------------------------------------------------------------ signature stamps (HTML only)

ACTION_RU = {"requested": "Затребовал", "checked": "Проверил", "prepared": "Составил", "verified": "Гл. бухгалтер",
             "approved": "Разрешил", "released": "Отпустил", "received": "Получил", "accepted": "Принял",
             "posted": "Провёл"}


def stamps_html(doc: Document) -> str:
    items = []
    for s in doc.steps:
        if s.status != "signed" or not s.user:
            continue
        kind = "ЭЦП (E-IMZO)" if s.certificate else "Электронная подпись"
        items.append(
            f'<div class="stamp"><div class="st-top"><span>{html.escape(ACTION_RU.get(s.action, s.action))}</span>'
            f'<span>{s.signed_at:%d.%m.%Y %H:%M}</span></div><b>ПОДПИСАНО</b>'
            f'<div class="st-name">{html.escape(s.user.full_name)}</div>'
            f'<div class="st-foot"><span>{kind}</span><span>#{html.escape((s.sign_hash or "")[:12])}</span></div></div>')
    return f'<div class="stamps">{"".join(items)}</div>' if items else ""


PRINT_CSS = """
@page { size: A4 landscape; margin: 10mm; }
* { box-sizing: border-box; }
body { margin: 0; padding: 16px; background: #fff; color: #000; font-family: Arial, Helvetica, sans-serif; }
table.xf { border-collapse: collapse; table-layout: fixed; font-family: Arial, Helvetica, sans-serif; }
table.xf td { padding: 0 2px; overflow: visible; line-height: 1.15; }
.stamps { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px; }
.stamp { width: 230px; border: 2px solid #1f6f3f; border-radius: 6px; padding: 6px 9px; color: #1f6f3f;
  font-size: 8pt; break-inside: avoid; }
.stamp b { display: block; text-align: center; font-size: 11pt; margin: 3px 0; letter-spacing: .5px; }
.stamp .st-top, .stamp .st-foot { display: flex; justify-content: space-between; gap: 6px; color: #333; }
.stamp .st-name { font-weight: 700; border-bottom: 1px solid #1f6f3f; padding-bottom: 2px; margin-bottom: 2px; }
.inv { width: 190mm; font-size: 9.5pt; }
.inv h1 { font-size: 14pt; text-align: center; margin: 14px 0 22px; }
.inv .head { display: grid; grid-template-columns: 52mm 1fr 52mm; align-items: start; border-top: 1px solid #000;
  padding-top: 18px; }
.inv .head .id { font-size: 7pt; word-break: break-all; padding-right: 6px; }
.inv .head .mid { text-align: center; }
.inv .parties { display: grid; grid-template-columns: 1fr 1fr; gap: 4px 22px; margin-top: 8px; }
.inv .parties p { margin: 3px 0; }
.inv .risk { background: #5cbf2a; color: #fff; text-align: center; padding: 6px; margin: 10px 0 14px; font-size: 10.5pt; }
.inv table { width: 100%; border-collapse: collapse; font-size: 7.5pt; }
.inv th, .inv td { border: 1px solid #000; padding: 3px; text-align: center; vertical-align: middle; }
.inv th { font-weight: 700; }
.inv td.r { text-align: right; }
.inv .estamps { display: flex; justify-content: space-between; margin-top: 24px; }
.inv .estamp { width: 64mm; border: 3px solid #bbb; border-radius: 6px; padding: 6px 10px; font-size: 7.5pt; color: #555; }
.inv .estamp.ok { border-color: #1a7f37; color: #1a7f37; background: #effbf1; }
.inv .estamp b { display: block; text-align: center; font-size: 12pt; margin: 8px 0; }
.inv .estamp .nm { font-weight: 700; border-bottom: 1px solid currentColor; padding-bottom: 2px; }
.inv .estamp .row { display: flex; justify-content: space-between; }
@media print { body { padding: 0; } }
"""


def page(title: str, body: str, landscape: bool = True) -> str:
    css = PRINT_CSS if landscape else PRINT_CSS.replace("A4 landscape", "A4 portrait")
    return (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{css}</style></head><body>{body}</body></html>")


def document_html(doc: Document, org: Organization) -> str | None:
    if doc.doc_type == "invoice":
        return page(f"Ҳисобварақ-фактура № {doc.number}", invoice_html(doc, org), landscape=False)
    built = build(doc, org)
    if not built:
        return None
    form, title, _ = built
    return page(f"{title} № {doc.number}", to_html(form) + stamps_html(doc))


# ------------------------------------------------------------------ invoice (Soliq / Didox layout)

ONES = ["", "бир", "икки", "уч", "тўрт", "беш", "олти", "етти", "саккиз", "тўққиз"]
TENS = ["", "ўн", "йигирма", "ўттиз", "қирқ", "эллик", "олтмиш", "етмиш", "саксон", "тўқсон"]
SCALES = ["", "минг", "миллион", "миллиард", "триллион"]


def words_uz(n: int) -> str:
    """Integer in Uzbek (Cyrillic) words: 65177587 -> Олтмиш беш миллион бир юз етмиш етти минг ..."""
    if n == 0:
        return "нол"
    parts = []
    i = 0
    while n:
        n, chunk = divmod(n, 1000)
        if chunk:
            h, rest = divmod(chunk, 100)
            t, o = divmod(rest, 10)
            w = []
            if h:
                w += [ONES[h], "юз"]
            if t:
                w.append(TENS[t])
            if o:
                w.append(ONES[o])
            if SCALES[i]:
                w.append(SCALES[i])
            parts.insert(0, " ".join(w))
        i += 1
    s = " ".join(parts)
    return s[0].upper() + s[1:]


def _uz_date(d: date) -> str:
    return f"{d.day}-{UZ_MONTHS[d.month - 1]} {d.year}-йил"


def _money(v) -> str:
    return fmt_num(float(v), MONEY).replace(",", ".")


def invoice_html(doc: Document, org: Organization) -> str:
    x = doc.extra or {}
    c = doc.counterparty
    e = html.escape
    contract_no, _, contract_date = (doc.contract or "").partition(" от ")
    head_mid = []
    if contract_no:
        cd = ""
        try:
            cd = _uz_date(datetime.strptime(contract_date.strip(), "%d.%m.%Y").date()) + " даги "
        except ValueError:
            pass
        head_mid.append(f"<b>{e(cd)}</b><b>{e(contract_no)}</b>-сонли шартномага ")
    head_mid.append(f"<b>{e(_uz_date(doc.doc_date))}</b> даги <b>{e(doc.number)}</b>-сонли")
    rows = []
    for ln in doc.lines:
        v = line_values(ln)
        rows.append(
            f"<tr><td>{ln.line_no}</td><td>{e(ln.nomenclature.name)}</td><td>{e(ln.note or ln.nomenclature.ikpu or '')}</td>"
            f"<td></td><td>{e(ln.nomenclature.unit_name)}</td><td>{fmt_num(float(ln.qty_requested), QTY)}</td>"
            f"<td class='r'>{_money(ln.price)}</td><td class='r'>{_money(v['amount'])}</td>"
            f"<td>{Decimal(ln.vat_rate).normalize():f}</td><td class='r'>{_money(v['vat'])}</td>"
            f"<td class='r'>{_money(v['total'])}</td><td>Олди сотди</td></tr>")
    t = doc_totals(doc)
    total = Decimal(t["total"])
    som, tiyin = int(total), int((total - int(total)) * 100)

    def party(title, name, address, inn, vat, bank, mfo):
        return (f"<p><b>{title}:</b>{e(name or '')}</p><p><b>Манзил:</b>{e(address or '')}</p>"
                f"<p><b>Идентификация рақами (СТИР):</b>{e(inn or '')}</p>"
                f"<p><b>ҚҚС тўловчисининг рўйхатдан ўтиш коди:</b> {e(vat or '')}</p>"
                f"<p><b>Банк ҳисобварағи:</b> {e(bank or '')}</p><p><b>Банк МФО:</b> {e(mfo or '')}</p>"
                f"<p><b>Телефон:</b></p>")

    seller = party("Етказиб берувчи", c.name if c else "", c.address if c else "", c.inn if c else "",
                   c.vat_code if c else "", c.bank_account if c else "", c.mfo if c else "")
    buyer = party("Сотиб олувчи", org.name, org.address, org.inn, org.vat_code, org.bank_account, org.mfo)

    def estamp(s, label, ok):
        if not s:
            return "<div></div>"
        at = s.get("at", "").replace("T", " ")
        try:
            at = datetime.fromisoformat(s["at"]).strftime("%d.%m.%Y %H:%M:%S")
        except (KeyError, ValueError):
            pass
        return (f'<div class="estamp{" ok" if ok else ""}"><div class="row"><span>№ {e(s.get("no", ""))}</span>'
                f'<span>{e(at)}</span></div><b>{label}</b><div class="nm">{e(s.get("by", ""))}</div></div>')

    return f"""<div class="inv">
  <div class="head"><div class="id"><b>ID:</b>{e(doc.external_id or '')}</div>
    <div class="mid">{''.join(head_mid)}<h1>ҲИСОБВАРАҚ-ФАКТУРА</h1></div><div></div></div>
  <div class="parties"><div>{seller}{f"<p><b>ЛотИд:</b> {e(x['lot_id'])}</p>" if x.get('lot_id') else ''}</div><div>{buyer}</div></div>
  {f'<div class="risk">Хавф даражаси: {e(x["risk"])}</div>' if x.get('risk') else ''}
  <table><thead>
    <tr><th rowspan="2">№</th><th rowspan="2">Маҳсулот ёки хизматга изоҳ</th>
      <th rowspan="2">Товар (хизмат)лар Ягона электрон миллий каталоги бўйича идентификация коди ва номи</th>
      <th rowspan="2">Товар/хизмат штрих коди</th><th rowspan="2">Ўлчов бирлиги</th><th rowspan="2">Миқдори</th>
      <th rowspan="2">Нархи</th><th rowspan="2">Етказиб бериш қиймати</th><th colspan="2">ҚҚС</th>
      <th rowspan="2">ҚҚСни ҳисобга олган ҳолда етказиб бериш қиймати</th><th rowspan="2">Товарни келиб чиқиши</th></tr>
    <tr><th>ставка</th><th>сумма</th></tr>
    <tr><th>x</th>{''.join(f'<th>{i}</th>' for i in range(1, 12))}</tr></thead>
    <tbody>{''.join(rows)}
    <tr><td colspan="7" class="r"><b>Жами:</b></td><td class="r">{_money(t['amount'])}</td><td>х</td>
      <td class="r">{_money(t['vat'])}</td><td class="r">{_money(t['total'])}</td><td>х</td></tr>
    <tr><td colspan="12" class="r"><b>Жами тўлашга: {e(words_uz(som))} сўм {tiyin} тийин</b></td></tr></tbody></table>
  <div class="parties" style="margin-top:18px">
    <div><p><b>Раҳбар:</b> {e(c.director if c and c.director else '')}</p><p><b>Бош бухгалтер:</b></p>
      <p><b>Товар берди:</b> {e(c.director if c and c.director else '')}</p></div>
    <div><p><b>Раҳбар:</b> {e(x.get('buyer_director', ''))}</p><p><b>Бош бухгалтер:</b> {e(x.get('buyer_chief_accountant', ''))}</p>
      <p><b>Қабул қилди:</b> {e(doc.via_person or '')}</p></div></div>
  <div class="estamps">{estamp(x.get('sent'), 'ЮБОРИЛГАН', False)}{estamp(x.get('accepted'), 'ҚАБУЛ ҚИЛИНГАН', True)}</div>
</div>"""
