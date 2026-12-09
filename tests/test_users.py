"""Accounts: pattern passwords (login + "1"), password viewing (admin only), policy, lockout, bulk accounts per
station, single users, Excel import of users."""
import io

from openpyxl import Workbook

from tests.base import ApiTest, _tokens, auth, client


def login(username, password):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def err(body):
    """Error code of a response: {"error": ...} from workflow errors, {"detail": ...} from HTTPException."""
    return body.get("error") or body.get("detail")


def bearer(token):
    return {"Authorization": "Bearer " + token}


class Users(ApiTest):
    @classmethod
    def setUpClass(cls):
        t = cls()
        have = {u["unit"]["id"] for u in t.get("/users") if u["role"] == "station_head" and u["unit"]}
        free = [u["id"] for u in t.get("/units?kind=station") if u["id"] not in have][:3]
        cls.bulk = t.post("/users/bulk", {"kinds": ["station"], "roles": ["station_head"], "unit_ids": free,
                                          "dry_run": False})["rows"]

    def station_user(self, i=0):
        x = self.bulk[i]
        r = login(x["username"], x["username"] + "1")
        self.assertEqual(r.status_code, 200, r.text)
        return x, bearer(r.json()["token"])

    # ---------------------------------------------------------------- pattern passwords
    def test_demo_accounts_use_pattern(self):
        for u in ("admin", "bosh.buxgalter", "material.buxgalter", "omborxona", "nurbulok", "rahbar"):
            r = login(u, u + "1")
            self.assertEqual(r.status_code, 200, u)
            self.assertFalse(r.json()["user"]["must_change_password"])

    def test_bulk_one_account_per_station(self):
        self.assertEqual(len(self.bulk), 3)
        for x in self.bulk:
            self.assertEqual(x["role"], "station_head")
            self.assertEqual(x["password"], x["username"] + "1")
            self.assertRegex(x["username"], r"^[a-z0-9.\-]+$")
        again = self.post("/users/bulk", {"kinds": ["station"], "roles": ["station_head"],
                                          "unit_ids": [x["unit"]["id"] for x in self.bulk]})
        self.assertEqual(again["rows"], [])
        self.post("/users/bulk", {"kinds": ["station"], "roles": ["requester"]}, status=400)
        _, h = self.station_user()
        self.assertEqual(self.c.get("/api/documents", headers=h).status_code, 200)

    def test_password_viewing_is_admin_only_and_audited(self):
        x, h = self.station_user()
        self.assertEqual(self.get(f"/users/{x['id']}/password")["password"], x["username"] + "1")
        everyone = self.get("/users-passwords")
        self.assertGreaterEqual(len(everyone), 9)
        self.assertEqual(self.c.get(f"/api/users/{x['id']}/password", headers=h).status_code, 403)
        self.assertEqual(self.c.get("/api/users-passwords", headers=h).status_code, 403)
        self.get("/users-passwords", user="bosh.buxgalter", status=403)
        actions = [a["action"] for a in self.get("/audit")]
        self.assertIn("view_password", actions)
        self.assertIn("view_passwords", actions)

    def test_change_password_policy_and_admin_sees_new(self):
        x, h = self.station_user(1)
        old = x["username"] + "1"
        for bad, code in (("short1", "password_too_short"), ("abcdefghij", "password_needs_letters_digits"),
                          (x["username"] + "2026", "password_too_common")):
            r = self.c.post("/api/auth/change-password", headers=h, json={"old_password": old, "new_password": bad})
            self.assertEqual((r.status_code, err(r.json())), (400, code), bad)
        r = self.c.post("/api/auth/change-password", headers=h, json={"old_password": "nope", "new_password": "Yangi2026parol"})
        self.assertEqual(err(r.json()), "wrong_password")
        r = self.c.post("/api/auth/change-password", headers=h, json={"old_password": old, "new_password": "Yangi2026parol"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/auth/me", headers=h).status_code, 401)      # old session ended
        self.assertEqual(self.get(f"/users/{x['id']}/password")["password"], "Yangi2026parol")
        rp = self.post(f"/users/{x['id']}/reset-password")                             # back to the pattern
        self.assertEqual(rp["password"], old)
        self.assertEqual(login(x["username"], old).status_code, 200)

    def test_lockout_and_unlock(self):
        x, _ = self.station_user(2)
        for _ in range(5):
            login(x["username"], "wrong-pass1")
        r = login(x["username"], x["username"] + "1")
        self.assertEqual((r.status_code, err(r.json())), (423, "account_locked"))
        self.assertFalse(self.post(f"/users/{x['id']}/unlock")["locked"])
        self.assertEqual(login(x["username"], x["username"] + "1").status_code, 200)

    def test_single_user_validation_and_deactivation(self):
        self.assertEqual(err(self.post("/users", {"full_name": "Test Odam", "role": "station_head"}, status=400)),
                         "unit_required")
        self.assertEqual(err(self.post("/users", {"full_name": "Test Odam", "role": "director", "pinfl": "123"},
                                       status=400)), "bad_pinfl")
        cu = self.post("/users", {"full_name": "Каримов Анвар Бахтиёрович", "role": "director", "pinfl": "31234567890123"})
        self.assertEqual(cu["password"], cu["user"]["username"] + "1")
        self.assertRegex(cu["user"]["username"], r"^[a-z0-9.\-]+$")
        self.post("/users", {"full_name": "Boshqa", "role": "director", "pinfl": "31234567890123"}, status=409)
        me = self.get("/auth/me")["user"]["id"]
        self.assertEqual(err(self.patch(f"/users/{me}", {"is_active": False}, status=400)), "cannot_lock_yourself_out")
        h = bearer(login(cu["user"]["username"], cu["password"]).json()["token"])
        self.patch(f"/users/{cu['user']['id']}", {"is_active": False})
        self.assertEqual(self.c.get("/api/auth/me", headers=h).status_code, 401)
        self.get("/users", user="bosh.buxgalter", status=403)

    def test_import_users_from_excel(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["F.I.Sh.", "Lavozim", "Bo'linma (nomi yoki 1C kodi)", "Rol", "JShShIR", "Telefon", "Login (ixtiyoriy)"])
        ws.append(["Sobirov Jasur", "Buxgalter", "", "Material buxgalter", "41234567890123", "", "j.sobirov"])
        ws.append(["Xato Odam", "", "Yo'q bekat", "Stansiya boshlig'i", "", "", ""])
        buf = io.BytesIO()
        wb.save(buf)
        r = self.c.post("/api/import/users", headers=auth("admin"), files={"file": ("u.xlsx", buf.getvalue())},
                        data={"commit": "false"}).json()
        self.assertTrue(r["problems"])
        ws.delete_rows(3)
        buf = io.BytesIO()
        wb.save(buf)
        r = self.c.post("/api/import/users", headers=auth("admin"), files={"file": ("u.xlsx", buf.getvalue())},
                        data={"commit": "true"}).json()
        self.assertEqual(r["created"], 1)
        self.assertEqual(login("j.sobirov", "j.sobirov1").status_code, 200)
        self.assertEqual(self.c.get("/api/users/template.xlsx", headers=auth("admin")).status_code, 200)

    def test_z_apply_pattern_keeps_admin_signed_in(self):
        r = self.post("/users-passwords/apply-pattern")
        self.assertTrue(r)
        self.assertEqual(self.c.get("/api/auth/me", headers=auth("admin")).status_code, 200)
        self.assertIn("apply_password_pattern", [a["action"] for a in self.get("/audit")])
        for k in [k for k in _tokens if not k.startswith("admin:")]:      # other sessions were ended
            del _tokens[k]
