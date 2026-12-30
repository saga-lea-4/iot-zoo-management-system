import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from werkzeug.security import generate_password_hash  # noqa: E402
import alerts  # noqa: E402
import counter  # noqa: E402
import crowd  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


class CrowdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            init_db()
            get_db().execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                             ("ravi", generate_password_hash("pw1"), "staff"))
            get_db().commit()
        self.client = self.app.test_client()
        self.sent = []
        self._orig = alerts.send_telegram
        self._orig_cfg = alerts.telegram_configured
        alerts.send_telegram = lambda text: (self.sent.append(text) or True)
        alerts.telegram_configured = lambda: True
        self.next_count = 0
        self.app.config["COUNTER"] = lambda data: self.next_count      # fake detector
        self.client.post("/login", data={"username": "ravi", "password": "pw1"})

    def tearDown(self):
        alerts.send_telegram = self._orig
        alerts.telegram_configured = self._orig_cfg
        os.unlink(self.tmp.name)

    def sql(self, query, args=()):
        con = sqlite3.connect(self.tmp.name)
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def frame(self, zone, n, key=True):
        self.next_count = n
        return self.client.post(f"/api/device/camera/{zone}", data=b"fake-jpeg-bytes",
                                headers=H if key else {})

    def crowd_row(self, zone):
        return next(r for r in self.client.get("/api/staff/crowd").get_json() if r["zone_id"] == zone)

    # ---- levels ----
    def test_levels(self):
        self.assertEqual(crowd.level_for(5, 40), "low")        # 12%
        self.assertEqual(crowd.level_for(15, 40), "low")       # 37.5%
        self.assertEqual(crowd.level_for(16, 40), "medium")    # 40%
        self.assertEqual(crowd.level_for(29, 40), "medium")    # 72.5%
        self.assertEqual(crowd.level_for(30, 40), "high")      # 75%
        self.assertEqual(crowd.level_for(60, 40), "high")      # over capacity
        self.assertEqual(crowd.level_for(3, 0), "low")         # no capacity set

    # ---- camera route ----
    def test_camera_needs_device_key(self):
        self.assertEqual(self.frame("penguin", 5, key=False).status_code, 403)

    def test_camera_unknown_zone(self):
        r = self.client.post("/api/device/camera/nowhere", data=b"x", headers=H)
        self.assertEqual(r.status_code, 404)

    def test_camera_empty_body(self):
        r = self.client.post("/api/device/camera/penguin", data=b"", headers=H)
        self.assertEqual(r.status_code, 400)

    def test_camera_too_large(self):
        r = self.client.post("/api/device/camera/penguin", data=b"x" * 2_500_000, headers=H)
        self.assertEqual(r.status_code, 413)

    def test_camera_stores_count(self):
        r = self.frame("penguin", 12)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["count"], 12)
        self.assertEqual(self.sql("SELECT count, source FROM crowd_counts"), [(12, "camera")])

    def test_unreadable_image_is_400(self):
        def bad(data):
            raise ValueError("not a readable image")
        self.app.config["COUNTER"] = bad
        r = self.client.post("/api/device/camera/penguin", data=b"junk", headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM crowd_counts"), [(0,)])

    def test_counter_crash_gives_readable_500(self):
        def boom(data):
            raise RuntimeError("something broke")
        self.app.config["COUNTER"] = boom
        r = self.client.post("/api/device/camera/penguin", data=b"junk", headers=H)
        self.assertEqual(r.status_code, 500)
        self.assertIn("RuntimeError: something broke", r.get_json()["error"])

    def test_counter_unavailable_is_503(self):
        def missing(data):
            raise counter.CounterUnavailable("OpenCV is not installed.")
        self.app.config["COUNTER"] = missing
        r = self.client.post("/api/device/camera/penguin", data=b"junk", headers=H)
        self.assertEqual(r.status_code, 503)

    def test_pictures_are_not_saved(self):
        before = set(os.listdir("."))
        self.frame("penguin", 3)
        self.assertEqual(set(os.listdir(".")), before)

    # ---- manual count route ----
    def test_source_is_reported(self):
        self.client.post("/api/device/crowd", json={"zone_id": "owl", "count": 4}, headers=H)
        self.frame("penguin", 8)
        self.assertEqual(self.crowd_row("owl")["source"], "manual")
        self.assertEqual(self.crowd_row("penguin")["source"], "camera")
        self.assertIn("detector", self.frame("penguin", 8).get_json())

    def test_manual_count(self):
        r = self.client.post("/api/device/crowd", json={"zone_id": "owl", "count": 4}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.crowd_row("owl")["count"], 4)

    def test_manual_count_rejects_bad_input(self):
        for body in ({"zone_id": "owl"}, {"zone_id": "owl", "count": "many"},
                     {"zone_id": "owl", "count": -1}, {"zone_id": "owl", "count": 99999}):
            self.assertEqual(self.client.post("/api/device/crowd", json=body, headers=H).status_code, 400)
        self.assertEqual(self.client.post("/api/device/crowd", json={"zone_id": "zz", "count": 1},
                                          headers=H).status_code, 404)

    # ---- smoothing ----
    def test_median_of_last_three(self):
        for n in (10, 30, 10):          # one wild frame is ignored
            self.frame("penguin", n)
        self.assertEqual(self.crowd_row("penguin")["count"], 10)

    def test_stale_counts_are_flagged(self):
        self.frame("penguin", 10)
        old = (alerts.utcnow() - timedelta(seconds=600)).strftime(alerts.FMT)
        self.sql("UPDATE crowd_counts SET recorded_at=?", (old,))
        row = self.crowd_row("penguin")
        self.assertTrue(row["stale"])
        self.assertIsNone(row["count"])

    def test_no_data_yet(self):
        row = self.crowd_row("frog")
        self.assertIsNone(row["count"])
        self.assertTrue(row["stale"])

    # ---- overcrowding alert ----
    def open_alerts(self, zone="penguin"):
        return self.sql("SELECT COUNT(*) FROM alerts WHERE enclosure_id=? AND alert_type='overcrowding' "
                        "AND resolved_at IS NULL", (zone,))[0][0]

    def test_alert_opens_once_and_clears_with_hysteresis(self):
        for _ in range(3):
            self.frame("penguin", 36)                      # 90% of 40
        self.assertEqual(self.open_alerts(), 1)
        self.assertEqual(len([m for m in self.sent if "crowded" in m]), 1)    # one message, not three
        for _ in range(3):
            self.frame("penguin", 28)                      # 70%: below high, above clear (65%)
        self.assertEqual(self.open_alerts(), 1)            # still open: no flapping
        for _ in range(3):
            self.frame("penguin", 20)                      # 50%
        self.assertEqual(self.open_alerts(), 0)
        self.assertTrue(any("no longer crowded" in m for m in self.sent))

    def test_single_spike_does_not_alert(self):
        for n in (10, 10, 38):
            self.frame("penguin", n)
        self.assertEqual(self.open_alerts(), 0)

    def test_alert_appears_in_staff_alert_list(self):
        for _ in range(3):
            self.frame("owl", 19)
        types = [a["alert_type"] for a in self.client.get("/api/staff/alerts").get_json()]
        self.assertIn("overcrowding", types)

    def test_missing_crowd_table_gives_clear_message(self):
        self.sql("DROP TABLE crowd_counts")
        r = self.client.get("/api/staff/crowd")
        self.assertEqual(r.status_code, 503)
        self.assertIn("init-db", r.get_json()["error"])

    def test_crowd_api_needs_login(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/staff/crowd").status_code, 401)

    def test_dashboard_has_crowd_panel(self):
        html = self.client.get("/staff").get_data(as_text=True)
        self.assertIn('id="crowd"', html)


@unittest.skipUnless(counter._cv2.__module__ and __import__("importlib").util.find_spec("cv2"),
                     "OpenCV not installed")
class CounterPlumbingTest(unittest.TestCase):
    """Checks that decoding and the HOG/NMS code run. It does NOT measure accuracy."""

    def setUp(self):
        os.environ["DETECTOR"] = "hog"
        import config
        config.DETECTOR = "hog"

    def jpeg(self, shade=128):
        import cv2
        import numpy as np
        ok, buf = cv2.imencode(".jpg", np.full((480, 640, 3), shade, dtype=np.uint8))
        return buf.tobytes()

    def test_blank_picture_counts_zero(self):
        self.assertEqual(counter.count_people(self.jpeg()), 0)

    def test_junk_bytes_raise_value_error(self):
        with self.assertRaises(ValueError):
            counter.count_people(b"this is not a jpeg")

    def test_auto_falls_back_to_hog_without_model_files(self):
        import config
        config.DETECTOR = "auto"
        if counter._mobilenet_files() is None:
            self.assertEqual(counter.detector_name(), "hog")

    def test_end_to_end_with_real_detector_on_blank_image(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        try:
            app = create_app(tmp.name)
            with app.app_context():
                init_db()
            r = app.test_client().post("/api/device/camera/penguin", data=self.jpeg(), headers=H)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["count"], 0)
        finally:
            os.unlink(tmp.name)


if __name__ == "__main__":
    unittest.main()
