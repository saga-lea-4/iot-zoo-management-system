"""Enclosure detail page backend (Step 7).

  - Animals of an enclosure: staff and management edit them, visitors read a safe subset.
  - Animal photos: uploaded by staff, re-saved safely (see photos.py).
  - Enclosures: management adds and archives, staff and management edit the details.
  - History for the detail page: temperature and humidity, alerts, light log, crowd counts.

Who sees what for an animal:
  visitors (no login)   name, species, sex, age, origin, arrived_on, fun_fact, photo
                        and only animals that are not hidden
  staff / management    everything, including notes and hidden animals
"""
import math
import os
import re
from datetime import date, datetime, timedelta

from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template,
                   request, send_from_directory, session)

import alerts
import config
import photos
from auth import require_role
from db import get_db

bp = Blueprint("detail", __name__)

SEXES = ("male", "female", "unknown")
HISTORY_HOURS = ("1", "6", "24")
MAX_POINTS = 300


# ---------- small helpers ----------
def _iso(ts):
    """'2026-11-18 09:30:00' (UTC, as stored) -> '2026-11-18T09:30:00Z' so the browser can show local time."""
    return ts.replace(" ", "T") + "Z" if ts else None


def _enclosure(db, enclosure_id, include_archived=False):
    row = db.execute("SELECT * FROM enclosures WHERE enclosure_id=?", (enclosure_id,)).fetchone()
    if row is None or (row["archived_at"] and not include_archived):
        return None
    return row


def _bad(message, status=400):
    return jsonify({"error": message}), status


def _photo_folder():
    return os.path.join(current_app.config["UPLOAD_DIR"], "animals")


def _text(data, key, label, maxlen, required=False):
    value = data.get(key)
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{label} is required")
    if len(value) > maxlen:
        raise ValueError(f"{label} is too long (at most {maxlen} characters)")
    return value or None


def _date(data, key, label):
    value = data.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a date")
    try:
        d = datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2024-05-31") from None
    if d > date.today():
        raise ValueError(f"{label} cannot be in the future")
    return d.isoformat()


def _number(data, key, label, lo, hi):
    value = data.get(key)
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"{label} is required")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    if not math.isfinite(number) or not (lo <= number <= hi):
        raise ValueError(f"{label} must be between {lo:g} and {hi:g}")
    return number


def age_text(born_on, today=None):
    """'3 years 2 months', '5 months', 'Under 1 month', or None when the birth date is unknown."""
    if not born_on:
        return None
    today = today or date.today()
    born = datetime.strptime(born_on, "%Y-%m-%d").date()
    months = (today.year - born.year) * 12 + today.month - born.month - (1 if today.day < born.day else 0)
    if months < 1:
        return "Under 1 month"
    years, months = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} year{'s' if years != 1 else ''}")
    if months:
        parts.append(f"{months} month{'s' if months != 1 else ''}")
    return " ".join(parts)


def _photo_url(row):
    return f"/media/animals/{row['photo']}" if row["photo"] else None


def _animal_public(row):
    """Only fields that visitors may see. notes and hidden flag are never included."""
    return {
        "id": row["id"], "name": row["name"], "species": row["species"], "sex": row["sex"],
        "scientific_name": row["scientific_name"],
        "age": age_text(row["born_on"]), "origin": row["origin"], "arrived_on": row["arrived_on"],
        "time_at_zoo": age_text(row["arrived_on"]),
        "fun_fact": row["fun_fact"], "photo_url": _photo_url(row),
    }


def _animal_staff(row):
    out = _animal_public(row)
    out.update({"born_on": row["born_on"], "notes": row["notes"], "visible": bool(row["visible"]),
                "updated_by": row["updated_by"], "updated_at": _iso(row["updated_at"])})
    return out


def _animal_fields(data):
    """Validate the editable animal fields. Raises ValueError with a message for the user."""
    sex = data.get("sex") or "unknown"
    if sex not in SEXES:
        raise ValueError("Sex must be male, female or unknown")
    visible = data.get("visible", True)
    if not isinstance(visible, bool):
        raise ValueError("Visible must be true or false")
    fields = {
        "name": _text(data, "name", "Name", 60, required=True),
        "species": _text(data, "species", "Species", 60),
        "scientific_name": _text(data, "scientific_name", "Scientific name", 80),
        "sex": sex,
        "born_on": _date(data, "born_on", "Birth date"),
        "origin": _text(data, "origin", "Origin", 120),
        "arrived_on": _date(data, "arrived_on", "Arrival date"),
        "fun_fact": _text(data, "fun_fact", "Fun fact", 200),
        "notes": _text(data, "notes", "Staff notes", 1000),
        "visible": 1 if visible else 0,
    }
    if fields["born_on"] and fields["arrived_on"] and fields["arrived_on"] < fields["born_on"]:
        raise ValueError("The arrival date cannot be before the birth date")
    return fields


def _enclosure_fields(data):
    fields = {
        "name": _text(data, "name", "Name", 60, required=True),
        "species": _text(data, "species", "Species", 60),
        "temp_min": _number(data, "temp_min", "Lowest safe temperature", -40, 80),
        "temp_max": _number(data, "temp_max", "Highest safe temperature", -40, 80),
        "hum_min": _number(data, "hum_min", "Lowest safe humidity", 0, 100),
        "hum_max": _number(data, "hum_max", "Highest safe humidity", 0, 100),
    }
    cap = _number(data, "capacity", "Capacity", 1, 10000)
    if cap != int(cap):
        raise ValueError("Capacity must be a whole number")
    fields["capacity"] = int(cap)
    if fields["temp_min"] >= fields["temp_max"]:
        raise ValueError("The lowest safe temperature must be below the highest")
    if fields["hum_min"] >= fields["hum_max"]:
        raise ValueError("The lowest safe humidity must be below the highest")
    return fields


def _make_enclosure_id(db, name, requested):
    if requested:
        if not isinstance(requested, str) or not re.fullmatch(r"[a-z0-9_]{2,30}", requested):
            raise ValueError("ID can only use lowercase letters, digits and _ (2 to 30 characters)")
        if db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=?", (requested,)).fetchone():
            raise LookupError("An enclosure with that ID already exists")
        return requested
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:26] or "enclosure"
    if len(base) < 2:
        base += "_x"
    candidate, n = base, 2
    while db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=?", (candidate,)).fetchone():
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def _downsample(rows, limit=MAX_POINTS):
    if len(rows) <= limit:
        return rows
    step = math.ceil(len(rows) / limit)
    kept = rows[::step]
    if kept[-1] is not rows[-1]:
        kept.append(rows[-1])
    return kept


def _hours_arg():
    hours = request.args.get("hours", "6")
    if hours not in HISTORY_HOURS:
        raise ValueError("hours must be 1, 6 or 24")
    return int(hours)


def _since(hours):
    return (alerts.utcnow() - timedelta(hours=hours)).strftime(alerts.FMT)


# ---------- pages ----------
@bp.get("/staff/enclosure/<enclosure_id>")
def enclosure_page(enclosure_id):
    if session.get("role") not in ("staff", "management"):
        return redirect("/login")
    if _enclosure(get_db(), enclosure_id, include_archived=True) is None:
        abort(404)
    return render_template("enclosure.html", enclosure_id=enclosure_id,
                           username=session["username"], role=session["role"])


# ---------- public: what visitors may see ----------
@bp.get("/api/public/enclosures/<enclosure_id>/animals")
def public_animals(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id) is None:
        return _bad("unknown enclosure", 404)
    rows = db.execute("SELECT * FROM animals WHERE enclosure_id=? AND visible=1 ORDER BY name COLLATE NOCASE",
                      (enclosure_id,)).fetchall()
    return jsonify([_animal_public(r) for r in rows])


@bp.get("/media/animals/<filename>")
def animal_photo(filename):
    """Serve a stored photo. Photos of hidden animals are only served to staff and management."""
    if not photos.NAME_RE.fullmatch(filename):
        abort(404)
    row = get_db().execute(
        """SELECT a.visible FROM animals a JOIN enclosures e ON e.enclosure_id = a.enclosure_id
           WHERE a.photo=? AND e.archived_at IS NULL""", (filename,)).fetchone()
    is_staff = session.get("role") in ("staff", "management")
    if row is None or not (row["visible"] or is_staff):
        abort(404)
    resp = send_from_directory(os.path.abspath(_photo_folder()), filename, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = ("public" if row["visible"] else "private") + ", max-age=3600"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------- animals (staff and management) ----------
def _animal_or_none(db, animal_id):
    return db.execute(
        """SELECT a.* FROM animals a JOIN enclosures e ON e.enclosure_id = a.enclosure_id
           WHERE a.id=? AND e.archived_at IS NULL""", (animal_id,)).fetchone()


@bp.get("/api/staff/enclosures/<enclosure_id>/animals")
@require_role("staff", "management")
def list_animals(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id, include_archived=True) is None:
        return _bad("unknown enclosure", 404)
    rows = db.execute("SELECT * FROM animals WHERE enclosure_id=? ORDER BY name COLLATE NOCASE",
                      (enclosure_id,)).fetchall()
    return jsonify([_animal_staff(r) for r in rows])


@bp.post("/api/staff/enclosures/<enclosure_id>/animals")
@require_role("staff", "management")
def create_animal(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id) is None:
        return _bad("unknown enclosure", 404)
    try:
        f = _animal_fields(request.get_json(silent=True) or {})
    except ValueError as exc:
        return _bad(str(exc))
    cur = db.execute(
        """INSERT INTO animals (enclosure_id, name, species, scientific_name, sex, born_on, origin, arrived_on,
                                fun_fact, notes, visible, updated_by, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (enclosure_id, f["name"], f["species"], f["scientific_name"], f["sex"], f["born_on"], f["origin"], f["arrived_on"],
         f["fun_fact"], f["notes"], f["visible"], session["username"], alerts.now_str()))
    db.commit()
    row = db.execute("SELECT * FROM animals WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(_animal_staff(row)), 201


@bp.patch("/api/staff/animals/<int:animal_id>")
@require_role("staff", "management")
def update_animal(animal_id):
    db = get_db()
    row = _animal_or_none(db, animal_id)
    if row is None:
        return _bad("unknown animal", 404)
    merged = {k: row[k] for k in ("name", "species", "scientific_name", "sex", "born_on", "origin", "arrived_on",
                                  "fun_fact", "notes")}
    merged["visible"] = bool(row["visible"])
    merged.update(request.get_json(silent=True) or {})       # only the fields that were sent change
    try:
        f = _animal_fields(merged)
    except ValueError as exc:
        return _bad(str(exc))
    db.execute(
        """UPDATE animals SET name=?, species=?, scientific_name=?, sex=?, born_on=?, origin=?, arrived_on=?, fun_fact=?,
                              notes=?, visible=?, updated_by=?, updated_at=? WHERE id=?""",
        (f["name"], f["species"], f["scientific_name"], f["sex"], f["born_on"], f["origin"], f["arrived_on"],
         f["fun_fact"], f["notes"], f["visible"], session["username"], alerts.now_str(), animal_id))
    db.commit()
    return jsonify(_animal_staff(db.execute("SELECT * FROM animals WHERE id=?", (animal_id,)).fetchone()))


@bp.delete("/api/staff/animals/<int:animal_id>")
@require_role("staff", "management")
def delete_animal(animal_id):
    db = get_db()
    row = _animal_or_none(db, animal_id)
    if row is None:
        return _bad("unknown animal", 404)
    db.execute("DELETE FROM animals WHERE id=?", (animal_id,))
    db.commit()
    photos.remove_photo(_photo_folder(), row["photo"])
    return jsonify({"status": "deleted"})


@bp.post("/api/staff/animals/<int:animal_id>/photo")
@require_role("staff", "management")
def upload_photo(animal_id):
    db = get_db()
    row = _animal_or_none(db, animal_id)
    if row is None:
        return _bad("unknown animal", 404)
    upload = request.files.get("photo")
    if upload is None:
        return _bad("Choose a photo to upload")
    data = upload.read(config.PHOTO_MAX_BYTES + 1)
    if len(data) > config.PHOTO_MAX_BYTES:
        return _bad(f"That photo is too large (at most {config.PHOTO_MAX_BYTES // 1_000_000} MB)", 413)
    try:
        name = photos.save_animal_photo(data, _photo_folder())
    except ValueError as exc:
        return _bad(str(exc))
    db.execute("UPDATE animals SET photo=?, updated_by=?, updated_at=? WHERE id=?",
               (name, session["username"], alerts.now_str(), animal_id))
    db.commit()
    photos.remove_photo(_photo_folder(), row["photo"])        # the replaced photo
    return jsonify({"photo_url": f"/media/animals/{name}"})


@bp.delete("/api/staff/animals/<int:animal_id>/photo")
@require_role("staff", "management")
def delete_photo(animal_id):
    db = get_db()
    row = _animal_or_none(db, animal_id)
    if row is None:
        return _bad("unknown animal", 404)
    db.execute("UPDATE animals SET photo=NULL, updated_by=?, updated_at=? WHERE id=?",
               (session["username"], alerts.now_str(), animal_id))
    db.commit()
    photos.remove_photo(_photo_folder(), row["photo"])
    return jsonify({"status": "removed"})


# ---------- enclosures: add (management), edit (staff and management), archive (management) ----------
def _enclosure_json(row):
    return {"enclosure_id": row["enclosure_id"], "name": row["name"], "species": row["species"],
            "temp_min": row["temp_min"], "temp_max": row["temp_max"],
            "hum_min": row["hum_min"], "hum_max": row["hum_max"], "capacity": row["capacity"],
            "archived": bool(row["archived_at"]), "archived_at": _iso(row["archived_at"])}


@bp.get("/api/staff/enclosures/archived")
@require_role("management")
def archived_enclosures():
    rows = get_db().execute("SELECT * FROM enclosures WHERE archived_at IS NOT NULL "
                            "ORDER BY archived_at DESC").fetchall()
    return jsonify([_enclosure_json(r) for r in rows])


@bp.get("/api/staff/enclosures/<enclosure_id>")
@require_role("staff", "management")
def enclosure_details(enclosure_id):
    row = _enclosure(get_db(), enclosure_id, include_archived=True)
    if row is None:
        return _bad("unknown enclosure", 404)
    return jsonify(_enclosure_json(row))


@bp.post("/api/staff/enclosures")
@require_role("management")
def add_enclosure():
    db = get_db()
    data = request.get_json(silent=True) or {}
    try:
        f = _enclosure_fields(data)
        enclosure_id = _make_enclosure_id(db, f["name"], data.get("enclosure_id"))
    except ValueError as exc:
        return _bad(str(exc))
    except LookupError as exc:
        return _bad(str(exc), 409)
    db.execute("""INSERT INTO enclosures (enclosure_id, name, species, temp_min, temp_max, hum_min, hum_max,
                                          capacity) VALUES (?,?,?,?,?,?,?,?)""",
               (enclosure_id, f["name"], f["species"], f["temp_min"], f["temp_max"],
                f["hum_min"], f["hum_max"], f["capacity"]))
    db.execute("INSERT INTO light_settings (enclosure_id, on_time, off_time) VALUES (?, '07:00', '19:00')",
               (enclosure_id,))
    db.commit()
    return jsonify(_enclosure_json(_enclosure(db, enclosure_id))), 201


@bp.patch("/api/staff/enclosures/<enclosure_id>")
@require_role("staff", "management")
def edit_enclosure(enclosure_id):
    db = get_db()
    row = _enclosure(db, enclosure_id)
    if row is None:
        return _bad("unknown enclosure", 404)
    merged = {k: row[k] for k in ("name", "species", "temp_min", "temp_max", "hum_min", "hum_max", "capacity")}
    merged.update(request.get_json(silent=True) or {})
    try:
        f = _enclosure_fields(merged)
    except ValueError as exc:
        return _bad(str(exc))
    db.execute("""UPDATE enclosures SET name=?, species=?, temp_min=?, temp_max=?, hum_min=?, hum_max=?,
                  capacity=? WHERE enclosure_id=?""",
               (f["name"], f["species"], f["temp_min"], f["temp_max"], f["hum_min"], f["hum_max"],
                f["capacity"], enclosure_id))
    db.commit()       # an open alert is re-checked against the new range by the next reading
    return jsonify(_enclosure_json(_enclosure(db, enclosure_id)))


@bp.post("/api/staff/enclosures/<enclosure_id>/archive")
@require_role("management")
def archive_enclosure(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id) is None:
        return _bad("unknown enclosure", 404)
    now = alerts.now_str()
    db.execute("UPDATE enclosures SET archived_at=? WHERE enclosure_id=?", (now, enclosure_id))
    # An archived enclosure no longer reports, so its open alerts would never clear by themselves.
    db.execute("UPDATE alerts SET resolved_at=? WHERE enclosure_id=? AND resolved_at IS NULL",
               (now, enclosure_id))
    db.commit()
    return jsonify({"status": "archived"})


@bp.post("/api/staff/enclosures/<enclosure_id>/restore")
@require_role("management")
def restore_enclosure(enclosure_id):
    db = get_db()
    row = _enclosure(db, enclosure_id, include_archived=True)
    if row is None or not row["archived_at"]:
        return _bad("unknown archived enclosure", 404)
    db.execute("UPDATE enclosures SET archived_at=NULL WHERE enclosure_id=?", (enclosure_id,))
    db.commit()
    return jsonify({"status": "restored"})


# ---------- history for the detail page ----------
@bp.get("/api/staff/enclosures/<enclosure_id>/history")
@require_role("staff", "management")
def history(enclosure_id):
    db = get_db()
    enc = _enclosure(db, enclosure_id, include_archived=True)
    if enc is None:
        return _bad("unknown enclosure", 404)
    try:
        hours = _hours_arg()
    except ValueError as exc:
        return _bad(str(exc))
    rows = db.execute("SELECT temp, humidity, recorded_at FROM readings WHERE enclosure_id=? AND recorded_at>=? "
                      "ORDER BY recorded_at, id", (enclosure_id, _since(hours))).fetchall()
    return jsonify({
        "hours": hours,
        "safe_temp": [enc["temp_min"], enc["temp_max"]],
        "safe_humidity": [enc["hum_min"], enc["hum_max"]],
        "points": [{"t": _iso(r["recorded_at"]), "temp": r["temp"], "humidity": r["humidity"]}
                   for r in _downsample(rows)],
    })


@bp.get("/api/staff/enclosures/<enclosure_id>/alerts")
@require_role("staff", "management")
def alert_history(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id, include_archived=True) is None:
        return _bad("unknown enclosure", 404)
    rows = db.execute("SELECT * FROM alerts WHERE enclosure_id=? ORDER BY id DESC LIMIT 50",
                      (enclosure_id,)).fetchall()
    out = []
    for r in rows:
        end = datetime.strptime(r["resolved_at"], alerts.FMT) if r["resolved_at"] else alerts.utcnow()
        start = datetime.strptime(r["triggered_at"], alerts.FMT)
        out.append({"alert_type": r["alert_type"], "value": r["value"], "started": _iso(r["triggered_at"]),
                    "ended": _iso(r["resolved_at"]), "active": r["resolved_at"] is None,
                    "duration_seconds": max(0, int((end - start).total_seconds()))})
    return jsonify(out)


@bp.get("/api/staff/enclosures/<enclosure_id>/lightlog")
@require_role("staff", "management")
def light_history(enclosure_id):
    db = get_db()
    if _enclosure(db, enclosure_id, include_archived=True) is None:
        return _bad("unknown enclosure", 404)
    rows = db.execute("SELECT at, changed_by, action FROM light_log WHERE enclosure_id=? "
                      "ORDER BY id DESC LIMIT 50", (enclosure_id,)).fetchall()
    settings = db.execute("SELECT on_time, off_time, mode, actual_state FROM light_settings "
                          "WHERE enclosure_id=?", (enclosure_id,)).fetchone()
    return jsonify({"settings": dict(settings) if settings else None,
                    "log": [{"at": _iso(r["at"]), "changed_by": r["changed_by"], "action": r["action"]}
                            for r in rows]})


@bp.get("/api/staff/enclosures/<enclosure_id>/crowd")
@require_role("staff", "management")
def crowd_history(enclosure_id):
    db = get_db()
    enc = _enclosure(db, enclosure_id, include_archived=True)
    if enc is None:
        return _bad("unknown enclosure", 404)
    try:
        hours = _hours_arg()
    except ValueError as exc:
        return _bad(str(exc))
    rows = db.execute("SELECT count, recorded_at, source FROM crowd_counts WHERE zone_id=? AND recorded_at>=? "
                      "ORDER BY recorded_at, id", (enclosure_id, _since(hours))).fetchall()
    return jsonify({"hours": hours, "capacity": enc["capacity"],
                    "points": [{"t": _iso(r["recorded_at"]), "count": r["count"], "source": r["source"]}
                               for r in _downsample(rows)]})
