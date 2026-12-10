"""Filling a document's materials from Excel: a plain table (the template) or a 1C print form; nothing is saved."""
import io

from openpyxl import Workbook, load_workbook

from tests.base import ApiTest, auth, client


def xlsx(rows) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class LinesFromExcel(ApiTest):
    default_user = "material.buxgalter"

    def setUp(self):
        super().setUp()
        self.noms = client.get("/api/nomenclature", headers=auth(self.default_user)).json()

    def send(self, data, doc_type="requisition", user=None):
        return client.post("/api/import/lines", headers=auth(user or self.default_user), data={"doc_type": doc_type},
                           files={"file": ("m.xlsx", data, "application/octet-stream")})

    def test_template_round_trip(self):
        r = client.get("/api/import/lines/template.xlsx", headers=auth(self.default_user))
        self.assertEqual(r.status_code, 200)
        head = [c.value for c in load_workbook(io.BytesIO(r.content)).active[1]]
        a, b = self.noms[0], self.noms[1]
        res = self.send(xlsx([head,
                              [a["code"], "", "", 5, 1200.5, 12],          # by number
                              ["", b["name"].upper(), "шт", "2,5", "", ""],  # by name, comma decimal, no price
                              ["XX-404", "Yo'q material", "шт", 1, 10, 0],    # matches nothing
                              ["", "Jami", "", 8.5, "", ""]])).json()
        self.assertEqual(res["source"], "table")
        self.assertEqual([(ln["nomenclature"]["id"], ln["qty"], ln["price"], ln["vat_rate"]) for ln in res["lines"]],
                         [(a["id"], "5", "1200.5", "12"), (b["id"], "2.5", None, None)])
        self.assertEqual([(m["row"], m["code"]) for m in res["missing"]], [(4, "XX-404")])

    def test_russian_headers_and_errors(self):
        a = self.noms[0]
        res = self.send(xlsx([["Наименование", "Номенклатурный номер", "Ед. изм.", "Количество", "Цена", "Сумма с НДС"],
                              [a["name"], a["code"], "шт", 3, 100, 336]]), "receipt").json()
        self.assertEqual([(ln["nomenclature"]["id"], ln["qty"], ln["price"], ln["vat_rate"]) for ln in res["lines"]],
                         [(a["id"], "3", "100", None)])          # "Сумма с НДС" is not a VAT rate
        self.assertEqual(self.send(xlsx([["hech narsa"], ["yo'q"]])).json()["error"], "no_rows")
        self.assertEqual(self.send(b"not a spreadsheet").status_code, 400)
        self.assertEqual(self.send(xlsx([["a"]]), "invoice").status_code, 400)

    def test_own_1c_print_forms(self):
        # the requisition and receipt printouts (made from the 1C templates) read back as the same lines
        for ty in ("requisition", "receipt"):
            d = next(x for x in self.get(f"/documents?doc_type={ty}") if x["lines"])
            want = [(ln["nomenclature"]["id"], float(ln["qty_requested"]), float(ln["price"]))
                    for ln in self.get(f"/documents/{d['id']}")["lines_detail"]]
            res = self.send(self.get(f"/documents/{d['id']}/export.xlsx").content, ty).json()
            self.assertEqual([(ln["nomenclature"]["id"], float(ln["qty"]), float(ln["price"])) for ln in res["lines"]],
                             want, ty)
