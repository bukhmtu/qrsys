"""Printed forms: downloads keep the 1C layout and can be uploaded back through the 1C import."""
from io import BytesIO

from openpyxl import load_workbook

from tests.base import ApiTest, auth

from app.forms import words_uz


class Forms(ApiTest):
    default_user = "material.buxgalter"

    def doc_id(self, doc_type: str, number: str) -> int:
        return next(d["id"] for d in self.get(f"/documents?doc_type={doc_type}") if d["number"] == number)

    def download(self, did: int) -> bytes:
        r = self.c.get(f"/api/documents/{did}/export.xlsx", headers=auth("material.buxgalter"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.content

    def reimport(self, kind: str, data: bytes) -> dict:
        r = self.c.post(f"/api/import/{kind}", headers=auth("material.buxgalter"),
                        files={"file": (f"{kind}.xlsx", data)}, data={"commit": "false"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_receipt_order_layout_and_round_trip(self):
        data = self.download(self.doc_id("receipt", "1608"))
        ws = load_workbook(BytesIO(data)).active
        self.assertEqual(ws["B3"].value, "ПРИХОДНЫЙ ОРДЕР №")
        self.assertEqual(ws["K3"].value, "1608")
        self.assertEqual(len(ws.merged_cells.ranges), 77)            # same merges as the 1C template
        self.assertEqual(ws["B15"].value, "Кондиционер 12")
        res = self.reimport("receipt", data)
        self.assertEqual(res["summary"]["number"], "1608")
        self.assertEqual(res["summary"]["doc_date"], "2026-11-03")
        self.assertEqual(res["summary"]["corr_account"], "6010")
        (line,) = res["preview"]
        self.assertEqual((line["code"], line["qty_requested"], line["price"], line["vat_rate"]),
                         ("ЦБ-047531", "1", "4642857.14", "12"))
        self.assertIn("already_imported", [p["code"] for p in res["problems"]])   # same number and date

    def test_requisition_round_trip_before_release(self):
        did = self.doc_id("requisition", "838")
        data = self.download(did)
        ws = load_workbook(BytesIO(data)).active
        self.assertEqual(ws["K2"].value, "треб № 838")
        res = self.reimport("requisition", data)
        self.assertEqual(res["summary"]["number"], "838")
        self.assertTrue(res["summary"]["recipient"])
        doc = self.get(f"/documents/{did}")
        self.assertEqual([ln["code"] for ln in res["preview"]],
                         [ln["nomenclature"]["code"] for ln in doc["lines_detail"]])
        self.assertTrue(all(ln["qty_actual"] is None for ln in res["preview"]))  # not released yet

    def test_html_forms(self):
        r = self.c.get(f"/api/documents/{self.doc_id('receipt', '1608')}/form.html",
                       headers=auth("material.buxgalter"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn("ПРИХОДНЫЙ ОРДЕР", r.text)
        self.assertIn("4 642 857,14", r.text)
        r = self.c.get(f"/api/documents/{self.doc_id('invoice', '17')}/form.html", headers=auth("bosh.buxgalter"))
        self.assertIn("ҲИСОБВАРАҚ-ФАКТУРА", r.text)
        self.assertIn("Олтмиш беш миллион бир юз етмиш етти минг беш юз саксон етти сўм 0 тийин", r.text)
        r = self.c.get(f"/api/documents/{self.doc_id('receipt', '1608')}/form.html", headers=auth("admin"))
        self.assertEqual(r.status_code, 403)

    def test_words(self):
        self.assertEqual(words_uz(65177587), "Олтмиш беш миллион бир юз етмиш етти минг беш юз саксон етти")
        self.assertEqual(words_uz(1000), "Бир минг")
        self.assertEqual(words_uz(12), "Ўн икки")
