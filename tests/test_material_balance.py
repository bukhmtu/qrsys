"""Lots (FIFO), the material balance of stations and departments, the write-off act and the material report.

A receipt makes a lot (supplier, date, INN, price); a requisition takes the oldest lots first and the station
receives exactly those lots; a write-off act (station head -> material accountant -> chief accountant -> manager)
takes them off the station's balance. The material report shows every unit in the layout of the 1C report.
"""
from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from tests.base import ROOT, ApiTest, auth

REPORT_FILE = ROOT / "backend" / "app" / "forms" / "material_report.xls"     # the 1C "Материальный отчет"


class MaterialBalance(ApiTest):
    default_user = "material.buxgalter"

    @classmethod
    def setUpClass(cls):
        t = cls()
        units = t.get("/units")
        cls.sklad = next(u for u in units if u["kind"] == "warehouse" and "МТС" in u["name"])
        cls.station = t.get("/auth/me", user="nurbulok")["user"]["unit"]
        cls.nom = t.post("/nomenclature", {"code": "TEST-FIFO-1", "name": "Sinov materiali FIFO", "unit_name": "шт",
                                           "account": "1010"})
        cls.cp = t.post("/counterparties", {"name": "\"Sinov Yetkazuvchi\" MChJ", "inn": "301234567"})
        # two lots: 10 pcs at 100, then 10 pcs at 130
        for qty, price in (("10", "100"), ("10", "130")):
            t.receive(qty, price)

    def receive(self, qty, price):
        d = self.post("/documents", {"doc_type": "receipt", "warehouse_id": self.sklad["id"],
                                     "counterparty_id": self.cp["id"], "operation_type": "Поступление",
                                     "corr_account": "6010",
                                     "lines": [{"nomenclature_id": self.nom["id"], "qty_requested": qty,
                                                "price": price}]})
        for u in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            self.sign(d["id"], u)
        line = self.get(f"/documents/{d['id']}", user="omborxona")["lines_detail"][0]["id"]
        self.sign(d["id"], "omborxona", actual={str(line): qty})

    def requisition(self, qty):
        d = self.post("/documents", {"doc_type": "requisition", "unit_id": self.station["id"], "lines": [
            {"nomenclature_id": self.nom["id"], "qty_requested": qty, "price": "0"}]}, user="material.buxgalter")
        self.patch(f"/documents/{d['id']}", {"warehouse_id": self.sklad["id"], "operation_type": "Списание",
                                             "cost_code": "1", "analytic_account": "1", "via_person": "X"})
        for u in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            self.sign(d["id"], u)
        line = self.get(f"/documents/{d['id']}", user="omborxona")["lines_detail"][0]["id"]
        self.sign(d["id"], "omborxona", actual={str(line): qty})
        self.sign(d["id"], "nurbulok")
        return d["id"]

    def station_lots(self):
        bal = self.get(f"/units/{self.station['id']}", user="nurbulok")["balance"]
        return [(r["qty"], r["amount"], r["batch"]["price"] if r["batch"] else None)
                for r in bal if r["nomenclature"]["id"] == self.nom["id"]]

    def test_1_fifo_issue_to_station(self):
        self.requisition("12")               # 10 from the first lot, 2 from the second
        self.assertEqual(sorted(self.station_lots(), key=lambda x: x[2]),
                         [("10", "1000.00", "100.00"), ("2", "260.00", "130.00")])
        rows = self.get(f"/stock?warehouse_id={self.sklad['id']}", user="bosh.buxgalter")["rows"]
        left = next(r for r in rows if r["nomenclature"]["id"] == self.nom["id"])
        self.assertEqual((Decimal(left["qty"]), Decimal(left["amount"])), (Decimal(8), Decimal("1040.00")))
        bal = self.get(f"/units/{self.station['id']}", user="nurbulok")["balance"]
        lot = next(r for r in bal if r["nomenclature"]["id"] == self.nom["id"])
        self.assertEqual((lot["batch"]["supplier"], lot["batch"]["inn"]), (self.cp["name"], "301234567"))
        self.get(f"/units/{self.station['id']}", user="admin")      # admin: reference data only
        self.assertEqual(self.get(f"/units/{self.station['id']}", user="admin")["balance"], [])

    def test_2_writeoff_act(self):
        meta = self.get("/meta")
        self.assertEqual([s["role"] for s in meta["chains"]["writeoff"]],
                         ["station_head", "accountant", "chief_accountant", "director"])
        too_much = self.post("/documents", {"doc_type": "writeoff", "notes": "Eskirgan", "lines": [
            {"nomenclature_id": self.nom["id"], "qty_requested": "50", "price": "0"}]}, user="nurbulok")
        self.assertEqual(too_much["unit"]["id"], self.station["id"])
        self.assertEqual(self.sign(too_much["id"], "nurbulok", status=400)["error"], "insufficient_stock")
        self.assertIn("stock_short_wo", [c["code"] for c in too_much["checks"]])

        # the kind of operation is the material accountant's alone: a station's value is dropped, a change refused
        self.assertEqual(meta["operation_types"]["writeoff"],
                         ["Списание", "Перевод на основной баланс", "Перевод в малоценные (МБП)"])
        d = self.post("/documents", {"doc_type": "writeoff", "notes": "Ishlatildi", "operation_type": "Списание",
                                     "lines": [{"nomenclature_id": self.nom["id"], "qty_requested": "11",
                                                "price": "0"}]}, user="nurbulok")
        did = d["id"]
        self.assertIsNone(d["operation_type"])
        self.assertNotIn("operation_type", d["permissions"]["edit_fields"])
        self.assertTrue(d["permissions"]["edit_lines"])                 # the draft's lines are still the author's
        self.patch(f"/documents/{did}", {"operation_type": "Списание"}, user="nurbulok", status=403)
        self.patch(f"/documents/{did}", {"notes": "Ishlatildi (ta'mir)"}, user="nurbulok")
        self.assertEqual(d["lines_detail"][0]["balance"], "12")
        self.sign(did, "nurbulok")
        self.get(f"/documents/{did}", user="omborxona", status=404)      # the warehouse has no part in it
        self.get(f"/documents/{did}", user="rahbar", status=404)          # not yet with the manager
        self.assertEqual(self.sign(did, "material.buxgalter", status=400)["error"], "missing_fields")
        self.patch(f"/documents/{did}", {"operation_type": "Перевод в малоценные (МБП)"})
        self.sign(did, "material.buxgalter")
        self.patch(f"/documents/{did}", {"operation_type": "Списание"}, user="bosh.buxgalter", status=403)
        self.sign(did, "bosh.buxgalter")
        before = self.station_lots()
        self.assertEqual(len(before), 2)
        done = self.sign(did, "rahbar")
        self.assertEqual(done["status"], "completed")
        self.assertEqual(self.station_lots(), [("1", "130.00", "130.00")])   # FIFO: the 100-lot went first
        line = self.get(f"/documents/{did}")["lines_detail"][0]
        self.assertEqual((line["qty_actual"], line["price"]), ("11.000", "102.73"))  # (1000 + 130) / 11
        # "to МБП": the materials join the station's list of low-value items
        low = self.get(f"/units/{self.station['id']}")["low_value"]
        self.assertEqual([(x["code"], x["qty"], x["amount"]) for x in low], [(self.nom["code"], "11", "1130.00")])
        # printed act
        r = self.c.get(f"/api/documents/{did}/form.html", headers=auth("nurbulok"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("АКТ СПИСАНИЯ МАТЕРИАЛОВ", r.text)
        self.assertIn("1 130,00", r.text)
        r = self.c.get(f"/api/documents/{did}/export.xlsx", headers=auth("material.buxgalter"))
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual(ws["A5"].value, f"АКТ СПИСАНИЯ МАТЕРИАЛОВ № {d['number']}")
        # station heads of other units and storekeepers cannot write acts for this station
        self.post("/documents", {"doc_type": "writeoff", "unit_id": self.sklad["id"], "lines": []},
                  status=400)
        self.post("/documents", {"doc_type": "writeoff", "unit_id": self.station["id"], "lines": []},
                  user="omborxona", status=403)

    def test_3_material_report(self):
        month = date.today().strftime("%Y-%m")
        rep = self.get(f"/units/{self.station['id']}/material-report?month={month}", user="nurbulok")
        rows = [r for r in rep["rows"] if r["code"] == "TEST-FIFO-1"]
        self.assertEqual(len(rows), 2)                                      # one line per lot
        first = next(r for r in rows if r["price"] == "100.00")
        self.assertEqual((first["in_qty"], first["out_qty"], first["closing_qty"]), ("10", "10", "0"))
        second = next(r for r in rows if r["price"] == "130.00")
        self.assertEqual((second["in_amount"], second["out_amount"], second["closing_amount"]),
                         ("260.00", "130.00", "130.00"))
        self.assertEqual(second["batch"]["supplier"], self.cp["name"])
        r = self.c.get(f"/api/units/{self.station['id']}/material-report?month={month}&format=xlsx",
                       headers=auth("bosh.buxgalter"))
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual(ws["A6"].value, "МАТЕРИАЛЬНЫЙ ОТЧЕТ")
        self.assertTrue(ws["A8"].value.startswith("По складу"))
        r = self.c.get(f"/api/units/{self.station['id']}/material-report?month={month}&format=html",
                       headers=auth("rahbar"))
        self.assertIn("Остаток на", r.text)
        self.get(f"/units/{self.station['id']}/material-report?month={month}", user="admin", status=403)
        self.get(f"/units/{self.sklad['id']}/material-report?month={month}", user="nurbulok", status=404)
        self.get(f"/units/{self.station['id']}/material-report?month=2026-13", status=400)

    def test_4_import_1c_material_report(self):
        data = REPORT_FILE.read_bytes()

        def upload(commit):
            r = self.c.post("/api/import/material_report", headers=auth("material.buxgalter"),
                            files={"file": ("иво11,26.xls", data)}, data={"commit": "true" if commit else "false"})
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()
        res = upload(False)
        self.assertEqual(res["summary"]["unit"], "РЖУИВО")
        self.assertEqual((res["summary"]["lines"], res["summary"]["total"]), (28, "36630218.66"))
        self.assertEqual(res["summary"]["on_date"], "2026-11-30")
        first = res["preview"][0]
        self.assertEqual((first["code"], first["qty"], first["supplier"], first["received_date"], first["inn"]),
                         ("00000006667", "2", "\"Gold Apolon\" Mchj", "2026-05-01", "306248041"))
        self.assertFalse([p for p in res["problems"] if p["level"] == "error"])
        done = upload(True)
        self.assertTrue(done["document_id"])
        unit = next(u for u in self.get("/units") if u["name"] == "РЖУИВО")
        u = self.get(f"/units/{unit['id']}")
        self.assertEqual(u["balance_total"], "36630218.66")
        self.assertEqual(len(u["balance"]), 28)
        self.assertIn("already_imported", [p["code"] for p in upload(False)["problems"]])
        # December: the imported closing balance is the opening balance, line for line as in 1C
        rep = self.get(f"/units/{unit['id']}/material-report?month=2026-12")
        self.assertEqual((rep["totals"]["opening_amount"], rep["totals"]["closing_amount"]),
                         ("36630218.66", "36630218.66"))
        self.assertEqual(rep["totals"]["opening_qty"], "2532")
        r = self.c.get(f"/api/units/{unit['id']}/material-report?month=2026-12&format=xlsx",
                       headers=auth("material.buxgalter"))
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual(ws["A7"].value, "За Декабрь 2026 г.")
        self.assertEqual(ws["G10"].value, "Остаток на 01.12.2026")
        self.assertEqual(ws["M10"].value, "Остаток на 01.01.2027")
        self.assertEqual(ws["C12"].value, "БЛОК ПИТАНИЯ")
        self.assertEqual(ws["O12"].value, "\"Gold Apolon\" Mchj")
        # a report downloaded from QRSYS goes back in through the same import
        r = self.c.post("/api/import/material_report", headers=auth("material.buxgalter"),
                        files={"file": ("mo.xlsx", r.content)}, data={"commit": "false"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["summary"]["total"], "36630218.66")
        r = self.c.post("/api/import/material_report", headers=auth("omborxona"),
                        files={"file": ("x.xls", data)}, data={"commit": "false"})
        self.assertEqual(r.status_code, 403)
