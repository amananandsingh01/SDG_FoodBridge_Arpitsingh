"""FoodBridge: a surplus food redistribution web application (SDG 12).

Flask REST API + SQLite. Run with:  python app.py
"""
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
SQL_TS = "%Y-%m-%d %H:%M:%S"  # UTC timestamps stored as text, sortable
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_PICKUP_WINDOW = timedelta(days=7)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('donor', 'receiver')),
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS food (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id   INTEGER NOT NULL REFERENCES users(id),
    name       TEXT NOT NULL,
    servings   INTEGER NOT NULL CHECK (servings > 0),
    location   TEXT NOT NULL,
    pickup_by  TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'available'
               CHECK (status IN ('available', 'claimed', 'withdrawn')),
    claimed_by INTEGER REFERENCES users(id),
    claimed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_food_status_pickup ON food (status, pickup_by);
CREATE INDEX IF NOT EXISTS idx_food_donor ON food (donor_id);
CREATE INDEX IF NOT EXISTS idx_food_claimer ON food (claimed_by);
"""


# ---------------------------------------------------------------- helpers
def now_utc():
    return datetime.now(timezone.utc)


def fmt(dt):
    return dt.astimezone(timezone.utc).strftime(SQL_TS)


def to_iso(sql_ts):
    """'2026-12-14 08:59:00' -> '2026-12-14T08:59:00Z' for the browser."""
    return sql_ts.replace(" ", "T") + "Z" if sql_ts else None


def parse_pickup(value):
    """Parse an ISO-8601 string from the client. Naive values are read as UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Choose a pickup deadline.")
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("That pickup deadline is not a valid date and time.")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def clean_text(value, label, min_len, max_len):
    if not isinstance(value, str):
        raise ValueError(f"{label} is required.")
    value = " ".join(value.split())
    if len(value) < min_len:
        raise ValueError(f"{label} is required.")
    if len(value) > max_len:
        raise ValueError(f"{label} must be {max_len} characters or fewer.")
    return value


def error(message, status=400):
    return jsonify({"error": message}), status


def get_secret_key(instance_path):
    env_key = os.environ.get("FOODBRIDGE_SECRET")
    if env_key:
        return env_key
    key_file = Path(instance_path) / "secret.key"
    if key_file.exists():
        return key_file.read_text().strip()
    key = secrets.token_hex(32)
    key_file.write_text(key)
    try:
        key_file.chmod(0o600)
    except OSError:
        pass
    return key


# ---------------------------------------------------------------- app factory
def create_app(config=None):
    app = Flask(__name__, instance_path=str(BASE_DIR / "instance"))
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    app.config.update(
        DATABASE=str(Path(app.instance_path) / "foodbridge.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if config:
        app.config.update(config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = get_secret_key(app.instance_path)

    # ------------------------------------------------------------ database
    def get_db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"], timeout=15)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def init_db():
        db = sqlite3.connect(app.config["DATABASE"])
        db.executescript(SCHEMA)
        db.commit()
        db.close()

    app.init_db = init_db
    init_db()

    # ------------------------------------------------------------ auth utils
    def current_user():
        uid = session.get("uid")
        if uid is None:
            return None
        return get_db().execute(
            "SELECT id, name, email, role FROM users WHERE id = ?", (uid,)
        ).fetchone()

    def login_required(role=None):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = current_user()
                if user is None:
                    return error("Log in to continue.", 401)
                if role and user["role"] != role:
                    who = "donors" if role == "donor" else "receivers"
                    return error(f"Only {who} can do this.", 403)
                g.user = user
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def json_body():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    def user_dict(u):
        return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"]}

    # ------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        )
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(404)
    def not_found(_e):
        if request.path.startswith("/api/"):
            return error("Not found.", 404)
        return render_template("index.html"), 404

    @app.errorhandler(405)
    def not_allowed(_e):
        return error("Method not allowed.", 405)

    @app.errorhandler(413)
    def too_large(_e):
        return error("Request is too large.", 413)

    # ------------------------------------------------------------ auth API
    @app.post("/api/register")
    def register():
        data = json_body()
        if data is None:
            return error("Send the form as JSON.", 415)
        try:
            name = clean_text(data.get("name"), "Name or organisation", 2, 80)
        except ValueError as e:
            return error(str(e))
        email = str(data.get("email", "")).strip().lower()
        password = data.get("password")
        role = data.get("role")
        if not EMAIL_RE.match(email) or len(email) > 120:
            return error("Enter a valid email address.")
        if not isinstance(password, str) or len(password) < 6:
            return error("Password must be at least 6 characters.")
        if len(password) > 128:
            return error("Password must be 128 characters or fewer.")
        if role not in ("donor", "receiver"):
            return error("Choose whether you donate or receive food.")

        db = get_db()
        try:
            cur = db.execute(
                "INSERT INTO users (name, email, password_hash, role, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, email, generate_password_hash(password), role, fmt(now_utc())),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return error("An account with this email already exists. Log in instead.", 409)

        session.clear()
        session.permanent = True
        session["uid"] = cur.lastrowid
        user = current_user()
        return jsonify({"user": user_dict(user)}), 201

    @app.post("/api/login")
    def login():
        data = json_body()
        if data is None:
            return error("Send the form as JSON.", 415)
        email = str(data.get("email", "")).strip().lower()
        password = data.get("password")
        row = get_db().execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        if (
            row is None
            or not isinstance(password, str)
            or not check_password_hash(row["password_hash"], password)
        ):
            return error("Email or password is incorrect.", 401)
        session.clear()
        session.permanent = True
        session["uid"] = row["id"]
        return jsonify({"user": user_dict(row)})

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify({"ok": True})

    @app.get("/api/me")
    def me():
        user = current_user()
        return jsonify({"user": user_dict(user) if user else None})

    # ------------------------------------------------------------ stats
    @app.get("/api/stats")
    def stats():
        db = get_db()
        listings = db.execute(
            "SELECT COUNT(*) FROM food WHERE status != 'withdrawn'"
        ).fetchone()[0]
        servings = db.execute(
            "SELECT COALESCE(SUM(servings), 0) FROM food WHERE status = 'claimed'"
        ).fetchone()[0]
        members = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        return jsonify({"listings": listings, "servings_claimed": servings, "members": members})

    # ------------------------------------------------------------ food API
    def food_dict(r, *, donor=True):
        d = {
            "id": r["id"],
            "name": r["name"],
            "servings": r["servings"],
            "location": r["location"],
            "pickup_by": to_iso(r["pickup_by"]),
            "status": r["status"],
        }
        if donor:
            d["donor_name"] = r["donor_name"]
        return d

    @app.get("/api/food")
    def list_food():
        q = " ".join(request.args.get("q", "").split())[:80]
        sql = (
            "SELECT f.*, u.name AS donor_name FROM food f "
            "JOIN users u ON u.id = f.donor_id "
            "WHERE f.status = 'available' AND f.pickup_by > ? "
        )
        params = [fmt(now_utc())]
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += "AND (f.name LIKE ? ESCAPE '\\' OR f.location LIKE ? ESCAPE '\\') "
            params += [like, like]
        sql += "ORDER BY f.pickup_by ASC, f.id ASC LIMIT 200"
        rows = get_db().execute(sql, params).fetchall()
        return jsonify({"food": [food_dict(r) for r in rows]})

    @app.post("/api/food")
    @login_required("donor")
    def post_food():
        data = json_body()
        if data is None:
            return error("Send the form as JSON.", 415)
        try:
            name = clean_text(data.get("name"), "Food name", 2, 80)
            location = clean_text(data.get("location"), "Pickup location", 2, 120)
            raw = data.get("servings")
            if isinstance(raw, bool) or raw in (None, ""):
                raise ValueError("Enter the number of servings.")
            try:
                servings = int(raw)
                if isinstance(raw, float) and raw != servings:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError("Servings must be a whole number.")
            if not 1 <= servings <= 10000:
                raise ValueError("Servings must be between 1 and 10,000.")
            pickup = parse_pickup(data.get("pickup_by"))
        except ValueError as e:
            return error(str(e))

        now = now_utc()
        if pickup <= now:
            return error("Pickup deadline must be in the future.")
        if pickup > now + MAX_PICKUP_WINDOW:
            return error("Pickup deadline must be within the next 7 days.")

        db = get_db()
        cur = db.execute(
            "INSERT INTO food (donor_id, name, servings, location, pickup_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (g.user["id"], name, servings, location, fmt(pickup), fmt(now)),
        )
        db.commit()
        row = db.execute(
            "SELECT f.*, u.name AS donor_name FROM food f JOIN users u ON u.id = f.donor_id "
            "WHERE f.id = ?", (cur.lastrowid,)
        ).fetchone()
        return jsonify({"food": food_dict(row)}), 201

    @app.post("/api/food/<int:food_id>/claim")
    @login_required("receiver")
    def claim_food(food_id):
        db = get_db()
        now = fmt(now_utc())
        # Single conditional UPDATE: only one concurrent request can match the
        # WHERE clause, so two receivers can never claim the same listing.
        cur = db.execute(
            "UPDATE food SET status = 'claimed', claimed_by = ?, claimed_at = ? "
            "WHERE id = ? AND status = 'available' AND pickup_by > ?",
            (g.user["id"], now, food_id, now),
        )
        db.commit()
        if cur.rowcount == 1:
            return jsonify({"ok": True, "message": "Claimed. Please collect on time."})
        row = db.execute("SELECT status, pickup_by FROM food WHERE id = ?", (food_id,)).fetchone()
        if row is None:
            return error("This listing no longer exists.", 404)
        if row["status"] == "claimed":
            return error("Someone else has already claimed this food.", 409)
        if row["status"] == "withdrawn":
            return error("The donor has withdrawn this listing.", 409)
        return error("The pickup deadline for this food has passed.", 410)

    @app.delete("/api/food/<int:food_id>")
    @login_required("donor")
    def withdraw_food(food_id):
        db = get_db()
        cur = db.execute(
            "UPDATE food SET status = 'withdrawn' "
            "WHERE id = ? AND donor_id = ? AND status = 'available'",
            (food_id, g.user["id"]),
        )
        db.commit()
        if cur.rowcount == 1:
            return jsonify({"ok": True})
        row = db.execute("SELECT donor_id, status FROM food WHERE id = ?", (food_id,)).fetchone()
        if row is None or row["donor_id"] != g.user["id"]:
            return error("Listing not found.", 404)
        if row["status"] == "claimed":
            return error("This food is already claimed and cannot be withdrawn.", 409)
        return error("This listing is already withdrawn.", 409)

    # ------------------------------------------------------------ dashboards
    @app.get("/api/my/donations")
    @login_required("donor")
    def my_donations():
        rows = get_db().execute(
            "SELECT f.*, c.name AS claimer_name, c.email AS claimer_email "
            "FROM food f LEFT JOIN users c ON c.id = f.claimed_by "
            "WHERE f.donor_id = ? AND f.status != 'withdrawn' "
            "ORDER BY f.created_at DESC, f.id DESC LIMIT 200",
            (g.user["id"],),
        ).fetchall()
        now = fmt(now_utc())
        out = []
        for r in rows:
            d = food_dict(r, donor=False)
            if r["status"] == "available" and r["pickup_by"] <= now:
                d["status"] = "expired"
            if r["status"] == "claimed":
                d["claimed_by"] = r["claimer_name"]
                d["claimer_email"] = r["claimer_email"]
            out.append(d)
        return jsonify({"donations": out})

    @app.get("/api/my/claims")
    @login_required("receiver")
    def my_claims():
        rows = get_db().execute(
            "SELECT f.*, u.name AS donor_name, u.email AS donor_email "
            "FROM food f JOIN users u ON u.id = f.donor_id "
            "WHERE f.claimed_by = ? ORDER BY f.claimed_at DESC, f.id DESC LIMIT 200",
            (g.user["id"],),
        ).fetchall()
        out = []
        for r in rows:
            d = food_dict(r)
            d["donor_email"] = r["donor_email"]
            out.append(d)
        return jsonify({"claims": out})

    return app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    app.run(host=host, port=port, debug=os.environ.get("FLASK_DEBUG") == "1", threaded=True)
