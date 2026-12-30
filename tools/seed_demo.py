"""Fill a SEPARATE demo database with 30 days of made-up data, so the management page can be
shown and checked before the real visitor dashboard exists.

    python tools/seed_demo.py                 # writes demo.db
    DATABASE=demo.db python app.py            # run the server on the demo data

Demo logins:  demo-director / demo1234 (management),  demo-staff / demo1234 (staff).
Your real zoo.db is never touched: this script refuses to overwrite a database that
is not marked as demo data.
"""
import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from werkzeug.security import generate_password_hash

from app import create_app
from db import get_db, init_db

FMT = "%Y-%m-%d %H:%M:%S"
# how popular each sample enclosure is (share of its capacity filled on an average day)
POPULARITY = {"penguin": 0.62, "reptile": 0.48, "frog": 0.41, "owl": 0.27}


def is_demo(path):
    try:
        con = sqlite3.connect(path)
        row = con.execute("SELECT value FROM app_meta WHERE key='demo'").fetchone()
        con.close()
        return bool(row and row[0] == "1")
    except sqlite3.Error:
        return False


def main(path):
    if os.path.exists(path):
        if not is_demo(path):
            sys.exit(f"{path} exists and is not demo data. Pick another file name; nothing was changed.")
        os.remove(path)
    rnd = random.Random(8)
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    app = create_app(path)
    with app.app_context():
        init_db()
        db = get_db()
        for name, role in (("demo-director", "management"), ("demo-staff", "staff")):
            db.execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                       (name, generate_password_hash("demo1234"), role))
        db.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('demo', '1')")

        # visitors: busier at weekends, groups of 1-8
        for d in range(29, -1, -1):
            day = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0)
            weekend = day.weekday() >= 5
            for _ in range(rnd.randint(95, 130) if weekend else rnd.randint(55, 92)):
                when = day + timedelta(minutes=rnd.randint(9 * 60, 16 * 60 + 30), seconds=rnd.randint(0, 59))
                if when > now:
                    continue
                size = max(1, min(8, int(rnd.gauss(3.7, 1.6))))
                parts = {"children": 0, "teens": 0, "adults": 0, "seniors": 0}
                for _p in range(size):
                    parts[rnd.choices(list(parts), weights=[38, 14, 42, 6])[0]] += 1
                db.execute("INSERT INTO visits (checked_in_at, children, teens, adults, seniors) VALUES (?,?,?,?,?)",
                           (when.strftime(FMT), *parts.values()))

        # environment readings: last 48 h, every 15 minutes, with slow drift
        encs = db.execute("SELECT * FROM enclosures").fetchall()
        for e in encs:
            mid_t = (e["temp_min"] + e["temp_max"]) / 2
            mid_h = (e["hum_min"] + e["hum_max"]) / 2
            for i in range(192, -1, -1):
                t = now - timedelta(minutes=15 * i)
                db.execute("INSERT INTO readings (enclosure_id, temp, humidity, recorded_at) VALUES (?,?,?,?)",
                           (e["enclosure_id"], round(mid_t + rnd.uniform(-1.4, 1.4), 1),
                            round(mid_h + rnd.uniform(-4, 4), 1), t.strftime(FMT)))

        # crowd counts: every 15 min while open, 30 days (the last row is fresh)
        for e in encs:
            base = POPULARITY.get(e["enclosure_id"], 0.35)
            for d in range(29, -1, -1):
                day = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0)
                boost = 1.25 if day.weekday() >= 5 else 1.0
                for slot in range(9 * 4, 17 * 4 + 1):
                    t = day + timedelta(minutes=15 * slot)
                    if t > now:
                        continue
                    peak = 1 + 0.35 * (1 - abs(slot - 13 * 4) / 16)
                    n = max(0, int(e["capacity"] * base * boost * peak * rnd.uniform(0.7, 1.15)))
                    db.execute("INSERT INTO crowd_counts (zone_id, count, recorded_at, source) VALUES (?,?,?,'camera')",
                               (e["enclosure_id"], n, t.strftime(FMT)))

        # one fresh count per enclosure so today's crowd level is not shown as 'no recent count'
        for e in encs:
            n = int(e["capacity"] * POPULARITY.get(e["enclosure_id"], 0.35))
            db.execute("INSERT INTO crowd_counts (zone_id, count, recorded_at, source) VALUES (?,?,?,'camera')",
                       (e["enclosure_id"], n, (now - timedelta(seconds=20)).strftime(FMT)))

        # past alerts (11 in the last week) and one open alert
        kinds = [("reptile", "temperature"), ("penguin", "temperature"), ("frog", "humidity"),
                 ("penguin", "overcrowding"), ("owl", "humidity"), ("reptile", "overcrowding")]
        for i in range(11):
            enc, kind = rnd.choice(kinds)
            t = now - timedelta(days=rnd.uniform(0.3, 6.8))
            db.execute("INSERT INTO alerts (enclosure_id, alert_type, value, triggered_at, resolved_at) VALUES (?,?,?,?,?)",
                       (enc, kind, 1, t.strftime(FMT), (t + timedelta(minutes=rnd.randint(8, 70))).strftime(FMT)))
        for i in range(8):
            enc, kind = rnd.choice(kinds)
            t = now - timedelta(days=rnd.uniform(8, 29))
            db.execute("INSERT INTO alerts (enclosure_id, alert_type, value, triggered_at, resolved_at) VALUES (?,?,?,?,?)",
                       (enc, kind, 1, t.strftime(FMT), (t + timedelta(minutes=rnd.randint(8, 70))).strftime(FMT)))
        db.execute("INSERT INTO alerts (enclosure_id, alert_type, value, triggered_at) VALUES ('frog','humidity',93,?)",
                   ((now - timedelta(minutes=22)).strftime(FMT),))

        # SOS events, all handled
        for d in (1.5, 4.2, 9, 15, 23):
            t = now - timedelta(days=d)
            ack = t + timedelta(seconds=rnd.randint(22, 55))
            db.execute("INSERT INTO sos_events (source, post_id, triggered_at, status, acknowledged_by, acknowledged_at, "
                       "resolved_at, resolution) VALUES ('post','sos_01',?,'resolved','demo-staff',?,?,?)",
                       (t.strftime(FMT), ack.strftime(FMT), (ack + timedelta(minutes=6)).strftime(FMT),
                        rnd.choice(["resolved", "false_alarm"])))

        # visitor reports
        cats = ["broken", "dirty", "animal", "lost", "other"]
        msgs = {"broken": "Railing near the viewing window is loose.", "dirty": "Bin by the picnic area is full.",
                "animal": "One of the birds looks quiet today.", "lost": "Found a child's red jacket.",
                "other": "Signboard is hard to read in the sun."}
        for i in range(17):
            t = now - timedelta(days=rnd.uniform(0.2, 29))
            cat = rnd.choice(cats)
            open_ = i < 3
            res = None if open_ else (t + timedelta(hours=rnd.uniform(1.2, 6))).strftime(FMT)
            db.execute("INSERT INTO visitor_reports (created_at, category, enclosure_id, message, status, resolved_at) "
                       "VALUES (?,?,?,?,?,?)",
                       (t.strftime(FMT), cat, rnd.choice(["penguin", "reptile", "frog", "owl", None]), msgs[cat],
                        "open" if open_ else "resolved", res))
        db.commit()
    print(f"Demo data written to {path}. Run:  DATABASE={path} python app.py")
    print("Log in as demo-director / demo1234 (management) or demo-staff / demo1234 (staff).")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo.db")
