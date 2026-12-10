"""Initial data: the organization, its 138 units (from цехлар.xls), the nomenclature and the three real
documents supplied (Приходный ордер № 1608, Требование № 838, Ҳисобварақ-фактура № 17).

Demo users get the password from the QRSYS_DEMO_PASSWORD environment variable (default below).
Change or disable them before going to production.
"""
import json
import os
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import workflow as wf
from .config import SEED_DIR
from .models import Counterparty, Document, DocumentLine, Nomenclature, Organization, Unit, User
from .config import PASSWORD_PATTERN
from .security import hash_password, seal

DEMO_PASSWORD = os.getenv("QRSYS_DEMO_PASSWORD", "demo1234")


def _pw(username: str) -> str:
    """Initial password of a seeded account: the organization's pattern if set, else the demo password."""
    return PASSWORD_PATTERN.replace("{login}", username) if PASSWORD_PATTERN else DEMO_PASSWORD

DEMO_USERS = [
    ("bosh.buxgalter", "Bosh buxgalter", "Bosh buxgalter", "chief_accountant"),
    ("material.buxgalter", "Material buxgalter", "Material buxgalter", "accountant"),
    ("omborxona", "Omborxona (Склад МТС)", "Omborxona mudiri", "storekeeper"),
    ("nurbulok", "Нурбулок — Stansiya boshlig'i", "Stansiya boshlig'i (Нурбулок)", "station_head"),
    ("rahbar", "Ruxsat beruvchi rahbar", "Ruxsat beruvchi rahbar", "director"),
    ("inventarizator", "Inventarizatsiya xodimi", "Inventarizatsiya xodimi", "inventory_officer"),
    ("admin", "Tizim administratori", "Administrator", "admin"),
]
# roles added after a server was first seeded: their account is made on the next start (see ensure_role_accounts)
LATER_ROLES = ("inventory_officer",)

# (code, name, OKEI code, unit, account, category, wear months)
NOMENCLATURE = [
    ("ЦБ-00018112", "Аптечка", None, "компл", "1010", "medical", None),
    ("ЦБ-048805", "Жилет синтетик матоли эркак ишчи ходимлар нимчаси", "796", "шт", "1080", "workwear", 12),
    ("ЦБ-049621", "Куртка зимняя из текстильных материалов (Қишки куртка ва шим)", "796", "шт", "1080",
     "workwear", 36),
    ("ЦБ-048843", "Спецодежда защитная", None, "туплам", "1080", "workwear", 12),
    ("ЦБ-031129", "Уч кисми металл химояли ботинка", "715", "пар", "1080", "workwear", 12),
    ("ЦБ-049334", "Бумага офисная", None, "пачка", "1010", "office", None),
    ("ЦБ-047531", "Кондиционер 12", "796", "шт", "1080", "equipment", None),
    ("ЦБ-050001", "Котел отопления", None, "to'plam", "1080", "equipment", None),
]


def ensure_role_accounts(db: Session) -> None:
    """A server seeded before a role existed gets that role's ready account too, like the other roles have.
    Only in the organization that has the seeded accounts, and only while it has nobody in that role."""
    org_id = db.scalar(select(User.org_id).where(User.username == "material.buxgalter"))
    if not org_id:
        return
    for username, full, pos, role in DEMO_USERS:
        if role not in LATER_ROLES:
            continue
        if db.scalar(select(User.id).where(User.org_id == org_id, User.role == role).limit(1)) \
                or db.scalar(select(User.id).where(User.username == username)):
            continue
        db.add(User(org_id=org_id, username=username, full_name=full, position=pos, role=role,
                    password_hash=hash_password(_pw(username)), password_enc=seal(_pw(username))))
    db.commit()


def seed(db: Session) -> None:
    if db.scalar(select(Organization.id).limit(1)):
        return

    org = Organization(
        name='"TEMIRYO\'LINFRATUZILMA" AJ — "Бухоро минтақавий темир йўл узели" филиали',
        short_name="РЖУ Бухара", code_1c="BUXORO MTYU", inn="310920400", vat_code="326010235557",
        bank_account="22604000605716744025", mfo="00450",
        address="200700, Бухоро вилояти, Когон шаҳар, Зебинисо-2")
    db.add(org)
    db.flush()

    units = json.loads((SEED_DIR / "units.json").read_text(encoding="utf-8"))
    by_name: dict[str, Unit] = {}
    for u in units:
        unit = Unit(org_id=org.id, code=u["code"], name=u["name"], short_name=u["short_name"], kind=u["kind"],
                    price_type=u.get("price_type"))
        db.add(unit)
        by_name[u["name"].lower()] = unit
    db.flush()
    sklad = by_name["склад мтс"]
    nurbulok = by_name["ст нурбулок"]

    noms: dict[str, Nomenclature] = {}
    for code, name, okei, uname, acc, cat, wear in NOMENCLATURE:
        n = Nomenclature(org_id=org.id, code=code, name=name, unit_code=okei, unit_name=uname, account=acc,
                         category=cat, wear_months=wear,
                         ikpu="08402001001000000" if code == "ЦБ-050001" else None)
        db.add(n)
        noms[code] = n

    roziyeva = Counterparty(org_id=org.id, name='"Ro`Ziyeva Oliya" Xususiy Korxona', code_1c="БХ-000612")
    sodiq = Counterparty(org_id=org.id, name='"SODIQ BARAKA TECH" XK', inn="312552232", vat_code="303010320789",
                         bank_account="20208000707341313001", mfo="01107",
                         address="Бухоро вилояти, Бухоро тумани, Yangiturmush MFY, Chorraha ko'chasi, 81-uy",
                         director="IKROMOV ISKANDAR ISLOMOVICH")
    db.add_all([roziyeva, sodiq])

    users: dict[str, User] = {}
    for username, full, pos, role in DEMO_USERS:
        u = User(org_id=org.id, username=username, full_name=full, position=pos, role=role,
                 unit_id=nurbulok.id if role == "station_head" else (
                     sklad.id if role == "storekeeper" else None),
                 password_hash=hash_password(_pw(username)), password_enc=seal(_pw(username)))
        db.add(u)
        users[role] = u
    db.flush()

    def make(doc_type, number, d, lines, **kw) -> Document:
        author = kw.pop("author")
        kw_role = author.role
        doc = Document(org_id=org.id, doc_type=doc_type, number=number, doc_date=d, status="draft",
                       created_by=author.id, **kw)
        for i, (code, qty, price, vat) in enumerate(lines, start=1):
            doc.lines.append(DocumentLine(line_no=i, nomenclature_id=noms[code].id, qty_requested=Decimal(qty),
                                          price=Decimal(price), vat_rate=Decimal(vat)))
        wf.create_steps(doc, kw_role)
        db.add(doc)
        db.flush()
        return doc

    def sign(doc, role, actual=None):
        wf.sign(db, doc, users[role], "seed", actual, None, _seed=True)
        db.flush()

    # Opening balance so that requisition 838 can be released (demo data, not from the source documents)
    ob = make("receipt", "0", date(2026, 11, 1), [
        ("ЦБ-00018112", 4, "241071.43", 0), ("ЦБ-048805", 40, "56999", 0), ("ЦБ-049621", 30, "490000", 0),
        ("ЦБ-048843", 6, "236517.86", 0), ("ЦБ-031129", 30, "204531.26", 0), ("ЦБ-049334", 60, "66026.78", 0),
    ], author=users["accountant"], warehouse_id=sklad.id, counterparty_id=roziyeva.id,
        operation_type="Boshlang'ich qoldiq", corr_account="0000",
        notes="Boshlang'ich qoldiq — demo ma'lumot. Haqiqiy qoldiqlar 1C dan import qilinadi.")
    for role in ("accountant", "chief_accountant", "director"):
        sign(ob, role)
    sign(ob, "storekeeper", {ln.id: ln.qty_requested for ln in ob.lines})

    # Приходный ордер № 1608 от 03.11.2026 (from the supplied file)
    r1608 = make("receipt", "1608", date(2026, 11, 3), [("ЦБ-047531", 1, "4642857.14", 12)],
                 author=users["accountant"], warehouse_id=sklad.id, counterparty_id=roziyeva.id,
                 operation_type="Поступление от поставщика", corr_account="6010", basis_doc="174 от 03.11.2026")
    for role in ("accountant", "chief_accountant", "director"):
        sign(r1608, role)
    sign(r1608, "storekeeper", {r1608.lines[0].id: Decimal(1)})

    # Ҳисобварақ-фактура № 17 от 11.11.2026 (Didox/Soliq e-invoice, accepted 01.12.2026)
    inv =Document(org_id=org.id, doc_type="invoice", number="17", doc_date=date(2026, 11, 11), status="accepted",
                   counterparty_id=sodiq.id, contract="9042160.1.1 от 21.10.2026",
                   external_id="6b0930758e50ace8cc34c149", created_by=users["chief_accountant"].id,
                   via_person="ARALOV NAJMIDDIN BAXRIDDINOVICH (ишончнома № 1322 от 03.11.2026)",
                   extra={"lot_id": "XT-262210079042160", "risk": "Паст",
                          "sent": {"no": "2029849880", "at": "2026-11-27T12:25:51", "by": "IKROMOV ISKANDAR ISLOMOVICH"},
                          "accepted": {"no": "2033517504", "at": "2026-12-01T08:49:40",
                                       "by": "ASROROV SANJAR SATTOROVICH"},
                          "buyer_director": "ASROROV SANJAR SATTOROVICH",
                          "buyer_chief_accountant": "BATIROV OLTIBEK KAMILEVICH"})
    inv.lines.append(DocumentLine(line_no=1, nomenclature_id=noms["ЦБ-050001"].id, qty_requested=Decimal(1),
                                  price=Decimal("61488289.62"), vat_rate=Decimal(6),
                                  note="08402001001000000 — Буғ қозон (барча турлари)"))
    db.add(inv)

    # Требование-накладная № 838 от 02.12.2026 (from the supplied file): signed by the station head,
    # waiting for the material accountant, who must fill the accounting fields before signing.
    r838 = make("requisition", "838", date(2026, 12, 2), [
        ("ЦБ-00018112", 1, "241071.43", 0), ("ЦБ-048805", 15, "56999", 0), ("ЦБ-049621", 15, "490000", 0),
        ("ЦБ-048843", 1, "236517.86", 0), ("ЦБ-031129", 14, "204531.26", 0), ("ЦБ-049334", 5, "66026.78", 0),
    ], author=users["station_head"], warehouse_id=sklad.id, unit_id=nurbulok.id)
    sign(r838, "station_head")
    db.commit()
