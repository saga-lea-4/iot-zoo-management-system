"""SOS logic (Step 5): events, acknowledgement, repeat alerts and offline posts."""
import sqlite3
import time
from datetime import datetime

import alerts
import config
import zoomap

FMT = alerts.FMT


def _age(ts):
    return alerts.age_seconds(ts)


def _pins():
    try:
        import mappins
        from db import get_db
        return mappins.nodes_for(get_db())
    except Exception:                       # never let a map problem hide an SOS
        return None


def label(ev):
    """Where an SOS came from, in words: the post's name, or the place nearest a visitor's phone."""
    if ev["source"] == "phone":
        near = zoomap.nearest_place(ev["lat"], ev["lng"], _pins())
        return f"a visitor's phone near {near}" if near else "a visitor's phone (location unknown)"
    return ev["location_name"] or "an SOS post"


def create_phone_event(db, visitor_id, lat, lng):
    """A visitor pressed SOS on their phone. Returns (event_id, created). A second press while
    the visitor's first SOS is still open is ignored."""
    existing = db.execute("SELECT id FROM sos_events WHERE source='phone' AND visitor_id=? AND status != 'resolved' "
                          "ORDER BY id DESC LIMIT 1", (visitor_id,)).fetchone()
    if existing is not None:
        return existing["id"], False
    cur = db.execute("INSERT INTO sos_events (source, post_id, lat, lng, visitor_id, triggered_at) "
                     "VALUES ('phone', NULL, ?, ?, ?, ?)", (lat, lng, visitor_id, alerts.now_str()))
    ev = db.execute("SELECT * FROM sos_events WHERE id=?", (cur.lastrowid,)).fetchone()
    if alerts.notify(f"\U0001F198 SOS from {label(ev)}!"):
        db.execute("UPDATE sos_events SET last_notified_at=? WHERE id=?", (alerts.now_str(), cur.lastrowid))
    db.commit()
    return cur.lastrowid, True


def open_event_for(db, post_id):
    return db.execute("SELECT * FROM sos_events WHERE post_id=? AND status != 'resolved' "
                      "ORDER BY id DESC LIMIT 1", (post_id,)).fetchone()


def heartbeat(db, post):
    """A post checked in. Clear any 'not responding' flag."""
    db.execute("UPDATE sos_posts SET last_heartbeat=? WHERE post_id=?", (alerts.now_str(), post["post_id"]))
    if post["offline_notified"]:
        db.execute("UPDATE sos_posts SET offline_notified=0 WHERE post_id=?", (post["post_id"],))
        alerts.notify(f"\u2705 SOS post '{post['location_name']}' is back online")
    db.commit()


def create_event(db, post):
    """Returns (event_id, created). A press while an SOS is still open is ignored."""
    existing = open_event_for(db, post["post_id"])
    if existing is not None:
        return existing["id"], False
    cur = db.execute("INSERT INTO sos_events (source, post_id, triggered_at) VALUES ('post', ?, ?)",
                     (post["post_id"], alerts.now_str()))
    if alerts.notify(f"\U0001F198 SOS at {post['location_name']}!"):
        db.execute("UPDATE sos_events SET last_notified_at=? WHERE id=?", (alerts.now_str(), cur.lastrowid))
    db.commit()
    return cur.lastrowid, True


def _get_event(db, event_id):
    return db.execute("SELECT e.*, p.location_name FROM sos_events e "
                      "LEFT JOIN sos_posts p ON p.post_id = e.post_id WHERE e.id=?", (event_id,)).fetchone()


def acknowledge(db, event_id, who):
    ev = _get_event(db, event_id)
    if ev is None:
        return "missing"
    if ev["status"] != "open":
        return "already"
    db.execute("UPDATE sos_events SET status='acknowledged', acknowledged_by=?, acknowledged_at=? WHERE id=?",
               (who, alerts.now_str(), event_id))
    db.commit()
    alerts.notify(f"\u2705 SOS at {label(ev)} acknowledged by {who}")
    return "ok"


def resolve(db, event_id, who, false_alarm=False):
    ev = _get_event(db, event_id)
    if ev is None:
        return "missing"
    if ev["status"] == "resolved":
        return "already"
    now = alerts.now_str()
    if ev["status"] == "open":                      # resolved without a separate acknowledge
        db.execute("UPDATE sos_events SET acknowledged_by=?, acknowledged_at=? WHERE id=?", (who, now, event_id))
    db.execute("UPDATE sos_events SET status='resolved', resolved_at=?, resolution=? WHERE id=?",
               (now, "false_alarm" if false_alarm else "resolved", event_id))
    db.commit()
    alerts.notify(f"\u2705 SOS at {label(ev)} closed by {who}" + (" (false alarm)" if false_alarm else ""))
    return "ok"


def escalate(db):
    """Repeat unanswered SOS alerts and report posts that stopped checking in.
    Called every few seconds by the background loop."""
    now = alerts.utcnow()
    for ev in db.execute("SELECT e.*, p.location_name FROM sos_events e "
                         "LEFT JOIN sos_posts p ON p.post_id = e.post_id WHERE e.status='open'").fetchall():
        age = _age(ev["triggered_at"])
        if ev["last_notified_at"] is None:
            # the first message never got through: try again straight away
            due, text = True, f"\U0001F198 SOS at {label(ev)}! ({age} s ago)"
        else:
            elapsed = (now - datetime.strptime(ev["last_notified_at"], FMT)).total_seconds()
            due = elapsed >= config.SOS_REPEAT_SECONDS
            text = f"\U0001F198\U0001F198 UNANSWERED SOS at {label(ev)} ({age} s ago)"
        if due and alerts.notify(text):
            db.execute("UPDATE sos_events SET last_notified_at=? WHERE id=?", (alerts.now_str(), ev["id"]))
    for p in db.execute("SELECT * FROM sos_posts WHERE last_heartbeat IS NOT NULL AND offline_notified=0").fetchall():
        if _age(p["last_heartbeat"]) > config.SOS_OFFLINE_SECONDS:
            if alerts.notify(f"\u26a0\ufe0f SOS post '{p['location_name']}' is not responding"):
                db.execute("UPDATE sos_posts SET offline_notified=1 WHERE post_id=?", (p["post_id"],))
    db.commit()


def overview(db):
    events = []
    for ev in db.execute("SELECT e.*, p.location_name FROM sos_events e "
                         "LEFT JOIN sos_posts p ON p.post_id = e.post_id "
                         "WHERE e.status != 'resolved' ORDER BY e.id").fetchall():
        events.append({"id": ev["id"], "post_id": ev["post_id"], "location_name": label(ev),
                       "status": ev["status"], "source": ev["source"],
                       "age_seconds": _age(ev["triggered_at"]),
                       "acknowledged_by": ev["acknowledged_by"]})
    posts = []
    for p in db.execute("SELECT * FROM sos_posts ORDER BY post_id").fetchall():
        age = _age(p["last_heartbeat"])
        state = "never" if age is None else ("offline" if age > config.SOS_OFFLINE_SECONDS else "ok")
        posts.append({"post_id": p["post_id"], "location_name": p["location_name"],
                      "state": state, "age_seconds": age})
    return {"events": events, "posts": posts}


def escalation_loop(db_path):
    """Runs in a background thread while the server is up."""
    while True:
        try:
            con = sqlite3.connect(db_path, timeout=10)
            con.row_factory = sqlite3.Row
            try:
                escalate(con)
            finally:
                con.close()
        except Exception as exc:                     # never let the loop die
            print("[sos loop]", type(exc).__name__)
        time.sleep(10)
