# FoodBridge

A surplus food redistribution web application for **SDG 12: Responsible Consumption and Production**.
Donors post surplus food; NGOs and volunteers find it and claim it before the pickup deadline.

## Features
- Separate donor and receiver accounts (passwords stored as salted hashes)
- Post food with servings, location and pickup deadline (past or incomplete entries are rejected)
- Search by food name or area; results ordered by nearest deadline; expired food is hidden automatically
- One-click claim. A single conditional `UPDATE` guarantees two people can never claim the same item
- Dashboards: donors see their donations and who claimed them; receivers see what they claimed, with donor contact
- Donors can withdraw an unclaimed listing
- Impact counter: total listings, servings claimed, members

## Tech stack
HTML, CSS, JavaScript (Fetch API) · Python, Flask (REST API, session login) · SQLite (`users`, `food`)

## Run it
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python seed.py                   # optional: demo accounts and sample food
python app.py                    # http://127.0.0.1:5000
```
Demo logins (after `seed.py`), password `demo1234`: `donor@example.com`, `receiver@example.com`.

Set `FOODBRIDGE_SECRET` to a long random string in production. Without it, a key is generated once
and stored in `instance/secret.key`. For deployment use a WSGI server, e.g. `gunicorn app:app`, and HTTPS.

## Tests
```bash
python -m unittest discover -s tests -v
```

## API
| Method | Path | Who | Purpose |
|---|---|---|---|
| POST | `/api/register` | anyone | Create account (`name`, `email`, `password`, `role`) |
| POST | `/api/login` | anyone | Log in (`email`, `password`) |
| POST | `/api/logout` | anyone | Log out |
| GET | `/api/me` | anyone | Current user or `null` |
| GET | `/api/stats` | anyone | Impact counters |
| GET | `/api/food?q=` | anyone | Available, unexpired food, soonest deadline first |
| POST | `/api/food` | donor | Post food (`name`, `servings`, `location`, `pickup_by` ISO-8601) |
| DELETE | `/api/food/<id>` | donor | Withdraw own unclaimed listing |
| POST | `/api/food/<id>/claim` | receiver | Claim a listing |
| GET | `/api/my/donations` | donor | Own listings with claim status |
| GET | `/api/my/claims` | receiver | Own claims |

## Project layout
```
app.py            Flask app, database schema, REST API
seed.py           Demo data
templates/        index.html (single page)
static/           style.css, app.js
tests/            unit tests
```

## Notes
- Pickup times are stored in UTC and shown in each user's local time.
- Deadlines can be at most 7 days ahead.
- Future scope: mobile apps with push alerts, map view, NGO verification, OTP at pickup.
