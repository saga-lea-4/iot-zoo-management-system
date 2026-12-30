"""Crowd levels, smoothing and the overcrowding alert (Step 6).

A camera frame gives one raw count. To avoid flicker we show the median of the last
CROWD_WINDOW counts (default 3) that are still fresh. Level = smoothed count / capacity:
  Low < 40%, Medium < 75%, High >= 75%.
The overcrowding alert opens at High and only clears once the crowd drops below 65%,
so a count hovering around 75% does not open and close the alert repeatedly.
"""
from statistics import median

import alerts
import config


def pct_of(count, capacity):
    if not capacity:
        return 0.0
    return 100.0 * count / capacity


def level_for(count, capacity):
    p = pct_of(count, capacity)
    if p >= config.CROWD_HIGH_PCT:
        return "high"
    if p >= config.CROWD_MEDIUM_PCT:
        return "medium"
    return "low"


def recent_counts(db, zone_id, limit=None):
    """Newest-first counts, only those within the stale window."""
    limit = limit or config.CROWD_WINDOW
    rows = db.execute(
        "SELECT count, recorded_at FROM crowd_counts WHERE zone_id=? ORDER BY id DESC LIMIT ?",
        (zone_id, limit)).fetchall()
    return [r for r in rows
            if (alerts.age_seconds(r["recorded_at"]) or 0) <= config.CAMERA_STALE_SECONDS]


def smoothed(db, zone_id):
    rows = recent_counts(db, zone_id)
    if not rows:
        return None
    return int(median(r["count"] for r in rows))


def record(db, zone_id, count, source="camera"):
    """Store a count and run the overcrowding rule. Returns the smoothed count."""
    db.execute("INSERT INTO crowd_counts (zone_id, count, recorded_at, source) VALUES (?,?,?,?)",
               (zone_id, int(count), alerts.now_str(), source))
    db.commit()
    enc = db.execute("SELECT * FROM enclosures WHERE enclosure_id=?", (zone_id,)).fetchone()
    value = smoothed(db, zone_id)
    check_overcrowding(db, enc, value)
    return value


def check_overcrowding(db, enc, count):
    cap = enc["capacity"]
    if not cap or count is None:
        return
    p = pct_of(count, cap)
    is_open = db.execute(
        "SELECT 1 FROM alerts WHERE enclosure_id=? AND alert_type='overcrowding' AND resolved_at IS NULL",
        (enc["enclosure_id"],)).fetchone() is not None
    name = enc["name"]
    if p >= config.CROWD_HIGH_PCT:
        alerts.open_alert(
            db, enc, "overcrowding", count,
            f"\U0001F465 {name} is crowded: {count} people (capacity {cap}, {p:.0f}%)",
            f"\U0001F465 Still crowded - {name}: {count} people (capacity {cap})")
    elif is_open and p < config.CROWD_CLEAR_PCT:
        alerts.close_alert(db, enc, "overcrowding",
                           f"✅ {name} is no longer crowded ({count} people, capacity {cap})")


def overview(db):
    """One row per enclosure for the staff dashboard."""
    out = []
    for e in db.execute("SELECT * FROM enclosures WHERE archived_at IS NULL ORDER BY name").fetchall():
        value = smoothed(db, e["enclosure_id"])
        last = db.execute("SELECT count, recorded_at, source FROM crowd_counts WHERE zone_id=? ORDER BY id DESC LIMIT 1",
                          (e["enclosure_id"],)).fetchone()
        age = alerts.age_seconds(last["recorded_at"]) if last else None
        cap = e["capacity"]
        out.append({
            "zone_id": e["enclosure_id"], "name": e["name"], "capacity": cap,
            "count": value,
            "latest": last["count"] if last else None,      # raw count from the newest picture
            "percent": round(pct_of(value, cap)) if value is not None else None,
            "level": level_for(value, cap) if value is not None else None,
            "age_seconds": age,
            "source": last["source"] if last else None,     # 'camera' or 'manual' (simulated number)
            "stale": age is None or age > config.CAMERA_STALE_SECONDS,
        })
    return out
