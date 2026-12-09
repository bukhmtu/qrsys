"""Lots (партии) and FIFO, the material balance of stations and departments, and the material report.

Warehouses keep their ledger in StockMove, every other unit (station, department, facility) in UnitMove. Both
carry the lot, so a material keeps its supplier, date of receipt and INN all the way to the station's report.
Stock that existed before lots were introduced has no lot (batch_id NULL); it is the oldest stock and goes
first, at its average cost.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .models import Batch, Document, DocumentLine, Nomenclature, StockMove, Unit, UnitMove

TWO = Decimal("0.01")
RU_MONTHS_NOM = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
                 "Ноябрь", "Декабрь"]


def q2(v) -> Decimal:
    return Decimal(v or 0).quantize(TWO, rounding=ROUND_HALF_UP)


def qs(v) -> str:
    """A quantity as text without trailing zeros: 12, 0.5, 0."""
    d = Decimal(v or 0).normalize()
    return f"{d:f}" if d else "0"


def is_warehouse(unit: Unit | None) -> bool:
    return bool(unit and unit.kind == "warehouse")


def ledger(unit: Unit):
    """(model, holder column) of the unit's ledger."""
    return (StockMove, StockMove.warehouse_id) if is_warehouse(unit) else (UnitMove, UnitMove.unit_id)


def new_batch(db: Session, org_id: int, nomenclature_id: int, price, received: date, supplier: str | None = None,
              inn: str | None = None, document_id: int | None = None) -> Batch:
    b = Batch(org_id=org_id, nomenclature_id=nomenclature_id, price=Decimal(price), supplier=supplier,
              supplier_inn=inn, received_date=received, document_id=document_id)
    db.add(b)
    db.flush()
    return b


@dataclass
class Lot:
    batch_id: int | None
    qty: Decimal
    amount: Decimal


def lots(db: Session, unit: Unit, nomenclature_id: int) -> list[Lot]:
    """What the unit holds of one material, lot by lot, oldest first (stock without a lot comes first)."""
    model, holder = ledger(unit)
    rows = db.execute(
        select(model.batch_id, func.sum(model.qty), func.sum(model.amount))
        .where(holder == unit.id, model.nomenclature_id == nomenclature_id)
        .group_by(model.batch_id)).all()
    dates = {b.id: (b.received_date, b.id) for b in db.scalars(
        select(Batch).where(Batch.id.in_([r[0] for r in rows if r[0]])))} if rows else {}
    out = [Lot(b, Decimal(q), Decimal(a)) for b, q, a in rows if Decimal(q) > 0]
    return sorted(out, key=lambda x: (x.batch_id is not None, dates.get(x.batch_id, (date.min, 0))))


def held(db: Session, unit: Unit, nomenclature_id: int) -> Decimal:
    model, holder = ledger(unit)
    return Decimal(db.scalar(select(func.coalesce(func.sum(model.qty), 0)).where(
        holder == unit.id, model.nomenclature_id == nomenclature_id)) or 0)


def take(available: list[Lot], qty: Decimal, fallback_price=0) -> list[Lot]:
    """FIFO: which lots `qty` comes from, with the cost of each part. A lot taken completely gives its whole
    remaining amount, so rounding never leaves kopecks behind."""
    out, rest = [], Decimal(qty)
    for lot in available:
        if rest <= 0:
            break
        part = min(rest, lot.qty)
        amount = lot.amount if part == lot.qty else q2(lot.amount / lot.qty * part)
        out.append(Lot(lot.batch_id, part, amount))
        rest -= part
    if rest > 0:                                   # more than is held (checked earlier); cost at the line price
        out.append(Lot(None, rest, q2(rest * Decimal(fallback_price))))
    return out


# ------------------------------------------------------------------ posting

def issue_from_warehouse(db: Session, doc: Document, ln: DocumentLine, qty: Decimal) -> None:
    """Stock leaves doc.warehouse FIFO; a requisition's recipient (station, department) takes the same lots."""
    wh = doc.warehouse
    recipient = doc.unit if doc.doc_type == "requisition" and doc.unit and not is_warehouse(doc.unit) else None
    for part in take(lots(db, wh, ln.nomenclature_id), qty, ln.price):
        db.add(StockMove(org_id=doc.org_id, document_id=doc.id, line_id=ln.id, warehouse_id=wh.id,
                         nomenclature_id=ln.nomenclature_id, counter_unit_id=doc.unit_id, batch_id=part.batch_id,
                         qty=-part.qty, amount=-part.amount, move_date=doc.doc_date))
        if recipient:
            db.add(UnitMove(org_id=doc.org_id, unit_id=recipient.id, nomenclature_id=ln.nomenclature_id,
                            batch_id=part.batch_id, document_id=doc.id, line_id=ln.id, counter_unit_id=wh.id,
                            qty=part.qty, amount=part.amount, move_date=doc.doc_date))
    db.flush()                                     # the next line of the same material sees what this one took


def receive_into_warehouse(db: Session, doc: Document, ln: DocumentLine, qty: Decimal) -> None:
    cp = doc.counterparty
    b = new_batch(db, doc.org_id, ln.nomenclature_id, ln.price, doc.doc_date, cp.name if cp else None,
                  cp.inn if cp else None, doc.id)
    db.add(StockMove(org_id=doc.org_id, document_id=doc.id, line_id=ln.id, warehouse_id=doc.warehouse_id,
                     nomenclature_id=ln.nomenclature_id, counter_unit_id=doc.unit_id, batch_id=b.id,
                     qty=qty, amount=q2(qty * Decimal(ln.price)), move_date=doc.doc_date))


def write_off(db: Session, doc: Document) -> None:
    """Акт списания: the unit's materials leave its balance FIFO; each line gets the actual cost."""
    unit = doc.unit
    for ln in doc.lines:
        qty = Decimal(ln.qty_requested)
        parts = take(lots(db, unit, ln.nomenclature_id), qty, ln.price)
        total = Decimal(0)
        for part in parts:
            db.add(UnitMove(org_id=doc.org_id, unit_id=unit.id, nomenclature_id=ln.nomenclature_id,
                            batch_id=part.batch_id, document_id=doc.id, line_id=ln.id, qty=-part.qty,
                            amount=-part.amount, move_date=doc.doc_date))
            total += part.amount
        ln.qty_actual = qty
        ln.price = (total / qty).quantize(TWO, rounding=ROUND_HALF_UP) if qty else ln.price
        db.flush()


def backfill_unit_moves(db: Session) -> int:
    """Requisitions issued before stations had their own ledger: give the recipients what they received."""
    done = set(db.scalars(select(UnitMove.line_id).where(UnitMove.line_id.is_not(None))))
    rows = db.execute(
        select(StockMove, Unit).join(Document, Document.id == StockMove.document_id)
        .join(Unit, Unit.id == StockMove.counter_unit_id)
        .where(Document.doc_type == "requisition", StockMove.qty < 0, Unit.kind != "warehouse")).all()
    n = 0
    for m, unit in rows:
        if m.line_id in done:
            continue
        db.add(UnitMove(org_id=m.org_id, unit_id=unit.id, nomenclature_id=m.nomenclature_id, batch_id=m.batch_id,
                        document_id=m.document_id, line_id=m.line_id, counter_unit_id=m.warehouse_id,
                        qty=-Decimal(m.qty), amount=-Decimal(m.amount), move_date=m.move_date))
        n += 1
    if n:
        db.commit()
    return n


# ------------------------------------------------------------------ balance and material report

def balance_rows(db: Session, unit: Unit, on: date | None = None) -> list[dict]:
    """What the unit holds now (or at the end of `on`), per material and lot."""
    model, holder = ledger(unit)
    stmt = (select(Nomenclature, model.batch_id, func.sum(model.qty), func.sum(model.amount))
            .join(Nomenclature, Nomenclature.id == model.nomenclature_id)
            .where(holder == unit.id).group_by(Nomenclature.id, model.batch_id))
    if on:
        stmt = stmt.where(model.move_date <= on)
    rows = [(n, b, Decimal(q), Decimal(a)) for n, b, q, a in db.execute(stmt).all() if Decimal(q) != 0]
    batches = _batches(db, [b for _, b, _, _ in rows])
    return sorted(({"nomenclature": n, "batch": batches.get(b), "qty": q, "amount": a} for n, b, q, a in rows),
                  key=_order)


def _batches(db: Session, ids) -> dict[int, Batch]:
    ids = [i for i in set(ids) if i]
    return {b.id: b for b in db.scalars(select(Batch).where(Batch.id.in_(ids)))} if ids else {}


def _order(r: dict):
    b = r["batch"]
    return (r["nomenclature"].name.lower().replace("ё", "е"), r["nomenclature"].code,
            b.received_date if b else date.min, b.id if b else 0)


def month_bounds(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    d1 = date(y, m, 1)
    d2 = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
    return d1, d2


def material_report(db: Session, unit: Unit, d1: date, d2: date) -> dict:
    """Материальный отчёт: per material and lot — opening balance, in, out, closing balance (qty and sum)."""
    model, holder = ledger(unit)
    before, inside = model.move_date < d1, (model.move_date >= d1) & (model.move_date <= d2)

    def s(cond, col):
        return func.sum(case((cond, col), else_=0))

    rows = db.execute(
        select(Nomenclature, model.batch_id,
               s(before, model.qty), s(before, model.amount),
               s(inside & (model.qty > 0), model.qty), s(inside & (model.qty > 0), model.amount),
               s(inside & (model.qty < 0), -model.qty), s(inside & (model.qty < 0), -model.amount))
        .join(Nomenclature, Nomenclature.id == model.nomenclature_id)
        .where(holder == unit.id, model.move_date <= d2)
        .group_by(Nomenclature.id, model.batch_id)).all()
    batches = _batches(db, [r[1] for r in rows])
    out = []
    for n, b, oq, oa, iq, ia, xq, xa in rows:
        oq, oa, iq, ia, xq, xa = (Decimal(v or 0) for v in (oq, oa, iq, ia, xq, xa))
        cq, ca = oq + iq - xq, oa + ia - xa
        if not any((oq, iq, xq, cq)):
            continue
        batch = batches.get(b)
        qty_for_price = cq or oq or iq or xq
        price = Decimal(batch.price) if batch else (abs((ca or oa or ia or xa) / qty_for_price) if qty_for_price else 0)
        out.append({"nomenclature": n, "batch": batch, "price": q2(price),
                    "opening_qty": oq, "opening_amount": q2(oa), "in_qty": iq, "in_amount": q2(ia),
                    "out_qty": xq, "out_amount": q2(xa), "closing_qty": cq, "closing_amount": q2(ca)})
    out.sort(key=_order)
    keys = ("opening_qty", "opening_amount", "in_qty", "in_amount", "out_qty", "out_amount", "closing_qty",
            "closing_amount")
    totals = {k: sum((r[k] for r in out), Decimal(0)) for k in keys}
    return {"unit": unit, "d1": d1, "d2": d2, "rows": out, "totals": totals}


def report_json(rep: dict) -> dict:
    def b(r):
        x = r["batch"]
        return {"supplier": x.supplier, "inn": x.supplier_inn, "received_date": str(x.received_date)} if x else None
    return {"unit_id": rep["unit"].id, "from": str(rep["d1"]), "to": str(rep["d2"]),
            "rows": [{"code": r["nomenclature"].code, "name": r["nomenclature"].name,
                      "account": r["nomenclature"].account, "unit_name": r["nomenclature"].unit_name,
                      "price": str(r["price"]), "batch": b(r),
                      **{k: qs(v) if k.endswith("_qty") else str(v) for k, v in r.items()
                         if k.endswith(("_qty", "_amount"))}} for r in rep["rows"]],
            "totals": {k: qs(v) if k.endswith("_qty") else str(q2(v)) for k, v in rep["totals"].items()}}
