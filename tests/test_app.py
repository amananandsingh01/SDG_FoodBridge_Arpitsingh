import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402


def iso(delta_hours):
    return (datetime.now(timezone.utc) + timedelta(hours=delta_hours)).isoformat()


class FoodBridgeTests(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.app = create_app({"DATABASE": self.db_path, "TESTING": True, "SECRET_KEY": "test"})

    def tearDown(self):
        os.remove(self.db_path)

    # helpers
    def client(self):
        return self.app.test_client()

    def register(self, c, name, email, role, password="secret1"):
        return c.post("/api/register", json={"name": name, "email": email, "password": password, "role": role})

    def donor(self, email="d@x.com"):
        c = self.client()
        self.assertEqual(self.register(c, "Demo Canteen", email, "donor").status_code, 201)
        return c

    def receiver(self, name="Demo NGO", email="r@x.com"):
        c = self.client()
        self.assertEqual(self.register(c, name, email, "receiver").status_code, 201)
        return c

    def post_food(self, c, hours=3, **over):
        body = {"name": "Veg pulao", "servings": 25, "location": "Vashi", "pickup_by": iso(hours)}
        body.update(over)
        return c.post("/api/food", json=body)

    # ---- auth
    def test_register_login_logout(self):
        c = self.client()
        r = self.register(c, "Demo Canteen", "A@X.com", "donor")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(c.get("/api/me").json["user"]["email"], "a@x.com")
        c.post("/api/logout")
        self.assertIsNone(c.get("/api/me").json["user"])
        self.assertEqual(c.post("/api/login", json={"email": "a@x.com", "password": "bad"}).status_code, 401)
        ok = c.post("/api/login", json={"email": "A@x.com", "password": "secret1"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json["user"]["role"], "donor")

    def test_password_is_salted_hash(self):
        self.donor("a@x.com")
        self.donor("b@x.com")
        import sqlite3
        rows = sqlite3.connect(self.db_path).execute("SELECT password_hash FROM users").fetchall()
        self.assertEqual(len(rows), 2)
        for (h,) in rows:
            self.assertNotIn("secret1", h)
        self.assertNotEqual(rows[0][0], rows[1][0])  # same password, different salt

    def test_register_validation(self):
        c = self.client()
        self.assertEqual(self.register(c, "N", "a@x.com", "donor").status_code, 400)
        self.assertEqual(self.register(c, "Name", "not-an-email", "donor").status_code, 400)
        self.assertEqual(self.register(c, "Name", "a@x.com", "donor", password="123").status_code, 400)
        self.assertEqual(self.register(c, "Name", "a@x.com", "admin").status_code, 400)
        self.assertEqual(c.post("/api/register", data="x").status_code, 415)

    def test_duplicate_email(self):
        self.donor("a@x.com")
        r = self.register(self.client(), "Other", "A@x.com", "receiver")
        self.assertEqual(r.status_code, 409)

    # ---- listing
    def test_post_food_requires_donor(self):
        self.assertEqual(self.client().post("/api/food", json={}).status_code, 401)
        self.assertEqual(self.post_food(self.receiver()).status_code, 403)

    def test_post_food_validation(self):
        d = self.donor()
        self.assertEqual(self.post_food(d, hours=-1).status_code, 400)       # past
        self.assertEqual(self.post_food(d, hours=24 * 30).status_code, 400)  # too far
        self.assertEqual(self.post_food(d, name="").status_code, 400)
        self.assertEqual(self.post_food(d, location=" ").status_code, 400)
        self.assertEqual(self.post_food(d, servings=0).status_code, 400)
        self.assertEqual(self.post_food(d, servings="abc").status_code, 400)
        self.assertEqual(self.post_food(d, servings=2.5).status_code, 400)
        self.assertEqual(self.post_food(d, servings=None).status_code, 400)
        self.assertEqual(self.post_food(d, pickup_by="garbage").status_code, 400)
        self.assertEqual(self.post_food(d).status_code, 201)

    def test_list_search_and_order(self):
        d = self.donor()
        self.post_food(d, hours=5, name="Bread loaves", location="Kharghar", servings=12)
        self.post_food(d, hours=2, name="Chapati and dal", location="Nerul", servings=40)
        self.post_food(d, hours=3, name="Veg pulao", location="Vashi")
        c = self.client()  # anonymous browsing is allowed
        names = [f["name"] for f in c.get("/api/food").json["food"]]
        self.assertEqual(names, ["Chapati and dal", "Veg pulao", "Bread loaves"])  # soonest first
        self.assertEqual([f["name"] for f in c.get("/api/food?q=nerul").json["food"]], ["Chapati and dal"])
        self.assertEqual([f["name"] for f in c.get("/api/food?q=PULAO").json["food"]], ["Veg pulao"])
        self.assertEqual(c.get("/api/food?q=zzz").json["food"], [])
        self.assertEqual(len(c.get("/api/food?q=%25").json["food"]), 0)  # '%' is literal, not wildcard

    def test_expired_hidden(self):
        d = self.donor()
        self.post_food(d, hours=3)
        import sqlite3
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE food SET pickup_by='2000-01-01 00:00:00'")
        con.commit()
        self.assertEqual(self.client().get("/api/food").json["food"], [])
        self.assertEqual(d.get("/api/my/donations").json["donations"][0]["status"], "expired")
        r = self.receiver()
        self.assertEqual(r.post("/api/food/1/claim").status_code, 410)

    # ---- claim
    def test_claim_flow(self):
        d = self.donor()
        fid = self.post_food(d).json["food"]["id"]
        r = self.receiver()
        self.assertEqual(r.post(f"/api/food/{fid}/claim").status_code, 200)
        self.assertEqual(r.get("/api/food").json["food"], [])  # removed from available
        claims = r.get("/api/my/claims").json["claims"]
        self.assertEqual(claims[0]["name"], "Veg pulao")
        self.assertEqual(claims[0]["donor_email"], "d@x.com")
        don = d.get("/api/my/donations").json["donations"][0]
        self.assertEqual((don["status"], don["claimed_by"]), ("claimed", "Demo NGO"))
        self.assertEqual(r.get("/api/stats").json, {"listings": 1, "servings_claimed": 25, "members": 2})
        # second claim fails
        r2 = self.receiver("Other NGO", "r2@x.com")
        self.assertEqual(r2.post(f"/api/food/{fid}/claim").status_code, 409)

    def test_claim_permissions(self):
        d = self.donor()
        fid = self.post_food(d).json["food"]["id"]
        self.assertEqual(self.client().post(f"/api/food/{fid}/claim").status_code, 401)
        self.assertEqual(d.post(f"/api/food/{fid}/claim").status_code, 403)
        self.assertEqual(self.receiver().post("/api/food/999/claim").status_code, 404)

    def test_concurrent_claims_only_one_wins(self):
        d = self.donor()
        fid = self.post_food(d).json["food"]["id"]
        receivers = [self.receiver(f"NGO {i}", f"r{i}@x.com") for i in range(8)]
        results = []
        barrier = threading.Barrier(len(receivers))

        def go(c):
            barrier.wait()
            results.append(c.post(f"/api/food/{fid}/claim").status_code)

        threads = [threading.Thread(target=go, args=(c,)) for c in receivers]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count(200), 1)
        self.assertEqual(results.count(409), len(receivers) - 1)

    # ---- withdraw
    def test_withdraw(self):
        d = self.donor()
        fid = self.post_food(d).json["food"]["id"]
        other = self.donor("o@x.com")
        self.assertEqual(other.delete(f"/api/food/{fid}").status_code, 404)  # not yours
        self.assertEqual(d.delete(f"/api/food/{fid}").status_code, 200)
        self.assertEqual(self.client().get("/api/food").json["food"], [])
        r = self.receiver()
        self.assertEqual(r.post(f"/api/food/{fid}/claim").status_code, 409)
        fid2 = self.post_food(d).json["food"]["id"]
        r.post(f"/api/food/{fid2}/claim")
        self.assertEqual(d.delete(f"/api/food/{fid2}").status_code, 409)  # claimed

    # ---- misc
    def test_stats_empty_and_pages(self):
        c = self.client()
        self.assertEqual(c.get("/api/stats").json, {"listings": 0, "servings_claimed": 0, "members": 0})
        page = c.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"FoodBridge", page.data)
        self.assertEqual(c.get("/static/app.js").status_code, 200)
        self.assertEqual(c.get("/api/nope").status_code, 404)

    def test_xss_text_is_returned_verbatim_as_data(self):
        d = self.donor()
        self.post_food(d, name="<script>alert(1)</script>")
        data = self.client().get("/api/food").json["food"][0]
        self.assertEqual(data["name"], "<script>alert(1)</script>")  # rendered via textContent in UI


if __name__ == "__main__":
    unittest.main()
