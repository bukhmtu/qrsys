"""A write-off act is made from one of a unit's three books and lists only that book's things:

* ``mat``   — materials on the unit's ledger (unit_moves), as before;
* ``fixed`` — fixed assets of the QR registry (a line per asset; a furniture set may give part of its pieces);
* ``mbp``   — low-value items (МБП) of the unit's list.

Every line still names a nomenclature (the printed act and the reports read it): a fixed asset or an МБП line gets one
made from the thing itself (its 1C code, name and unit), and the line keeps which asset or МБП row it takes off.
The act posts when the accountant approves it; the operation type may move the thing to another book:
a material "to МБП" joins the unit's МБП list, an МБП item "to the main balance" becomes a fixed asset."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Asset, Document, DocumentLine, LowValueItem, Nomenclature, UnitMove, User

BOOKS = ("mat", "fixed", "mbp")
OP_WRITE_OFF, OP_TO_FIXED, OP_TO_MBP = "Списание", "Перевод на основной баланс", "Перевод в малоценные (МБП)"
OPERATIONS = {"mat": [OP_WRITE_OFF, OP_TO_MBP], "fixed": [OP_WRITE_OFF], "mbp": [OP_WRITE_OFF, OP_TO_FIXED]}
TWO = Decimal("0.01")


from .workflow import WorkflowError as BookError  # noqa: E402  (the API answers it like any workflow error)


def book_of(doc: Document) -> str:
    b = (doc.extra or {}).get("book") if doc.doc_type == "writeoff" else None
    return b if b in BOOKS else "mat"


def _nomenclature(db: Session, org_id: int, code: str, name: str, unit_name: str, account: str, category: str) -> Nomenclature:
    code = (code or "").strip()[:40]
    n = db.scalar(select(Nomenclature).where(Nomenclature.org_id == org_id, Nomenclature.code == code))
    if not n:
        n = Nomenclature(org_id=org_id, code=code, name=name[:300], unit_name=(unit_name or "шт")[:30],
                         account=(account or "")[:10], category=category)
        db.add(n)
        db.flush()
    return n


def line_source(db: Session, user: User, doc: Document, nomenclature_id: int | None, asset_id: int | None,
                low_value_id: int | None) -> tuple[Nomenclature, int | None, int | None]:
    """What a new line of the document takes: (nomenclature, asset_id, low_value_id). Raises BookError."""
    book = book_of(doc)
    if book == "fixed":
        a = db.get(Asset, asset_id) if asset_id else None
        if not a or a.org_id != user.org_id or a.status == "written_off" or (doc.unit_id and a.unit_id != doc.unit_id):
            raise BookError("bad_asset")
        n = _nomenclature(db, user.org_id, f"ОС-{a.ext_inv_no or a.inv_no}", a.name, "шт", a.account or "0150",
                          "fixed_asset")
        return n, a.id, None
    if book == "mbp":
        x = db.get(LowValueItem, low_value_id) if low_value_id else None
        if not x or x.org_id != user.org_id or (doc.unit_id and x.unit_id != doc.unit_id):
            raise BookError("bad_low_value")
        n = _nomenclature(db, user.org_id, x.code or f"МБП-{x.id}", x.name, x.unit_name, x.account or "014.3",
                          "low_value")
        return n, None, x.id
    n = db.get(Nomenclature, nomenclature_id) if nomenclature_id else None
    if not n or n.org_id != user.org_id:
        raise BookError("bad_nomenclature")
    return n, None, None


def held(db: Session, doc: Document, ln: DocumentLine) -> Decimal:
    """How much of the line's thing the act's unit still has in the act's book."""
    book = book_of(doc)
    if book == "fixed":
        a = db.get(Asset, ln.asset_id) if ln.asset_id else None
        ok = a and a.status != "written_off" and a.unit_id == doc.unit_id
        return Decimal(a.qty or 1) if ok else Decimal(0)
    if book == "mbp":
        x = db.get(LowValueItem, ln.low_value_id) if ln.low_value_id else None
        return Decimal(x.qty) if x and x.unit_id == doc.unit_id else Decimal(0)
    from . import stock
    return stock.held(db, doc.unit, ln.nomenclature_id)


def key(doc: Document, ln: DocumentLine):
    """Lines taking the same thing add up."""
    return {"fixed": ln.asset_id, "mbp": ln.low_value_id}.get(book_of(doc), ln.nomenclature_id)


def check_operation(doc: Document) -> None:
    if doc.operation_type and doc.operation_type not in OPERATIONS[book_of(doc)]:
        raise BookError("op_not_for_book", {"op": doc.operation_type})


def post(db: Session, doc: Document, user: User | None) -> None:
    """The approved act takes its things off the book (and, by its operation type, puts them on another one)."""
    from . import stock
    book = book_of(doc)
    if book == "mat":
        stock.write_off(db, doc)
        if doc.operation_type == OP_TO_MBP:
            for ln in doc.lines:
                _to_mbp(db, doc, ln)
        return
    for ln in doc.lines:
        q = Decimal(ln.qty_requested)
        if book == "fixed":
            _asset_off(db, doc, ln, q, user)
        else:
            x = db.get(LowValueItem, ln.low_value_id)
            share = q / Decimal(x.qty) if x.qty else Decimal(1)
            part = (Decimal(x.amount) * share).quantize(TWO, rounding=ROUND_HALF_UP)
            ln.price = (part / q).quantize(TWO, rounding=ROUND_HALF_UP) if q else ln.price
            if q >= Decimal(x.qty):
                db.delete(x)
            else:
                x.qty, x.amount = Decimal(x.qty) - q, Decimal(x.amount) - part
            if doc.operation_type == OP_TO_FIXED:
                _to_fixed(db, doc, ln, q, part, user)
        ln.qty_actual = q
    db.flush()


def _asset_off(db: Session, doc: Document, ln: DocumentLine, q: Decimal, user: User | None) -> None:
    from .assets import event
    a = db.get(Asset, ln.asset_id)
    have, n = a.qty or 1, int(q)
    value_out = {}
    if n < have:
        share = Decimal(n) / Decimal(have)
        for f in ("initial_value", "residual_value"):
            v = getattr(a, f)
            if v is not None:
                part = (Decimal(v) * share).quantize(TWO)
                value_out[f] = str(part)
                setattr(a, f, Decimal(v) - part)
        a.qty = have - n
        out = Decimal(value_out.get("initial_value", 0))
    else:
        a.status = "written_off"
        out = Decimal(a.initial_value or 0)
    ln.price = (out / q).quantize(TWO, rounding=ROUND_HALF_UP) if q else ln.price
    event(db, user, a, "written_off", {"qty": n, "left": 0 if a.status == "written_off" else a.qty,
                                       "act": doc.number, "value": value_out or None})


def _src(doc: Document) -> str:
    return f"Акт № {doc.number} от {doc.doc_date:%d.%m.%Y}"


def _to_mbp(db: Session, doc: Document, ln: DocumentLine) -> None:
    last = db.scalar(select(LowValueItem.line_no).where(LowValueItem.unit_id == doc.unit_id)
                     .order_by(LowValueItem.line_no.desc()).limit(1)) or 0
    n, q = ln.nomenclature, Decimal(ln.qty_actual or ln.qty_requested)
    # the cost the lots actually left at (the line's price is that cost rounded per piece)
    cost = -Decimal(db.scalar(select(func.coalesce(func.sum(UnitMove.amount), 0)).where(UnitMove.line_id == ln.id)) or 0)
    db.add(LowValueItem(org_id=doc.org_id, unit_id=doc.unit_id, line_no=last + 1, account="014.3", code=n.code,
                        name=n.name, unit_name=n.unit_name, acquired=doc.doc_date, price=ln.price, qty=q,
                        amount=cost.quantize(TWO, rounding=ROUND_HALF_UP), source=_src(doc),
                        created_by=doc.created_by))


def _to_fixed(db: Session, doc: Document, ln: DocumentLine, q: Decimal, value: Decimal, user: User | None) -> None:
    from .assets import CATEGORIES, event, guess_category, make_inv_no, next_seq, org_prefix
    cat = guess_category(ln.nomenclature.name)
    seq = next_seq(db, doc.org_id)
    unit = doc.unit
    a = Asset(org_id=doc.org_id, seq=seq, inv_no=make_inv_no(CATEGORIES[cat], seq, org_prefix(db, doc.org_id)),
              category=cat, name=ln.nomenclature.name[:300], department=unit.short_name or unit.name, unit_id=unit.id,
              account=CATEGORIES[cat], year_in=doc.doc_date.year, initial_value=value, qty=max(int(q), 1),
              source_ref=_src(doc)[:120], created_by=user.id if user else doc.created_by)
    db.add(a)
    db.flush()
    event(db, user, a, "imported", {"source": _src(doc)})
