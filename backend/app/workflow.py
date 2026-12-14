"""Document workflow: signature chains, validation, stock posting and automatic checks."""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Document, DocumentLine, SignatureStep, StockMove, User, utcnow

TWO = Decimal("0.01")

ROLES = {
    "chief_accountant": "Bosh buxgalter",
    "accountant": "Material buxgalter",
    "storekeeper": "Omborxona",
    "station_head": "Stansiya boshlig'i",
    "director": "Ruxsat beruvchi rahbar",
    "inventory_officer": "Inventarizatsiya xodimi",
    "admin": "Administrator",
}

# Roles merged into others: one profile per station signs both the request and the receipt.
ROLE_RENAMES = {"requester": "station_head", "receiver": "station_head"}

# Signature chains, as the organization decided (2026-12): every document goes
#   material accountant -> chief accountant -> approving manager -> warehouse.
# Only the material accountant makes receipts, issues and transfers; a station head starts a requisition for
# their station and confirms receiving the goods. The warehouse sees a document only once the manager approved it.
# `requires` lists header fields that must be filled before that step can be signed.
CHAINS: dict[str, list[dict]] = {
    "requisition": [
        {"role": "station_head", "action": "requested", "requires": ["unit_id"]},
        {"role": "accountant", "action": "checked",
         "requires": ["unit_id", "warehouse_id", "operation_type", "cost_code", "analytic_account", "via_person"]},
        {"role": "chief_accountant", "action": "verified", "requires": []},
        {"role": "director", "action": "approved", "requires": []},
        {"role": "storekeeper", "action": "released", "requires": [], "fills_actual": True},
        {"role": "station_head", "action": "received", "requires": []},
    ],
    "receipt": [
        {"role": "accountant", "action": "prepared",
         "requires": ["warehouse_id", "counterparty_id", "operation_type", "corr_account"]},
        {"role": "chief_accountant", "action": "verified", "requires": []},
        {"role": "director", "action": "approved", "requires": []},
        {"role": "storekeeper", "action": "accepted", "requires": [], "fills_actual": True},
    ],
    # Internal transfer between warehouses: after approval the sending warehouse issues (stock leaves at average
    # cost) and the receiving warehouse confirms (stock arrives at the same cost).
    "transfer": [
        {"role": "accountant", "action": "prepared", "requires": ["warehouse_id", "unit_id"]},
        {"role": "chief_accountant", "action": "verified", "requires": []},
        {"role": "director", "action": "approved", "requires": []},
        {"role": "storekeeper", "action": "released", "requires": [], "fills_actual": True},
        {"role": "storekeeper", "action": "accepted", "requires": []},
    ],
    # Акт списания: a station or department writes off materials it holds (used up, worn out). The station head
    # prepares it (or the material accountant writes it for a unit without its own profile); once the manager
    # approves, the materials leave the unit's balance, lot by lot (FIFO).
    "writeoff": [
        {"role": "station_head", "action": "prepared", "requires": ["unit_id"]},
        {"role": "accountant", "action": "checked", "requires": ["unit_id", "operation_type"]},
        {"role": "chief_accountant", "action": "verified", "requires": []},
        {"role": "director", "action": "approved", "requires": []},
    ],
    "invoice": [],
    "opening": [],      # opening balances imported from 1C, posted directly
}

# Steps of earlier chains that documents created before a change may still carry
LEGACY_SPECS = {
    ("chief_accountant", "posted"): {"role": "chief_accountant", "action": "posted", "requires": []},
}

# Document status after the step with this action is signed
STATUS_AFTER = {
    "requested": "pending", "prepared": "pending", "checked": "pending", "verified": "pending",
    "approved": "approved", "released": "released", "received": "completed",
    "accepted": "accepted", "posted": "completed",
}

OUT_TYPES = ("requisition", "transfer")      # documents that take stock out of `warehouse_id`
STATION_TYPES = ("requisition", "writeoff", "opening")   # what a station head sees of their own unit

ACCOUNTING_FIELDS = {"operation_type", "cost_code", "corr_account", "analytic_account", "via_person", "notes"}
HEADER_FIELDS = ["number", "doc_date", "warehouse_id", "unit_id", "counterparty_id", "operation_type", "cost_code",
                 "corr_account", "analytic_account", "via_person", "basis_doc", "payment_doc", "contract", "notes"]
# The kind of operation (in an act: write-off, onto the main balance, into low-value items) is the material
# accountant's decision alone: nobody else may set or change it.
ACCOUNTANT_ONLY = {"operation_type"}


class WorkflowError(Exception):
    def __init__(self, code: str, params: dict | None = None, status: int = 400):
        super().__init__(code)
        self.code, self.params, self.status = code, params or {}, status


def q2(v) -> Decimal:
    return Decimal(v or 0).quantize(TWO, rounding=ROUND_HALF_UP)


def line_values(line: DocumentLine) -> dict:
    qty = line.qty_actual if line.qty_actual is not None else line.qty_requested
    amount = q2(Decimal(qty) * Decimal(line.price))
    vat = q2(amount * Decimal(line.vat_rate or 0) / 100)
    return {"qty": Decimal(qty), "amount": amount, "vat": vat, "total": amount + vat}


def doc_totals(doc: Document) -> dict:
    amount = vat = Decimal(0)
    for ln in doc.lines:
        v = line_values(ln)
        amount += v["amount"]
        vat += v["vat"]
    return {"amount": amount, "vat": vat, "total": amount + vat, "lines": len(doc.lines)}


def balance(db: Session, warehouse_id: int | None, nomenclature_id: int) -> tuple[Decimal, Decimal]:
    if not warehouse_id:
        return Decimal(0), Decimal(0)
    row = db.execute(
        select(func.coalesce(func.sum(StockMove.qty), 0), func.coalesce(func.sum(StockMove.amount), 0))
        .where(StockMove.warehouse_id == warehouse_id, StockMove.nomenclature_id == nomenclature_id)
    ).one()
    return Decimal(row[0]), Decimal(row[1])


def chain_for(doc_type: str, creator_role: str | None = None, unit_has_head: bool = True) -> list[dict]:
    """The steps of one document. A requisition written by the material accountant (for a unit without its own
    profile, or imported from 1C) starts at the accountant; the "received" step needs a station head to sign it."""
    chain = list(CHAINS.get(doc_type, []))
    if doc_type == "writeoff" and creator_role != "station_head":
        chain = chain[1:]
    if doc_type == "requisition":
        if creator_role != "station_head":
            chain = [s for s in chain if s["action"] != "requested"]
            if not unit_has_head:
                chain = [s for s in chain if s["action"] != "received"]
    return chain


def create_steps(doc: Document, creator_role: str | None = None, unit_has_head: bool = True) -> None:
    doc.steps.clear()
    for i, s in enumerate(chain_for(doc.doc_type, creator_role, unit_has_head), start=1):
        doc.steps.append(SignatureStep(step_no=i, role=s["role"], action=s["action"],
                                       status="pending" if i == 1 else "waiting"))


def current_step(doc: Document) -> SignatureStep | None:
    return next((s for s in doc.steps if s.status == "pending"), None)


def step_spec(doc: Document, step: SignatureStep) -> dict:
    """Found by role and action, so documents keep working when a chain gets steps added or removed."""
    spec = next((s for s in CHAINS.get(doc.doc_type, []) if s["role"] == step.role and s["action"] == step.action),
                None)
    return spec or LEGACY_SPECS.get((step.role, step.action)) or {"role": step.role, "action": step.action,
                                                                  "requires": []}


def reached(doc: Document, role: str) -> bool:
    """Has the document come to a step of this role (every earlier step signed)?"""
    for s in sorted(doc.steps, key=lambda x: x.step_no):
        if s.role == role:
            return True
        if s.status != "signed":
            return False
    return False


def warehouse_ok(doc: Document, step: SignatureStep, user: User) -> bool:
    """A storekeeper bound to a warehouse works only with that warehouse: the sending warehouse issues, the
    receiving one (unit_id of a transfer) accepts."""
    if user.role != "storekeeper" or not user.unit_id or not user.unit or user.unit.kind != "warehouse":
        return True
    if doc.doc_type == "transfer" and step.action == "accepted":
        return doc.unit_id == user.unit_id
    return doc.warehouse_id == user.unit_id


def visible(doc: Document, user: User) -> bool:
    """Who sees which document. Both accountants see everything; the approving manager sees a document once the
    chief accountant sent it on (and every finished one, also those signed before the manager joined the chain),
    the warehouse once the manager approved it (only its own warehouse); a station head sees the requisitions of
    their station: requisitions, write-off acts and the opening balance."""
    role = user.role
    if role in ("chief_accountant", "accountant"):
        return True
    if role == "station_head":
        return doc.doc_type in STATION_TYPES and bool(user.unit_id) and doc.unit_id == user.unit_id
    if role == "director":
        return not doc.steps or doc.status == "completed" or reached(doc, "director")
    if role == "storekeeper":
        if doc.doc_type not in ("requisition", "receipt", "transfer", "opening"):
            return False
        if user.unit_id and user.unit and user.unit.kind == "warehouse" and user.unit_id not in (
                doc.warehouse_id, doc.unit_id if doc.doc_type == "transfer" else None):
            return False
        return not doc.steps or reached(doc, "storekeeper")
    return False


def missing_fields(doc: Document, step: SignatureStep) -> list[str]:
    return [f for f in step_spec(doc, step)["requires"] if not getattr(doc, f)]


def can_edit_header(doc: Document, user: User) -> set[str]:
    """Which header fields this user may change right now: the author of a draft everything, the signer of the
    current step the accounting fields and whatever that step requires."""
    mine = set() if user.role == "accountant" else ACCOUNTANT_ONLY
    if doc.status == "draft" and doc.created_by == user.id:
        return {"*"} if not mine else set(HEADER_FIELDS) - mine
    step = current_step(doc)
    if step and step.role == user.role and doc.status not in ("rejected", "completed") and warehouse_ok(doc, step, user):
        return (ACCOUNTING_FIELDS | set(step_spec(doc, step)["requires"])) - mine
    return set()


def _chain_hash(doc: Document, step: SignatureStep, user: User) -> str:
    prev = next((s.sign_hash for s in reversed(doc.steps) if s.step_no < step.step_no and s.sign_hash), "")
    body = {
        "doc": [doc.doc_type, doc.number, str(doc.doc_date), doc.warehouse_id, doc.unit_id, doc.counterparty_id,
                doc.operation_type, doc.cost_code, doc.analytic_account, doc.corr_account],
        "lines": [[ln.nomenclature_id, str(ln.qty_requested), str(ln.qty_actual), str(ln.price)] for ln in doc.lines],
        "step": [step.step_no, step.action, user.id, user.full_name],
        "prev": prev,
    }
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _check_step(doc: Document, user: User) -> SignatureStep:
    step = current_step(doc)
    if not step:
        raise WorkflowError("no_pending_step")
    if step.role != user.role:
        raise WorkflowError("not_your_step", {"role": step.role}, 403)
    if not warehouse_ok(doc, step, user):
        raise WorkflowError("not_your_warehouse", status=403)
    # One person may not sign for two different roles. Steps the chain gives to the same role on purpose
    # (the station head requests and later receives) may be signed by the same person.
    if any(s.user_id == user.id and s.status == "signed" and s.role != step.role for s in doc.steps):
        raise WorkflowError("segregation_of_duties", status=403)
    miss = missing_fields(doc, step)
    if miss:
        raise WorkflowError("missing_fields", {"fields": miss})
    if not doc.lines:
        raise WorkflowError("no_lines")
    return step


def writeoff_short(db: Session, doc: Document) -> list[dict]:
    """Lines of a write-off act asking for more than the unit holds (several lines of one material add up)."""
    from . import books
    if not doc.unit:
        return []
    need: dict = {}
    for ln in doc.lines:
        k = books.key(doc, ln)
        need[k] = need.get(k, Decimal(0)) + Decimal(ln.qty_requested)
    out = []
    for ln in doc.lines:
        have = books.held(db, doc, ln)
        if need[books.key(doc, ln)] > have:
            out.append({"line": ln.line_no, "name": ln.nomenclature.name,
                        "need": str(need[books.key(doc, ln)]), "have": str(have)})
    return out


def validate_actual(db: Session, doc: Document, step: SignatureStep,
                    actual: dict[int, Decimal] | None) -> dict[int, Decimal] | None:
    """For the step that records real quantities: check them and return {line_id: qty}."""
    if not step_spec(doc, step).get("fills_actual"):
        return None
    actual = actual or {}
    out: dict[int, Decimal] = {}
    for ln in doc.lines:
        if ln.id not in actual:
            raise WorkflowError("actual_qty_required", {"line": ln.line_no})
        val = Decimal(actual[ln.id])
        if val < 0 or val > Decimal(ln.qty_requested):
            raise WorkflowError("actual_qty_range", {"line": ln.line_no})
        if doc.doc_type in OUT_TYPES:
            bal, _ = balance(db, doc.warehouse_id, ln.nomenclature_id)
            if val > bal:
                raise WorkflowError("insufficient_stock", {"line": ln.line_no, "balance": str(bal), "qty": str(val)})
        out[ln.id] = val
    if all(v == 0 for v in out.values()):
        raise WorkflowError("nothing_to_post")
    return out


def sign_payload(db: Session, doc: Document, user: User, actual: dict[int, Decimal] | None) -> str:
    """Canonical text the signer signs. Deterministic: the server rebuilds it to check an E-IMZO signature."""
    step = _check_step(doc, user)
    act = validate_actual(db, doc, step, actual)
    _check_writeoff(db, doc)
    return canonical(doc, step, user, act)


def _check_writeoff(db: Session, doc: Document) -> None:
    if doc.doc_type != "writeoff":
        return
    from . import stock
    from . import books
    if not doc.unit or stock.is_warehouse(doc.unit):
        raise WorkflowError("writeoff_unit")
    books.check_operation(doc)
    if books.book_of(doc) == "fixed":
        for ln in doc.lines:
            if Decimal(ln.qty_requested) != Decimal(ln.qty_requested).to_integral_value():
                raise WorkflowError("qty_whole", {"line": ln.line_no})
    short = writeoff_short(db, doc)
    if short:
        s = short[0]
        raise WorkflowError("insufficient_stock", {"line": s["line"], "balance": s["have"], "qty": s["need"]})


def canonical(doc: Document, step: SignatureStep, user: User, act: dict[int, Decimal] | None) -> str:
    def qa(ln):
        v = act.get(ln.id) if act is not None else ln.qty_actual
        return None if v is None else f"{Decimal(v).normalize():f}"
    body = {
        "doc": {"type": doc.doc_type, "number": doc.number, "date": str(doc.doc_date),
                "warehouse": doc.warehouse.code if doc.warehouse else None,
                "unit": doc.unit.code if doc.unit else None,
                "counterparty": doc.counterparty.name if doc.counterparty else None,
                "operation_type": doc.operation_type, "cost_code": doc.cost_code,
                "analytic_account": doc.analytic_account, "corr_account": doc.corr_account,
                "via_person": doc.via_person},
        "lines": [{"no": ln.line_no, "code": ln.nomenclature.code, "name": ln.nomenclature.name,
                   "qty": f"{Decimal(ln.qty_requested).normalize():f}", "qty_actual": qa(ln),
                   "price": f"{Decimal(ln.price):.2f}", "vat": f"{Decimal(ln.vat_rate or 0).normalize():f}"}
                  for ln in doc.lines],
        "total": f"{doc_totals(doc)['total']:.2f}" if act is None else None,
        "step": {"no": step.step_no, "action": step.action, "signer": user.username},
        "prev": [s.sign_hash for s in doc.steps if s.status == "signed"],
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sign(db: Session, doc: Document, user: User, ip: str | None, actual: dict[int, Decimal] | None,
         comment: str | None, pkcs7: str | None = None, _seed: bool = False) -> None:
    """_seed=True is used only by seed.py to sign demo documents without E-IMZO."""
    from . import eimzo
    step = _check_step(doc, user)
    act = validate_actual(db, doc, step, actual)
    _check_writeoff(db, doc)

    if eimzo.SIGNATURE_MODE == "eimzo" and not _seed:
        if not pkcs7:
            raise WorkflowError("eimzo_signature_required")
        payload = canonical(doc, step, user, act)
        try:
            info = eimzo.verify_attached(pkcs7, payload, ip)
        except eimzo.EimzoError as exc:
            raise WorkflowError(exc.code, exc.params) from exc
        signer = info["signer"]
        if user.pinfl and signer.get("pinfl") and str(signer["pinfl"]) != user.pinfl:
            raise WorkflowError("certificate_not_yours", status=403)
        step.certificate = pkcs7
        step.signer_info = signer
        step.verified = True

    if doc.doc_type == "transfer" and step.action in ("prepared", "released"):
        _check_transfer(db, doc)
    if act is not None:
        for ln in doc.lines:
            ln.qty_actual = act[ln.id]
        db.flush()
        _post_stock(db, doc)
    if doc.doc_type == "transfer" and step.action == "accepted":
        _post_transfer_in(db, doc)
    if doc.doc_type == "writeoff" and step.action == "approved":
        from . import books
        books.post(db, doc, user)

    step.status = "signed"
    step.user_id = user.id
    step.signed_at = utcnow()
    step.ip = ip
    step.comment = comment
    step.sign_hash = _chain_hash(doc, step, user)
    doc.status = STATUS_AFTER[step.action]
    nxt = next((s for s in doc.steps if s.step_no == step.step_no + 1), None)
    if nxt:
        nxt.status = "pending"
    else:
        doc.status = "completed"


def _post_stock(db: Session, doc: Document) -> None:
    """A receipt makes a new lot (cost excl. VAT, supplier, date); an issue takes the oldest lots first (FIFO), and
    a requisition's station or department receives those same lots on its own balance."""
    from . import stock
    for ln in doc.lines:
        qty = Decimal(ln.qty_actual or 0)
        if qty == 0:
            continue
        if doc.doc_type == "receipt":
            stock.receive_into_warehouse(db, doc, ln, qty)
        else:
            stock.issue_from_warehouse(db, doc, ln, qty)


def _check_transfer(db: Session, doc: Document) -> None:
    from .models import Unit
    target = db.get(Unit, doc.unit_id) if doc.unit_id else None
    if not target or target.kind != "warehouse":
        raise WorkflowError("transfer_target_not_warehouse")
    if doc.unit_id == doc.warehouse_id:
        raise WorkflowError("transfer_same_warehouse")


def _post_transfer_in(db: Session, doc: Document) -> None:
    """The receiving warehouse takes the goods at exactly the cost they left the sender with."""
    out = db.scalars(select(StockMove).where(StockMove.document_id == doc.id, StockMove.qty < 0)).all()
    for m in out:
        db.add(StockMove(org_id=doc.org_id, document_id=doc.id, line_id=m.line_id, warehouse_id=doc.unit_id,
                         nomenclature_id=m.nomenclature_id, counter_unit_id=doc.warehouse_id, batch_id=m.batch_id,
                         qty=-Decimal(m.qty), amount=-Decimal(m.amount), move_date=doc.doc_date))


def reject(doc: Document, user: User, ip: str | None, reason: str) -> None:
    step = current_step(doc)
    if not step:
        raise WorkflowError("no_pending_step")
    if step.role != user.role:
        raise WorkflowError("not_your_step", {"role": step.role}, 403)
    if step.step_no == 1:
        raise WorkflowError("cannot_reject_own_draft")
    # once goods have physically moved (stock posted) the document can no longer be rejected
    if any(step_spec(doc, s).get("fills_actual") and s.status == "signed" for s in doc.steps):
        raise WorkflowError("already_posted")
    if not reason or len(reason.strip()) < 5:
        raise WorkflowError("reason_required")
    step.status = "rejected"
    step.user_id = user.id
    step.signed_at = utcnow()
    step.ip = ip
    step.comment = reason.strip()
    doc.status = "rejected"
    doc.reject_reason = reason.strip()


def reopen(doc: Document, user: User) -> None:
    if doc.status != "rejected":
        raise WorkflowError("not_rejected")
    if doc.created_by != user.id:
        raise WorkflowError("only_author", status=403)
    first = doc.steps[0] if doc.steps else None
    create_steps(doc, "station_head" if first and first.role == "station_head" else user.role,
                 unit_has_head=any(s.action == "received" for s in doc.steps))
    for ln in doc.lines:
        ln.qty_actual = None
    doc.status = "draft"


# ---------------------------------------------------------------- automatic checks (offline, rule based)

def run_checks(db: Session, doc: Document) -> list[dict]:
    out: list[dict] = []
    if doc.doc_type == "invoice":
        t = doc_totals(doc)
        out.append({"level": "ok", "code": "invoice_totals", "params": {"total": str(t["total"])}})
        return out
    t = doc_totals(doc)
    if doc.lines:
        out.append({"level": "ok", "code": "totals_ok",
                    "params": {"lines": len(doc.lines), "total": str(t["total"])}})

    step = current_step(doc)
    if step:
        miss = missing_fields(doc, step)
        if miss:
            out.append({"level": "error", "code": "missing_fields_for_step",
                        "params": {"fields": miss, "role": step.role}})
        # look one step ahead so the current signer can prepare
        nxt = next((s for s in doc.steps if s.step_no == step.step_no + 1), None)
        if nxt:
            miss2 = [f for f in missing_fields(doc, nxt) if f not in miss]
            if miss2:
                out.append({"level": "warn", "code": "missing_fields_next",
                            "params": {"fields": miss2, "role": nxt.role}})

    if doc.doc_type in OUT_TYPES and doc.status not in ("released", "accepted", "completed"):
        for ln in doc.lines:
            bal, _ = balance(db, doc.warehouse_id, ln.nomenclature_id)
            if Decimal(ln.qty_requested) > bal:
                out.append({"level": "error", "code": "stock_short",
                            "params": {"line": ln.line_no, "name": ln.nomenclature.name,
                                       "need": str(ln.qty_requested), "have": str(bal)}})
    if doc.doc_type == "writeoff" and doc.status not in ("completed", "rejected"):
        for s in writeoff_short(db, doc):
            out.append({"level": "error", "code": "stock_short_wo", "params": s})

    if t["total"] > 0 and len(doc.lines) > 1:
        for ln in doc.lines:
            share = line_values(ln)["total"] / t["total"] * 100
            if share >= 50:
                out.append({"level": "info", "code": "concentration",
                            "params": {"name": ln.nomenclature.name, "share": f"{share:.1f}"}})

    if doc.doc_type == "requisition" and doc.unit_id:
        for ln in doc.lines:
            nom = ln.nomenclature
            window = nom.wear_months * 30 if nom.wear_months else 30
            since = doc.doc_date - timedelta(days=window)
            prev = db.execute(
                select(Document.number, Document.doc_date)
                .join(DocumentLine, DocumentLine.document_id == Document.id)
                .where(Document.org_id == doc.org_id, Document.doc_type == "requisition",
                       Document.id != doc.id, Document.unit_id == doc.unit_id,
                       Document.status.notin_(["rejected", "draft"]),
                       DocumentLine.nomenclature_id == ln.nomenclature_id,
                       Document.doc_date >= since, Document.doc_date <= doc.doc_date)
            ).first()
            if prev:
                code = "wear_period" if nom.wear_months else "duplicate_recent"
                out.append({"level": "warn", "code": code,
                            "params": {"name": nom.name, "number": prev[0], "date": str(prev[1]),
                                       "months": nom.wear_months}})
    if doc.doc_type == "receipt":
        for ln in doc.lines:
            if ln.qty_actual is not None and Decimal(ln.qty_actual) != Decimal(ln.qty_requested):
                out.append({"level": "warn", "code": "receipt_diff",
                            "params": {"name": ln.nomenclature.name, "doc": str(ln.qty_requested),
                                       "got": str(ln.qty_actual)}})
    return out


def next_number(db: Session, org_id: int, doc_type: str) -> str:
    nums = db.scalars(select(Document.number).where(Document.org_id == org_id, Document.doc_type == doc_type)).all()
    ints = [int(n) for n in nums if str(n).isdigit()]
    return str(max(ints) + 1 if ints else 1)


def today() -> date:
    return date.today()
