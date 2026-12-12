"""A set under one QR (10 chairs): counted at a stock-take, broken pieces taken off the books on the spot."""
import io

from openpyxl import load_workbook

from tests.base import ApiTest


class GroupAssets(ApiTest):
    default_user = "material.buxgalter"

    def officer(self):
        for u in self.get("/users", user="admin"):
            if u["role"] == "inventory_officer" and u["is_active"]:
                return u["username"]
        return self.post("/users", {"full_name": "Inventar Xodim", "role": "inventory_officer"}, user="admin")["user"]["username"]

    def test_ten_chairs_one_label_two_written_off(self):
        me = self.officer()
        dep = "Guruh sinov bo'limi"
        s0 = self.post("/inventory/sessions", {"department": dep, "kind": "initial"}, user=me)
        a = self.post("/assets", {"category": "furniture", "name": "Stul", "quantity": 10, "one_label": True,
                                  "initial_value": "1000000", "session_id": s0["id"]}, user=me)
        self.assertNotIn("batch", a)                                  # one asset, one QR
        self.assertEqual(a["qty"], 10)
        self.post(f"/inventory/sessions/{s0['id']}/close", user=me)

        s = self.post("/inventory/sessions", {"department": dep, "kind": "check"}, user=me)
        it = s["items"][0]
        self.assertEqual((it["expected_qty"], it["counted"]), (10, None))
        r = self.post(f"/inventory/sessions/{s['id']}/items/{it['id']}", {"counted": 8}, user=me)
        self.assertEqual((r["item"]["result"], r["item"]["counted"]), ("found", 8))
        # the 2 missing ones are broken: off the books now; value follows the count
        full = self.post(f"/assets/{a['inv_no']}/writeoff", {"qty": 2, "reason": "broken"}, user=me)
        self.assertEqual((full["qty"], full["status"], full["initial_value"]), (8, "working", "800000.00"))
        self.post(f"/assets/{a['inv_no']}/writeoff", {"qty": 9}, user=me, status=400)
        ev = next(e for e in full["events"] if e["kind"] == "written_off")
        self.assertEqual((ev["data"]["qty"], ev["data"]["left"], ev["data"]["session"]), (2, 8, s["number"]))
        done = self.post(f"/inventory/sessions/{s['id']}/close", user=me)
        self.assertEqual(done["items"][0]["written_off"], 2)

        raw = self.get(f"/inventory/sessions/{s['id']}/act.xlsx", user=me).content
        ws = load_workbook(io.BytesIO(raw)).active
        row = next(r for r in ws.iter_rows(values_only=True) if r[2] == a["inv_no"])
        self.assertEqual((row[6], row[8]), (8, 10))                   # fact 8, books 10
        self.assertIn("списано 2", row[10])

    def test_single_thing_written_off_whole(self):
        a = self.post("/assets", {"category": "printer", "name": "Printer eski"})
        full = self.post(f"/assets/{a['inv_no']}/writeoff", {"qty": 1, "reason": "worn"})
        self.assertEqual((full["status"], full["qty"]), ("written_off", 1))
        self.post(f"/assets/{a['inv_no']}/writeoff", {"qty": 1}, status=409)
