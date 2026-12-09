"""Several railway nodes on one server: the platform administrator sets a node up, and the nodes never see each
other's data."""
from tests.base import ApiTest, auth, client, forget


class Organizations(ApiTest):
    default_user = "superadmin"

    @classmethod
    def setUpClass(cls):
        t = cls()
        res = t.post("/orgs", {"name": "Samarqand mintaqaviy temir yo'l uzeli", "short_name": "RJU Samarqand",
                               "code_1c": "SAMARQAND MTYU", "login_prefix": "smq", "asset_prefix": "SM"})
        cls.org = res["org"]
        cls.admin = res["admin"]

    def test_1_setup_and_logins(self):
        self.assertEqual((self.admin["username"], self.admin["password"]), ("smq.admin", "smq.admin1"))
        names = [o["short_name"] for o in self.get("/orgs")]
        self.assertIn("RJU Samarqand", names)
        self.assertNotIn("QRSYS", names)                                  # the platform itself is not a node
        r = self.post("/orgs", {"name": "Boshqa uzel", "short_name": "XY", "login_prefix": "smq"}, status=409)
        self.assertEqual(r["detail"], "duplicate_login_prefix")
        self.post("/orgs", {"name": "Boshqa uzel", "short_name": "XY", "login_prefix": "1bad"}, status=400)
        # the platform administrator does no accounting and manages no node's users
        self.get("/documents", status=403)
        self.get("/users", status=403)
        # a node's administrator cannot manage nodes or create a platform administrator
        self.get("/orgs", user="admin", status=403)
        r = self.post("/users", {"full_name": "Yashirin egasi", "role": "superadmin"}, user="admin", status=400)
        self.assertEqual(r["detail"], "bad_role")

    def test_2_nodes_do_not_see_each_other(self):
        me = self.get("/auth/me", user="smq.admin")
        self.assertEqual(me["org"]["short_name"], "RJU Samarqand")
        self.assertEqual(self.get("/units", user="smq.admin"), [])        # none of Buxoro's 138 units
        unit = self.post("/units", {"code": "S-001", "name": "Склад Самарканд", "kind": "warehouse"}, user="smq.admin")
        self.assertNotIn(unit["id"], [u["id"] for u in self.get("/units", user="admin")])
        acc = self.post("/users", {"full_name": "Karimov Anvar", "role": "accountant"}, user="smq.admin")
        login = acc["user"]["username"]
        self.assertTrue(login.startswith("smq."), login)                  # generated logins carry the prefix
        smq_users = {u["username"] for u in self.get("/users", user="smq.admin")}
        self.assertEqual(smq_users, {"smq.admin", login})
        self.assertNotIn(login, {u["username"] for u in self.get("/users", user="admin")})
        buxoro_doc = self.get("/documents", user="material.buxgalter")[0]["id"]
        self.assertEqual(self.get("/documents", user=login), [])
        self.get(f"/documents/{buxoro_doc}", user=login, status=404)
        self.assertEqual(self.get("/stock", user=login)["rows"], [])
        self.assertEqual(self.get("/assets/meta", user=login)["prefix"], "SM")
        self.assertEqual(self.get(f"/units/{unit['id']}", user="material.buxgalter", status=404)["detail"], "not_found")

    def test_3_disable_and_restore(self):
        self.get("/auth/me", user="smq.admin")
        self.patch(f"/orgs/{self.org['id']}", {"is_active": False})
        self.get("/auth/me", user="smq.admin", status=401)                # open sessions end
        forget("smq.admin")
        r = client.post("/api/auth/login", json={"username": "smq.admin", "password": "smq.admin1"})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "org_disabled"))
        self.patch(f"/orgs/{self.org['id']}", {"is_active": True})
        self.get("/auth/me", user="smq.admin")
        # a locked-out node administrator gets the initial password back
        admin_id = next(o for o in self.get("/orgs") if o["id"] == self.org["id"])["admins"][0]["id"]
        r = self.post(f"/orgs/{self.org['id']}/admins/{admin_id}/reset")
        self.assertEqual(r, {"username": "smq.admin", "password": "smq.admin1"})
        forget("smq.admin")
        self.assertEqual(client.post("/api/auth/login", json={"username": "smq.admin", "password": "smq.admin1"})
                         .status_code, 200)
        self.assertIn("Authorization", auth("smq.admin"))


class CopiedPasswords(ApiTest):
    default_user = "admin"

    def test_copies_from_another_server_are_restored(self):
        from app.db import SessionLocal
        from app.models import User
        from app.users import reseal_passwords
        from sqlalchemy import select
        uid = next(u["id"] for u in self.get("/users") if u["username"] == "rahbar")
        with SessionLocal() as db:
            db.scalar(select(User).where(User.id == uid)).password_enc = "sealed-with-another-key"
            db.commit()
        self.get(f"/users/{uid}/password", status=404)
        with SessionLocal() as db:
            self.assertGreaterEqual(reseal_passwords(db), 1)
        self.assertEqual(self.get(f"/users/{uid}/password")["password"], "rahbar1")
