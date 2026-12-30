import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from werkzeug.security import generate_password_hash  # noqa: E402
import alerts  # noqa: E402
import lighting  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


def hm(text):
    return lighting.to_minutes(text)


class ScheduleLogicTest(unittest.TestCase):
    def test_normal_day_schedule(self):
        on, off = "07:00", "19:00"
        self.assertFalse(lighting.should_be_on(hm("06:59"), on, off))
        self.assertTrue(lighting.should_be_on(hm("07:00"), on, off))
        self.assertTrue(lighting.should_be_on(hm("18:59"), on, off))
        self.assertFalse(lighting.should_be_on(hm("19:00"), on, off))

    def test_schedule_crossing_midnight(self):
        on, off = "18:00", "06:00"
        self.assertTrue(lighting.should_be_on(hm("18:00"), on, off))
        self.assertTrue(lighting.should_be_on(hm("23:30"), on, off))
        self.assertTrue(lighting.should_be_on(hm("00:00"), on, off))
        self.assertTrue(lighting.should_be_on(hm("05:59"), on, off))
        self.assertFalse(lighting.should_be_on(hm("06:00"), on, off))
        self.assertFalse(lighting.should_be_on(hm("12:00"), on, off))

    def test_modes_override_the_schedule(self):
        self.assertTrue(lighting.desired_on("force_on", "07:00", "19:00", hm("03:00")))
        self.assertFalse(lighting.desired_on("force_off", "07:00", "19:00", hm("12:00")))
        self.assertTrue(lighting.desired_on("auto", "07:00", "19:00", hm("12:00")))

    def test_time_format_check(self):
        self.assertTrue(lighting.valid_hhmm("07:30"))
        for bad in ("7:30", "24:00", "12:60", "abc", "", None, 730):
            self.assertFalse(lighting.valid_hhmm(bad))


class LightingApiTest(unittest.TestCase):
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
        self.client.post("/login", data={"username": "ravi", "password": "pw1"})

    def tearDown(self):
        alerts.send_telegram = self._orig
        alerts.telegram_configured = self._orig_cfg
        os.unlink(self.tmp.name)

    def sql(self, query, args=(), write=False):
        con = sqlite3.connect(self.tmp.name)
        try:
            rows = con.execute(query, args).fetchall()
            if write:
                con.commit()
            return rows
        finally:
            con.close()

    def lights(self):
        return {r["enclosure_id"]: r for r in self.client.get("/api/staff/lighting").get_json()}

    def device(self, enc="reptile", state="off", dark=False):
        return self.client.post(f"/api/device/light/{enc}", headers=H, json={"state": state, "ldr_dark": dark})

    # ---- staff API ----
    def test_lighting_needs_login(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/staff/lighting").status_code, 401)
        self.assertEqual(anon.post("/api/staff/lighting/reptile/mode", json={"mode": "auto"}).status_code, 401)

    def test_defaults_are_seeded(self):
        data = self.lights()
        self.assertEqual(len(data), 4)
        self.assertEqual((data["owl"]["on_time"], data["owl"]["off_time"]), ("18:00", "06:00"))
        self.assertEqual(data["reptile"]["mode"], "auto")
        self.assertTrue(data["reptile"]["offline"])

    def test_change_schedule(self):
        r = self.client.post("/api/staff/lighting/reptile/schedule", json={"on_time": "08:30", "off_time": "20:15"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.lights()["reptile"]["on_time"], "08:30")
        log = self.client.get("/api/staff/lighting/log").get_json()
        self.assertIn("schedule 08:30-20:15", log[0]["action"])
        self.assertEqual(log[0]["changed_by"], "ravi")

    def test_bad_schedules_rejected(self):
        for body in ({"on_time": "25:00", "off_time": "06:00"}, {"on_time": "07:00", "off_time": "07:00"},
                     {"on_time": "07:00"}, {}):
            r = self.client.post("/api/staff/lighting/reptile/schedule", json=body)
            self.assertEqual(r.status_code, 400, body)
        self.assertEqual(self.client.post("/api/staff/lighting/nope/schedule",
                         json={"on_time": "07:00", "off_time": "08:00"}).status_code, 404)

    def test_mode_override_and_back_to_auto(self):
        self.assertEqual(self.client.post("/api/staff/lighting/reptile/mode", json={"mode": "force_on"}).status_code, 200)
        r = self.lights()["reptile"]
        self.assertEqual(r["mode"], "force_on")
        self.assertTrue(r["desired_on"])
        self.assertGreater(r["override_minutes_left"], 170)          # about 3 hours
        self.client.post("/api/staff/lighting/reptile/mode", json={"mode": "auto"})
        self.assertIsNone(self.lights()["reptile"]["override_minutes_left"])
        self.assertEqual(self.client.post("/api/staff/lighting/reptile/mode", json={"mode": "bright"}).status_code, 400)

    def test_override_expires(self):
        self.client.post("/api/staff/lighting/reptile/mode", json={"mode": "force_on"})
        self.sql("UPDATE light_settings SET override_until='2000-01-01 00:00:00' WHERE enclosure_id='reptile'", write=True)
        self.assertEqual(self.lights()["reptile"]["mode"], "auto")
        log = self.client.get("/api/staff/lighting/log").get_json()
        self.assertTrue(any("override expired" in e["action"] for e in log))

    # ---- device API ----
    def test_device_needs_key(self):
        r = self.client.post("/api/device/light/reptile", json={"state": "on"})
        self.assertEqual(r.status_code, 403)

    def test_device_gets_schedule_and_reports_state(self):
        r = self.device(state="on")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"on_time": "07:00", "off_time": "19:00", "mode": "auto"})
        row = self.lights()["reptile"]
        self.assertEqual(row["actual_state"], "on")
        self.assertFalse(row["offline"])

    def test_device_gets_new_settings(self):
        self.client.post("/api/staff/lighting/reptile/schedule", json={"on_time": "09:00", "off_time": "21:00"})
        self.client.post("/api/staff/lighting/reptile/mode", json={"mode": "force_off"})
        self.assertEqual(self.device().get_json(), {"on_time": "09:00", "off_time": "21:00", "mode": "force_off"})

    def test_device_bad_requests(self):
        self.assertEqual(self.device(state="dim").status_code, 400)
        self.assertEqual(self.device(enc="nope").status_code, 404)

    def test_lamp_fault_alert_once_then_clears(self):
        self.device(state="on", dark=True)
        self.device(state="on", dark=True)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.lights()["reptile"]["fault"])
        self.assertEqual(self.client.get("/api/staff/alerts/summary").get_json()["total"], 1)
        self.device(state="on", dark=False)
        self.assertFalse(self.lights()["reptile"]["fault"])
        self.assertIn("working again", self.sent[-1])

    def test_dark_when_off_is_not_a_fault(self):
        self.device(state="off", dark=True)
        self.assertEqual(self.sent, [])
        self.assertFalse(self.lights()["reptile"]["fault"])


if __name__ == "__main__":
    unittest.main()
