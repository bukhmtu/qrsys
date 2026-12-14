"""Data model.

Multi-tenant: every business row belongs to an Organization (a regional railway node,
e.g. "Бухоро минтақавий темир йўл узели"), so one deployment can serve many nodes.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

Money = Numeric(18, 2)
Qty = Numeric(18, 3)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    short_name: Mapped[str] = mapped_column(String(120))
    code_1c: Mapped[str | None] = mapped_column(String(60))          # e.g. "BUXORO MTYU"
    inn: Mapped[str | None] = mapped_column(String(20))
    vat_code: Mapped[str | None] = mapped_column(String(30))
    bank_account: Mapped[str | None] = mapped_column(String(30))
    mfo: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(String(300))
    country: Mapped[str] = mapped_column(String(2), default="UZ")
    currency: Mapped[str] = mapped_column(String(3), default="UZS")
    # several railway nodes share one server: generated logins get the node's prefix ("smq.admin"), asset
    # numbers its prefix ("SM-1080-000001"); a disabled node cannot log in. The platform organization holds
    # only the platform administrator (superadmin), who sets the nodes up and sees none of their data.
    login_prefix: Mapped[str | None] = mapped_column(String(20))
    asset_prefix: Mapped[str | None] = mapped_column(String(10))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_platform: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Unit(Base):
    """Структурное подразделение: station (bekat), warehouse (ombor), department (bo'lim), facility."""
    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    short_name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), index=True)
    responsible: Mapped[str | None] = mapped_column(String(200))     # МОЛ
    phone: Mapped[str | None] = mapped_column(String(40))
    price_type: Mapped[str | None] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Nomenclature(Base):
    __tablename__ = "nomenclature"
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))                    # номенклатурный номер (ЦБ-...)
    name: Mapped[str] = mapped_column(String(300))
    unit_code: Mapped[str | None] = mapped_column(String(10))        # ОКЕИ (796 = шт)
    unit_name: Mapped[str] = mapped_column(String(30))
    account: Mapped[str] = mapped_column(String(10))                 # 1010, 1080 ...
    category: Mapped[str | None] = mapped_column(String(60))         # workwear, office, equipment...
    ikpu: Mapped[str | None] = mapped_column(String(30))             # Ягона электрон миллий каталог коди
    wear_months: Mapped[int | None] = mapped_column(Integer)         # спецодежда: срок носки
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Counterparty(Base):
    __tablename__ = "counterparties"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    code_1c: Mapped[str | None] = mapped_column(String(30))
    inn: Mapped[str | None] = mapped_column(String(20))
    vat_code: Mapped[str | None] = mapped_column(String(30))
    bank_account: Mapped[str | None] = mapped_column(String(30))
    mfo: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(String(300))
    director: Mapped[str | None] = mapped_column(String(200))


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    position: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(30))
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))
    password_hash: Mapped[str] = mapped_column(String(300))
    password_enc: Mapped[str | None] = mapped_column(String(300), nullable=True)   # reversible copy, see security.seal
    pinfl: Mapped[str | None] = mapped_column(String(14))            # ЖШШИР: must match the E-IMZO certificate
    locale: Mapped[str] = mapped_column(String(10), default="uz")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    phone: Mapped[str | None] = mapped_column(String(40))
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)   # temporary password issued
    token_version: Mapped[int] = mapped_column(Integer, default=0)               # bump = log out everywhere
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
    unit: Mapped[Unit | None] = relationship()
    org: Mapped[Organization] = relationship()


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("org_id", "doc_type", "number", "doc_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    doc_type: Mapped[str] = mapped_column(String(20), index=True)    # receipt | requisition | invoice
    number: Mapped[str] = mapped_column(String(40))
    doc_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)

    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))        # recipient (requisition)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"))
    source_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))  # receipt made from invoice

    operation_type: Mapped[str | None] = mapped_column(String(60))   # Вид операции
    cost_code: Mapped[str | None] = mapped_column(String(60))        # Шифр учета затрат (xarajat shifri)
    corr_account: Mapped[str | None] = mapped_column(String(60))     # Корреспондирующий счет
    analytic_account: Mapped[str | None] = mapped_column(String(60))
    via_person: Mapped[str | None] = mapped_column(String(200))      # Через кого / ишончнома
    basis_doc: Mapped[str | None] = mapped_column(String(120))       # сопроводительный документ
    payment_doc: Mapped[str | None] = mapped_column(String(120))
    contract: Mapped[str | None] = mapped_column(String(120))
    external_id: Mapped[str | None] = mapped_column(String(80))      # Didox/Soliq ID of e-invoice
    notes: Mapped[str | None] = mapped_column(Text)
    reject_reason: Mapped[str | None] = mapped_column(Text)
    extra: Mapped[dict | None] = mapped_column(JSON)

    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    lines: Mapped[list[DocumentLine]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="DocumentLine.line_no")
    steps: Mapped[list[SignatureStep]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="SignatureStep.step_no")
    warehouse: Mapped[Unit | None] = relationship(foreign_keys=[warehouse_id])
    unit: Mapped[Unit | None] = relationship(foreign_keys=[unit_id])
    counterparty: Mapped[Counterparty | None] = relationship()
    author: Mapped[User | None] = relationship()


class DocumentLine(Base):
    __tablename__ = "document_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    nomenclature_id: Mapped[int] = mapped_column(ForeignKey("nomenclature.id"))
    qty_requested: Mapped[Decimal] = mapped_column(Qty)      # затребовано / по документу
    qty_actual: Mapped[Decimal | None] = mapped_column(Qty)  # отпущено / принято (filled by storekeeper)
    price: Mapped[Decimal] = mapped_column(Money)
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    note: Mapped[str | None] = mapped_column(String(300))
    # an act made from the fixed-asset or МБП book: the asset / МБП row the line takes off (see books.py)
    asset_id: Mapped[int | None] = mapped_column(Integer)
    low_value_id: Mapped[int | None] = mapped_column(Integer)
    document: Mapped[Document] = relationship(back_populates="lines")
    nomenclature: Mapped[Nomenclature] = relationship()


class SignatureStep(Base):
    __tablename__ = "signature_steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    step_no: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(30))
    action: Mapped[str] = mapped_column(String(30))          # requested | verified | approved | released | received
    status: Mapped[str] = mapped_column(String(20), default="waiting")  # waiting | pending | signed | rejected
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    sign_hash: Mapped[str | None] = mapped_column(String(128))  # chain hash (E-IMZO PKCS#7 goes in `certificate`)
    certificate: Mapped[str | None] = mapped_column(Text)                # attached PKCS#7 from E-IMZO
    signer_info: Mapped[dict | None] = mapped_column(JSON)              # name / TIN / PINFL / serial from the cert
    verified: Mapped[bool] = mapped_column(Boolean, default=False)      # verified by the E-IMZO server
    comment: Mapped[str | None] = mapped_column(Text)
    document: Mapped[Document] = relationship(back_populates="steps")
    user: Mapped[User | None] = relationship()


class Batch(Base):
    """A lot (партия): one receipt of one material from one supplier at one price. Stock is issued FIFO by lot,
    and the lot travels with the material to the station, so material reports can show supplier, date and INN."""
    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    nomenclature_id: Mapped[int] = mapped_column(ForeignKey("nomenclature.id"), index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4))           # unit cost excl. VAT
    supplier: Mapped[str | None] = mapped_column(String(300))
    supplier_inn: Mapped[str | None] = mapped_column(String(20))
    received_date: Mapped[date] = mapped_column(Date, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))   # receipt / opening balance


class StockMove(Base):
    """Immutable stock ledger. Balance = SUM(qty) per (warehouse, nomenclature)."""
    __tablename__ = "stock_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    line_id: Mapped[int | None] = mapped_column(ForeignKey("document_lines.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("units.id"), index=True)
    nomenclature_id: Mapped[int] = mapped_column(ForeignKey("nomenclature.id"), index=True)
    counter_unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))  # who received the goods
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), index=True)  # NULL: before lots existed
    qty: Mapped[Decimal] = mapped_column(Qty)
    amount: Mapped[Decimal] = mapped_column(Money)
    move_date: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UnitMove(Base):
    """Material balance of a station, department or other unit (материальный отчёт МОЛ): materials it received
    from a warehouse, opening balances from 1C and write-offs. Kept apart from the warehouse ledger so stock
    totals stay what the warehouses hold."""
    __tablename__ = "unit_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), index=True)
    nomenclature_id: Mapped[int] = mapped_column(ForeignKey("nomenclature.id"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    line_id: Mapped[int | None] = mapped_column(ForeignKey("document_lines.id"))
    counter_unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))  # the warehouse it came from
    qty: Mapped[Decimal] = mapped_column(Qty)
    amount: Mapped[Decimal] = mapped_column(Money)
    move_date: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user: Mapped[User | None] = relationship()


# ------------------------------------------------------------------ fixed assets & QR inventory

class AssetPhoto(Base):
    """The photo of an asset, kept in the database so that it survives on hosts without a lasting disk."""
    __tablename__ = "asset_photos"
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Asset(Base):
    """A tagged item of equipment (основное средство / инвентарь): computer, printer, furniture ...

    `inv_no` is what the QR label carries, e.g. "BX-0150-001482" (prefix · account · sequence)."""
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("org_id", "inv_no"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    inv_no: Mapped[str] = mapped_column(String(40), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    ext_inv_no: Mapped[str | None] = mapped_column(String(40))        # number from 1C / old paper label
    category: Mapped[str] = mapped_column(String(30), index=True)     # computer | laptop | printer | ...
    name: Mapped[str] = mapped_column(String(300))
    brand_model: Mapped[str | None] = mapped_column(String(200))
    serial: Mapped[str | None] = mapped_column(String(100), index=True)
    department: Mapped[str | None] = mapped_column(String(200), index=True)  # bo'lim
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))
    location: Mapped[str | None] = mapped_column(String(120))         # xona / room
    responsible: Mapped[str | None] = mapped_column(String(200))      # foydalanuvchi / MOL
    account: Mapped[str] = mapped_column(String(10), default="0150")
    year_in: Mapped[int | None] = mapped_column(Integer)
    receipt_doc: Mapped[str | None] = mapped_column(String(120))
    initial_value: Mapped[Decimal | None] = mapped_column(Money)
    residual_value: Mapped[Decimal | None] = mapped_column(Money)
    useful_life: Mapped[int | None] = mapped_column(Integer)           # years; None = category default
    status: Mapped[str] = mapped_column(String(20), default="working", index=True)  # working|repair|broken|written_off
    # pieces under this one QR: a set of chairs or desks carries one label; the count is checked at a stock-take
    qty: Mapped[int] = mapped_column(Integer, default=1)
    specs: Mapped[dict | None] = mapped_column(JSON)
    notes: Mapped[str | None] = mapped_column(Text)
    source_ref: Mapped[str | None] = mapped_column(String(120), index=True)  # "Kompyuterlar#12" for re-import checks
    has_photo: Mapped[bool] = mapped_column(Boolean, default=False)
    label_printed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    unit: Mapped[Unit | None] = relationship()


class AssetEvent(Base):
    """History of an asset: created, imported, updated, found, moved, status, label, note, missing."""
    __tablename__ = "asset_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict | None] = mapped_column(JSON)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_sessions.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user: Mapped[User | None] = relationship()


class InventorySession(Base):
    """One stock-take (инвентаризация) by a commission, over one department or the whole organization."""
    __tablename__ = "inventory_sessions"
    __table_args__ = (UniqueConstraint("org_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    number: Mapped[str] = mapped_column(String(40))                   # "12/2026"
    on_date: Mapped[date] = mapped_column(Date)
    department: Mapped[str | None] = mapped_column(String(200))       # None = whole organization
    kind: Mapped[str | None] = mapped_column(String(20), default="check")  # initial = first visit | check = scan vs list
    category: Mapped[str | None] = mapped_column(String(30))          # None = all categories
    commission: Mapped[str | None] = mapped_column(Text)              # names, one per line
    status: Mapped[str] = mapped_column(String(20), default="open")   # open | closed
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    items: Mapped[list[InventoryItem]] = relationship(back_populates="session", cascade="all, delete-orphan")


class InventoryItem(Base):
    __tablename__ = "inventory_items"
    __table_args__ = (UniqueConstraint("session_id", "asset_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("inventory_sessions.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    # pending | found | labeled (found, new label stuck) | moved | new (registered during the count) | missing
    result: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    expected_department: Mapped[str | None] = mapped_column(String(200))
    expected_location: Mapped[str | None] = mapped_column(String(120))
    found_department: Mapped[str | None] = mapped_column(String(200))
    found_location: Mapped[str | None] = mapped_column(String(120))
    expected_status: Mapped[str | None] = mapped_column(String(20))
    found_status: Mapped[str | None] = mapped_column(String(20))
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scanned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text)
    expected_qty: Mapped[int | None] = mapped_column(Integer)         # pieces on the books when the count began
    counted: Mapped[int | None] = mapped_column(Integer)              # pieces counted (None = not counted: all there)
    written_off: Mapped[int] = mapped_column(Integer, default=0)      # pieces taken off the books during the count
    session: Mapped[InventorySession] = relationship(back_populates="items")
    asset: Mapped[Asset] = relationship()
    scanner: Mapped[User | None] = relationship()


class AssetMove(Base):
    """Act of an internal move of fixed assets (акт о внутреннем перемещении ОС, form OS-2).

    `items` keeps what each asset looked like before the move, so the act prints the same forever."""
    __tablename__ = "asset_moves"
    __table_args__ = (UniqueConstraint("org_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    number: Mapped[str] = mapped_column(String(40))                   # "3/2026"
    on_date: Mapped[date] = mapped_column(Date)
    to_department: Mapped[str | None] = mapped_column(String(200))
    to_unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"))
    to_location: Mapped[str | None] = mapped_column(String(120))
    to_responsible: Mapped[str | None] = mapped_column(String(200))
    reason: Mapped[str | None] = mapped_column(Text)
    items: Mapped[list] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    to_unit: Mapped[Unit | None] = relationship()
    author: Mapped[User | None] = relationship()


class LowValueItem(Base):
    """Малоценные и быстроизнашивающиеся предметы (МБП, account 014.x) a unit holds in use: computers below the
    fixed-asset threshold, chairs, desks, cameras. Kept apart from the material ledger: they are not consumed and
    are listed by the inventory list (форма ИНВ-3) they came from."""
    __tablename__ = "low_value_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    account: Mapped[str] = mapped_column(String(20), default="014.3")
    code: Mapped[str | None] = mapped_column(String(40), index=True)          # номенклатурный номер in 1C
    name: Mapped[str] = mapped_column(String(300))
    unit_name: Mapped[str | None] = mapped_column(String(30))                 # шт, комплект, кв.м
    acquired: Mapped[date | None] = mapped_column(Date)
    price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    qty: Mapped[Decimal] = mapped_column(Qty)
    amount: Mapped[Decimal] = mapped_column(Money)
    inv_no: Mapped[str | None] = mapped_column(String(40))
    source: Mapped[str | None] = mapped_column(String(120), index=True)       # "ИНВ-3 № 18 от 04.12.2026"
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
