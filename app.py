import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from flask import Flask, jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash

import alerts
import config
import counter
import crowd
import detail
import lighting
import management
import sos
import mappins
import newenclosure
import visitor
from auth import require_device_key, require_role
from db import close_db, get_db


def create_app(database=None, background=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = config.SECRET_KEY
    app.config["DATABASE"] = database or config.DATABASE
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=config.SESSION_HOURS)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["UPLOAD_DIR"] = config.UPLOAD_DIR
    app.config["MAX_CONTENT_LENGTH"] = 4_000_000          # no request body is ever larger than this
    app.teardown_appcontext(close_db)
    app.register_blueprint(detail.bp)
    app.register_blueprint(management.bp)
    app.register_blueprint(visitor.bp)
    app.register_blueprint(mappins.bp)
    app.register_blueprint(newenclosure.bp)

    @app.errorhandler(413)
    def too_large(_exc):
        return jsonify({"error": "That upload is too large"}), 413

    @app.errorhandler(sqlite3.OperationalError)
    def database_out_of_date(exc):
        # Most often: new code was copied over but 'python manage.py init-db' was not run yet.
        print("[database error]", exc)
        if request.path.startswith("/api/"):
            return jsonify({"error": "The database is out of date. Stop the server, run "
                                     "'python manage.py init-db', then start it again."}), 503
        raise exc

    # The SOS repeat-alert loop starts on the first request of a real server run
    # (not in tests, which pass their own database).
    if background is None:
        background = database is None
    if background:
        started = []

        @app.before_request
        def _start_background_loop():
            if not started:
                started.append(True)
                threading.Thread(target=sos.escalation_loop, args=(app.config["DATABASE"],),
                                 daemon=True).start()

    # ---------- public ----------
    @app.get("/")
    def home():
        return redirect("/login")

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            row = get_db().execute(
                "SELECT * FROM users WHERE username = ?",
                (request.form.get("username", ""),),
            ).fetchone()
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session.clear()
                session.permanent = True          # applies the 10-hour lifetime
                session["user_id"] = row["user_id"]
                session["username"] = row["username"]
                session["role"] = row["role"]
                return redirect("/management" if row["role"] == "management" else "/staff")
            # same message whether the username or the password was wrong
            return render_template("login.html", error="Wrong username or password"), 401
        return render_template("login.html", error=None)

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect("/login")

    # ---------- pages (placeholders until the dashboards are built) ----------
    @app.get("/staff")
    def staff_page():
        if session.get("role") not in ("staff", "management"):
            return redirect("/login")
        return render_template("staff.html", username=session["username"], role=session["role"])


    # ---------- device API (ESP32 nodes) ----------
    @app.post("/api/device/reading")
    @require_device_key
    def device_reading():
        data = request.get_json(silent=True) or {}
        enclosure_id = data.get("enclosure_id")
        try:
            temp = float(data["temp"])
            humidity = float(data["humidity"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "temp and humidity must be numbers"}), 400
        if not (-40 <= temp <= 80 and 0 <= humidity <= 100):
            return jsonify({"error": "reading out of sensor range"}), 400
        db = get_db()
        enc = db.execute("SELECT * FROM enclosures WHERE enclosure_id = ? AND archived_at IS NULL",
                         (enclosure_id,)).fetchone()
        if enc is None:
            return jsonify({"error": "unknown enclosure"}), 404
        db.execute("INSERT INTO readings (enclosure_id, temp, humidity) VALUES (?, ?, ?)",
                   (enclosure_id, temp, humidity))
        db.commit()
        alerts.check_environment(db, enc, temp, humidity)     # Step 2
        return jsonify({"status": "stored"})

    @app.post("/api/device/readings")
    @require_device_key
    def device_readings():
        """Many readings at once from the gateway, each with the time it was measured (UTC seconds).
        Used for live data and to catch up after an outage. Sending the same batch twice is safe.
        Bad items are skipped, so one of them can never block the gateway's queue."""
        items = (request.get_json(silent=True) or {}).get("readings")
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            return jsonify({"error": "readings must be a list of 1 to 100 items"}), 400
        db = get_db()
        now = alerts.utcnow()
        known = {r["enclosure_id"]: r for r in
                 db.execute("SELECT * FROM enclosures WHERE archived_at IS NULL")}
        stored = duplicates = skipped = 0
        newest = {}
        for item in items:
            try:
                enc = known[item["enclosure_id"]]
                temp, humidity = float(item["temp"]), float(item["humidity"])
                at = datetime.fromtimestamp(int(item["utc"]), timezone.utc).replace(tzinfo=None)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                skipped += 1
                continue
            if not (-40 <= temp <= 80 and 0 <= humidity <= 100
                    and now - timedelta(days=7) <= at <= now + timedelta(minutes=5)):
                skipped += 1
                continue
            eid, stamp = enc["enclosure_id"], at.strftime(alerts.FMT)
            if db.execute("SELECT 1 FROM readings WHERE enclosure_id=? AND recorded_at=?", (eid, stamp)).fetchone():
                duplicates += 1
                continue
            db.execute("INSERT INTO readings (enclosure_id, temp, humidity, recorded_at) VALUES (?,?,?,?)",
                       (eid, temp, humidity, stamp))
            stored += 1
            if eid not in newest or at > newest[eid][0]:
                newest[eid] = (at, enc, temp, humidity)
        db.commit()
        # Old readings are history: only a current one may open or close an alert.
        for at, enc, temp, humidity in newest.values():
            if (now - at).total_seconds() <= config.STALE_SECONDS:
                alerts.check_environment(db, enc, temp, humidity)
        return jsonify({"status": "stored", "stored": stored, "duplicates": duplicates, "skipped": skipped})

    # ---------- staff API ----------
    @app.get("/api/staff/enclosures/status")
    @require_role("staff", "management")
    def enclosure_status():
        db = get_db()
        active = {}
        for a in db.execute("SELECT enclosure_id, alert_type FROM alerts WHERE resolved_at IS NULL"):
            active.setdefault(a["enclosure_id"], []).append(a["alert_type"])
        rows = db.execute("""
            SELECT e.*, r.temp, r.humidity, r.recorded_at
            FROM enclosures e
            LEFT JOIN readings r ON r.id = (
                SELECT id FROM readings WHERE enclosure_id = e.enclosure_id
                ORDER BY recorded_at DESC, id DESC LIMIT 1)
            WHERE e.archived_at IS NULL
            ORDER BY e.name""").fetchall()
        result = []
        for r in rows:
            has = r["temp"] is not None
            age = alerts.age_seconds(r["recorded_at"])
            result.append({
                "enclosure_id": r["enclosure_id"], "name": r["name"], "species": r["species"],
                "temp": r["temp"], "humidity": r["humidity"], "last_seen": r["recorded_at"],
                "age_seconds": age,
                "stale": age is None or age > config.STALE_SECONDS,
                "temp_ok": has and r["temp_min"] <= r["temp"] <= r["temp_max"],
                "humidity_ok": has and r["hum_min"] <= r["humidity"] <= r["hum_max"],
                "safe_temp": [r["temp_min"], r["temp_max"]],
                "safe_humidity": [r["hum_min"], r["hum_max"]],
                "active_alerts": active.get(r["enclosure_id"], []),
            })
        return jsonify(result)

    @app.get("/api/staff/alerts")
    @require_role("staff", "management")
    def active_alerts():
        rows = get_db().execute("""
            SELECT a.id, a.enclosure_id, e.name, a.alert_type, a.value, a.triggered_at
            FROM alerts a JOIN enclosures e ON e.enclosure_id = a.enclosure_id
            WHERE a.resolved_at IS NULL AND e.archived_at IS NULL ORDER BY a.triggered_at DESC""").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["since_seconds"] = alerts.age_seconds(d["triggered_at"])
            out.append(d)
        return jsonify(out)

    @app.get("/api/staff/alerts/summary")
    @require_role("staff", "management")
    def alerts_summary():
        n = get_db().execute("SELECT COUNT(*) FROM alerts WHERE resolved_at IS NULL").fetchone()[0]
        return jsonify({"total": n})

    # ---------- crowd counting (Step 6) ----------
    def _zone_or_404(db, zone_id):
        return db.execute("SELECT * FROM enclosures WHERE enclosure_id = ? AND archived_at IS NULL",
                          (zone_id,)).fetchone()

    @app.post("/api/device/camera/<zone_id>")
    @require_device_key
    def device_camera(zone_id):
        """Body = one raw JPEG (what an ESP32-CAM posts). Counted in memory, then discarded."""
        db = get_db()
        if _zone_or_404(db, zone_id) is None:
            return jsonify({"error": "unknown zone"}), 404
        if request.content_length and request.content_length > config.MAX_FRAME_BYTES:
            return jsonify({"error": "image too large"}), 413
        data = request.get_data()
        if not data:
            return jsonify({"error": "empty body"}), 400
        if len(data) > config.MAX_FRAME_BYTES:
            return jsonify({"error": "image too large"}), 413
        count_fn = app.config.get("COUNTER") or counter.count_people
        try:
            n = count_fn(data)
        except counter.CounterUnavailable as exc:
            return jsonify({"error": str(exc)}), 503
        except ValueError:
            return jsonify({"error": "not a readable image"}), 400
        except Exception as exc:                    # a bug or a broken OpenCV install: say what it was
            import traceback
            traceback.print_exc()
            return jsonify({"error": f"The picture counter failed: {type(exc).__name__}: {exc}"}), 500
        if config.SAVE_DEBUG_FRAMES:
            import os
            os.makedirs("debug_frames", exist_ok=True)
            with open(os.path.join("debug_frames", f"{zone_id}.jpg"), "wb") as f:
                f.write(data)
        detector = app.config.get("COUNTER_NAME") or counter.detector_name()
        value = crowd.record(db, zone_id, n, "camera")
        print(f"[camera] {zone_id}: {n} people counted by {detector}")
        return jsonify({"status": "counted", "count": n, "smoothed": value, "detector": detector})

    @app.post("/api/device/crowd")
    @require_device_key
    def device_crowd():
        """A count sent directly as JSON (simulators, or a counter running on another machine)."""
        data = request.get_json(silent=True) or {}
        try:
            n = int(data["count"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "count must be a whole number"}), 400
        if not (0 <= n <= 10000):
            return jsonify({"error": "count out of range"}), 400
        db = get_db()
        if _zone_or_404(db, data.get("zone_id")) is None:
            return jsonify({"error": "unknown zone"}), 404
        value = crowd.record(db, data["zone_id"], n, "manual")
        return jsonify({"status": "stored", "smoothed": value})

    @app.get("/api/staff/crowd")
    @require_role("staff", "management")
    def staff_crowd():
        try:
            return jsonify(crowd.overview(get_db()))
        except sqlite3.OperationalError:
            return jsonify({"error": "The database is out of date. Stop the server, run "
                                     "'python manage.py init-db', then start it again."}), 503

    # ---------- lighting (Step 4) ----------
    def expire_overrides(db):
        """Manual overrides return to Auto after OVERRIDE_HOURS."""
        now = alerts.now_str()
        for r in db.execute("SELECT enclosure_id FROM light_settings WHERE mode != 'auto' "
                            "AND override_until IS NOT NULL AND override_until <= ?", (now,)).fetchall():
            db.execute("UPDATE light_settings SET mode='auto', override_until=NULL WHERE enclosure_id=?",
                       (r["enclosure_id"],))
            db.execute("INSERT INTO light_log (enclosure_id, changed_by, action, at) VALUES (?,?,?,?)",
                       (r["enclosure_id"], "system", "override expired, back to auto", now))
        db.commit()

    def log_light(db, enclosure_id, who, action):
        db.execute("INSERT INTO light_log (enclosure_id, changed_by, action, at) VALUES (?,?,?,?)",
                   (enclosure_id, who, action, alerts.now_str()))

    @app.get("/api/staff/lighting")
    @require_role("staff", "management")
    def staff_lighting():
        db = get_db()
        expire_overrides(db)
        now_min = lighting.local_minutes()
        faults = {r["enclosure_id"] for r in db.execute(
            "SELECT enclosure_id FROM alerts WHERE alert_type='light_fault' AND resolved_at IS NULL")}
        rows = db.execute("""SELECT e.enclosure_id, e.name, l.* FROM light_settings l
                             JOIN enclosures e ON e.enclosure_id = l.enclosure_id
                             WHERE e.archived_at IS NULL
                             ORDER BY e.name""").fetchall()
        out = []
        for r in rows:
            age = alerts.age_seconds(r["last_seen"])
            left = None
            if r["mode"] != "auto" and r["override_until"]:
                left = max(0, int((datetime.strptime(r["override_until"], alerts.FMT)
                                   - alerts.utcnow()).total_seconds() // 60))
            out.append({
                "enclosure_id": r["enclosure_id"], "name": r["name"],
                "on_time": r["on_time"], "off_time": r["off_time"], "mode": r["mode"],
                "override_minutes_left": left,
                "scheduled_on": lighting.should_be_on(now_min, r["on_time"], r["off_time"]),
                "desired_on": lighting.desired_on(r["mode"], r["on_time"], r["off_time"], now_min),
                "actual_state": r["actual_state"],
                "offline": age is None or age > config.LIGHT_OFFLINE_SECONDS,
                "fault": r["enclosure_id"] in faults,
            })
        return jsonify(out)

    @app.post("/api/staff/lighting/<enclosure_id>/mode")
    @require_role("staff", "management")
    def set_light_mode(enclosure_id):
        mode = (request.get_json(silent=True) or {}).get("mode")
        if mode not in ("auto", "force_on", "force_off"):
            return jsonify({"error": "mode must be auto, force_on or force_off"}), 400
        db = get_db()
        if not db.execute("SELECT 1 FROM light_settings WHERE enclosure_id=?", (enclosure_id,)).fetchone():
            return jsonify({"error": "unknown enclosure"}), 404
        until = None if mode == "auto" else (
            alerts.utcnow() + timedelta(hours=config.OVERRIDE_HOURS)).strftime(alerts.FMT)
        db.execute("UPDATE light_settings SET mode=?, override_until=? WHERE enclosure_id=?",
                   (mode, until, enclosure_id))
        log_light(db, enclosure_id, session["username"], f"mode {mode}")
        db.commit()
        return jsonify({"status": "ok", "mode": mode})

    @app.post("/api/staff/lighting/<enclosure_id>/schedule")
    @require_role("staff", "management")
    def set_light_schedule(enclosure_id):
        data = request.get_json(silent=True) or {}
        on_time, off_time = data.get("on_time"), data.get("off_time")
        if not (lighting.valid_hhmm(on_time) and lighting.valid_hhmm(off_time)):
            return jsonify({"error": "times must look like 07:30"}), 400
        if on_time == off_time:
            return jsonify({"error": "on and off times must differ"}), 400
        db = get_db()
        if not db.execute("SELECT 1 FROM light_settings WHERE enclosure_id=?", (enclosure_id,)).fetchone():
            return jsonify({"error": "unknown enclosure"}), 404
        db.execute("UPDATE light_settings SET on_time=?, off_time=? WHERE enclosure_id=?",
                   (on_time, off_time, enclosure_id))
        log_light(db, enclosure_id, session["username"], f"schedule {on_time}-{off_time}")
        db.commit()
        return jsonify({"status": "ok"})

    @app.get("/api/staff/lighting/log")
    @require_role("staff", "management")
    def light_log():
        rows = get_db().execute("""SELECT l.at, e.name, l.changed_by, l.action FROM light_log l
                                   JOIN enclosures e ON e.enclosure_id = l.enclosure_id
                                   ORDER BY l.id DESC LIMIT 20""").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/device/light/<enclosure_id>")
    @require_device_key
    def device_light(enclosure_id):
        data = request.get_json(silent=True) or {}
        state = data.get("state")
        if state not in ("on", "off"):
            return jsonify({"error": "state must be on or off"}), 400
        ldr_dark = bool(data.get("ldr_dark", False))
        db = get_db()
        enc = db.execute("SELECT * FROM enclosures WHERE enclosure_id=? AND archived_at IS NULL",
                         (enclosure_id,)).fetchone()
        if enc is None or not db.execute("SELECT 1 FROM light_settings WHERE enclosure_id=?",
                                         (enclosure_id,)).fetchone():
            return jsonify({"error": "unknown enclosure"}), 404
        expire_overrides(db)
        db.execute("UPDATE light_settings SET actual_state=?, last_seen=? WHERE enclosure_id=?",
                   (state, alerts.now_str(), enclosure_id))
        db.commit()
        if state == "on" and ldr_dark:           # lit but dark: the lamp may have failed
            alerts.open_alert(db, enc, "light_fault", 1,
                              f"\u26a0\ufe0f {enc['name']}: the light is on but the room is dark, the lamp may have failed",
                              f"\u26a0\ufe0f Still a possible lamp fault in {enc['name']}")
        elif state == "on":
            alerts.close_alert(db, enc, "light_fault", f"\u2705 {enc['name']}: the lamp is working again")
        row = db.execute("SELECT on_time, off_time, mode FROM light_settings WHERE enclosure_id=?",
                         (enclosure_id,)).fetchone()
        return jsonify(dict(row))

    # ---------- SOS (Step 5) ----------
    def _post_or_404(db, post_id):
        return db.execute("SELECT * FROM sos_posts WHERE post_id=?", (post_id,)).fetchone()

    @app.post("/api/device/sos")
    @require_device_key
    def device_sos():
        db = get_db()
        post = _post_or_404(db, (request.get_json(silent=True) or {}).get("post_id"))
        if post is None:
            return jsonify({"error": "unknown post"}), 404
        sos.heartbeat(db, post)
        event_id, created = sos.create_event(db, post)
        return jsonify({"status": "received" if created else "already_active", "event_id": event_id})

    @app.post("/api/device/sos/<post_id>/poll")
    @require_device_key
    def device_sos_poll(post_id):
        db = get_db()
        post = _post_or_404(db, post_id)
        if post is None:
            return jsonify({"error": "unknown post"}), 404
        sos.heartbeat(db, post)
        ev = sos.open_event_for(db, post_id)
        return jsonify({"state": ev["status"] if ev else "none", "event_id": ev["id"] if ev else None})

    @app.get("/api/staff/sos")
    @require_role("staff", "management")
    def staff_sos():
        return jsonify(sos.overview(get_db()))

    @app.post("/api/staff/sos/<int:event_id>/ack")
    @require_role("staff", "management")
    def staff_sos_ack(event_id):
        result = sos.acknowledge(get_db(), event_id, session["username"])
        if result == "missing":
            return jsonify({"error": "unknown SOS"}), 404
        if result == "already":
            return jsonify({"error": "already acknowledged"}), 409
        return jsonify({"status": "ok"})

    @app.post("/api/staff/sos/<int:event_id>/resolve")
    @require_role("staff", "management")
    def staff_sos_resolve(event_id):
        false_alarm = bool((request.get_json(silent=True) or {}).get("false_alarm"))
        result = sos.resolve(get_db(), event_id, session["username"], false_alarm)
        if result == "missing":
            return jsonify({"error": "unknown SOS"}), 404
        if result == "already":
            return jsonify({"error": "already closed"}), 409
        return jsonify({"status": "ok"})

    return app


app = create_app()
