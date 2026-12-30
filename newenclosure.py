"""Guided setup: add an enclosure, its animals, its map pin and its lamp times in one go,
then show how to connect its monitoring (sensor board, camera)."""
import re

from flask import Blueprint, jsonify, redirect, render_template, request, session

import alerts
import config
import detail
import mappins
from auth import require_role
from db import get_db

bp = Blueprint("newenclosure", __name__)
MAX_ANIMALS = 30
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _bad(message, status=400):
    return jsonify({"error": message}), status


@bp.get("/management/new-enclosure")
def page():
    if session.get("role") != "management":
        return redirect("/login")
    return render_template("newenclosure.html", username=session["username"], role="management", active="enclosures")


@bp.post("/api/management/enclosures/setup")
@require_role("management")
def setup():
    db = get_db()
    data = request.get_json(silent=True) or {}
    enc_in = data.get("enclosure") if isinstance(data.get("enclosure"), dict) else {}
    # ---- check everything first, so nothing is half-created ----
    try:
        f = detail._enclosure_fields(enc_in)
        enclosure_id = detail._make_enclosure_id(db, f["name"], enc_in.get("enclosure_id"))
        lamp_on = (enc_in.get("lamp_on") or "07:00").strip() if isinstance(enc_in.get("lamp_on") or "07:00", str) else ""
        lamp_off = (enc_in.get("lamp_off") or "19:00").strip() if isinstance(enc_in.get("lamp_off") or "19:00", str) else ""
        if not HHMM.match(lamp_on) or not HHMM.match(lamp_off):
            raise ValueError("Lamp times must look like 07:00")
        pin = data.get("pin")
        coords = None
        if pin:
            coords = mappins._coords(pin if isinstance(pin, dict) else {})
        raw_animals = data.get("animals") or []
        if not isinstance(raw_animals, list) or len(raw_animals) > MAX_ANIMALS:
            raise ValueError(f"Add at most {MAX_ANIMALS} animals here. You can add more later.")
        animals = []
        for i, a in enumerate(raw_animals, 1):
            if not isinstance(a, dict):
                raise ValueError(f"Animal {i} is not valid")
            a = dict(a)
            if not a.get("species"):
                a["species"] = f["species"]
            try:
                animals.append(detail._animal_fields(a))
            except ValueError as exc:
                raise ValueError(f"Animal {i}: {exc}") from None
    except ValueError as exc:
        return _bad(str(exc))
    except LookupError as exc:
        return _bad(str(exc), 409)
    # ---- create it all ----
    now = alerts.now_str()
    db.execute("""INSERT INTO enclosures (enclosure_id, name, species, temp_min, temp_max, hum_min, hum_max, capacity)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (enclosure_id, f["name"], f["species"], f["temp_min"], f["temp_max"], f["hum_min"], f["hum_max"], f["capacity"]))
    db.execute("INSERT INTO light_settings (enclosure_id, on_time, off_time) VALUES (?,?,?)", (enclosure_id, lamp_on, lamp_off))
    for a in animals:
        db.execute("""INSERT INTO animals (enclosure_id, name, species, scientific_name, sex, born_on, origin, arrived_on,
                                           fun_fact, notes, visible, updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (enclosure_id, a["name"], a["species"], a["scientific_name"], a["sex"], a["born_on"], a["origin"],
                    a["arrived_on"], a["fun_fact"], a["notes"], a["visible"], session["username"], now))
    if coords:
        db.execute("INSERT OR REPLACE INTO map_pins (id, kind, name, lat, lng, enclosure_id, updated_by, updated_at) "
                   "VALUES (?,?,?,?,?,?,?,?)", (enclosure_id, "enclosure", f["name"], coords[0], coords[1],
                                                enclosure_id, session["username"], now))
    db.commit()
    base = request.host_url.rstrip("/")
    mid_t, mid_h = round((f["temp_min"] + f["temp_max"]) / 2, 1), round((f["hum_min"] + f["hum_max"]) / 2)
    return jsonify({
        "enclosure_id": enclosure_id, "name": f["name"], "animals_added": len(animals), "pinned": bool(coords),
        "monitoring": {
            "server_base": base,
            "board_config": f'#define ENCLOSURE_ID "{enclosure_id}"\n#define SERVER_BASE "{base}"\n#define DEVICE_KEY "YOUR_DEVICE_KEY"',
            "test_reading": (f"curl -X POST {base}/api/device/reading -H \"X-Device-Key: YOUR_DEVICE_KEY\" "
                             f"-H \"Content-Type: application/json\" "
                             f"-d '{{\"enclosure_id\":\"{enclosure_id}\",\"temp\":{mid_t},\"humidity\":{mid_h}}}'"),
            "camera": f"python tools/webcam_sender.py --key YOUR_DEVICE_KEY --enclosure {enclosure_id}",
            "local_only": base.startswith(("http://localhost", "http://127.0.0.1")),
        },
    }), 201
