"""QR labels for what a receipt brought: one asset per piece once the warehouse has accepted it, never twice."""
from tests.base import ApiTest


class ReceiptAssets(ApiTest):
    default_user = "material.buxgalter"

    def receipt(self, status="completed"):
        return next(d for d in self.get("/documents?doc_type=receipt") if d["status"] == status and d["lines"] > 1)

    def test_pieces_get_their_own_numbers_once(self):
        d = self.receipt()
        plan = self.get(f"/documents/{d['id']}/assets")
        units = {p["unit_name"]: p for p in plan["lines"]}
        self.assertEqual(units["компл"]["pieces"], 4)
        self.assertEqual((units["пачка"]["pieces"], units["пачка"]["reason"]), (0, "not_countable"))
        self.assertEqual((units["пар"]["pieces"], units["пар"]["reason"]), (0, "not_countable"))
        kompl = units["компл"]
        keeper = self.storekeeper_for(self.get(f"/documents/{d['id']}")["warehouse"]["id"])
        r = self.post(f"/documents/{d['id']}/assets", {"lines": [kompl["line_id"]]}, user=keeper)
        nos = [a["inv_no"] for a in r["created"]]
        self.assertEqual((len(nos), len(set(nos))), (4, 4))
        a = self.get(f"/assets/{nos[0]}")
        self.assertEqual((a["name"], a["category"], a["receipt_doc"].startswith("Kirim orderi №"), a["unit"]["kind"]),
                         (kompl["name"], "other", True, "warehouse"))
        again = self.post(f"/documents/{d['id']}/assets", {"lines": [kompl["line_id"]]})
        self.assertEqual(again["created"], [])                        # pressed twice: nothing new
        self.assertEqual(next(p for p in again["lines"] if p["line_id"] == kompl["line_id"])["existing"], 4)
        self.assertEqual(len(again["assets"]), 4)

    def test_only_accepted_receipts_and_asset_roles(self):
        d = self.receipt()
        self.get(f"/documents/{d['id']}/assets", user="nurbulok", status=403)        # a station head
        draft = next((x for x in self.get("/documents?doc_type=receipt") if x["status"] != "completed"), None)
        if draft:
            self.get(f"/documents/{draft['id']}/assets", status=409)
        req = self.get("/documents?doc_type=requisition")[0]
        self.get(f"/documents/{req['id']}/assets", status=400)
