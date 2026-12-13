"""Load demo data: python seed.py   (safe to run more than once)

Demo logins (password for both: demo1234)
  donor@example.com     Demo Canteen  (donor)
  receiver@example.com  Demo NGO      (receiver)
"""
import sqlite3
from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

from app import SQL_TS, app


def main():
    ts = lambda h: (datetime.now(timezone.utc) + timedelta(hours=h)).strftime(SQL_TS)
    db = sqlite3.connect(app.config["DATABASE"])
    pw = generate_password_hash("demo1234")
    for name, email, role in [
        ("Demo Canteen", "donor@example.com", "donor"),
        ("Demo NGO", "receiver@example.com", "receiver"),
    ]:
        db.execute(
            "INSERT OR IGNORE INTO users (name, email, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (name, email, pw, role, ts(0)),
        )
    donor_id = db.execute("SELECT id FROM users WHERE email='donor@example.com'").fetchone()[0]
    if db.execute("SELECT COUNT(*) FROM food WHERE donor_id=?", (donor_id,)).fetchone()[0] == 0:
        for food, servings, place, hours in [
            ("Veg pulao", 25, "Vashi", 4),
            ("Chapati and dal", 40, "Nerul", 3),
            ("Bread loaves", 12, "Kharghar", 6),
        ]:
            db.execute(
                "INSERT INTO food (donor_id, name, servings, location, pickup_by, created_at) VALUES (?,?,?,?,?,?)",
                (donor_id, food, servings, place, ts(hours), ts(0)),
            )
    db.commit()
    db.close()
    print("Demo data ready. Log in as donor@example.com or receiver@example.com (password: demo1234).")


if __name__ == "__main__":
    main()
