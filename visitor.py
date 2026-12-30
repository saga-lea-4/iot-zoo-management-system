"""Visitor dashboard (no login): the page a QR code opens on a visitor's phone.

Visitors are anonymous. The browser makes a random visitor_id and keeps it in localStorage; it is only
used to stop duplicate check-ins and to limit spam, never to identify anyone.
"""
import math
import os
import re
from datetime import timedelta

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_from_directory, session

import alerts
import config
import crowd
import mappins
import photos
import sos
import zoomap
from auth import require_role
from db import get_db

bp = Blueprint("visitor", __name__)

# category -> (label shown to visitors, urgent?)  Urgent reports also go to Telegram at once.
REPORT_TYPES = {
    "animal": ("Animal looks unwell or in distress", True),
    "safety": ("Safety hazard", True),
    "broken": ("Something broken", False),
    "dirty": ("Needs cleaning", False),
    "lost": ("Lost and found", False),
    "other": ("Something else", False),
}
ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
MAX_GROUP = 60


def _bad(msg, code=400):
    return jsonify({"error": msg}), code


def _visitor_id(data):
    vid = (data or {}).get("visitor_id") or ""
    return vid if isinstance(vid, str) and ID_RE.fullmatch(vid) else None


def _number(data, key, lo, hi):
    try:
        v = float(data.get(key))
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi and math.isfinite(v) else None


def _report_folder():
    return current_app.config["UPLOAD_DIR"] + "/reports"


# ---------- page ----------
@bp.get("/visit")
def visit_page():
    return render_template("visitor.html")


# ---------- what the page needs ----------
@bp.get("/api/public/config")
def public_config():
    db = get_db()
    nodes, edges = mappins.build(db)
    return jsonify({
        "zoo": {"lat": config.ZOO_LAT, "lng": config.ZOO_LNG, "radius_m": config.ZOO_RADIUS_M},
        "nodes": nodes, "edges": edges,
        "map_style": config.MAP_STYLE if config.MAP_STYLE in ("drawn", "street") else "drawn",
        "report_types": [{"id": k, "label": v[0], "urgent": v[1]} for k, v in REPORT_TYPES.items()],
    })


@bp.get("/api/public/status")
def public_status():
    """Crowd level for each enclosure. Visitors never see temperatures, counts of alerts or staff data."""
    db = get_db()
    out = {}
    for r in crowd.overview(db):
        out[r["zone_id"]] = {"level": None if r["stale"] else r["level"],
                             "percent": None if r["stale"] else r["percent"]}
    return jsonify({"crowd": out})


@bp.post("/api/public/geofence")
def geofence():
    data = request.get_json(silent=True) or {}
    lat, lng = _number(data, "lat", -90, 90), _number(data, "lng", -180, 180)
    if lat is None or lng is None:
        return _bad("lat and lng must be numbers")
    return jsonify({"inside": zoomap.inside(lat, lng),
                    "distance_m": round(zoomap.distance_from_centre(lat, lng))})


# ---------- one-time group check-in ----------
@bp.post("/api/public/checkin")
def checkin():
    data = request.get_json(silent=True) or {}
    vid = _visitor_id(data)
    if vid is None:
        return _bad("missing visitor id")
    counts = {}
    for k in ("children", "teens", "adults", "seniors"):
        try:
            v = int(data.get(k, 0))
        except (TypeError, ValueError):
            return _bad("group sizes must be whole numbers")
        if not 0 <= v <= MAX_GROUP:
            return _bad(f"each group size must be between 0 and {MAX_GROUP}")
        counts[k] = v
    if sum(counts.values()) < 1:
        return _bad("add at least one person")
    db = get_db()
    since = alerts.utcnow().replace(hour=0, minute=0, second=0).strftime(alerts.FMT)
    if db.execute("SELECT 1 FROM visits WHERE visitor_id=? AND checked_in_at>=?", (vid, since)).fetchone():
        return jsonify({"status": "already_checked_in"})
    db.execute("INSERT INTO visits (checked_in_at, children, teens, adults, seniors, visitor_id) VALUES (?,?,?,?,?,?)",
               (alerts.now_str(), counts["children"], counts["teens"], counts["adults"], counts["seniors"], vid))
    db.commit()
    return jsonify({"status": "checked_in"})


# ---------- problem reports ----------
@bp.post("/api/public/reports")
def create_report():
    """Multipart form: category, message, enclosure_id, lat, lng, visitor_id, optional photo."""
    form = request.form
    vid = _visitor_id(form)
    if vid is None:
        return _bad("missing visitor id")
    category = form.get("category", "")
    if category not in REPORT_TYPES:
        return _bad("choose what kind of problem it is")
    message = (form.get("message") or "").strip()
    if len(message) > 500:
        return _bad("the description must be 500 characters or fewer")
    if category == "other" and not message:
        return _bad("please describe the problem")
    db = get_db()
    enclosure_id = form.get("enclosure_id") or None
    if enclosure_id and not db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=? AND archived_at IS NULL",
                                       (enclosure_id,)).fetchone():
        return _bad("unknown enclosure")
    lat, lng = _number(form, "lat", -90, 90), _number(form, "lng", -180, 180)
    if lat is None or lng is None:
        lat = lng = None
    hour_ago = (alerts.utcnow() - timedelta(hours=1)).strftime(alerts.FMT)
    recent = db.execute("SELECT COUNT(*) FROM visitor_reports WHERE visitor_id=? AND created_at>=?",
                        (vid, hour_ago)).fetchone()[0]
    if recent >= 5:
        return _bad("You have sent several reports already. Staff are on it. For an emergency use the SOS button.", 429)
    photo_name = None
    upload = request.files.get("photo")
    if upload and upload.filename:
        data = upload.read(config.PHOTO_MAX_BYTES + 1)
        if len(data) > config.PHOTO_MAX_BYTES:
            return _bad("that photo is too large")
        try:
            photo_name = photos.save_animal_photo(data, _report_folder())
        except ValueError as exc:
            return _bad(str(exc))
    label, urgent = REPORT_TYPES[category]
    cur = db.execute(
        "INSERT INTO visitor_reports (created_at, category, enclosure_id, message, visitor_id, lat, lng, photo, urgent) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (alerts.now_str(), category, enclosure_id, message, vid, lat, lng, photo_name, 1 if urgent else 0))
    db.commit()
    if urgent:
        where = ""
        if enclosure_id:
            where = " at " + db.execute("SELECT name FROM enclosures WHERE enclosure_id=?", (enclosure_id,)).fetchone()["name"]
        elif lat is not None:
            near = zoomap.nearest_place(lat, lng, mappins.nodes_for(db))
            where = f" near {near}" if near else ""
        alerts.notify(f"\U0001F6A8 Visitor report: {label}{where}" + (f" - \"{message[:120]}\"" if message else ""))
    return jsonify({"status": "received", "id": cur.lastrowid, "urgent": urgent}), 201


# ---------- SOS from a visitor's phone ----------
@bp.post("/api/public/sos")
def phone_sos():
    data = request.get_json(silent=True) or {}
    vid = _visitor_id(data)
    if vid is None:
        return _bad("missing visitor id")
    lat, lng = _number(data, "lat", -90, 90), _number(data, "lng", -180, 180)
    if lat is None or lng is None:
        lat = lng = None
    db = get_db()
    hour_ago = (alerts.utcnow() - timedelta(hours=1)).strftime(alerts.FMT)
    if db.execute("SELECT COUNT(*) FROM sos_events WHERE source='phone' AND visitor_id=? AND triggered_at>=?",
                  (vid, hour_ago)).fetchone()[0] >= 3:
        return _bad("SOS was already sent from this phone. Please stay where you are or find a staff member.", 429)
    event_id, created = sos.create_phone_event(db, vid, lat, lng)
    return jsonify({"status": "received" if created else "already_active", "event_id": event_id})


@bp.get("/api/public/sos/<int:event_id>")
def phone_sos_status(event_id):
    """The visitor's page asks whether staff have seen the SOS. The visitor id must match."""
    vid = request.args.get("visitor_id", "")
    row = get_db().execute("SELECT status FROM sos_events WHERE id=? AND source='phone' AND visitor_id=?",
                           (event_id, vid)).fetchone()
    if row is None:
        return _bad("unknown SOS", 404)
    return jsonify({"status": row["status"]})


# ---------- staff side of reports ----------
@bp.get("/media/reports/<filename>")
def report_photo(filename):
    """Visitor photos are for staff and management only."""
    if session.get("role") not in ("staff", "management"):
        abort(404)
    if not photos.NAME_RE.fullmatch(filename):
        abort(404)
    row = get_db().execute("SELECT 1 FROM visitor_reports WHERE photo=?", (filename,)).fetchone()
    if row is None:
        abort(404)
    resp = send_from_directory(os.path.abspath(_report_folder()), filename, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=600"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.post("/api/staff/reports/<int:report_id>/progress")
@require_role("staff", "management")
def report_in_progress(report_id):
    db = get_db()
    cur = db.execute("UPDATE visitor_reports SET in_progress_at=?, handled_by=? "
                     "WHERE id=? AND status='open' AND in_progress_at IS NULL",
                     (alerts.now_str(), session["username"], report_id))
    db.commit()
    if not cur.rowcount:
        return _bad("unknown report, or it is already being handled", 404)
    return jsonify({"status": "in_progress"})


@bp.get("/api/staff/reports")
@require_role("staff", "management")
def staff_reports():
    """Open reports for the live operations page: urgent first, then newest."""
    from management import REPORT_CATEGORIES
    rows = get_db().execute(
        "SELECT r.id, r.created_at, r.category, r.message, r.urgent, r.photo, r.in_progress_at, r.handled_by, "
        "e.name AS enclosure FROM visitor_reports r LEFT JOIN enclosures e ON e.enclosure_id=r.enclosure_id "
        "WHERE r.status='open' ORDER BY r.urgent DESC, r.created_at DESC LIMIT 30").fetchall()
    return jsonify([{"id": r["id"], "category": REPORT_CATEGORIES.get(r["category"], "Other"),
                     "enclosure": r["enclosure"], "message": r["message"], "urgent": bool(r["urgent"]),
                     "age_seconds": alerts.age_seconds(r["created_at"]),
                     "in_progress": r["in_progress_at"] is not None, "handled_by": r["handled_by"],
                     "photo_url": ("/media/reports/" + r["photo"]) if r["photo"] else None} for r in rows])
