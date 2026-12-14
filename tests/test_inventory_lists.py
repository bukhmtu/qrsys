"""A department's three books from 1C: fixed assets (ИНВ-1) into the QR registry, low-value items (ИНВ-3, МБП) into
the unit's own list; both show on the unit page next to its materials."""
from io import BytesIO

from openpyxl import Workbook

from tests.base import ApiTest, auth


def sheet(rows: dict[int, dict[int, str]], n: int = 60) -> bytes:
    """A workbook laid out like the 1C print: {row: {column: text}} (0-based)."""
    wb = Workbook()
    ws = wb.active
    for r, cells in rows.items():
        for c, v in cells.items():
            ws.cell(r + 1, c + 1, v)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


class InventoryLists(ApiTest):
    default_user = "material.buxgalter"

    @classmethod
    def setUpClass(cls):
        t = cls()
        # the last department: the officer's tests start a first visit at the first unit and need it empty
        cls.dep = [u for u in t.get("/units") if u["kind"] == "department"][-1]
        cls.place = cls.dep["short_name"] or cls.dep["name"]

    def send(self, kind, data, commit, status=200, **form):
        r = self.c.post(f"/api/import/{kind}", headers=auth(self.default_user),
                        files={"file": (f"{kind}.xlsx", data)}, data={"commit": str(commit).lower(), **form})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def os_file(self):
        return sheet({
            6: {0: "РЖУ БУХАРА"}, 8: {0: self.place}, 9: {0: "(структурное подразделение)"},
            14: {5: "ИНВЕНТАРИЗАЦИОННАЯ ОПИСЬ", 10: "29", 12: "01.12.2026"}, 15: {5: "ОСНОВНЫХ СРЕДСТВ"},
            29: {1: "Лицо(а), ответственное(ые) за сохранность основных средств:", 28: "GULOMOV B.G."},
            32: {28: "GAFFAROV U.A."},
            39: {0: "Номер по порядку", 2: "Наименование, назначение и краткая характеристика объекта",
                 8: "Год выпуска", 9: "Номер", 12: "Фактическое наличие", 17: "По данным бухгалтерского учета"},
            40: {9: "инвен-тарный", 10: "заводской", 12: "количество, шт.", 13: "стоимость, сум, тийин.",
                 17: "количество, шт.", 19: "стоимость, сум, тийин."},
            41: {0: "1", 2: "2", 8: "6", 9: "7"},
            42: {0: "1", 2: "Компьютер (I5+ASUS+RAM 8Gb+Монитор 22)", 8: "2018", 9: "48232", 17: "1", 19: "7 690 800,00"},
            43: {0: "2", 2: "Сервер HP ProLiant DL380 Gen10", 8: "2024", 9: "48310", 17: "1", 19: "462 155 530,62"},
            44: {11: "Итого", 17: "2", 19: "469 846 330,62"},
        })

    def mbp_file(self):
        return sheet({
            5: {1: self.place}, 6: {6: "структурное подразделение", 33: "Вид деятельности"},
            14: {1: "ИНВЕНТАРИЗАЦИОННАЯ ОПИСЬ", 14: "18", 18: "04.12.2026"}, 16: {6: "товарно-материальных ценностей"},
            39: {1: "Номер по поряд-ку", 2: "Счет, субсчет", 5: "Товарно-материальные ценности", 9: "Единица измерения",
                 11: "Дата приобре- тения", 12: "Цена, сум, т.", 13: "Номер", 17: "Фактическое наличие",
                 22: "По данным бухгалтерского учета"},
            40: {5: "наименование, характеристика (вид, сорт, группа)", 8: "код (номенклатурный номер)",
                 9: "Код по ОКЕИ", 10: "Наиме- нование", 13: "инвен- тарный", 17: "количество", 20: "сумма, сум, т.",
                 22: "количество", 26: "сумма, сум, т."},
            41: {1: "1", 2: "2", 5: "3", 8: "4"},
            42: {1: "1", 2: "014.3", 5: "Стул силва", 8: "ЦБ-02202775", 9: "796", 10: "шт", 11: "30.04.2025",
                 12: "566964.28", 22: "7", 26: "3968749.96"},
            43: {1: "2", 2: "014.3", 5: "Жалюзи металлические", 8: "00000050594", 10: "кв.м", 11: "13.11.2024",
                 12: "2545890.41", 22: "5.84", 26: "14868000"},
            44: {16: "Итого", 22: "12.84", 26: "18836749.96"},
        })

    def test_1_fixed_assets(self):
        dry = self.send("inv_os", self.os_file(), False)
        self.assertEqual(dry["summary"]["unit"], self.dep["name"])
        self.assertEqual((dry["summary"]["lines"], dry["summary"]["total"]), (2, "469846330.62"))
        self.assertEqual(dry["summary"]["responsible"], "GULOMOV B.G., GAFFAROV U.A.")
        self.assertEqual([x["category"] for x in dry["preview"]], ["computer", "computer"])
        done = self.send("inv_os", self.os_file(), True)
        self.assertEqual((done["created"], done["unit_id"]), (2, self.dep["id"]))
        again = self.send("inv_os", self.os_file(), True)              # the same list twice adds nothing
        self.assertEqual(again["created"], 0)
        u = self.get(f"/units/{self.dep['id']}")
        mine = [a for a in u["fixed_assets"] if a["ext_inv_no"] in ("48232", "48310")]
        self.assertEqual(sorted((a["ext_inv_no"], a["year_in"], a["value"]) for a in mine),
                         [("48232", 2018, "7690800.00"), ("48310", 2024, "462155530.62")])
        card = self.get(f"/assets/{mine[0]['inv_no']}")
        self.assertEqual(card["unit"]["id"], self.dep["id"])

    def test_2_low_value_items(self):
        dry = self.send("inv_mbp", self.mbp_file(), False)
        self.assertEqual((dry["summary"]["lines"], dry["summary"]["total"]), (2, "18836749.96"))
        self.send("inv_mbp", self.mbp_file(), True)
        self.assertIn("mbp_replaced", [p["code"] for p in self.send("inv_mbp", self.mbp_file(), False)["problems"]])
        self.send("inv_mbp", self.mbp_file(), True)                    # replaces, does not double
        low = self.get(f"/units/{self.dep['id']}")["low_value"]
        self.assertEqual([(x["name"], x["qty"], x["amount"], x["account"]) for x in low],
                         [("Стул силва", "7", "3968749.96", "014.3"), ("Жалюзи металлические", "5.84", "14868000.00", "014.3")])
        self.assertEqual(low[0]["acquired"], "2025-04-30")

    def test_3_rules(self):
        r = self.c.post("/api/import/inv_mbp", headers=auth("nurbulok"), files={"file": ("x.xlsx", self.mbp_file())},
                        data={"commit": "false"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.send("inv_mbp", sheet({1: {0: "Что-то другое"}}), False, status=400)["error"],
                         "not_inventory_list")
        # a department named differently in 1C can be picked by hand
        other = next(u for u in self.get("/units") if u["kind"] == "station")
        dry = self.send("inv_mbp", self.mbp_file(), False, unit_id=str(other["id"]))
        self.assertEqual(dry["summary"]["unit"], other["name"])

    def test_4_acts_from_a_book(self):
        """An act made from the fixed-asset or МБП book lists only that book's things and takes them off it."""
        dep = self.dep["id"]
        u = self.get(f"/units/{dep}")
        pc = next(a for a in u["fixed_assets"] if a["ext_inv_no"] == "48232")
        chair = next(x for x in u["low_value"] if x["name"] == "Стул силва")
        # a fixed asset of another unit, or a material line, does not go into a fixed-asset act
        other = next(x for x in self.get("/units") if x["kind"] == "station")
        self.assertEqual(self.post("/documents", {"doc_type": "writeoff", "book": "fixed", "unit_id": other["id"],
                                                  "lines": [{"asset_id": pc["id"], "qty_requested": "1", "price": "0"}]},
                                   status=400)["error"], "bad_asset")

        act = self.post("/documents", {"doc_type": "writeoff", "book": "fixed", "unit_id": dep,
                                       "operation_type": "Перевод в малоценные (МБП)",
                                       "lines": [{"asset_id": pc["id"], "qty_requested": "1", "price": "0"}]})
        self.assertEqual((act["book"], act["lines_detail"][0]["asset_id"], act["lines_detail"][0]["balance"]),
                         ("fixed", pc["id"], "1"))
        self.assertEqual(act["lines_detail"][0]["nomenclature"]["code"], "ОС-48232")
        self.assertEqual(self.sign(act["id"], "material.buxgalter", status=400)["error"], "op_not_for_book")
        self.patch(f"/documents/{act['id']}", {"operation_type": "Списание"})
        for who in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            done = self.sign(act["id"], who)
        self.assertEqual(done["status"], "completed")
        u = self.get(f"/units/{dep}")
        self.assertNotIn(pc["id"], [a["id"] for a in u["fixed_assets"]])
        self.assertEqual(self.get(f"/assets/{pc['inv_no']}")["status"], "written_off")
        self.assertNotIn("ОС-48232", [n["code"] for n in self.get("/nomenclature?q=48232")])

        # two of seven chairs go to the main balance: the МБП row keeps five, a fixed asset of two appears
        act = self.post("/documents", {"doc_type": "writeoff", "book": "mbp", "unit_id": dep,
                                       "operation_type": "Перевод на основной баланс",
                                       "lines": [{"low_value_id": chair["id"], "qty_requested": "2", "price": "0"}]})
        for who in ("material.buxgalter", "bosh.buxgalter", "rahbar"):
            self.sign(act["id"], who)
        u = self.get(f"/units/{dep}")
        left = next(x for x in u["low_value"] if x["id"] == chair["id"])
        self.assertEqual((left["qty"], left["amount"]), ("5", "2834821.40"))
        new = next(a for a in u["fixed_assets"] if a["name"] == "Стул силва")
        self.assertEqual((new["qty"], new["value"]), (2, "1133928.56"))
        line = self.get(f"/documents/{act['id']}")["lines_detail"][0]
        self.assertEqual((line["qty_actual"], line["price"]), ("2.000", "566964.28"))
