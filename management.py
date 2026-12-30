"""Management overview numbers (Step 8). Read-only: every figure is worked out from the tables."""
from datetime import datetime, timedelta
from statistics import median

from flask import Blueprint, jsonify, render_template, request, session, redirect

import alerts
import crowd
from auth import require_role
from db import get_db

bp = Blueprint("management", __name__)

AGE_GROUPS = (("children", "Child"), ("teens", "Teen"), ("adults", "Adult"), ("seniors", "Senior"))
REPORT_CATEGORIES = {"broken": "Broken or unsafe", "dirty": "Cleanliness", "animal": "Animal concern",
                     "lost": "Lost and found", "safety": "Safety hazard", "other": "Other"}


def _days_arg():
    try:
        days = int(request.args.get("days", 7))
    except ValueError:
        days = 7
    return days if days in (7, 30) else 7


def _iso(ts):
    return ts.replace(" ", "T") + "Z" if ts else None


def _seconds_between(a, b):
    fmt = "%Y-%m-%d %H:%M:%S"
    try:
        return (datetime.strptime(b[:19], fmt) - datetime.strptime(a[:19], fmt)).total_seconds()
    except (TypeError, ValueError):
        return None


@bp.get("/management")
def management_page():
    if session.get("role") != "management":
        return redirect("/login")
    return render_template("management.html", username=session["username"], role="management")


@bp.get("/api/management/overview")
@require_role("management")
def overview():
    db = get_db()
    days = _days_arg()
    now = alerts.utcnow()
    today = now.date()
    since_day = today - timedelta(days=days - 1)
    since = since_day.strftime("%Y-%m-%d 00:00:00")
    day_list = [(since_day + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]

    # ---- what needs attention right now ----
    open_alerts = db.execute(
        "SELECT COUNT(*) FROM alerts a JOIN enclosures e ON e.enclosure_id=a.enclosure_id "
        "WHERE a.resolved_at IS NULL AND e.archived_at IS NULL").fetchone()[0]
    open_sos = db.execute("SELECT COUNT(*) FROM sos_events WHERE status IN ('open','acknowledged')").fetchone()[0]
    open_reports = db.execute("SELECT COUNT(*) FROM visitor_reports WHERE status='open'").fetchone()[0]

    # ---- visitors ----
    rows = db.execute("SELECT substr(checked_in_at,1,10) AS d, COUNT(*) AS groups_n, "
                      "SUM(children+teens+adults+seniors) AS people, SUM(children) AS c, SUM(teens) AS t, "
                      "SUM(adults) AS a, SUM(seniors) AS s FROM visits WHERE checked_in_at>=? GROUP BY d",
                      (since,)).fetchall()
    by_day = {r["d"]: r for r in rows}
    per_day = [{"date": d, "visitors": int(by_day[d]["people"] or 0) if d in by_day else 0,
                "groups": by_day[d]["groups_n"] if d in by_day else 0} for d in day_list]
    prev_since = (since_day - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    prev = db.execute("SELECT COUNT(*) AS g, COALESCE(SUM(children+teens+adults+seniors),0) AS p FROM visits "
                      "WHERE checked_in_at>=? AND checked_in_at<?", (prev_since, since)).fetchone()
    people = sum(p["visitors"] for p in per_day)
    groups = sum(p["groups"] for p in per_day)
    ages = {k: sum(int(r[col] or 0) for r in rows) for k, col in
            (("children", "c"), ("teens", "t"), ("adults", "a"), ("seniors", "s"))}
    age_total = sum(ages.values())

    # ---- busiest enclosures, from real crowd counts ----
    busiest = []
    for e in db.execute("SELECT enclosure_id, name, capacity FROM enclosures WHERE archived_at IS NULL"):
        r = db.execute("SELECT AVG(count) AS avg, MAX(count) AS peak, COUNT(*) AS n FROM crowd_counts "
                       "WHERE zone_id=? AND recorded_at>=?", (e["enclosure_id"], since)).fetchone()
        if r["n"]:
            busiest.append({"enclosure_id": e["enclosure_id"], "name": e["name"],
                            "avg_pct": round(crowd.pct_of(r["avg"], e["capacity"]), 1),
                            "peak_pct": round(crowd.pct_of(r["peak"], e["capacity"]), 1),
                            "samples": r["n"]})
    busiest.sort(key=lambda b: -b["avg_pct"])

    # ---- operations ----
    sos_rows = db.execute("SELECT triggered_at, acknowledged_at FROM sos_events WHERE triggered_at>=?",
                          (since,)).fetchall()
    ack_times = [s for s in (_seconds_between(r["triggered_at"], r["acknowledged_at"])
                             for r in sos_rows if r["acknowledged_at"]) if s is not None]
    rep_rows = db.execute("SELECT created_at, resolved_at, status FROM visitor_reports WHERE created_at>=?",
                          (since,)).fetchall()
    fix_hours = [s / 3600 for s in (_seconds_between(r["created_at"], r["resolved_at"])
                                    for r in rep_rows if r["resolved_at"]) if s is not None]
    alert_rows = db.execute("SELECT substr(triggered_at,1,10) AS d, COUNT(*) AS n FROM alerts "
                            "WHERE triggered_at>=? GROUP BY d", (since,)).fetchall()
    alert_map = {r["d"]: r["n"] for r in alert_rows}
    alerts_per_day = [{"date": d, "alerts": alert_map.get(d, 0)} for d in day_list]

    # ---- enclosure table ----
    status = {}
    for a in db.execute("SELECT enclosure_id FROM alerts WHERE resolved_at IS NULL"):
        status[a["enclosure_id"]] = "alert"
    levels = {c["zone_id"]: c for c in crowd.overview(db)}
    enclosures = []
    for e in db.execute("SELECT * FROM enclosures WHERE archived_at IS NULL ORDER BY name"):
        animals = db.execute("SELECT COUNT(*) FROM animals WHERE enclosure_id=?", (e["enclosure_id"],)).fetchone()[0]
        last = db.execute("SELECT temp, humidity, recorded_at FROM readings WHERE enclosure_id=? "
                          "ORDER BY id DESC LIMIT 1", (e["enclosure_id"],)).fetchone()
        enclosures.append({"enclosure_id": e["enclosure_id"], "name": e["name"], "species": e["species"],
                           "capacity": e["capacity"], "animals": animals,
                           "alert": status.get(e["enclosure_id"]) == "alert",
                           "temp": last["temp"] if last else None, "humidity": last["humidity"] if last else None,
                           "crowd_level": None if levels[e["enclosure_id"]]["stale"] else levels[e["enclosure_id"]]["level"],
                           "crowd_pct": None if levels[e["enclosure_id"]]["stale"] else levels[e["enclosure_id"]]["percent"],
                           "last_seen": _iso(last["recorded_at"]) if last else None})
    demo = db.execute("SELECT value FROM app_meta WHERE key='demo'").fetchone()

    return jsonify({
        "days": days, "demo": bool(demo and demo["value"] == "1"),
        "attention": {"alerts": open_alerts, "sos": open_sos, "reports": open_reports},
        "visitors": {"people": people, "groups": groups,
                     "prev_people": prev["p"], "prev_groups": prev["g"],
                     "avg_group": round(people / groups, 1) if groups else None,
                     "per_day": per_day,
                     "ages": [{"key": k, "label": lbl, "count": ages[k],
                               "pct": round(100 * ages[k] / age_total) if age_total else 0}
                              for k, lbl in AGE_GROUPS]},
        "busiest": busiest[:6],
        "operations": {"sos_count": len(sos_rows),
                       "sos_ack_seconds": round(median(ack_times)) if ack_times else None,
                       "reports_count": len(rep_rows),
                       "report_fix_hours": round(median(fix_hours), 1) if fix_hours else None,
                       "alerts_count": sum(alert_map.values()), "alerts_per_day": alerts_per_day},
        "enclosures": enclosures,
    })


@bp.get("/api/management/reports")
@require_role("management")
def reports():
    rows = get_db().execute(
        "SELECT r.id, r.created_at, r.category, r.message, r.status, r.resolved_at, r.urgent, r.photo, "
        "r.in_progress_at, r.handled_by, e.name AS enclosure "
        "FROM visitor_reports r LEFT JOIN enclosures e ON e.enclosure_id=r.enclosure_id "
        "ORDER BY (r.status='open') DESC, r.created_at DESC LIMIT 50").fetchall()
    return jsonify([{"id": r["id"], "created_at": _iso(r["created_at"]),
                     "category": REPORT_CATEGORIES.get(r["category"], "Other"),
                     "enclosure": r["enclosure"], "message": r["message"], "status": r["status"],
                     "resolved_at": _iso(r["resolved_at"]), "urgent": bool(r["urgent"]),
                     "in_progress": r["in_progress_at"] is not None and r["status"] == "open",
                     "handled_by": r["handled_by"],
                     "photo_url": ("/media/reports/" + r["photo"]) if r["photo"] else None} for r in rows])


@bp.post("/api/management/reports/<int:report_id>/resolve")
@require_role("management", "staff")
def resolve_report(report_id):
    db = get_db()
    cur = db.execute("UPDATE visitor_reports SET status='resolved', resolved_at=? WHERE id=? AND status='open'",
                     (alerts.now_str(), report_id))
    db.commit()
    if not cur.rowcount:
        return jsonify({"error": "unknown or already resolved report"}), 404
    return jsonify({"status": "resolved"})
