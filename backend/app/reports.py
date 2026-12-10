"""Accounting reports over the stock ledger (stock_moves), with Excel export.

- turnover:     оборотно-сальдовая ведомость (aylanma vedomost) — opening, receipts, issues, closing per item
- mol:          материальный отчёт МОЛ — one warehouse: opening, every incoming / outgoing document, closing
- consumption:  issues to stations / units over a period (what each unit received)
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from .db import get_db
from .deps import require
from .models import Counterparty, Document, Nomenclature, Organization, StockMove, Unit, User

from .fastjson import FastRoute

router = APIRouter(prefix="/api/reports", route_class=FastRoute)
REPORT_ROLES = ("chief_accountant", "accountant", "director", "storekeeper")
reader = require(*REPORT_ROLES)
ZERO = Decimal(0)


def _d(v) -> Decimal:
    return Decimal(v or 0)


def _m(v: Decimal) -> str:
    return f"{Decimal(v).quantize(Decimal('0.01'))}"


def _period(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    today = date.today()
    d2 = date_to or today
    d1 = date_from or d2.replace(day=1)
    if d1 > d2:
        raise HTTPException(400, "bad_period")
    return d1, d2


def _warehouse(db: Session, user: User, warehouse_id: int | None) -> Unit | None:
    if not warehouse_id:
        return None
    w = db.get(Unit, warehouse_id)
    if not w or w.org_id != user.org_id or w.kind != "warehouse":
        raise HTTPException(404, "not_found")
    return w


# ------------------------------------------------------------------ turnover

def turnover_data(db: Session, user: User, d1: date, d2: date, warehouse_id: int | None, account: str | None) -> dict:
    before, inside = StockMove.move_date < d1, and_(StockMove.move_date >= d1, StockMove.move_date <= d2)
    cols = [
        func.sum(case((before, StockMove.qty), else_=0)), func.sum(case((before, StockMove.amount), else_=0)),
        func.sum(case((and_(inside, StockMove.qty > 0), StockMove.qty), else_=0)),
        func.sum(case((and_(inside, StockMove.qty > 0), StockMove.amount), else_=0)),
        func.sum(case((and_(inside, StockMove.qty < 0), -StockMove.qty), else_=0)),
        func.sum(case((and_(inside, StockMove.qty < 0), -StockMove.amount), else_=0)),
    ]
    stmt = (select(Nomenclature, *cols).join(StockMove, StockMove.nomenclature_id == Nomenclature.id)
            .join(Document, Document.id == StockMove.document_id)
            .where(StockMove.org_id == user.org_id, StockMove.move_date <= d2).group_by(Nomenclature.id))
    if warehouse_id:
        stmt = stmt.where(StockMove.warehouse_id == warehouse_id)
    else:   # whole organization: moving stock between own warehouses is neither a receipt nor an issue
        stmt = stmt.where(Document.doc_type != "transfer")
    if account:
        stmt = stmt.where(Nomenclature.account == account)
    rows, tot = [], dict.fromkeys(("open_a", "in_a", "out_a", "close_a"), ZERO)
    for n, oq, oa, iq, ia, xq, xa in db.execute(stmt).all():
        oq, oa, iq, ia, xq, xa = map(_d, (oq, oa, iq, ia, xq, xa))
        cq, ca = oq + iq - xq, oa + ia - xa
        if not any((oq, oa, iq, ia, xq, xa)):
            continue
        rows.append({"nomenclature": {"id": n.id, "code": n.code, "name": n.name, "account": n.account,
                                      "unit_name": n.unit_name},
                     "open_q": str(oq), "open_a": _m(oa), "in_q": str(iq), "in_a": _m(ia),
                     "out_q": str(xq), "out_a": _m(xa), "close_q": str(cq), "close_a": _m(ca)})
        for k, v in (("open_a", oa), ("in_a", ia), ("out_a", xa), ("close_a", ca)):
            tot[k] += v
    rows.sort(key=lambda r: (r["nomenclature"]["account"], r["nomenclature"]["name"]))
    return {"date_from": str(d1), "date_to": str(d2), "rows": rows, "totals": {k: _m(v) for k, v in tot.items()}}


@router.get("/turnover")
def turnover(date_from: date | None = None, date_to: date | None = None, warehouse_id: int | None = None,
             account: str | None = None, user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    w = _warehouse(db, user, warehouse_id)
    return {**turnover_data(db, user, d1, d2, warehouse_id, account), "warehouse": _unit(w), "account": account}


# ------------------------------------------------------------------ MOL report

def mol_data(db: Session, user: User, w: Unit, d1: date, d2: date) -> dict:
    opening = _d(db.scalar(select(func.sum(StockMove.amount)).where(
        StockMove.org_id == user.org_id, StockMove.warehouse_id == w.id, StockMove.move_date < d1)))
    moves = db.execute(
        select(Document, func.sum(StockMove.qty), func.sum(StockMove.amount), func.count(StockMove.id))
        .join(StockMove, StockMove.document_id == Document.id)
        .where(StockMove.org_id == user.org_id, StockMove.warehouse_id == w.id,
               StockMove.move_date >= d1, StockMove.move_date <= d2)
        .group_by(Document.id).order_by(Document.doc_date, Document.id)).all()
    units = {u.id: u for u in db.scalars(select(Unit).where(Unit.org_id == user.org_id))}
    cps = {c.id: c for c in db.scalars(select(Counterparty).where(Counterparty.org_id == user.org_id))}
    incoming, outgoing = [], []
    for doc, q, a, n in moves:
        a = _d(a)
        if a >= 0:
            src = (cps[doc.counterparty_id].name if doc.counterparty_id in cps else None) if doc.doc_type == "receipt" \
                else (units[doc.warehouse_id].name if doc.doc_type == "transfer" and doc.warehouse_id in units else None)
            incoming.append({"doc_id": doc.id, "doc_type": doc.doc_type, "number": doc.number, "date": str(doc.doc_date),
                             "party": src, "lines": n, "amount": _m(a)})
        else:
            dst = units[doc.unit_id].name if doc.unit_id in units else None
            outgoing.append({"doc_id": doc.id, "doc_type": doc.doc_type, "number": doc.number, "date": str(doc.doc_date),
                             "party": dst, "lines": n, "amount": _m(-a)})
    tin = sum((_d(x["amount"]) for x in incoming), ZERO)
    tout = sum((_d(x["amount"]) for x in outgoing), ZERO)
    keepers = db.scalars(select(User.full_name).where(User.org_id == user.org_id, User.unit_id == w.id,
                                                      User.role == "storekeeper", User.is_active.is_(True))).all()
    return {"warehouse": _unit(w), "mol": w.responsible or ", ".join(keepers) or None,
            "date_from": str(d1), "date_to": str(d2), "opening": _m(opening), "incoming": incoming,
            "outgoing": outgoing, "total_in": _m(tin), "total_out": _m(tout), "closing": _m(opening + tin - tout)}


@router.get("/mol")
def mol(warehouse_id: int, date_from: date | None = None, date_to: date | None = None,
        user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    return mol_data(db, user, _warehouse(db, user, warehouse_id), d1, d2)


# ------------------------------------------------------------------ issues to units

def consumption_data(db: Session, user: User, d1: date, d2: date, kind: str | None, unit_id: int | None) -> dict:
    base = (StockMove.org_id == user.org_id, StockMove.qty < 0, StockMove.move_date >= d1, StockMove.move_date <= d2,
            Document.doc_type == "requisition")
    stmt = (select(Unit, func.sum(-StockMove.amount), func.count(func.distinct(Document.id)),
                   func.count(func.distinct(StockMove.nomenclature_id)))
            .join(StockMove, StockMove.counter_unit_id == Unit.id).join(Document, Document.id == StockMove.document_id)
            .where(*base).group_by(Unit.id))
    if kind:
        stmt = stmt.where(Unit.kind == kind)
    units = [{"unit": _unit(u), "amount": _m(_d(a)), "documents": nd, "items": ni}
             for u, a, nd, ni in db.execute(stmt).all()]
    units.sort(key=lambda x: -Decimal(x["amount"]))
    out = {"date_from": str(d1), "date_to": str(d2), "kind": kind, "units": units,
           "total": _m(sum((Decimal(x["amount"]) for x in units), ZERO))}
    if unit_id:
        items = db.execute(
            select(Nomenclature, func.sum(-StockMove.qty), func.sum(-StockMove.amount))
            .join(StockMove, StockMove.nomenclature_id == Nomenclature.id)
            .join(Document, Document.id == StockMove.document_id)
            .where(*base, StockMove.counter_unit_id == unit_id).group_by(Nomenclature.id)).all()
        out["detail"] = sorted(({"nomenclature": {"id": n.id, "code": n.code, "name": n.name, "unit_name": n.unit_name,
                                                  "account": n.account}, "qty": str(_d(q)), "amount": _m(_d(a))}
                                for n, q, a in items), key=lambda x: -Decimal(x["amount"]))
    return out


@router.get("/consumption")
def consumption(date_from: date | None = None, date_to: date | None = None, kind: str | None = None,
                unit_id: int | None = None, user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    return consumption_data(db, user, d1, d2, kind, unit_id)


# ------------------------------------------------------------------ Excel

thin = Side(style="thin", color="000000")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)
B = Font(bold=True)
HEAD = PatternFill("solid", fgColor="DDE7FF")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
NUM, QTY = "#,##0.00", "#,##0.###"


def _fmt_date(s: str) -> str:
    y, m, d = s.split("-")
    return f"{d}.{m}.{y}"


def _sheet(title: str, org: Organization, lines: list[str]):
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws["A1"] = org.short_name
    ws["A2"] = lines[0]
    ws["A2"].font = Font(bold=True, size=13)
    for i, text in enumerate(lines[1:], start=3):
        ws.cell(row=i, column=1, value=text)
    return wb, ws, len(lines) + 3


def _head(ws, r: int, heads: list[str], widths: list[int]) -> int:
    for i, (h, w) in enumerate(zip(heads, widths), start=1):
        c = ws.cell(row=r, column=i, value=h)
        c.font, c.alignment, c.border, c.fill = B, CENTER, BOX, HEAD
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[r].height = 34
    return r + 1


def _row(ws, r: int, vals: list, fmts: dict[int, str], bold: bool = False) -> int:
    for i, v in enumerate(vals, start=1):
        c = ws.cell(row=r, column=i, value=v)
        c.border = BOX
        if i in fmts:
            c.number_format = fmts[i]
        if bold:
            c.font = B
    return r + 1


def _xlsx(wb: Workbook, name: str) -> Response:
    buf = BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/turnover.xlsx")
def turnover_xlsx(date_from: date | None = None, date_to: date | None = None, warehouse_id: int | None = None,
                  account: str | None = None, user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    w = _warehouse(db, user, warehouse_id)
    data = turnover_data(db, user, d1, d2, warehouse_id, account)
    org = db.get(Organization, user.org_id)
    wb, ws, r = _sheet("Оборотная ведомость", org, [
        "ОБОРОТНО-САЛЬДОВАЯ ВЕДОМОСТЬ ПО МАТЕРИАЛАМ",
        f"Период: {_fmt_date(data['date_from'])} — {_fmt_date(data['date_to'])}",
        f"Склад: {w.name if w else 'все склады'}" + (f"; счёт {account}" if account else "")])
    heads = ["Счёт", "Номенкл. номер", "Наименование", "Ед.", "Нач. кол-во", "Нач. сумма", "Приход кол-во",
             "Приход сумма", "Расход кол-во", "Расход сумма", "Кон. кол-во", "Кон. сумма"]
    r = _head(ws, r, heads, [8, 15, 44, 7, 11, 15, 11, 15, 11, 15, 11, 15])
    f = {5: QTY, 6: NUM, 7: QTY, 8: NUM, 9: QTY, 10: NUM, 11: QTY, 12: NUM}
    for x in data["rows"]:
        n = x["nomenclature"]
        r = _row(ws, r, [n["account"], n["code"], n["name"], n["unit_name"],
                         float(x["open_q"]), float(x["open_a"]), float(x["in_q"]), float(x["in_a"]),
                         float(x["out_q"]), float(x["out_a"]), float(x["close_q"]), float(x["close_a"])], f)
    t = data["totals"]
    _row(ws, r, ["", "", "Итого", "", None, float(t["open_a"]), None, float(t["in_a"]), None, float(t["out_a"]),
                 None, float(t["close_a"])], f, bold=True)
    ws.freeze_panes = ws.cell(row=8, column=4)
    return _xlsx(wb, f"Aylanma_vedomost_{d1}_{d2}.xlsx")


@router.get("/mol.xlsx")
def mol_xlsx(warehouse_id: int, date_from: date | None = None, date_to: date | None = None,
             user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    w = _warehouse(db, user, warehouse_id)
    data = mol_data(db, user, w, d1, d2)
    org = db.get(Organization, user.org_id)
    wb, ws, r = _sheet("Материальный отчёт", org, [
        "МАТЕРИАЛЬНЫЙ ОТЧЁТ", f"Склад: {w.name}", f"Материально ответственное лицо: {data['mol'] or '________________'}",
        f"Период: {_fmt_date(data['date_from'])} — {_fmt_date(data['date_to'])}"])
    types = {"receipt": "Приходный ордер", "requisition": "Требование-накладная", "transfer": "Перемещение",
             "opening": "Начальный остаток"}
    r = _head(ws, r, ["Дата", "Документ", "№", "От кого / кому", "Строк", "Сумма"], [12, 24, 10, 46, 8, 17])
    f = {6: NUM}
    r = _row(ws, r, ["", "Остаток на начало", "", "", None, float(data["opening"])], f, bold=True)
    for title, items, total in (("Приход", data["incoming"], data["total_in"]), ("Расход", data["outgoing"], data["total_out"])):
        r = _row(ws, r, ["", title, "", "", None, None], {}, bold=True)
        for x in items:
            r = _row(ws, r, [_fmt_date(x["date"]), types.get(x["doc_type"], x["doc_type"]), x["number"], x["party"] or "",
                             x["lines"], float(x["amount"])], f)
        r = _row(ws, r, ["", f"Итого {title.lower()}", "", "", None, float(total)], f, bold=True)
    r = _row(ws, r, ["", "Остаток на конец", "", "", None, float(data["closing"])], f, bold=True)
    r += 2
    for label in ("Материально ответственное лицо", "Отчёт проверил (бухгалтер)"):
        ws.cell(row=r, column=1, value=label).font = B
        ws.cell(row=r, column=4, value="________________________")
        r += 1
    return _xlsx(wb, f"MOL_hisoboti_{d1}_{d2}.xlsx")


@router.get("/consumption.xlsx")
def consumption_xlsx(date_from: date | None = None, date_to: date | None = None, kind: str | None = None,
                     user: User = Depends(reader), db: Session = Depends(get_db)):
    d1, d2 = _period(date_from, date_to)
    data = consumption_data(db, user, d1, d2, kind, None)
    org = db.get(Organization, user.org_id)
    wb, ws, r = _sheet("Расход по подразделениям", org, [
        "РАСХОД МАТЕРИАЛОВ ПО ПОДРАЗДЕЛЕНИЯМ", f"Период: {_fmt_date(data['date_from'])} — {_fmt_date(data['date_to'])}"])
    r = _head(ws, r, ["Подразделение", "Документов", "Позиций", "Сумма"], [46, 12, 12, 17])
    for x in data["units"]:
        r = _row(ws, r, [x["unit"]["name"], x["documents"], x["items"], float(x["amount"])], {4: NUM})
    _row(ws, r, ["Итого", None, None, float(data["total"])], {4: NUM}, bold=True)
    # one sheet with every unit's items
    ws2 = wb.create_sheet("По материалам")
    r2 = _head(ws2, 1, ["Подразделение", "Номенкл. номер", "Наименование", "Ед.", "Количество", "Сумма"],
               [34, 15, 44, 7, 12, 17])
    for x in data["units"]:
        detail = consumption_data(db, user, d1, d2, kind, x["unit"]["id"])["detail"]
        for it in detail:
            n = it["nomenclature"]
            r2 = _row(ws2, r2, [x["unit"]["name"], n["code"], n["name"], n["unit_name"], float(it["qty"]),
                                float(it["amount"])], {5: QTY, 6: NUM})
    return _xlsx(wb, f"Bekatlar_sarfi_{d1}_{d2}.xlsx")


def _unit(u: Unit | None) -> dict | None:
    return None if not u else {"id": u.id, "name": u.name, "short_name": u.short_name, "kind": u.kind,
                               "responsible": u.responsible}
