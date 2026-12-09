"""Warehouse-to-warehouse transfer and the stock reports built on the ledger.

Transfer chain: material accountant -> chief accountant -> approving manager -> sending warehouse -> receiving
warehouse."""
from datetime import date

from tests.base import ApiTest, auth


class TransferAndReports(ApiTest):
    default_user = "bosh.buxgalter"

    @classmethod
    def setUpClass(cls):
        t = cls()
        whs = t.warehouses()
        cls.src = whs["Склад МТС"]
        cls.dst = next(w for name, w in whs.items() if name != "Склад МТС")
        rows = t.get(f"/stock?warehouse_id={cls.src['id']}")["rows"]
        cls.item = max(rows, key=lambda r: float(r["qty"]))
        cls.nom_id = cls.item["nomenclature"]["id"]
        cls.dst_keeper = t.storekeeper_for(cls.dst["id"])

    def new_transfer(self, qty="5", dst=None):
        d = self.post("/documents", {"doc_type": "transfer", "warehouse_id": self.src["id"],
                                     "unit_id": (dst or self.dst)["id"],
                                     "lines": [{"nomenclature_id": self.nom_id, "qty_requested": qty,
                                                "price": self.item["avg_price"]}]}, user="material.buxgalter")
        return d["id"]

    def approve(self, did):
        for user in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            self.sign(did, user)

    def test_full_transfer_moves_stock_at_cost(self):
        src0, dst0 = self.stock_qty(self.src["id"], self.nom_id), self.stock_qty(self.dst["id"], self.nom_id)
        did = self.new_transfer("5")
        doc = self.get(f"/documents/{did}")
        self.assertEqual([s["role"] for s in doc["steps"]],
                         ["accountant", "chief_accountant", "director", "storekeeper", "storekeeper"])
        self.get(f"/documents/{did}", user="omborxona", status=404)          # not approved yet: invisible
        self.approve(did)
        line = self.get(f"/documents/{did}", user="omborxona")["lines_detail"][0]["id"]
        self.sign(did, self.dst_keeper, status=403, actual={str(line): "5"})  # the receiver cannot issue
        d = self.sign(did, "omborxona", actual={str(line): "5"})
        self.assertEqual(d["status"], "released")
        self.assertEqual(self.stock_qty(self.src["id"], self.nom_id), src0 - 5)
        self.assertEqual(self.stock_qty(self.dst["id"], self.nom_id), dst0)          # in transit until accepted
        r = self.sign(did, "omborxona", status=403)                                    # sender cannot accept
        self.assertEqual(r["error"], "not_your_warehouse")
        d = self.sign(did, self.dst_keeper)
        self.assertEqual(d["status"], "completed")
        self.assertEqual(self.stock_qty(self.dst["id"], self.nom_id), dst0 + 5)
        moves = self.get(f"/stock/moves?nomenclature_id={self.nom_id}")
        mine = [m for m in moves if m["doc_id"] == did]
        self.assertEqual(len(mine), 2)
        self.assertEqual(sum(float(m["amount"]) for m in mine), 0.0)                   # cost preserved
        r = self.c.get(f"/api/documents/{did}/export.xlsx", headers=auth("omborxona"))
        self.assertEqual(r.status_code, 200)

    def test_transfer_validation(self):
        d = self.post("/documents", {"doc_type": "transfer", "warehouse_id": self.src["id"], "unit_id": self.src["id"],
                                     "lines": [{"nomenclature_id": self.nom_id, "qty_requested": "1", "price": "1"}]},
                      user="material.buxgalter")
        r = self.sign(d["id"], "material.buxgalter", status=400)        # caught before it is sent on
        self.assertEqual(r["error"], "transfer_same_warehouse")
        too_much = self.new_transfer("100000")
        self.approve(too_much)
        line = self.get(f"/documents/{too_much}", user="omborxona")["lines_detail"][0]["id"]
        r = self.sign(too_much, "omborxona", status=400, actual={str(line): "100000"})
        self.assertIn(r["error"], ("insufficient_stock", "actual_qty_range"))
        for user in ("omborxona", "nurbulok", "bosh.buxgalter"):        # only the material accountant makes them
            self.post("/documents", {"doc_type": "transfer", "warehouse_id": self.src["id"], "lines": []},
                      user=user, status=403)

    def test_turnover_balances(self):
        today = date.today().isoformat()
        data = self.get(f"/reports/turnover?date_from=2000-01-01&date_to={today}&warehouse_id={self.src['id']}")
        stock = {r["nomenclature"]["id"]: r for r in self.get(f"/stock?warehouse_id={self.src['id']}")["rows"]}
        for row in data["rows"]:
            n = row["nomenclature"]["id"]
            self.assertAlmostEqual(float(row["close_q"]), float(stock[n]["qty"]) if n in stock else 0.0, places=3)
            self.assertAlmostEqual(float(row["open_q"]) + float(row["in_q"]) - float(row["out_q"]), float(row["close_q"]))
        t = data["totals"]
        self.assertAlmostEqual(float(t["open_a"]) + float(t["in_a"]) - float(t["out_a"]), float(t["close_a"]), places=2)
        org = self.get(f"/reports/turnover?date_from=2000-01-01&date_to={today}")
        self.assertTrue(org["rows"])
        self.get("/reports/turnover", user="nurbulok", status=403)
        self.get("/reports/turnover", user="admin", status=403)
        self.get("/reports/turnover?date_from=2026-02-01&date_to=2026-01-01", status=400)

    def test_mol_and_consumption(self):
        today = date.today().isoformat()
        m = self.get(f"/reports/mol?warehouse_id={self.src['id']}&date_from=2000-01-01&date_to={today}")
        self.assertAlmostEqual(float(m["opening"]) + float(m["total_in"]) - float(m["total_out"]), float(m["closing"]), places=2)
        self.assertTrue(m["incoming"])
        cons = self.get(f"/reports/consumption?date_from=2000-01-01&date_to={today}")
        self.assertIn("units", cons)
        for path in (f"/reports/turnover.xlsx?warehouse_id={self.src['id']}", f"/reports/mol.xlsx?warehouse_id={self.src['id']}",
                     "/reports/consumption.xlsx?date_from=2000-01-01"):
            r = self.c.get("/api" + path, headers=auth("bosh.buxgalter"))
            self.assertEqual(r.status_code, 200, path)
            self.assertTrue(r.content.startswith(b"PK"))
