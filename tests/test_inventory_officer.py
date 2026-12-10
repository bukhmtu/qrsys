"""The inventory officer: registers a department's equipment on the first visit, scans it against the list later."""
from tests.base import ApiTest


class InventoryOfficer(ApiTest):
    default_user = "material.buxgalter"

    def officer(self):
        for u in self.get("/users", user="admin"):
            if u["role"] == "inventory_officer" and u["is_active"]:
                return u["username"]
        return self.post("/users", {"full_name": "Inventar Xodim", "role": "inventory_officer"}, user="admin")["user"]["username"]

    def test_first_visit_then_check(self):
        me = self.officer()
        unit = next(u for u in self.get("/units") if u["kind"] != "warehouse")
        dep = unit["short_name"]
        meta = self.get("/assets/meta", user=me)
        if dep in meta["departments"]:
            self.skipTest("unit already has equipment")
        self.post("/inventory/sessions", {"department": dep, "kind": "check"}, user=me, status=400)
        s = self.post("/inventory/sessions", {"department": dep, "kind": "initial"}, user=me)
        self.assertEqual((s["kind"], s["counts"]["total"]), ("initial", 0))
        a = self.post("/assets", {"category": "printer", "name": "Printer HP", "session_id": s["id"], "quantity": 2}, user=me)
        nos = [x["inv_no"] for x in a["batch"]]
        self.assertEqual(self.get(f"/assets/{nos[0]}", user=me)["unit_id"], unit["id"])    # tied to the unit by name
        self.post(f"/inventory/sessions/{s['id']}/close", user=me)
        # a year later: scan one, the other is missing
        chk = self.post("/inventory/sessions", {"department": dep, "kind": "check"}, user=me)
        self.assertEqual(chk["counts"]["total"], 2)
        self.post(f"/inventory/sessions/{chk['id']}/scan", {"code": nos[0]}, user=me)
        done = self.post(f"/inventory/sessions/{chk['id']}/close", user=me)
        self.assertEqual({i["asset"]["inv_no"]: i["result"] for i in done["items"]}, {nos[0]: "found", nos[1]: "missing"})
        self.assertEqual(self.get("/assets/meta", user=me)["last_counts"][dep], chk["on_date"])

    def test_sees_only_equipment(self):
        me = self.officer()
        self.get("/documents", user=me, status=403)
        self.get("/stock", user=me, status=403)
        self.get("/assets", user=me)
        self.get("/fixed/moves", user=me)
        self.post("/fixed/moves", {"codes": ["X"], "to_department": "Y"}, user=me, status=403)
        self.post("/inventory/sessions", {"kind": "initial"}, user=me, status=400)       # first visit needs a place

    def test_ready_account(self):
        from app.db import SessionLocal
        from app.seed import ensure_role_accounts
        with SessionLocal() as db:
            ensure_role_accounts(db)          # a later start makes nothing twice
        officers = [u for u in self.get("/users", user="admin") if u["role"] == "inventory_officer"]
        self.assertIn("inventarizator", [u["username"] for u in officers])
        self.assertEqual(self.get("/auth/me", user="inventarizator")["user"]["role"] if "user" in
                         self.get("/auth/me", user="inventarizator") else self.get("/auth/me", user="inventarizator")["role"],
                         "inventory_officer")

    def test_recheck_continues_open_one_and_keeps_dates(self):
        me = self.officer()
        dep = next(d for d, n in self.get("/assets/meta", user=me)["dep_counts"].items() if n)
        a = self.post("/inventory/sessions", {"department": dep, "kind": "check", "reuse_open": True}, user=me)
        b = self.post("/inventory/sessions", {"department": dep, "kind": "check", "reuse_open": True}, user=me)
        self.assertEqual((b["id"], b.get("reused")), (a["id"], True))          # no second open check of one place
        inv = a["items"][0]["asset"]["inv_no"]
        r = self.post(f"/inventory/sessions/{a['id']}/scan", {"code": inv}, user=me)
        self.assertEqual(r["item"]["result"], "found")
        self.assertEqual(r["asset"]["inventories"][0]["number"], a["number"])
        self.post(f"/inventory/sessions/{a['id']}/close", user=me)
        c = self.post("/inventory/sessions", {"department": dep, "kind": "check", "reuse_open": True}, user=me)
        self.assertNotEqual(c["id"], a["id"])                                  # closed: a new one starts

    def test_places_grouped_by_kind(self):
        me = self.officer()
        meta = self.get("/assets/meta", user=me)
        kinds = {p["name"]: p["kind"] for p in meta["places"]}
        for u in self.get("/units"):
            if u["is_active"]:
                self.assertEqual(kinds.get(u["short_name"]), u["kind"] if u["kind"] in ("station", "facility", "warehouse") else "department")
        for d, n in meta["dep_counts"].items():                      # every department with equipment is a place
            self.assertEqual(next(p["n"] for p in meta["places"] if p["name"] == d), n)
