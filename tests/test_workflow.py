"""Signing chains and who sees what.

Requisition: station head -> material accountant -> chief accountant -> approving manager -> warehouse ->
station head. Receipt: material accountant -> chief accountant -> approving manager -> warehouse. The approving
manager sees a document after the chief accountant, the warehouse after the manager. The administrator takes no
part in the accounting work."""
from tests.base import ApiTest, auth


class Chains(ApiTest):
    default_user = "material.buxgalter"

    @classmethod
    def setUpClass(cls):
        t = cls()
        units = t.get("/units")
        cls.sklad = next(u for u in units if u["kind"] == "warehouse" and "МТС" in u["name"])
        cls.me = t.get("/auth/me", user="nurbulok")["user"]
        cls.other_station = next(u for u in units if u["kind"] == "station" and u["id"] != cls.me["unit"]["id"])
        cls.department = next(u for u in units if u["kind"] == "department")
        stock = t.get(f"/stock?warehouse_id={cls.sklad['id']}")["rows"]
        cls.item = max(stock, key=lambda r: float(r["qty"]))

    def line(self, qty="1"):
        return [{"nomenclature_id": self.item["nomenclature"]["id"], "qty_requested": qty, "price": self.item["avg_price"]}]

    def test_roles_and_chains(self):
        meta = self.get("/meta")
        self.assertEqual(set(meta["roles"]), {"chief_accountant", "accountant", "storekeeper", "station_head",
                                              "director", "inventory_officer", "admin"})
        roles = lambda t: [s["role"] for s in meta["chains"][t]]  # noqa: E731
        self.assertEqual(roles("requisition"), ["station_head", "accountant", "chief_accountant", "director",
                                                "storekeeper", "station_head"])
        self.assertEqual(roles("receipt"), ["accountant", "chief_accountant", "director", "storekeeper"])

    def test_full_requisition(self):
        # only the material accountant writes a requisition; the station head signs that the goods arrived
        self.post("/documents", {"doc_type": "requisition", "lines": self.line()}, user="nurbulok", status=403)
        doc = self.post("/documents", {"doc_type": "requisition", "unit_id": self.me["unit"]["id"],
                                       "lines": self.line()})
        did = doc["id"]
        self.assertEqual([s["role"] for s in doc["steps"]],
                         ["accountant", "chief_accountant", "director", "storekeeper", "station_head"])
        self.get(f"/documents/{did}", user="rahbar", status=404)            # still with the accountants
        self.get(f"/documents/{did}", user="omborxona", status=404)
        self.sign(did, "bosh.buxgalter", status=403)                         # the material accountant is first
        r = self.sign(did, "material.buxgalter", status=400)
        self.assertEqual(r["error"], "missing_fields")
        self.patch(f"/documents/{did}", {"warehouse_id": self.sklad["id"], "operation_type": "Хозяйственные нужды",
                                         "cost_code": "1", "analytic_account": "1", "via_person": "X"})
        self.assertEqual(self.sign(did, "material.buxgalter")["status"], "pending")
        self.get(f"/documents/{did}", user="rahbar", status=404)
        self.assertEqual(self.sign(did, "bosh.buxgalter")["status"], "pending")
        self.assertIn(did, [x["id"] for x in self.get("/documents?mine=true", user="rahbar")])
        self.assertNotIn(did, [x["id"] for x in self.get("/documents", user="omborxona")])
        self.assertEqual(self.sign(did, "rahbar")["status"], "approved")
        self.assertIn(did, [x["id"] for x in self.get("/documents?mine=true", user="omborxona")])
        before = self.stock_qty(self.sklad["id"], self.item["nomenclature"]["id"])
        line = self.get(f"/documents/{did}", user="omborxona")["lines_detail"][0]["id"]
        self.assertEqual(self.sign(did, "omborxona", actual={str(line): "1"})["status"], "released")
        self.assertEqual(self.stock_qty(self.sklad["id"], self.item["nomenclature"]["id"]), before - 1)
        self.assertEqual(self.sign(did, "nurbulok")["status"], "completed")       # same person, same role
        mine = self.get(f"/units/{self.me['unit']['id']}", user="nurbulok")
        self.assertTrue(any(r["nomenclature"]["id"] == self.item["nomenclature"]["id"] for r in mine["balance"]))
        self.get(f"/units/{self.other_station['id']}", user="nurbulok", status=404)
        # another station's head neither sees nor writes for it
        nu = self.post("/users", {"full_name": "Boshqa bekat boshlig'i", "role": "station_head",
                                  "unit_id": self.other_station["id"]}, user="admin")
        other = nu["user"]["username"]
        self.get(f"/documents/{did}", user=other, status=404)
        self.post("/documents", {"doc_type": "requisition", "unit_id": self.me["unit"]["id"], "lines": []},
                  user=other, status=403)

    def test_accountant_requisition_for_unit_without_profile(self):
        d = self.post("/documents", {"doc_type": "requisition", "unit_id": self.department["id"],
                                     "warehouse_id": self.sklad["id"], "operation_type": "Хозяйственные нужды",
                                     "cost_code": "1", "analytic_account": "1", "via_person": "Y",
                                     "lines": self.line()})
        self.assertEqual([s["role"] for s in d["steps"]], ["accountant", "chief_accountant", "director", "storekeeper"])

    def test_receipt_manual(self):
        cp = self.get("/counterparties")[0]
        d = self.post("/documents", {"doc_type": "receipt", "warehouse_id": self.sklad["id"], "counterparty_id": cp["id"],
                                     "operation_type": "Поступление от поставщика", "corr_account": "6010",
                                     "lines": self.line("3")})
        did = d["id"]
        before = self.stock_qty(self.sklad["id"], self.item["nomenclature"]["id"])
        for user in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            self.sign(did, user)
        self.assertEqual(self.stock_qty(self.sklad["id"], self.item["nomenclature"]["id"]), before)  # not yet in
        line = self.get(f"/documents/{did}", user="omborxona")["lines_detail"][0]["id"]
        self.assertEqual(self.sign(did, "omborxona", actual={str(line): "3"})["status"], "completed")
        self.assertEqual(self.stock_qty(self.sklad["id"], self.item["nomenclature"]["id"]), before + 3)
        for user in ("omborxona", "bosh.buxgalter", "nurbulok"):
            self.post("/documents", {"doc_type": "receipt", "lines": []}, user=user, status=403)

    def test_rejection_goes_back_to_author(self):
        d = self.post("/documents", {"doc_type": "receipt", "warehouse_id": self.sklad["id"],
                                     "counterparty_id": self.get("/counterparties")[0]["id"],
                                     "operation_type": "Поступление от поставщика", "corr_account": "6010",
                                     "lines": self.line()})
        self.sign(d["id"], "material.buxgalter")
        r = self.post(f"/documents/{d['id']}/reject", {"reason": "Narx noto'g'ri"}, user="bosh.buxgalter")
        self.assertEqual(r["status"], "rejected")
        r = self.post(f"/documents/{d['id']}/reopen")
        self.assertEqual((r["status"], r["steps"][0]["role"]), ("draft", "accountant"))

    def test_stock_visibility(self):
        for user in ("bosh.buxgalter", "material.buxgalter", "omborxona", "rahbar"):
            self.get("/stock", user=user)
        self.get("/stock", user="nurbulok", status=403)
        self.get("/stock", user="admin", status=403)


class AdminRole(ApiTest):
    def test_admin_stays_out_of_accounting(self):
        for path in ("/documents", "/stock", "/dashboard", "/assets", "/reports/turnover", "/fixed/moves"):
            self.get(path, status=403)
        self.post("/documents", {"doc_type": "receipt", "lines": []}, status=403)
        self.get("/audit")
        self.get("/users")

    def test_admin_adds_units_and_sees_system_status(self):
        u = self.post("/units", {"code": "ST-999", "name": "Ст Yangi bekat", "kind": "station"})
        self.assertEqual((u["kind"], u["short_name"]), ("station", "Ст Yangi bekat"))
        self.post("/units", {"code": "ST-999", "name": "Boshqa", "kind": "station"}, status=409)
        self.post("/units", {"code": "X-1", "name": "Noma'lum", "kind": "planet"}, status=400)
        self.post("/units", {"code": "X-2", "name": "Nomi", "kind": "station"}, user="bosh.buxgalter", status=403)
        s = self.get("/system/status")
        self.assertTrue(s["ok"])
        self.assertGreaterEqual(s["users"]["active"], 6)
        self.assertIn("backups", s)
        self.get("/system/status", user="bosh.buxgalter", status=403)
        r = self.c.get(f"/api/units/{u['id']}", headers=auth("admin"))
        self.assertEqual(r.json()["balance"], [])


class EmptyDrafts(ApiTest):
    default_user = "material.buxgalter"

    def test_no_empty_documents_and_live_counter(self):
        wh = self.get("/units?kind=warehouse")[0]["id"]
        r = self.post("/documents", {"doc_type": "receipt", "warehouse_id": wh, "lines": []}, status=400)
        self.assertEqual(r["detail"], "lines_required")
        before = self.get("/changes")["v"]
        nom = self.get("/nomenclature")[0]["id"]
        d = self.post("/documents", {"doc_type": "receipt", "warehouse_id": wh,
                                     "lines": [{"nomenclature_id": nom, "qty_requested": "2", "price": "10"}]})
        after = self.get("/changes")["v"]
        self.assertNotEqual(before, after)                          # open pages see the new document
        r = self.patch(f"/documents/{d['id']}", {"lines": []}, status=400)
        self.assertEqual(r["detail"], "lines_required")
        self.assertEqual(self.c.get("/api/changes").status_code, 401)
        # signing in (good or wrong password) only writes login bookkeeping: open pages must not redraw for it
        quiet = self.get("/changes")["v"]
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "bosh.buxgalter", "password": "bosh.buxgalter1"}).status_code, 200)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "bosh.buxgalter", "password": "wrong"}).status_code, 401)
        self.assertEqual(self.get("/changes")["v"], quiet)
        chain = self.get("/meta")["chains"]["receipt"][0]
        self.assertIn("corr_account", chain["requires"])


class FastClient(ApiTest):
    def test_versioned_assets_cached_for_a_year(self):
        from app.main import BUILD
        page = self.c.get("/")
        self.assertEqual(page.headers["cache-control"], "no-cache")
        self.assertIn(f'/assets/v/{BUILD}/js/app.js', page.text)
        self.assertIn('rel="modulepreload"', page.text)
        r = self.c.get(f"/assets/v/{BUILD}/js/app.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("immutable", r.headers["cache-control"])
        self.assertIn("javascript", r.headers["content-type"])
        self.assertEqual(self.c.get(f"/assets/v/{BUILD}/../backend/app/config.py").status_code, 404)
