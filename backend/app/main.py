"""QRSYS — electronic material accounting. FastAPI application (JSON API + static web client)."""
from __future__ import annotations

import hashlib
import io
import mimetypes
import os
import time
from datetime import date
from decimal import Decimal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from . import assets, books, eimzo, security, fixed_assets, forms, importer, keepawake, live, migrate, orgs, reports, system, users
from . import stock as ledger
from . import workflow as wf
from .config import APP_NAME, CORS_ORIGINS, FRONTEND_DIR
from .db import DB_STATS, Base, SessionLocal, engine, get_db
from .fastjson import FastRoute
from .models import (AuditLog, Counterparty, Document, DocumentLine, Nomenclature, Organization, StockMove, Unit,
                     User, Asset, LowValueItem)
from .deps import STOCK_ROLES, audit, client_ip, current_user, require, sort_key, unit_scope, worker
from .security import create_token, read_token, verify_password
from .seed import ensure_role_accounts, seed

app = FastAPI(title=APP_NAME, version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.router.route_class = FastRoute      # endpoints encode their own JSON, see fastjson.py
if CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


# The site moved: an old server set up with REDIRECT_TO sends every page to the new address (the #/... part of a
# link, e.g. a QR label's #/a/<inv_no>, is kept by the browser). Its health check still answers, so the host keeps it up.
REDIRECT_TO = os.getenv("REDIRECT_TO", "").strip().rstrip("/")


@app.middleware("http")
async def _headers(request: Request, call_next):
    if REDIRECT_TO and request.url.path != "/api/health":
        q = request.url.query
        return RedirectResponse(f"{REDIRECT_TO}{request.url.path}{'?' + q if q else ''}", status_code=302)
    started = time.perf_counter()
    stats = {"n": 0, "ms": 0.0, "conn": 0.0}
    DB_STATS.set(stats)
    resp = await call_next(request)
    path = request.url.path
    # how long the server itself took (browser DevTools -> Network -> Timing), to tell server time from network time;
    # db = time inside SQL statements (n of them), conn = time spent opening new database connections
    resp.headers["Server-Timing"] = (f"app;dur={(time.perf_counter() - started) * 1000:.0f}, db;dur={stats['ms']:.0f};desc=\"{stats['n']} q\", "
                                     f"conn;dur={stats['conn']:.0f}")
    if path.startswith("/assets/v/"):                      # versioned scripts/styles: the URL changes with the code
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif not path.startswith("/api/"):                     # the page itself: always fresh, so deploys show at once
        resp.headers["Cache-Control"] = "no-cache"
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return resp


app.include_router(assets.router)
app.include_router(users.router)
app.include_router(reports.router)
app.include_router(fixed_assets.router)
app.include_router(system.router)
app.include_router(orgs.router)


@app.on_event("startup")
def _startup() -> None:
    if REDIRECT_TO:                                     # only forwards visitors: no database work, no self-pinging
        return
    keepawake.start()
    migrate.upgrade(engine, Base)
    with SessionLocal() as db:
        if os.getenv("QRSYS_SEED", "demo") != "none":   # "none": an empty server, nodes are set up by superadmin
            seed(db)
        ensure_role_accounts(db)              # roles added later get their ready account too (seeded nodes only)
        orgs.ensure_platform(db)              # the platform administrator who sets up the railway nodes
        ledger.backfill_unit_moves(db)        # stations get what was issued to them before they had a balance
        assets.move_photos_to_db(db)          # photos live in the database (hosts may have no lasting disk)
    users.reseal_passwords_in_background()


@app.exception_handler(wf.WorkflowError)
def _wf_error(_: Request, exc: wf.WorkflowError):
    return JSONResponse(status_code=exc.status, content={"error": exc.code, "params": exc.params})


# ------------------------------------------------------------------ helpers

def money(v) -> str:
    return str(wf.q2(v))


def unit_out(u: Unit | None) -> dict | None:
    if not u:
        return None
    return {"id": u.id, "code": u.code, "name": u.name, "short_name": u.short_name, "kind": u.kind,
            "responsible": u.responsible, "phone": u.phone, "is_active": u.is_active}


def unit_has_head(db: Session, unit_id: int | None) -> bool:
    """Does the unit have an active station head who can confirm receiving goods?"""
    return bool(unit_id and db.scalar(select(User.id).where(User.unit_id == unit_id, User.role == "station_head",
                                                            User.is_active.is_(True)).limit(1)))


def nom_out(n: Nomenclature) -> dict:
    return {"id": n.id, "code": n.code, "name": n.name, "unit_code": n.unit_code, "unit_name": n.unit_name,
            "account": n.account, "category": n.category, "ikpu": n.ikpu, "wear_months": n.wear_months}


def cp_out(c: Counterparty | None) -> dict | None:
    if not c:
        return None
    return {"id": c.id, "name": c.name, "code_1c": c.code_1c, "inn": c.inn, "vat_code": c.vat_code,
            "bank_account": c.bank_account, "mfo": c.mfo, "address": c.address, "director": c.director}


def user_out(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "position": u.position, "role": u.role,
            "unit": unit_out(u.unit), "locale": u.locale, "must_change_password": bool(u.must_change_password)}


# what doc_summary reads, loaded with the list in a fixed number of queries; left lazy, the warehouse, unit and
# counterparty cost one query per distinct station, which grows with the data
SUMMARY_LOAD = (selectinload(Document.lines), selectinload(Document.steps), joinedload(Document.warehouse),
                joinedload(Document.unit), joinedload(Document.counterparty))


def doc_summary(d: Document) -> dict:
    t = wf.doc_totals(d)
    step = wf.current_step(d)
    return {"id": d.id, "doc_type": d.doc_type, "number": d.number, "doc_date": str(d.doc_date),
            "status": d.status, "warehouse": unit_out(d.warehouse), "unit": unit_out(d.unit),
            "counterparty": cp_out(d.counterparty), "amount": money(t["amount"]), "vat": money(t["vat"]),
            "total": money(t["total"]), "lines": t["lines"],
            "book": books.book_of(d) if d.doc_type == "writeoff" else None,
            "pending_role": step.role if step else None,
            "signed_steps": sum(1 for s in d.steps if s.status == "signed"), "total_steps": len(d.steps)}


def doc_full(db: Session, d: Document, user: User) -> dict:
    out = doc_summary(d)
    step = wf.current_step(d)
    lines = []
    for ln in d.lines:
        v = wf.line_values(ln)
        bal = None
        if d.doc_type in wf.OUT_TYPES and d.warehouse_id:
            bal = str(wf.balance(db, d.warehouse_id, ln.nomenclature_id)[0])
        elif d.doc_type == "writeoff" and d.unit and d.status not in ("completed", "rejected"):
            bal = ledger.qs(books.held(db, d, ln))
        lines.append({"id": ln.id, "line_no": ln.line_no, "nomenclature": nom_out(ln.nomenclature),
                      "qty_requested": str(ln.qty_requested),
                      "qty_actual": None if ln.qty_actual is None else str(ln.qty_actual),
                      "price": money(ln.price), "vat_rate": str(ln.vat_rate), "amount": money(v["amount"]),
                      "vat": money(v["vat"]), "total": money(v["total"]), "balance": bal, "note": ln.note,
                      "asset_id": ln.asset_id, "low_value_id": ln.low_value_id})
    editable = wf.can_edit_header(d, user)
    out.update({
        "operation_type": d.operation_type, "cost_code": d.cost_code, "corr_account": d.corr_account,
        "analytic_account": d.analytic_account, "via_person": d.via_person, "basis_doc": d.basis_doc,
        "payment_doc": d.payment_doc, "contract": d.contract, "external_id": d.external_id, "notes": d.notes,
        "reject_reason": d.reject_reason, "extra": d.extra, "source_id": d.source_id,
        "author": user_out(d.author) if d.author else None, "created_at": d.created_at.isoformat(),
        "lines_detail": lines,
        "steps": [{"step_no": s.step_no, "role": s.role, "action": s.action, "status": s.status,
                   "user": s.user.full_name if s.user else None, "signed_at": s.signed_at.isoformat() if s.signed_at else None,
                   "sign_hash": s.sign_hash, "comment": s.comment, "verified": s.verified,
                   "signer_info": s.signer_info,
                   "requires": wf.step_spec(d, s)["requires"],
                   "fills_actual": bool(wf.step_spec(d, s).get("fills_actual"))}
                  for s in d.steps],
        "checks": wf.run_checks(db, d),
        "permissions": {
            "edit_fields": sorted(editable),
            "edit_lines": d.status == "draft" and d.created_by == user.id,
            "sign": my_turn(d, step, user),
            "reject": bool(step and step.step_no > 1 and step.role == user.role and wf.warehouse_ok(d, step, user)),
            "reopen": d.status == "rejected" and d.created_by == user.id,
            "to_receipt": d.doc_type == "invoice" and user.role == "accountant" and not db.scalar(
                select(Document.id).where(Document.source_id == d.id)),
        },
        "pending_step": None if not step else {"step_no": step.step_no, "role": step.role, "action": step.action,
                                               "missing": wf.missing_fields(d, step)},
    })
    return out


def my_turn(d: Document, step, user: User) -> bool:
    """The current step is this user's to sign (role, warehouse, and no second role on the same document)."""
    return bool(step and step.role == user.role and wf.warehouse_ok(d, step, user) and not any(
        s.user_id == user.id and s.status == "signed" and s.role != step.role for s in d.steps))


def scoped(stmt, user: User):
    """Station heads see only their own station's requisitions, write-off acts and opening balance (the rest of
    wf.visible runs in Python)."""
    unit = unit_scope(user)
    if unit:
        stmt = stmt.where(Document.unit_id == unit, Document.doc_type.in_(wf.STATION_TYPES))
    return stmt


def load_doc(db: Session, doc_id: int, user: User) -> Document:
    d = db.scalar(scoped(select(Document), user).where(Document.id == doc_id, Document.org_id == user.org_id).options(
        selectinload(Document.lines).selectinload(DocumentLine.nomenclature),
        selectinload(Document.steps).selectinload(wf.SignatureStep.user)))
    if not d or not wf.visible(d, user):
        raise HTTPException(404, "not_found")
    return d


# ------------------------------------------------------------------ auth

class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username.strip().lower()))
    if user and (minutes := users.login_locked(user)):
        audit(db, None, "login_locked", "user", user.id, client_ip(request), {"username": user.username})
        db.commit()
        raise wf.WorkflowError("account_locked", {"minutes": minutes}, 423)
    org = db.get(Organization, user.org_id) if user else None
    if user and org and org.is_active is False and verify_password(body.password, user.password_hash):
        raise HTTPException(403, "org_disabled")
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        if user and user.is_active:
            users.login_failed(user)
        audit(db, None, "login_failed", "user", user.id if user else None, client_ip(request),
              {"username": body.username[:60]})
        db.commit()
        raise HTTPException(401, "invalid_credentials")
    users.login_ok(user)
    audit(db, user, "login", "user", user.id, client_ip(request))
    db.commit()
    return {"token": create_token(user.id, user.org_id, user.token_version or 0), "user": user_out(user)}


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


@app.post("/api/auth/change-password")
def change_password(body: PasswordIn, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(400, "wrong_password")
    if body.new_password == body.old_password:
        raise HTTPException(400, "password_same")
    users.check_policy(body.new_password, user.username)
    users.set_password(user, body.new_password, must_change=False)
    user.token_version = (user.token_version or 0) + 1          # other open sessions are logged out
    audit(db, user, "change_password", "user", user.id, client_ip(request))
    db.commit()
    return {"token": create_token(user.id, user.org_id, user.token_version), "user": user_out(user)}


@app.get("/api/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(Organization, user.org_id)
    return {"user": user_out(user), "org": {"id": org.id, "name": org.name, "short_name": org.short_name,
                                            "inn": org.inn, "currency": org.currency,
                                            "is_platform": bool(org.is_platform)}}


@app.get("/api/changes")
def changes(request: Request):
    """The organization's change counter for live pages: checks the token's signature only, no database."""
    auth = request.headers.get("authorization", "")
    data = read_token(auth[7:]) if auth.lower().startswith("bearer ") else None
    if not data:
        raise HTTPException(401, "unauthorized")
    return {"v": live.version(data["org"])}


@app.get("/api/meta")
def meta():
    return {"signature": eimzo.public_config(), "roles": list(wf.ROLES), "chains": {k: [{"role": s["role"], "action": s["action"],
                                                                                       "requires": s["requires"]} for s in v]
                                                for k, v in wf.CHAINS.items()},
            "unit_kinds": ["station", "warehouse", "department", "facility"],
            "accounts": ["1010", "1020", "1030", "1040", "1050", "1060", "1070", "1080", "1090"],
            "operation_types": {
                "requisition": ["Расход на производство", "Передача в эксплуатацию", "Выдача спецодежды",
                                "Хозяйственные нужды", "Ремонт и содержание"],
                "transfer": ["Внутреннее перемещение"],
                # an act takes materials off a unit's balance in one of three ways
                "writeoff": ["Списание", "Перевод на основной баланс", "Перевод в малоценные (МБП)"],
                "receipt": ["Поступление от поставщика", "Возврат из подразделения", "Оприходование излишков",
                            "Безвозмездное поступление"]},
            # which of them an act of each book allows (materials, fixed assets, МБП)
            "writeoff_operations": books.OPERATIONS}


# ------------------------------------------------------------------ dashboard

@app.get("/api/dashboard")
def dashboard(user: User = Depends(worker), db: Session = Depends(get_db)):
    docs = [d for d in db.scalars(scoped(select(Document), user).where(Document.org_id == user.org_id).options(
        *SUMMARY_LOAD).order_by(Document.doc_date.desc(),
                                                                             Document.id.desc())).all()
            if wf.visible(d, user)]
    mine = [d for d in docs if my_turn(d, wf.current_step(d), user)]
    stock_value = db.scalar(select(func.coalesce(func.sum(StockMove.amount), 0)).where(
        StockMove.org_id == user.org_id)) or 0 if user.role in STOCK_ROLES else 0
    month_start = date.today().replace(day=1)
    issued = db.scalar(select(func.coalesce(func.sum(StockMove.amount), 0)).where(
        StockMove.org_id == user.org_id, StockMove.qty < 0, StockMove.move_date >= month_start,
        *([StockMove.counter_unit_id == user.unit_id] if unit_scope(user) else []))) or 0
    counts = {}
    for d in docs:
        counts.setdefault(d.doc_type, {}).setdefault(d.status, 0)
        counts[d.doc_type][d.status] += 1
    units = db.execute(select(Unit.kind, func.count()).where(Unit.org_id == user.org_id).group_by(Unit.kind)).all()
    return {"my_queue": [doc_summary(d) for d in mine], "recent": [doc_summary(d) for d in docs[:8]],
            "stock_value": money(stock_value), "issued_this_month": money(-Decimal(issued)), "counts": counts,
            "units": {k: n for k, n in units},
            "invoices_waiting": [doc_summary(d) for d in docs if d.doc_type == "invoice" and not any(
                x.source_id == d.id for x in docs)]}


# ------------------------------------------------------------------ reference data

@app.get("/api/units")
def list_units(kind: str | None = None, q: str | None = None, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    stmt = select(Unit).where(Unit.org_id == user.org_id)
    if kind:
        stmt = stmt.where(Unit.kind == kind)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Unit.name.ilike(like), Unit.code.ilike(like)))
    units = sorted(db.scalars(stmt).all(), key=lambda u: (u.kind, sort_key(u.short_name)))
    issued = dict(db.execute(select(StockMove.counter_unit_id, func.sum(-StockMove.amount)).where(
        StockMove.org_id == user.org_id, StockMove.qty < 0).group_by(StockMove.counter_unit_id)).all())
    docs = dict(db.execute(select(Document.unit_id, func.count()).where(
        Document.org_id == user.org_id, Document.doc_type == "requisition").group_by(Document.unit_id)).all())
    return [{**unit_out(u), "issued_total": money(issued.get(u.id, 0) or 0), "requisitions": docs.get(u.id, 0)}
            for u in units]


@app.get("/api/units/{unit_id}")
def get_unit(unit_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    u = db.get(Unit, unit_id)
    if not u or u.org_id != user.org_id or ((scope := unit_scope(user)) and scope != u.id):
        raise HTTPException(404, "not_found")
    if user.role == "admin":                          # reference data only, no materials or documents
        return {**unit_out(u), "balance": [], "balance_total": "0.00", "documents": [], "fixed_assets": [],
                "low_value": []}
    rows = ledger.balance_rows(db, u) if can_see_balance(u, user) else []
    books = unit_books(db, u) if can_see_balance(u, user) else {"fixed_assets": [], "low_value": []}
    docs = [d for d in db.scalars(scoped(select(Document), user).where(
        or_(Document.unit_id == u.id, Document.warehouse_id == u.id)).options(
        *SUMMARY_LOAD).order_by(Document.doc_date.desc())).all()
        if wf.visible(d, user)]
    return {**unit_out(u), "balance": [balance_out(r) for r in rows],
            "balance_total": money(sum((r["amount"] for r in rows), Decimal(0))),
            "documents": [doc_summary(d) for d in docs], **books}


def unit_books(db: Session, u: Unit) -> dict:
    """The unit's other two books beside its materials: fixed assets (the QR registry) and low-value items (МБП)."""
    fixed = db.scalars(select(Asset).where(Asset.org_id == u.org_id, Asset.unit_id == u.id,
                                           Asset.status != "written_off").order_by(Asset.seq)).all()
    low = db.scalars(select(LowValueItem).where(LowValueItem.org_id == u.org_id, LowValueItem.unit_id == u.id)
                     .order_by(LowValueItem.line_no)).all()
    return {
        "fixed_assets": [{"id": a.id, "inv_no": a.inv_no, "ext_inv_no": a.ext_inv_no, "name": a.name, "category": a.category,
                          "year_in": a.year_in, "qty": a.qty or 1, "account": a.account, "status": a.status,
                          "value": money(a.initial_value) if a.initial_value is not None else None,
                          "responsible": a.responsible, "label_printed": a.label_printed_at is not None}
                         for a in fixed],
        "low_value": [{"id": x.id, "no": x.line_no, "account": x.account, "code": x.code, "name": x.name, "unit_name": x.unit_name,
                       "acquired": x.acquired.isoformat() if x.acquired else None,
                       "price": money(x.price) if x.price is not None else None, "qty": ledger.qs(x.qty),
                       "amount": money(x.amount), "inv_no": x.inv_no, "source": x.source} for x in low],
    }


def can_see_balance(u: Unit, user: User) -> bool:
    """A unit's materials: accountants and the manager see every unit, a station head their own (unit_scope checked
    that already), a storekeeper the warehouse they work in (or all warehouses when not bound to one)."""
    if user.role in ("chief_accountant", "accountant", "director", "station_head"):
        return True
    if user.role == "storekeeper":
        bound = user.unit_id and user.unit and user.unit.kind == "warehouse"
        return u.kind == "warehouse" and (not bound or user.unit_id == u.id)
    return False


def batch_out(b) -> dict | None:
    return {"id": b.id, "supplier": b.supplier, "inn": b.supplier_inn,
            "received_date": str(b.received_date) if b.received_date else None, "price": money(b.price)} if b else None


def balance_out(r: dict) -> dict:
    q, a = r["qty"], r["amount"]
    return {"nomenclature": nom_out(r["nomenclature"]), "batch": batch_out(r["batch"]), "qty": ledger.qs(q),
            "amount": money(a), "price": money(a / q) if q else "0.00"}


@app.get("/api/units/{unit_id}/material-report")
def material_report(unit_id: int, month: str | None = None, date_from: date | None = None,
                    date_to: date | None = None, format: str = "json", user: User = Depends(worker),
                    db: Session = Depends(get_db)):
    """Материальный отчет of one unit (warehouse, station, department) for a month, in the 1C layout."""
    u = db.get(Unit, unit_id)
    if not u or u.org_id != user.org_id or ((scope := unit_scope(user)) and scope != u.id) \
            or not can_see_balance(u, user):
        raise HTTPException(404, "not_found")
    try:
        d1, d2 = ledger.month_bounds(month) if month else (date_from, date_to)
    except ValueError:
        raise HTTPException(400, "bad_month") from None
    if not d1 or not d2 or d2 < d1:
        raise HTTPException(400, "bad_period")
    rep = ledger.material_report(db, u, d1, d2)
    if format == "json":
        return ledger.report_json(rep)
    org = db.get(Organization, user.org_id)
    form = forms.material_report_form(rep, org)
    if format == "xlsx":
        name = f"Materialnyi_otchet_{u.id}_{d1:%Y-%m}.xlsx"
        return Response(forms.to_xlsx(form, "Материальный отчет"),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if format == "html":
        return Response(forms.page(f"Материальный отчет — {u.name}", forms.to_html(form)),
                        media_type="text/html; charset=utf-8")
    raise HTTPException(400, "bad_format")


UNIT_KINDS = ("station", "warehouse", "department", "facility")


class UnitIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=2, max_length=200)
    short_name: str | None = Field(default=None, max_length=200)
    kind: str
    responsible: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)


@app.post("/api/units")
def create_unit(body: UnitIn, request: Request, user: User = Depends(require("admin")), db: Session = Depends(get_db)):
    """A new station, warehouse, department or enterprise (facility) of the organization."""
    if body.kind not in UNIT_KINDS:
        raise HTTPException(400, "bad_kind")
    code = body.code.strip()
    if db.scalar(select(Unit.id).where(Unit.org_id == user.org_id, Unit.code == code)):
        raise HTTPException(409, "duplicate_code")
    name = " ".join(body.name.split())
    u = Unit(org_id=user.org_id, code=code, name=name, short_name=(body.short_name or "").strip() or name,
             kind=body.kind, responsible=(body.responsible or "").strip() or None,
             phone=(body.phone or "").strip() or None, is_active=True)
    db.add(u)
    db.flush()
    audit(db, user, "create", "unit", u.id, client_ip(request), body.model_dump())
    db.commit()
    return unit_out(u)


class UnitPatch(BaseModel):
    responsible: str | None = None
    phone: str | None = None
    is_active: bool | None = None
    short_name: str | None = None
    name: str | None = None


@app.patch("/api/units/{unit_id}")
def patch_unit(unit_id: int, body: UnitPatch, request: Request, user: User = Depends(require("admin")),
               db: Session = Depends(get_db)):
    u = db.get(Unit, unit_id)
    if not u or u.org_id != user.org_id:
        raise HTTPException(404, "not_found")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(u, k, v)
    audit(db, user, "update", "unit", u.id, client_ip(request), changes)
    db.commit()
    return unit_out(u)


@app.get("/api/nomenclature")
def list_nom(q: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Nomenclature).where(Nomenclature.org_id == user.org_id, Nomenclature.is_active.is_(True),
                                      # made for acts of the fixed-asset / МБП books, not materials to pick
                                      or_(Nomenclature.category.is_(None),
                                          Nomenclature.category.not_in(("fixed_asset", "low_value"))))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Nomenclature.name.ilike(like), Nomenclature.code.ilike(like)))
    return [nom_out(n) for n in db.scalars(stmt.order_by(Nomenclature.name)).all()]


class NomIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=2, max_length=300)
    unit_name: str = Field(min_length=1, max_length=30)
    unit_code: str | None = None
    account: str = Field(min_length=4, max_length=10)
    category: str | None = None
    ikpu: str | None = None
    wear_months: int | None = Field(default=None, ge=1, le=120)


@app.post("/api/nomenclature")
def create_nom(body: NomIn, request: Request, user: User = Depends(require("chief_accountant", "accountant")),
               db: Session = Depends(get_db)):
    if db.scalar(select(Nomenclature.id).where(Nomenclature.org_id == user.org_id, Nomenclature.code == body.code)):
        raise HTTPException(409, "duplicate_code")
    n = Nomenclature(org_id=user.org_id, **body.model_dump())
    db.add(n)
    db.flush()
    audit(db, user, "create", "nomenclature", n.id, client_ip(request), body.model_dump())
    db.commit()
    return nom_out(n)


@app.get("/api/counterparties")
def list_cp(user: User = Depends(worker), db: Session = Depends(get_db)):
    return [cp_out(c) for c in db.scalars(select(Counterparty).where(Counterparty.org_id == user.org_id)
                                          .order_by(Counterparty.name)).all()]


class CpIn(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$|^\d{14}$")
    code_1c: str | None = None
    address: str | None = None


@app.post("/api/counterparties")
def create_cp(body: CpIn, request: Request, user: User = Depends(require("chief_accountant", "accountant")),
              db: Session = Depends(get_db)):
    c = Counterparty(org_id=user.org_id, **body.model_dump())
    db.add(c)
    db.flush()
    audit(db, user, "create", "counterparty", c.id, client_ip(request), body.model_dump())
    db.commit()
    return cp_out(c)


# ------------------------------------------------------------------ stock

@app.get("/api/stock")
def stock(warehouse_id: int | None = None, user: User = Depends(require(*STOCK_ROLES)), db: Session = Depends(get_db)):
    stmt = (select(StockMove.warehouse_id, Nomenclature, func.sum(StockMove.qty), func.sum(StockMove.amount),
                   func.max(StockMove.move_date))
            .join(Nomenclature, Nomenclature.id == StockMove.nomenclature_id)
            .where(StockMove.org_id == user.org_id).group_by(StockMove.warehouse_id, Nomenclature.id))
    if warehouse_id:
        stmt = stmt.where(StockMove.warehouse_id == warehouse_id)
    whs = {u.id: u for u in db.scalars(select(Unit).where(Unit.org_id == user.org_id, Unit.kind == "warehouse"))}
    rows = []
    for wid, n, q, a, last in db.execute(stmt).all():
        q, a = Decimal(q), Decimal(a)
        rows.append({"warehouse": unit_out(whs.get(wid)), "nomenclature": nom_out(n), "qty": str(q),
                     "amount": money(a), "avg_price": money(a / q) if q else "0.00", "last_move": str(last)})
    return {"warehouses": [unit_out(w) for w in whs.values()], "rows": rows,
            "total": money(sum(Decimal(r["amount"]) for r in rows))}


@app.get("/api/stock/moves")
def stock_moves(nomenclature_id: int, warehouse_id: int | None = None, user: User = Depends(require(*STOCK_ROLES)),
                db: Session = Depends(get_db)):
    stmt = (select(StockMove, Document).join(Document, Document.id == StockMove.document_id)
            .where(StockMove.org_id == user.org_id, StockMove.nomenclature_id == nomenclature_id)
            .order_by(StockMove.move_date, StockMove.id))
    if warehouse_id:
        stmt = stmt.where(StockMove.warehouse_id == warehouse_id)
    run_q = Decimal(0)
    out = []
    for m, d in db.execute(stmt).all():
        run_q += Decimal(m.qty)
        out.append({"date": str(m.move_date), "doc_id": d.id, "doc_type": d.doc_type, "number": d.number,
                    "qty": str(m.qty), "amount": money(m.amount), "balance": str(run_q),
                    "unit": unit_out(db.get(Unit, m.counter_unit_id)) if m.counter_unit_id else None})
    return out


# ------------------------------------------------------------------ documents

@app.get("/api/documents")
def list_documents(doc_type: str | None = None, status: str | None = None, q: str | None = None,
                   mine: bool = False, user: User = Depends(worker), db: Session = Depends(get_db)):
    stmt = scoped(select(Document), user).where(Document.org_id == user.org_id).options(
        *SUMMARY_LOAD)
    if doc_type:
        stmt = stmt.where(Document.doc_type == doc_type)
    if status:
        stmt = stmt.where(Document.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.outerjoin(Unit, Unit.id == Document.unit_id).where(
            or_(Document.number.ilike(like), Unit.name.ilike(like)))
    docs = [d for d in db.scalars(stmt.order_by(Document.doc_date.desc(), Document.id.desc())).all()
            if wf.visible(d, user)]
    if mine:
        docs = [d for d in docs if my_turn(d, wf.current_step(d), user)]
    return [doc_summary(d) for d in docs]


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: int, user: User = Depends(worker), db: Session = Depends(get_db)):
    return doc_full(db, load_doc(db, doc_id, user), user)


class LineIn(BaseModel):
    nomenclature_id: int | None = None
    asset_id: int | None = None                       # an act from the fixed-asset book
    low_value_id: int | None = None                   # an act from the МБП book
    qty_requested: Decimal = Field(gt=0)
    price: Decimal = Field(ge=0)
    vat_rate: Decimal = Field(default=Decimal(0), ge=0, le=100)
    note: str | None = None


class DocIn(BaseModel):
    doc_type: str = Field(pattern="^(receipt|requisition|transfer|writeoff)$")
    book: str = Field(default="mat", pattern="^(mat|fixed|mbp)$")   # a write-off act: the unit's book it is made from
    number: str | None = None
    doc_date: date | None = None
    warehouse_id: int | None = None
    unit_id: int | None = None
    counterparty_id: int | None = None
    operation_type: str | None = None
    cost_code: str | None = None
    corr_account: str | None = None
    analytic_account: str | None = None
    via_person: str | None = None
    basis_doc: str | None = None
    payment_doc: str | None = None
    contract: str | None = None
    notes: str | None = None
    lines: list[LineIn] = []


HEADER_FIELDS = wf.HEADER_FIELDS


def _check_refs(db: Session, user: User, data: dict) -> None:
    for key, model in (("warehouse_id", Unit), ("unit_id", Unit), ("counterparty_id", Counterparty)):
        if data.get(key):
            obj = db.get(model, data[key])
            if not obj or obj.org_id != user.org_id:
                raise HTTPException(400, f"bad_{key}")
    if data.get("warehouse_id") and db.get(Unit, data["warehouse_id"]).kind != "warehouse":
        raise HTTPException(400, "warehouse_must_be_warehouse")


def _set_lines(db: Session, user: User, doc: Document, lines: list[LineIn]) -> None:
    doc.lines.clear()
    db.flush()
    for i, ln in enumerate(lines, start=1):
        n, asset_id, low_value_id = books.line_source(db, user, doc, ln.nomenclature_id, ln.asset_id, ln.low_value_id)
        doc.lines.append(DocumentLine(line_no=i, nomenclature_id=n.id, qty_requested=ln.qty_requested,
                                      price=ln.price, vat_rate=ln.vat_rate, note=ln.note,
                                      asset_id=asset_id, low_value_id=low_value_id))


@app.post("/api/documents")
def create_document(body: DocIn, request: Request, user: User = Depends(worker), db: Session = Depends(get_db)):
    # requisitions, receipts and transfers are made by the material accountant only; a station writes off acts
    allowed = {"requisition": ("accountant",), "receipt": ("accountant",), "transfer": ("accountant",),
               "writeoff": ("station_head", "accountant")}
    if user.role not in allowed[body.doc_type]:
        raise HTTPException(403, "forbidden")
    data = body.model_dump(exclude={"lines", "book"})
    if body.doc_type == "writeoff":
        data["extra"] = {"book": body.book}
    if user.role != "accountant":
        for k in wf.ACCOUNTANT_ONLY:
            data[k] = None
    _check_refs(db, user, data)
    data["number"] = data["number"] or wf.next_number(db, user.org_id, body.doc_type)
    data["doc_date"] = data["doc_date"] or wf.today()
    if body.doc_type in ("requisition", "writeoff") and not data.get("unit_id") and user.unit_id:
        data["unit_id"] = user.unit_id
    if body.doc_type == "writeoff":
        data["warehouse_id"] = None                   # an act writes off what the unit itself holds
        if data.get("unit_id") and db.get(Unit, data["unit_id"]).kind == "warehouse":
            raise HTTPException(400, "writeoff_unit")
    if unit_scope(user) and data.get("unit_id") != user.unit_id:
        raise HTTPException(403, "unit_locked")
    if not body.lines:                                # no empty drafts: a document is saved with its materials
        raise HTTPException(400, "lines_required")
    doc = Document(org_id=user.org_id, status="draft", created_by=user.id, **data)
    db.add(doc)
    _set_lines(db, user, doc, body.lines)
    wf.create_steps(doc, user.role, unit_has_head(db, data.get("unit_id")))
    db.flush()
    audit(db, user, "create", "document", doc.id, client_ip(request), {"type": doc.doc_type, "number": doc.number})
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


class DocPatch(BaseModel):
    number: str | None = None
    doc_date: date | None = None
    warehouse_id: int | None = None
    unit_id: int | None = None
    counterparty_id: int | None = None
    operation_type: str | None = None
    cost_code: str | None = None
    corr_account: str | None = None
    analytic_account: str | None = None
    via_person: str | None = None
    basis_doc: str | None = None
    payment_doc: str | None = None
    contract: str | None = None
    notes: str | None = None
    lines: list[LineIn] | None = None


@app.patch("/api/documents/{doc_id}")
def patch_document(doc_id: int, body: DocPatch, request: Request, user: User = Depends(worker),
                   db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    allowed = wf.can_edit_header(doc, user)
    changes = body.model_dump(exclude_unset=True, exclude={"lines"})
    for k in changes:
        if "*" not in allowed and k not in allowed:
            raise HTTPException(403, f"field_locked:{k}")
    _check_refs(db, user, changes)
    if unit_scope(user) and "unit_id" in changes and changes["unit_id"] != user.unit_id:
        raise HTTPException(403, "unit_locked")
    for k, v in changes.items():
        setattr(doc, k, v.strip() if isinstance(v, str) else v)
    if body.lines is not None:
        if doc.status != "draft" or doc.created_by != user.id:
            raise HTTPException(403, "lines_locked")
        if not body.lines:
            raise HTTPException(400, "lines_required")
        _set_lines(db, user, doc, body.lines)
    audit(db, user, "update", "document", doc.id, client_ip(request),
          {k: str(v) for k, v in changes.items()} | ({"lines": len(body.lines)} if body.lines is not None else {}))
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


class SignIn(BaseModel):
    actual: dict[int, Decimal] | None = None
    comment: str | None = None
    pkcs7: str | None = Field(default=None, max_length=200_000)   # attached PKCS#7 (base64) from E-IMZO


class PayloadIn(BaseModel):
    actual: dict[int, Decimal] | None = None


@app.post("/api/documents/{doc_id}/sign-payload")
def sign_payload(doc_id: int, body: PayloadIn, user: User = Depends(worker), db: Session = Depends(get_db)):
    """The exact text to sign with E-IMZO (base64 of it is what create_pkcs7 receives)."""
    doc = load_doc(db, doc_id, user)
    payload = wf.sign_payload(db, doc, user, body.actual)
    import hashlib
    return {"payload": payload, "sha256": hashlib.sha256(payload.encode()).hexdigest(),
            "signature": eimzo.public_config()}


@app.post("/api/documents/{doc_id}/sign")
def sign_document(doc_id: int, body: SignIn, request: Request, user: User = Depends(worker),
                  db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    step = wf.current_step(doc)
    wf.sign(db, doc, user, client_ip(request), body.actual, body.comment, body.pkcs7)
    audit(db, user, "sign", "document", doc.id, client_ip(request),
          {"step": step.step_no if step else None, "action": step.action if step else None})
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


class RejectIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


@app.post("/api/documents/{doc_id}/reject")
def reject_document(doc_id: int, body: RejectIn, request: Request, user: User = Depends(worker),
                    db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    wf.reject(doc, user, client_ip(request), body.reason)
    audit(db, user, "reject", "document", doc.id, client_ip(request), {"reason": body.reason})
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


@app.post("/api/documents/{doc_id}/reopen")
def reopen_document(doc_id: int, request: Request, user: User = Depends(worker), db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    wf.reopen(doc, user)
    audit(db, user, "reopen", "document", doc.id, client_ip(request))
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int, request: Request, user: User = Depends(worker), db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    if doc.status != "draft" or any(s.status == "signed" for s in doc.steps):
        raise HTTPException(409, "only_unsigned_drafts")
    if doc.created_by != user.id:
        raise HTTPException(403, "forbidden")
    audit(db, user, "delete", "document", doc.id, client_ip(request), {"number": doc.number, "type": doc.doc_type})
    db.delete(doc)
    db.commit()
    return {"ok": True}


@app.post("/api/documents/{doc_id}/to-receipt")
def invoice_to_receipt(doc_id: int, request: Request, user: User = Depends(require("accountant")),
                       db: Session = Depends(get_db)):
    inv = load_doc(db, doc_id, user)
    if inv.doc_type != "invoice":
        raise HTTPException(400, "not_invoice")
    if db.scalar(select(Document.id).where(Document.source_id == inv.id)):
        raise HTTPException(409, "already_converted")
    wh = db.scalar(select(Unit).where(Unit.org_id == user.org_id, Unit.kind == "warehouse").order_by(Unit.id))
    doc = Document(org_id=user.org_id, doc_type="receipt", number=wf.next_number(db, user.org_id, "receipt"),
                   doc_date=wf.today(), status="draft", created_by=user.id, source_id=inv.id,
                   warehouse_id=wh.id if wh else None, counterparty_id=inv.counterparty_id,
                   operation_type="Поступление от поставщика", corr_account="6010",
                   basis_doc=f"Ҳисобварақ-фактура № {inv.number} от {inv.doc_date:%d.%m.%Y}", contract=inv.contract,
                   via_person=inv.via_person)
    for ln in inv.lines:
        doc.lines.append(DocumentLine(line_no=ln.line_no, nomenclature_id=ln.nomenclature_id,
                                      qty_requested=ln.qty_requested, price=ln.price, vat_rate=ln.vat_rate))
    wf.create_steps(doc, user.role)
    db.add(doc)
    db.flush()
    audit(db, user, "create_from_invoice", "document", doc.id, client_ip(request), {"invoice": inv.id})
    db.commit()
    return doc_full(db, load_doc(db, doc.id, user), user)


# ------------------------------------------------------------------ QR labels for what a receipt brought

# Things counted in pieces get an inventory number and a QR each when the warehouse has accepted the receipt;
# metres, packs or pairs do not. Each piece remembers its line ("doc:<id>:<line>#<n>"), so pressing the button again
# makes only what is still missing.
COUNTABLE_UNITS = {"шт", "шт.", "штук", "штука", "компл", "компл.", "комплект", "к-т", "туплам", "тўплам", "to'plam",
                   "to‘plam", "dona", "ед", "ед."}
MAX_PIECES = 2000


def _accepted_receipt(db: Session, doc_id: int, user: User) -> Document:
    d = load_doc(db, doc_id, user)
    if d.doc_type != "receipt":
        raise HTTPException(400, "not_a_receipt")
    if d.status != "completed":
        raise HTTPException(409, "receipt_not_accepted")
    return d


def _receipt_plan(db: Session, d: Document) -> tuple[list[dict], list[Asset]]:
    made = db.scalars(select(Asset).where(Asset.org_id == d.org_id, Asset.source_ref.like(f"doc:{d.id}:%"))
                      .order_by(Asset.seq)).all()
    have: dict[int, int] = {}
    for a in made:
        lid = int(a.source_ref.split(":")[2].split("#")[0])
        have[lid] = have.get(lid, 0) + 1
    plan = []
    for ln in sorted(d.lines, key=lambda x: x.line_no):
        q = ln.qty_actual if ln.qty_actual is not None else ln.qty_requested
        unit = (ln.nomenclature.unit_name or "").strip().lower()
        reason = None if unit in COUNTABLE_UNITS else "not_countable"
        if not reason and (q <= 0 or q != q.to_integral_value()):
            reason = "not_whole"
        plan.append({"line_id": ln.id, "line_no": ln.line_no, "name": ln.nomenclature.name, "code": ln.nomenclature.code,
                     "unit_name": ln.nomenclature.unit_name, "qty": str(q), "price": money(ln.price),
                     "pieces": 0 if reason else int(q), "existing": have.get(ln.id, 0), "reason": reason})
    return plan, made


@app.get("/api/documents/{doc_id}/assets")
def receipt_assets(doc_id: int, user: User = Depends(require(*assets.ACCOUNTING_ROLES)), db: Session = Depends(get_db)):
    plan, made = _receipt_plan(db, _accepted_receipt(db, doc_id, user))
    return {"lines": plan, "assets": [assets.asset_row(a) for a in made]}


class ReceiptAssetsIn(BaseModel):
    lines: list[int] = Field(min_length=1, max_length=500)


@app.post("/api/documents/{doc_id}/assets")
def make_receipt_assets(doc_id: int, body: ReceiptAssetsIn, request: Request,
                        user: User = Depends(require(*assets.ACCOUNTING_ROLES)), db: Session = Depends(get_db)):
    d = _accepted_receipt(db, doc_id, user)
    plan, _ = _receipt_plan(db, d)
    want = [p for p in plan if p["line_id"] in set(body.lines) and p["pieces"] > p["existing"]]
    if sum(p["pieces"] - p["existing"] for p in want) > MAX_PIECES:
        raise HTTPException(400, "too_many_pieces")
    lines = {ln.id: ln for ln in d.lines}
    wh = d.warehouse
    seq = assets.next_seq(db, user.org_id)
    prefix = assets.org_prefix(db, user.org_id)
    account = assets.CATEGORIES["other"]
    note = f"Kirim orderi № {d.number} ({d.doc_date:%d.%m.%Y})"[:120]
    created = []
    for p in want:
        ln = lines[p["line_id"]]
        for k in range(p["existing"] + 1, p["pieces"] + 1):
            a = Asset(org_id=user.org_id, seq=seq, inv_no=assets.make_inv_no(account, seq, prefix), category="other",
                      account=account, name=ln.nomenclature.name, department=wh.name if wh else None,
                      unit_id=d.warehouse_id, responsible=wh.responsible if wh else None, year_in=d.doc_date.year,
                      receipt_doc=note, initial_value=ln.price, status="working", source_ref=f"doc:{d.id}:{ln.id}#{k}",
                      created_by=user.id)
            db.add(a)
            db.flush()
            assets.event(db, user, a, "created", {"inv_no": a.inv_no, "receipt": d.number})
            created.append(a)
            seq += 1
    if created:
        audit(db, user, "create_assets", "document", d.id, client_ip(request),
              {"count": len(created), "from": created[0].inv_no, "to": created[-1].inv_no})
    db.commit()
    plan, made = _receipt_plan(db, d)
    return {"created": [assets.asset_row(a) for a in created], "lines": plan,
            "assets": [assets.asset_row(a) for a in made]}


@app.get("/api/documents/{doc_id}/export.xlsx")
def export_document(doc_id: int, user: User = Depends(worker), db: Session = Depends(get_db)):
    doc = load_doc(db, doc_id, user)
    """The 1C printed form (Приходный ордер M-4, Требование-накладная МФУ-25) filled with this document."""
    built = forms.build(doc, db.get(Organization, user.org_id))
    if not built:
        raise HTTPException(400, "not_exportable")
    form, title, name = built
    return Response(forms.to_xlsx(form, title),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/documents/{doc_id}/form.html")
def document_form(doc_id: int, user: User = Depends(worker), db: Session = Depends(get_db)):
    """The same printed form as a page to view and print (or save as PDF); invoices in the Soliq layout."""
    page = forms.document_html(load_doc(db, doc_id, user), db.get(Organization, user.org_id))
    if page is None:
        raise HTTPException(400, "not_exportable")
    return Response(page, media_type="text/html; charset=utf-8")


@app.get("/api/audit")
def audit_list(entity: str | None = None, entity_id: int | None = None, limit: int = 200,
               user: User = Depends(require("admin", "chief_accountant", "director")), db: Session = Depends(get_db)):
    stmt = select(AuditLog).where(AuditLog.org_id == user.org_id)
    if entity:
        stmt = stmt.where(AuditLog.entity == entity)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    rows = db.scalars(stmt.order_by(AuditLog.at.desc()).limit(min(limit, 1000))).all()
    return [{"at": r.at.isoformat(), "user": r.user.full_name if r.user else None, "action": r.action,
             "entity": r.entity, "entity_id": r.entity_id, "ip": r.ip, "data": r.data} for r in rows]


IMPORT_ROLES = {
    "units": ("admin",),
    "users": ("admin",),
    "nomenclature": ("chief_accountant", "accountant"),
    "balances": ("chief_accountant", "accountant"),
    "requisition": ("accountant",),
    "receipt": ("accountant",),
    "material_report": ("chief_accountant", "accountant"),
    "inv_os": ("chief_accountant", "accountant"),
    "inv_mbp": ("chief_accountant", "accountant"),
    "assets": ("chief_accountant", "accountant", "storekeeper"),
}
MAX_UPLOAD = 10 * 1024 * 1024


@app.exception_handler(importer.ImportError_)
def _imp_error(_: Request, exc: importer.ImportError_):
    return JSONResponse(status_code=400, content={"error": exc.code, "params": exc.params})


LINES_HEAD = ["Nomenklatura raqami / Номенкл. №", "Nomi / Наименование", "O'lchov birligi / Ед. изм.",
              "Miqdor / Количество", "Narx / Цена", "QQS % / НДС %"]


@app.get("/api/import/lines/template.xlsx")
def lines_template(user: User = Depends(worker)):
    """An empty table of materials for filling a document from Excel (the number or the name is enough)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Materiallar"
    ws.append(LINES_HEAD)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E3F2EE")
    ws.append(["ЦБ-00012345", "Болт М12х80", "шт", 10, 1500, 12])
    for col, w in zip("ABCDEF", (26, 44, 18, 16, 14, 14)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="materiallar_shablon.xlsx"'})


@app.post("/api/import/lines")
async def import_lines(file: UploadFile = File(...), doc_type: str = Form(...), user: User = Depends(worker),
                       db: Session = Depends(get_db)):
    """Material lines read from a spreadsheet, for the document form being filled: nothing is saved here."""
    if doc_type not in ("requisition", "receipt", "transfer", "writeoff"):
        raise HTTPException(400, "bad_doc_type")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "file_too_large")
    try:
        res = importer.parse_lines(db, user, file.filename or "", data, doc_type)
    except importer.ImportError_:
        raise
    except Exception as exc:                      # unreadable / corrupt spreadsheet
        raise HTTPException(400, "unreadable_file") from exc
    return {"source": res["source"], "missing": res["missing"],
            "lines": [{"row": ln["row"], "nomenclature": nom_out(ln["nomenclature"]), "qty": str(ln["qty"]),
                       "price": None if ln["price"] is None else str(ln["price"]),
                       "vat_rate": None if ln["vat_rate"] is None else str(ln["vat_rate"])} for ln in res["lines"]]}


@app.post("/api/import/{kind}")
async def import_file(kind: str, request: Request, file: UploadFile = File(...), commit: bool = Form(False),
                      warehouse_id: int | None = Form(None), on_date: date | None = Form(None),
                      unit_id: int | None = Form(None),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    if kind not in IMPORT_ROLES:
        raise HTTPException(404, "unknown_kind")
    if user.role not in IMPORT_ROLES[kind]:
        raise HTTPException(403, "forbidden")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "file_too_large")
    try:
        res = importer.run_import(db, user, kind, file.filename or "", data, commit, warehouse_id, on_date, unit_id)
    except (importer.ImportError_, HTTPException):
        db.rollback()
        raise
    except Exception as exc:                      # unreadable / corrupt spreadsheet
        db.rollback()
        raise HTTPException(400, "unreadable_file") from exc
    if commit:
        audit(db, user, "import", kind, res.get("document_id"), client_ip(request),
              {"file": (file.filename or "")[:120], "summary": {k: str(v) for k, v in res["summary"].items()}})
        db.commit()
    else:
        db.rollback()
    return res


@app.get("/api/health")
def health():
    # key: a one-way fingerprint of the encryption key (tells two servers' keys apart, reveals nothing of it);
    # reseal: state of the startup re-encryption of copied passwords (users.reseal_passwords_in_background)
    return {"ok": True, "db": engine.dialect.name, "key": security.key_id(), "reseal": users.RESEAL_STATE,
            "up": int(time.time() - STARTED), "awake": keepawake.STATE, "redirect": REDIRECT_TO or None}


# ------------------------------------------------------------------ web client

# Speed: every script and style is served under /assets/v/<build>/..., where <build> is a fingerprint of the
# whole web client, and cached by the browser for a year. A deploy changes the fingerprint, so the page (never
# cached) points at new URLs. The page also lists every module up front (modulepreload), so the browser fetches
# them all at once instead of discovering them import by import.
def _fingerprint() -> str:
    h = hashlib.sha1()
    for f in sorted(FRONTEND_DIR.rglob("*")):
        if f.is_file():
            h.update(f.relative_to(FRONTEND_DIR).as_posix().encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


BUILD = _fingerprint()
STARTED = time.time()
mimetypes.add_type("text/javascript", ".js")          # some Windows setups map .js to text/plain


def _index_html() -> str:
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8").replace('"/assets/', f'"/assets/v/{BUILD}/')
    mods = sorted(p.relative_to(FRONTEND_DIR).as_posix() for p in (FRONTEND_DIR / "js").rglob("*.js")
                  if "vendor" not in p.parts)
    preload = "".join(f'\n  <link rel="modulepreload" href="/assets/v/{BUILD}/{m}">' for m in mods)
    return html.replace("</head>", f"{preload}\n</head>", 1)


INDEX_HTML = _index_html()


@app.get("/assets/v/{build}/{path:path}", include_in_schema=False)
def versioned_asset(build: str, path: str):
    f = (FRONTEND_DIR / path).resolve()
    if not f.is_file() or FRONTEND_DIR.resolve() not in f.parents:
        raise HTTPException(404)
    return FileResponse(f)


app.mount("/assets", StaticFiles(directory=FRONTEND_DIR), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return HTMLResponse(INDEX_HTML)
