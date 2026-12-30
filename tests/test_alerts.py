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
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


class AlertTest(unittest.TestCase):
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
        self.result = True
        self._orig = alerts.send_telegram
        self._orig_cfg = alerts.telegram_configured
        alerts.telegram_configured = lambda: True
        alerts.send_telegram = lambda text: (self.sent.append(text) or self.result)

    def tearDown(self):
        alerts.send_telegram = self._orig
        alerts.telegram_configured = self._orig_cfg
        os.unlink(self.tmp.name)

    def post(self, temp, hum=50, enc="reptile"):
        return self.client.post("/api/device/reading", headers=H,
                                json={"enclosure_id": enc, "temp": temp, "humidity": hum})

    def rows(self, sql, args=()):
        con = sqlite3.connect(self.tmp.name)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def test_in_range_makes_no_alert(self):
        self.post(30)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM alerts"), [])

    def test_alert_sent_once(self):
        self.post(40)
        self.post(41)
        self.assertEqual(len(self.rows("SELECT * FROM alerts")), 1)
        self.assertEqual(len(self.sent), 1)

    def test_back_in_range_resolves(self):
        self.post(40)
        self.post(30)
        self.assertEqual(self.rows("SELECT * FROM alerts WHERE resolved_at IS NULL"), [])
        self.assertEqual(len(self.sent), 2)
        self.assertIn("back in the safe range", self.sent[1])

    def test_reminder_after_interval(self):
        self.post(40)
        con = sqlite3.connect(self.tmp.name)
        con.execute("UPDATE alerts SET last_notified_at = '2000-01-01 00:00:00'")
        con.commit()
        con.close()
        self.post(40)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("Still out of range", self.sent[1])

    def test_humidity_alert(self):
        self.post(30, 95)
        self.assertEqual(self.rows("SELECT alert_type FROM alerts"), [("humidity",)])

    def test_failed_send_is_retried(self):
        self.result = False
        self.post(40)
        self.post(40)
        self.assertEqual(len(self.sent), 2)           # tried again on the next reading
        self.assertEqual(len(self.rows("SELECT * FROM alerts")), 1)

    def test_staff_summary_and_list(self):
        self.client.post("/login", data={"username": "ravi", "password": "pw1"})
        self.post(40)
        self.assertEqual(self.client.get("/api/staff/alerts/summary").get_json()["total"], 1)
        listing = self.client.get("/api/staff/alerts").get_json()
        self.assertEqual(listing[0]["alert_type"], "temperature")
        status = {e["enclosure_id"]: e for e in self.client.get("/api/staff/enclosures/status").get_json()}
        self.assertEqual(status["reptile"]["active_alerts"], ["temperature"])

    def test_alert_summary_needs_login(self):
        self.assertEqual(self.client.get("/api/staff/alerts/summary").status_code, 401)


if __name__ == "__main__":
    unittest.main()


class NoTelegramTest(unittest.TestCase):
    """With Telegram not set up, an alert is recorded once and not re-printed on every reading."""
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            init_db()
        self.client = self.app.test_client()
        self.calls = []
        self._orig = alerts.send_telegram
        alerts.send_telegram = lambda text: (self.calls.append(text) or False)

    def tearDown(self):
        alerts.send_telegram = self._orig
        os.unlink(self.tmp.name)

    def test_no_repeat_when_not_configured(self):
        for _ in range(3):
            self.client.post("/api/device/reading", headers=H,
                             json={"enclosure_id": "reptile", "temp": 40, "humidity": 50})
        self.assertEqual(len(self.calls), 1)
