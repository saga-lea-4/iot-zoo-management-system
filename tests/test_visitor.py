import io
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from PIL import Image  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
import alerts  # noqa: E402
import config  # noqa: E402
import zoomap  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

VID = "abcdef0123456789"
H = {"X-Device-Key": "test-device-key"}


def jpeg():
    b = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 10)).save(b, "JPEG")
    b.seek(0)
    return b


class VisitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.up = tempfile.mkdtemp()
        self.app = create_app(self.tmp.name)
        self.app.config["UPLOAD_DIR"] = self.up
        with self.app.app_context():
            init_db()
            for n, r in (("ravi", "staff"), ("boss", "management")):
                get_db().execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                                 (n, generate_password_hash("pw1"), r))
            get_db().commit()
        self.c = self.app.test_client()
        self.sent = []
        self._o = (alerts.send_telegram, alerts.telegram_configured)
        alerts.send_telegram = lambda t: (self.sent.append(t) or True)
        alerts.telegram_configured = lambda: True

    def tearDown(self):
        alerts.send_telegram, alerts.telegram_configured = self._o
        os.unlink(self.tmp.name)

    def login(self, who="ravi"):
        c = self.app.test_client()
        c.post("/login", data={"username": who, "password": "pw1"})
        return c

    # ---- page and config
    def test_page_is_public(self):
        r = self.c.get("/visit")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Zoo guide", r.data)

    def test_config_has_pins_and_edges_and_hides_archived(self):
        d = self.c.get("/api/public/config").get_json()
        ids = {n["id"] for n in d["nodes"]}
        self.assertTrue({"gate", "reptile", "penguin", "frog", "owl", "restroom", "cafe"} <= ids)
        for a, b in d["edges"]:
            self.assertIn(a, ids)
            self.assertIn(b, ids)
        with self.app.app_context():
            get_db().execute("UPDATE enclosures SET archived_at=? WHERE enclosure_id='owl'", (alerts.now_str(),))
            get_db().commit()
        d = self.c.get("/api/public/config").get_json()
        self.assertNotIn("owl", {n["id"] for n in d["nodes"]})
        for a, b in d["edges"]:
            self.assertNotIn("owl", (a, b))

    def test_every_map_node_is_reachable(self):
        adj = {}
        for a, b in zoomap.EDGES:
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
        seen, todo = set(), ["gate"]
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(adj.get(n, ()))
        self.assertEqual(seen, {n["id"] for n in zoomap.NODES})

    # ---- geofence
    def test_geofence(self):
        inside = self.c.post("/api/public/geofence", json={"lat": config.ZOO_LAT, "lng": config.ZOO_LNG}).get_json()
        self.assertTrue(inside["inside"])
        far = self.c.post("/api/public/geofence", json={"lat": config.ZOO_LAT + 0.05, "lng": config.ZOO_LNG}).get_json()
        self.assertFalse(far["inside"])
        self.assertGreater(far["distance_m"], 4000)
        self.assertEqual(self.c.post("/api/public/geofence", json={"lat": "x"}).status_code, 400)
        self.assertEqual(self.c.post("/api/public/geofence", json={"lat": 999, "lng": 0}).status_code, 400)

    # ---- crowd status
    def test_status_shows_levels_only(self):
        self.c.post("/api/device/crowd", json={"zone_id": "penguin", "count": 36}, headers=H)   # 90% of 40
        d = self.c.get("/api/public/status").get_json()["crowd"]
        self.assertEqual(d["penguin"]["level"], "high")
        self.assertIsNone(d["frog"]["level"])                      # no data yet
        self.assertEqual(set(d["penguin"]), {"level", "percent"})  # nothing else leaks

    # ---- check-in
    def test_checkin_once_per_day(self):
        body = {"visitor_id": VID, "children": 2, "teens": 0, "adults": 2, "seniors": 1}
        self.assertEqual(self.c.post("/api/public/checkin", json=body).get_json()["status"], "checked_in")
        self.assertEqual(self.c.post("/api/public/checkin", json=body).get_json()["status"], "already_checked_in")
        with self.app.app_context():
            row = get_db().execute("SELECT * FROM visits").fetchall()
            self.assertEqual(len(row), 1)
            self.assertEqual((row[0]["children"], row[0]["adults"], row[0]["seniors"]), (2, 2, 1))

    def test_checkin_validation(self):
        bad = [{"visitor_id": VID},                                         # nobody
               {"visitor_id": VID, "adults": -1}, {"visitor_id": VID, "adults": 999},
               {"visitor_id": VID, "adults": "two"}, {"adults": 1}, {"visitor_id": "x", "adults": 1}]
        for b in bad:
            self.assertEqual(self.c.post("/api/public/checkin", json=b).status_code, 400, b)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)

    def test_checkin_feeds_management_overview(self):
        self.c.post("/api/public/checkin", json={"visitor_id": VID, "adults": 3})
        d = self.login("boss").get("/api/management/overview").get_json()
        self.assertIn("visitors", str(d).lower())

    # ---- reports
    def report(self, **kw):
        data = {"visitor_id": VID, "category": "broken", "message": "gate is loose", "enclosure_id": "owl"}
        data.update(kw)
        photo = data.pop("photo", None)
        if photo is not None:
            data["photo"] = (photo, "p.jpg")
        return self.c.post("/api/public/reports", data=data, content_type="multipart/form-data")

    def test_report_saved_and_visible_to_management(self):
        r = self.report(lat="12.9237", lng="77.4989")
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.get_json()["urgent"])
        self.assertEqual(self.sent, [])                          # not urgent: no Telegram
        rows = self.login("boss").get("/api/management/reports").get_json()
        self.assertEqual(rows[0]["category"], "Broken or unsafe")
        self.assertEqual(rows[0]["enclosure"], "Nocturnal House")
        self.assertFalse(rows[0]["urgent"])

    def test_urgent_report_alerts_telegram(self):
        r = self.report(category="animal", message="limping")
        self.assertTrue(r.get_json()["urgent"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Nocturnal House", self.sent[0])
        self.assertIn("limping", self.sent[0])

    def test_report_validation(self):
        self.assertEqual(self.report(category="nonsense").status_code, 400)
        self.assertEqual(self.report(category="other", message="").status_code, 400)
        self.assertEqual(self.report(message="x" * 501).status_code, 400)
        self.assertEqual(self.report(enclosure_id="dragon").status_code, 400)
        self.assertEqual(self.report(visitor_id="bad").status_code, 400)

    def test_report_rate_limit(self):
        for _ in range(5):
            self.assertEqual(self.report().status_code, 201)
        self.assertEqual(self.report().status_code, 429)
        self.assertEqual(self.report(visitor_id="another-visitor-1").status_code, 201)

    def test_report_photo_stored_clean_and_staff_only(self):
        r = self.report(photo=jpeg())
        self.assertEqual(r.status_code, 201)
        rows = self.login("boss").get("/api/management/reports").get_json()
        url = rows[0]["photo_url"]
        self.assertTrue(re.fullmatch(r"/media/reports/[0-9a-f]{32}\.jpg", url))
        self.assertEqual(self.c.get(url).status_code, 404)                 # visitors cannot fetch it
        self.assertEqual(self.login("ravi").get(url).status_code, 200)

    def test_report_photo_must_be_an_image(self):
        r = self.c.post("/api/public/reports", content_type="multipart/form-data",
                        data={"visitor_id": VID, "category": "broken", "photo": (io.BytesIO(b"<script>x</script>"), "a.jpg")})
        self.assertEqual(r.status_code, 400)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM visitor_reports").fetchone()[0], 0)

    def test_staff_can_start_then_resolve(self):
        self.report()
        s = self.login("ravi")
        self.assertEqual(s.post("/api/staff/reports/1/progress").status_code, 200)
        self.assertEqual(s.post("/api/staff/reports/1/progress").status_code, 404)    # already started
        row = self.login("boss").get("/api/management/reports").get_json()[0]
        self.assertTrue(row["in_progress"])
        self.assertEqual(row["handled_by"], "ravi")
        self.assertEqual(s.post("/api/management/reports/1/resolve").status_code, 200)
        self.assertFalse(self.login("boss").get("/api/management/reports").get_json()[0]["in_progress"])
        self.assertEqual(self.c.post("/api/staff/reports/1/progress").status_code, 401)

    def test_staff_report_list_urgent_first_and_login_needed(self):
        self.report(category="dirty", message="spill")
        self.report(category="safety", message="loose cable")
        self.assertEqual(self.c.get("/api/staff/reports").status_code, 401)
        rows = self.login("ravi").get("/api/staff/reports").get_json()
        self.assertEqual([r["urgent"] for r in rows], [True, False])
        self.assertEqual(rows[0]["category"], "Safety hazard")
        self.login("boss").post("/api/management/reports/1/resolve")
        self.assertEqual(len(self.login("ravi").get("/api/staff/reports").get_json()), 1)

    # ---- phone SOS
    def test_phone_sos_flow(self):
        r = self.c.post("/api/public/sos", json={"visitor_id": VID, "lat": config.ZOO_LAT, "lng": config.ZOO_LNG})
        self.assertEqual(r.get_json()["status"], "received")
        eid = r.get_json()["event_id"]
        self.assertEqual(len(self.sent), 1)
        self.assertIn("visitor's phone near", self.sent[0])
        again = self.c.post("/api/public/sos", json={"visitor_id": VID})
        self.assertEqual(again.get_json()["status"], "already_active")
        self.assertEqual(len(self.sent), 1)
        staff = self.login("ravi")
        ev = staff.get("/api/staff/sos").get_json()["events"][0]
        self.assertEqual(ev["source"], "phone")
        self.assertIn("visitor's phone", ev["location_name"])
        self.assertEqual(self.c.get(f"/api/public/sos/{eid}?visitor_id={VID}").get_json()["status"], "open")
        self.assertEqual(staff.post(f"/api/staff/sos/{eid}/ack").status_code, 200)
        self.assertEqual(self.c.get(f"/api/public/sos/{eid}?visitor_id={VID}").get_json()["status"], "acknowledged")
        self.assertEqual(self.c.get(f"/api/public/sos/{eid}?visitor_id=someoneelse12").status_code, 404)
        self.assertEqual(staff.post(f"/api/staff/sos/{eid}/resolve", json={}).status_code, 200)

    def test_phone_sos_without_location_still_alerts(self):
        r = self.c.post("/api/public/sos", json={"visitor_id": VID})
        self.assertEqual(r.status_code, 200)
        self.assertIn("location unknown", self.sent[0])

    def test_phone_sos_repeats_when_unanswered(self):
        import sos
        self.c.post("/api/public/sos", json={"visitor_id": VID})
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE sos_events SET last_notified_at='2000-01-01 00:00:00'")
            db.commit()
            sos.escalate(db)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("UNANSWERED", self.sent[1])

    def test_phone_sos_limit(self):
        import sos
        for i in range(3):
            self.c.post("/api/public/sos", json={"visitor_id": VID})
            with self.app.app_context():
                db = get_db()
                db.execute("UPDATE sos_events SET status='resolved'")
                db.commit()
        self.assertEqual(self.c.post("/api/public/sos", json={"visitor_id": VID}).status_code, 429)

    # ---- the page script only calls things that exist
    def test_script_endpoints_exist(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "visitor.js")) as f:
            js = f.read()
        urls = set(re.findall(r"'(/api/public/[a-z/]+)", js))
        rules = {r.rule for r in self.app.url_map.iter_rules()}
        for u in urls:
            self.assertTrue(any(r == u or r.startswith(u) for r in rules), u)


if __name__ == "__main__":
    unittest.main()


class _AnimalFacts:
    def test_visitors_see_scientific_name_age_and_time_at_zoo(self):
        rows = self.c.get("/api/public/enclosures/reptile/animals").get_json()
        iggy = next(a for a in rows if a["name"] == "Iggy")
        self.assertEqual(iggy["scientific_name"], "Iguana iguana")
        self.assertTrue(iggy["age"])
        self.assertEqual(iggy["arrived_on"], "2021-09-01")
        self.assertTrue(iggy["time_at_zoo"])
        self.assertNotIn("notes", iggy)

    def test_staff_can_save_a_scientific_name(self):
        c = self.login()
        r = c.post("/api/staff/enclosures/owl/animals", json={"name": "Hedwig", "species": "Snowy owl",
                   "scientific_name": "  Bubo scandiacus ", "born_on": "2022-02-01", "arrived_on": "2022-06-01"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["scientific_name"], "Bubo scandiacus")
        r = c.patch("/api/staff/animals/%d" % r.get_json()["id"], json={"scientific_name": "x" * 81})
        self.assertEqual(r.status_code, 400)


VisitorTest.test_visitors_see_scientific_name_age_and_time_at_zoo = _AnimalFacts.test_visitors_see_scientific_name_age_and_time_at_zoo
VisitorTest.test_staff_can_save_a_scientific_name = _AnimalFacts.test_staff_can_save_a_scientific_name


class _MapPins:
    def test_management_adds_moves_and_removes_pins(self):
        boss = self.login("boss")
        mid = boss.get("/api/management/pins").get_json()
        self.assertEqual(mid["unpinned_enclosures"], [])
        # a brand-new enclosure has no pin yet
        r = boss.post("/api/staff/enclosures", json={"name": "Lion Den", "species": "Lion", "temp_min": 15,
                      "temp_max": 30, "hum_min": 30, "hum_max": 70, "capacity": 20})
        self.assertEqual(r.status_code, 201)
        lion = r.get_json()["enclosure_id"]
        cfg = self.c.get("/api/public/config").get_json()
        self.assertNotIn(lion, {n["id"] for n in cfg["nodes"]})
        self.assertEqual([e["id"] for e in boss.get("/api/management/pins").get_json()["unpinned_enclosures"]], [lion])
        c0 = boss.get("/api/management/pins").get_json()["centre"]
        r = boss.post("/api/management/pins", json={"kind": "enclosure", "enclosure_id": lion,
                      "lat": c0["lat"] + 0.0004, "lng": c0["lng"] + 0.0003})
        self.assertEqual(r.status_code, 201)
        cfg = self.c.get("/api/public/config").get_json()
        node = next(n for n in cfg["nodes"] if n["id"] == lion)
        self.assertEqual(node["name"], "Lion Den")
        self.assertTrue(30 < node["y"] < 60 and 20 < node["x"] < 45)
        self.assertTrue(any(lion in e for e in cfg["edges"]))                      # it is connected to a walkway
        self.assertEqual(boss.post("/api/management/pins", json={"kind": "enclosure", "enclosure_id": lion,
                         "lat": c0["lat"], "lng": c0["lng"]}).status_code, 409)
        # a new cafe, then move it, then remove it
        r = boss.post("/api/management/pins", json={"kind": "food", "name": "Lake Cafe", "lat": c0["lat"] - 0.0005, "lng": c0["lng"]})
        pid = r.get_json()["id"]
        self.assertTrue(any(n["id"] == pid and n["kind"] == "food" for n in self.c.get("/api/public/config").get_json()["nodes"]))
        self.assertEqual(boss.patch("/api/management/pins/" + pid, json={"lat": c0["lat"] - 0.0006, "lng": c0["lng"]}).status_code, 200)
        self.assertEqual(boss.delete("/api/management/pins/" + pid).status_code, 200)
        self.assertFalse(any(n["id"] == pid for n in self.c.get("/api/public/config").get_json()["nodes"]))

    def test_moving_a_builtin_pin_can_be_reset(self):
        boss = self.login("boss")
        c0 = boss.get("/api/management/pins").get_json()["centre"]
        boss.patch("/api/management/pins/cafe", json={"lat": c0["lat"], "lng": c0["lng"]})
        cafe = next(n for n in self.c.get("/api/public/config").get_json()["nodes"] if n["id"] == "cafe")
        self.assertAlmostEqual(cafe["x"], 0, delta=1)
        boss.delete("/api/management/pins/cafe")
        cafe = next(n for n in self.c.get("/api/public/config").get_json()["nodes"] if n["id"] == "cafe")
        self.assertEqual((cafe["x"], cafe["y"]), (115, -150))

    def test_only_management_and_sensible_input(self):
        self.assertEqual(self.c.get("/api/management/pins").status_code, 401)
        self.assertEqual(self.login("ravi").get("/api/management/pins").status_code, 403)
        boss = self.login("boss")
        c0 = boss.get("/api/management/pins").get_json()["centre"]
        self.assertEqual(boss.post("/api/management/pins", json={"kind": "food", "name": "X", "lat": c0["lat"] + 1, "lng": c0["lng"]}).status_code, 400)
        self.assertEqual(boss.post("/api/management/pins", json={"kind": "food", "name": " ", "lat": c0["lat"], "lng": c0["lng"]}).status_code, 400)
        self.assertEqual(boss.patch("/api/management/pins/plaza", json={"lat": c0["lat"], "lng": c0["lng"]}).status_code, 400)
        self.assertEqual(boss.get("/management/map").status_code, 200)
        self.assertEqual(self.login("ravi").get("/management/map").status_code, 302)


for _n in ("test_management_adds_moves_and_removes_pins", "test_moving_a_builtin_pin_can_be_reset", "test_only_management_and_sensible_input"):
    setattr(VisitorTest, _n, getattr(_MapPins, _n))


class _Setup:
    def test_guided_setup_creates_everything_at_once(self):
        boss = self.login("boss")
        c0 = boss.get("/api/management/pins").get_json()["centre"]
        r = boss.post("/api/management/enclosures/setup", json={
            "enclosure": {"name": "Lion Den", "species": "African lion", "temp_min": 15, "temp_max": 30, "hum_min": 30,
                          "hum_max": 70, "capacity": 20, "lamp_on": "06:30", "lamp_off": "18:00"},
            "animals": [{"name": "Simba", "scientific_name": "Panthera leo", "sex": "male", "born_on": "2020-01-01",
                         "arrived_on": "2021-02-02", "origin": "Zoo-bred", "fun_fact": "Roars carry 8 km."}, {"name": ""}][:1],
            "pin": {"lat": c0["lat"] + 0.0004, "lng": c0["lng"] + 0.0003}})
        self.assertEqual(r.status_code, 201, r.data)
        d = r.get_json()
        eid = d["enclosure_id"]
        self.assertEqual((d["animals_added"], d["pinned"]), (1, True))
        self.assertIn(f'ENCLOSURE_ID "{eid}"', d["monitoring"]["board_config"])
        self.assertIn(f"--enclosure {eid}", d["monitoring"]["camera"])
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT on_time, off_time FROM light_settings WHERE enclosure_id=?", (eid,)).fetchone()[:], ("06:30", "18:00"))
            self.assertEqual(db.execute("SELECT scientific_name FROM animals WHERE enclosure_id=?", (eid,)).fetchone()[0], "Panthera leo")
        self.assertTrue(any(n["id"] == eid for n in self.c.get("/api/public/config").get_json()["nodes"]))
        # a device can report for it straight away
        self.assertEqual(self.c.post("/api/device/reading", json={"enclosure_id": eid, "temp": 22, "humidity": 50}, headers=H).status_code, 200)

    def test_guided_setup_creates_nothing_when_something_is_wrong(self):
        boss = self.login("boss")
        bad = boss.post("/api/management/enclosures/setup", json={
            "enclosure": {"name": "Tiger Den", "temp_min": 15, "temp_max": 30, "hum_min": 30, "hum_max": 70, "capacity": 20},
            "animals": [{"name": "Ok"}, {"name": "Bad", "born_on": "not a date"}]})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Animal 2", bad.get_json()["error"])
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM enclosures WHERE name='Tiger Den'").fetchone())
        self.assertEqual(self.login("ravi").post("/api/management/enclosures/setup", json={}).status_code, 403)
        self.assertEqual(boss.get("/management/new-enclosure").status_code, 200)


for _n in ("test_guided_setup_creates_everything_at_once", "test_guided_setup_creates_nothing_when_something_is_wrong"):
    setattr(VisitorTest, _n, getattr(_Setup, _n))
