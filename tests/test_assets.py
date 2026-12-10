"""Fixed assets: depreciation, department -> unit links (station scope), move acts (OS-2)."""
from datetime import date
from types import SimpleNamespace

from tests.base import ApiTest, auth


class FixedAssets(ApiTest):
    default_user = "material.buxgalter"
    def new_asset(self, **kw):
        body = {"category": "computer", "name": "Test PC", "department": "Sinov bo'limi"} | kw
        return self.post("/assets", body, user="material.buxgalter")

    # ---------------------------------------------------------------- depreciation
    def test_straight_line_depreciation(self):
        y = date.today().year - 2
        a = self.new_asset(name="Amortizatsiya PC", year_in=y, initial_value="6000000", department="Amort bo'limi")
        self.assertEqual(a["life_years"], 5)
        rep = self.get(f"/fixed/depreciation?on_date={y + 1}-12-31&department=Amort bo'limi")
        row = next(r for r in rep["rows"] if r["inv_no"] == a["inv_no"])
        self.assertEqual(row["months"], 24)
        self.assertEqual(row["monthly"], "100000.00")
        self.assertEqual(row["accumulated"], "2400000.00")
        self.assertEqual(row["this_year"], "1200000.00")
        self.assertEqual(row["net"], "3600000.00")
        # mid-month: the running month is not charged yet
        row = next(r for r in self.get(f"/fixed/depreciation?on_date={y}-03-15")["rows"] if r["inv_no"] == a["inv_no"])
        self.assertEqual(row["months"], 2)
        # fully depreciated, never below zero
        row = next(r for r in self.get(f"/fixed/depreciation?on_date={y + 9}-06-30")["rows"] if r["inv_no"] == a["inv_no"])
        self.assertEqual((row["net"], row["fully"], row["this_year"]), ("0.00", True, "0.00"))
        # own useful life wins over the category default
        a = self.patch(f"/assets/{a['inv_no']}", {"useful_life": 10}, user="material.buxgalter")
        self.assertEqual(a["life_years"], 10)
        self.assertEqual(a["depreciation"]["monthly"], "50000.00")
        # assets without a value are counted, not listed
        self.new_asset(name="No value PC", department="Amort bo'limi")
        rep = self.get("/fixed/depreciation?department=Amort bo'limi")
        self.assertEqual(rep["no_value"], 1)
        r = self.c.get("/api/fixed/depreciation.xlsx", headers=auth("bosh.buxgalter"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))
        self.get("/fixed/depreciation", user="nurbulok", status=403)

    # ---------------------------------------------------------------- department -> unit
    def test_department_link_scopes_station_head(self):
        me = self.get("/auth/me", user="nurbulok")
        unit_id = me["user"]["unit"]["id"] if "user" in me else me["unit"]["id"]
        a = self.new_asset(name="Bekat PC", department="Nurbulok bekati")
        other = self.new_asset(name="Ofis PC", department="Boshqa bo'lim")
        self.assertEqual(self.get("/assets", user="nurbulok"), [])
        self.get(f"/assets/{a['inv_no']}", user="nurbulok", status=404)
        self.post("/fixed/departments", {"links": [{"department": "Nurbulok bekati", "unit_id": unit_id}]},
                  user="omborxona", status=403)
        self.post("/fixed/departments", {"links": [{"department": "Nurbulok bekati", "unit_id": unit_id}]},
                  user="bosh.buxgalter")
        mine = [x["inv_no"] for x in self.get("/assets", user="nurbulok")]
        self.assertEqual(mine, [a["inv_no"]])
        self.assertEqual(self.get(f"/assets/{a['inv_no']}", user="nurbulok")["unit"]["id"], unit_id)
        self.get(f"/assets/{other['inv_no']}", user="nurbulok", status=404)
        # a new asset of a linked department is linked too; moving it out unlinks it
        b = self.new_asset(name="Bekat printer", category="printer", department="Nurbulok bekati")
        self.assertEqual(b["unit_id"], unit_id)
        b = self.patch(f"/assets/{b['inv_no']}", {"department": "Boshqa bo'lim"}, user="material.buxgalter")
        self.assertIsNone(b["unit_id"])
        deps = {r["department"]: r for r in self.get("/fixed/departments")["rows"]}
        self.assertEqual(deps["Nurbulok bekati"]["unit"]["id"], unit_id)
        self.assertIsNone(deps["Boshqa bo'lim"]["unit"])

    def test_department_suggestion(self):
        from app.fixed_assets import _suggest
        units = [SimpleNamespace(id=1, name="РЖУ Кадр"), SimpleNamespace(id=2, name="РЖУ Фин. Отдел"),
                 SimpleNamespace(id=3, name="Хисоб ва статистика")]
        self.assertEqual(_suggest("Kadrlar bo'limi", units).id, 1)
        self.assertEqual(_suggest("Hisob va statistika bo'limi", units).id, 3)
        self.assertIsNone(_suggest("Yoshlar", units))

    # ---------------------------------------------------------------- move act
    def test_move_act(self):
        a = self.new_asset(name="Move PC 1", location="3-xona", responsible="Aliyev A.", year_in=2024,
                           initial_value="1200000")
        b = self.new_asset(name="Move PC 2", location="3-xona", serial="SN-MOVE-2")
        m = self.post("/fixed/moves", {"codes": [a["inv_no"], b["inv_no"].lower()], "to_department": "Yangi bo'lim",
                                       "to_location": "12-xona", "to_responsible": "Karimov K.",
                                       "reason": "Buyruq № 7"}, user="omborxona")
        self.assertEqual(m["count"], 2)
        self.assertTrue(m["number"].endswith(f"/{date.today().year}"))
        self.assertEqual(m["items"][0]["from_location"], "3-xona")
        self.assertEqual(m["items"][0]["from_responsible"], "Aliyev A.")
        self.assertIsNotNone(m["items"][0]["net_value"])
        a2 = self.get(f"/assets/{a['inv_no']}")
        self.assertEqual((a2["department"], a2["location"], a2["responsible"]), ("Yangi bo'lim", "12-xona", "Karimov K."))
        self.assertEqual(a2["events"][0]["kind"], "moved")
        self.assertEqual(a2["events"][0]["data"]["act"], m["number"])
        r = self.c.get(f"/api/fixed/moves/{m['id']}/act.xlsx", headers=auth("bosh.buxgalter"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))
        self.assertIn(m["id"], [x["id"] for x in self.get("/fixed/moves")])
        self.post("/fixed/moves", {"codes": [a["inv_no"]]}, user="omborxona", status=400)
        self.post("/fixed/moves", {"codes": ["BX-0150-999999"], "to_location": "1"}, user="omborxona", status=404)
        self.post("/fixed/moves", {"codes": [a["inv_no"]], "to_location": "1"}, user="nurbulok", status=403)


class Photos(ApiTest):
    default_user = "material.buxgalter"

    def test_photo_is_kept_in_the_database(self):
        from app.db import SessionLocal
        from app.models import AssetPhoto
        a = self.post("/assets", {"category": "printer", "name": "Rasmli printer", "department": "Sinov bo'limi"})
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
        r = self.c.post(f"/api/assets/{a['inv_no']}/photo", headers=auth("material.buxgalter"),
                        files={"file": ("p.png", png, "image/png")})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["has_photo"])
        r = self.c.get(f"/api/assets/{a['inv_no']}/photo", headers=auth("material.buxgalter"))
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "image/png", png))
        with SessionLocal() as db:
            self.assertEqual(db.get(AssetPhoto, a["id"]).data, png)       # not a file on disk


class IdenticalPieces(ApiTest):
    """100 identical things that arrived together: each its own inventory number, so each its own QR."""
    default_user = "material.buxgalter"

    def test_each_piece_gets_its_own_number(self):
        a = self.post("/assets", {"category": "monitor", "name": "Monitor Dell P2422H", "department": "Sinov bo'limi",
                                  "quantity": 100})
        nos = [x["inv_no"] for x in a["batch"]]
        self.assertEqual((len(nos), len(set(nos)), a["inv_no"]), (100, 100, nos[0]))
        seqs = [int(n.rsplit("-", 1)[1]) for n in nos]
        self.assertEqual(seqs, list(range(seqs[0], seqs[0] + 100)))          # consecutive
        qr = {self.c.get(f"/api/qr/{n}.svg").content for n in nos[:3]}
        self.assertEqual(len(qr), 3)                                          # three different QR pictures
        self.assertEqual(self.get(f"/assets/{nos[-1]}")["name"], "Monitor Dell P2422H")

    def test_serial_only_for_one(self):
        r = self.c.post("/api/assets", headers=auth(self.default_user),
                        json={"category": "monitor", "name": "X", "serial": "SN1", "quantity": 2})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "serial_with_quantity"))
        self.assertNotIn("batch", self.post("/assets", {"category": "monitor", "name": "Y", "serial": "SN-ONE"}))
