"""Map pins that management can add and move from the website.

The built-in pins and walkways live in zoomap.py. This module layers the changes made on the
"Map pins" page on top of them:
  - a default pin can be moved (its new position is stored here as an override);
  - a new enclosure, restroom, cafe or first-aid point can be added anywhere on the real map.
Positions are stored as GPS points; the rest of the app works in metres from the zoo centre."""
import math
import re

from flask import Blueprint, jsonify, redirect, render_template, request, session

import alerts
import config
import zoomap
from auth import require_role
from db import get_db

bp = Blueprint("mappins", __name__)

KINDS = {"enclosure": "Enclosure", "restroom": "Restrooms", "food": "Food and drink", "aid": "First aid"}
MAX_FROM_CENTRE_M = 3000          # a pin further away than this is almost certainly a typing slip
_DEFAULT = {n["id"]: n for n in zoomap.NODES}


def _bad(message, status=400):
    return jsonify({"error": message}), status


def _to_lat_lng(x, y):
    lat = config.ZOO_LAT + y / zoomap.M_PER_DEG_LAT
    lng = config.ZOO_LNG + x / (zoomap.M_PER_DEG_LAT * math.cos(math.radians(config.ZOO_LAT)))
    return lat, lng


def _live_enclosures(db):
    return {r["enclosure_id"]: r for r in db.execute("SELECT * FROM enclosures WHERE archived_at IS NULL")}


def build(db):
    """(nodes, edges) for the visitor map: the defaults, moved or renamed where management changed
    them, plus the added pins. Each node has x and y in metres from the zoo centre."""
    live = _live_enclosures(db)
    saved = {r["id"]: r for r in db.execute("SELECT * FROM map_pins")}
    nodes = []
    for base in zoomap.NODES:
        n = dict(base)
        if n["kind"] == "enclosure":
            if n["id"] not in live:
                continue                                     # archived or removed enclosure: no pin
            n["name"], n["species"] = live[n["id"]]["name"], live[n["id"]]["species"]
        s = saved.get(n["id"])
        if s is not None:
            n["x"], n["y"] = (round(v, 1) for v in zoomap.to_metres(s["lat"], s["lng"]))
            if n["kind"] != "enclosure" and s["name"]:
                n["name"] = s["name"]
        nodes.append(n)
    taken = {n["id"] for n in nodes}
    for pid, s in saved.items():
        if pid in _DEFAULT or pid in taken:
            continue
        kind = s["kind"]
        if kind == "enclosure":
            enc = live.get(s["enclosure_id"] or pid)
            if enc is None:
                continue
            name, species = enc["name"], enc["species"]
        else:
            name, species = s["name"], None
        x, y = (round(v, 1) for v in zoomap.to_metres(s["lat"], s["lng"]))
        n = {"id": pid, "kind": kind, "name": name, "x": x, "y": y}
        if species:
            n["species"] = species
        nodes.append(n)
    ids = {n["id"] for n in nodes}
    edges = [list(e) for e in zoomap.EDGES if e[0] in ids and e[1] in ids]
    # a pin that is not on the built-in walkways gets a path to the closest walkway corner
    linked = {i for e in edges for i in e}
    corners = [n for n in nodes if n["id"] in linked and n["id"] in _DEFAULT and
               (_DEFAULT[n["id"]]["kind"] in ("junction", "gate"))]
    for n in nodes:
        if n["id"] in linked or not corners:
            continue
        nearest = min(corners, key=lambda c: math.hypot(c["x"] - n["x"], c["y"] - n["y"]))
        edges.append([n["id"], nearest["id"]])
    return nodes, edges


def nodes_for(db):
    return build(db)[0]


def _pin_json(n, db_row):
    lat, lng = _to_lat_lng(n["x"], n["y"])
    return {"id": n["id"], "kind": n["kind"], "name": n["name"], "lat": round(lat, 6), "lng": round(lng, 6),
            "builtin": n["id"] in _DEFAULT, "moved": db_row is not None and n["id"] in _DEFAULT,
            "species": n.get("species")}


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "place"


def _coords(data):
    try:
        lat, lng = float(data.get("lat")), float(data.get("lng"))
    except (TypeError, ValueError):
        raise ValueError("Tap the map to choose where this goes") from None
    if not (math.isfinite(lat) and math.isfinite(lng)) or abs(lat) > 90 or abs(lng) > 180:
        raise ValueError("That is not a real map position")
    if zoomap.distance_from_centre(lat, lng) > MAX_FROM_CENTRE_M:
        raise ValueError("That is more than 3 km from the zoo centre. Choose a spot closer to the zoo.")
    return lat, lng


# ---------- page ----------
@bp.get("/management/map")
def page():
    if session.get("role") != "management":
        return redirect("/login")
    return render_template("mappins.html", username=session["username"], role="management",
                           active="map", zoo={"lat": config.ZOO_LAT, "lng": config.ZOO_LNG})


# ---------- API (management only) ----------
@bp.get("/api/management/pins")
@require_role("management")
def list_pins():
    db = get_db()
    nodes = nodes_for(db)
    saved = {r["id"]: r for r in db.execute("SELECT * FROM map_pins")}
    pinned = {n["id"] for n in nodes if n["kind"] == "enclosure"}
    free = [{"id": e["enclosure_id"], "name": e["name"]} for e in _live_enclosures(db).values()
            if e["enclosure_id"] not in pinned]
    return jsonify({"pins": [_pin_json(n, saved.get(n["id"])) for n in nodes if n["kind"] != "junction"],
                    "unpinned_enclosures": free, "centre": {"lat": config.ZOO_LAT, "lng": config.ZOO_LNG},
                    "kinds": KINDS})


@bp.post("/api/management/pins")
@require_role("management")
def add_pin():
    db = get_db()
    data = request.get_json(silent=True) or {}
    kind = data.get("kind")
    if kind not in KINDS:
        return _bad("Choose what kind of place this is")
    try:
        lat, lng = _coords(data)
    except ValueError as exc:
        return _bad(str(exc))
    if kind == "enclosure":
        eid = data.get("enclosure_id")
        live = _live_enclosures(db)
        if eid not in live:
            return _bad("Choose an enclosure from the list. Add new enclosures on the Enclosures page first.")
        if any(n["id"] == eid for n in nodes_for(db)):
            return _bad("That enclosure already has a pin. Drag it to move it.", 409)
        pid, name = eid, live[eid]["name"]
    else:
        name = (data.get("name") or "").strip() if isinstance(data.get("name"), str) else ""
        if not name:
            return _bad("Give this place a name")
        if len(name) > 60:
            return _bad("The name is too long (at most 60 characters)")
        base = "p_" + _slug(name)
        pid, i = base, 2
        while db.execute("SELECT 1 FROM map_pins WHERE id=?", (pid,)).fetchone() or pid in _DEFAULT:
            pid, i = f"{base}_{i}", i + 1
    db.execute("INSERT OR REPLACE INTO map_pins (id, kind, name, lat, lng, enclosure_id, updated_by, updated_at) "
               "VALUES (?,?,?,?,?,?,?,?)",
               (pid, kind, name, lat, lng, pid if kind == "enclosure" else None, session["username"], alerts.now_str()))
    db.commit()
    return jsonify({"id": pid}), 201


@bp.patch("/api/management/pins/<pin_id>")
@require_role("management")
def move_pin(pin_id):
    db = get_db()
    data = request.get_json(silent=True) or {}
    node = next((n for n in nodes_for(db) if n["id"] == pin_id), None)
    if node is None:
        return _bad("unknown pin", 404)
    if node["kind"] == "junction":
        return _bad("This point is a walkway corner and cannot be moved")
    try:
        lat, lng = _coords({"lat": data.get("lat", _to_lat_lng(node["x"], node["y"])[0]),
                            "lng": data.get("lng", _to_lat_lng(node["x"], node["y"])[1])})
    except ValueError as exc:
        return _bad(str(exc))
    name = node["name"]
    if node["kind"] != "enclosure" and isinstance(data.get("name"), str) and data["name"].strip():
        name = data["name"].strip()[:60]
    row = db.execute("SELECT kind, enclosure_id FROM map_pins WHERE id=?", (pin_id,)).fetchone()
    db.execute("INSERT OR REPLACE INTO map_pins (id, kind, name, lat, lng, enclosure_id, updated_by, updated_at) "
               "VALUES (?,?,?,?,?,?,?,?)",
               (pin_id, node["kind"], name, lat, lng, (row["enclosure_id"] if row else None) or
                (pin_id if node["kind"] == "enclosure" else None), session["username"], alerts.now_str()))
    db.commit()
    return jsonify({"status": "saved"})


@bp.delete("/api/management/pins/<pin_id>")
@require_role("management")
def remove_pin(pin_id):
    """A pin that management added is removed. A built-in pin goes back to its original position."""
    db = get_db()
    cur = db.execute("DELETE FROM map_pins WHERE id=?", (pin_id,))
    db.commit()
    if cur.rowcount == 0 and pin_id not in _DEFAULT:
        return _bad("unknown pin", 404)
    return jsonify({"status": "removed" if pin_id not in _DEFAULT else "reset"})
