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
import sos  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


class SosTest(unittest.TestCase):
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
        self.ok = True
        self._orig = alerts.send_telegram
        self._orig_cfg = alerts.telegram_configured
        alerts.send_telegram = lambda text: (self.sent.append(text) or self.ok)
        alerts.telegram_configured = lambda: True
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

    def press(self, post="sos_01"):
        return self.client.post("/api/device/sos", headers=H, json={"post_id": post})

    def poll(self, post="sos_01"):
        return self.client.post(f"/api/device/sos/{post}/poll", headers=H).get_json()

    def escalate(self):
        con = sqlite3.connect(self.tmp.name)
        con.row_factory = sqlite3.Row
        try:
            sos.escalate(con)
        finally:
            con.close()

    # ---- pressing ----
    def test_device_needs_key(self):
        self.assertEqual(self.client.post("/api/device/sos", json={"post_id": "sos_01"}).status_code, 403)
        self.assertEqual(self.client.post("/api/device/sos/sos_01/poll").status_code, 403)

    def test_unknown_post(self):
        self.assertEqual(self.press("nope").status_code, 404)
        self.assertEqual(self.client.post("/api/device/sos/nope/poll", headers=H).status_code, 404)

    def test_press_creates_event_and_one_message(self):
        r = self.press().get_json()
        self.assertEqual(r["status"], "received")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Penguin Pool", self.sent[0])

    def test_second_press_is_ignored_while_open(self):
        self.press()
        r = self.press().get_json()
        self.assertEqual(r["status"], "already_active")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sos_events")[0][0], 1)

    def test_press_after_closing_makes_a_new_event(self):
        first = self.press().get_json()["event_id"]
        self.client.post(f"/api/staff/sos/{first}/resolve", json={})
        second = self.press().get_json()
        self.assertEqual(second["status"], "received")
        self.assertNotEqual(first, second["event_id"])

    # ---- polling and acknowledging ----
    def test_poll_shows_state_changes(self):
        self.assertEqual(self.poll()["state"], "none")
        ev = self.press().get_json()["event_id"]
        self.assertEqual(self.poll()["state"], "open")
        self.client.post(f"/api/staff/sos/{ev}/ack")
        self.assertEqual(self.poll()["state"], "acknowledged")
        self.client.post(f"/api/staff/sos/{ev}/resolve", json={})
        self.assertEqual(self.poll()["state"], "none")

    def test_staff_sees_and_acknowledges(self):
        ev = self.press().get_json()["event_id"]
        data = self.client.get("/api/staff/sos").get_json()
        self.assertEqual(data["events"][0]["status"], "open")
        self.assertEqual(data["events"][0]["location_name"], "Near the Penguin Pool")
        self.assertEqual(self.client.post(f"/api/staff/sos/{ev}/ack").status_code, 200)
        ev_now = self.client.get("/api/staff/sos").get_json()["events"][0]
        self.assertEqual((ev_now["status"], ev_now["acknowledged_by"]), ("acknowledged", "ravi"))
        self.assertIn("acknowledged by ravi", self.sent[-1])
        self.assertEqual(self.client.post(f"/api/staff/sos/{ev}/ack").status_code, 409)
        self.assertEqual(self.client.post("/api/staff/sos/999/ack").status_code, 404)

    def test_staff_routes_need_login(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/staff/sos").status_code, 401)
        self.assertEqual(anon.post("/api/staff/sos/1/ack").status_code, 401)

    def test_resolve_and_false_alarm(self):
        ev = self.press().get_json()["event_id"]
        self.assertEqual(self.client.post(f"/api/staff/sos/{ev}/resolve", json={"false_alarm": True}).status_code, 200)
        row = self.sql("SELECT status, resolution, acknowledged_by FROM sos_events WHERE id=?", (ev,))[0]
        self.assertEqual(row, ("resolved", "false_alarm", "ravi"))
        self.assertEqual(self.client.get("/api/staff/sos").get_json()["events"], [])
        self.assertEqual(self.client.post(f"/api/staff/sos/{ev}/resolve", json={}).status_code, 409)

    # ---- repeat alerts ----
    def test_unanswered_sos_is_repeated(self):
        self.press()
        self.escalate()
        self.assertEqual(len(self.sent), 1)                  # too soon
        self.sql("UPDATE sos_events SET last_notified_at='2000-01-01 00:00:00'")
        self.escalate()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("UNANSWERED", self.sent[1])

    def test_acknowledged_sos_is_not_repeated(self):
        ev = self.press().get_json()["event_id"]
        self.client.post(f"/api/staff/sos/{ev}/ack")
        count = len(self.sent)
        self.sql("UPDATE sos_events SET last_notified_at='2000-01-01 00:00:00'")
        self.escalate()
        self.assertEqual(len(self.sent), count)

    def test_failed_send_is_retried(self):
        self.ok = False
        self.press()
        self.escalate()                                      # never notified, so it tries again
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM sos_events")[0][0], 1)

    # ---- posts that stop responding ----
    def test_offline_post_reported_once_then_back_online(self):
        self.poll()
        self.sql("UPDATE sos_posts SET last_heartbeat='2000-01-01 00:00:00' WHERE post_id='sos_01'")
        self.escalate()
        self.escalate()
        self.assertEqual(len([m for m in self.sent if "not responding" in m]), 1)
        states = {p["post_id"]: p["state"] for p in self.client.get("/api/staff/sos").get_json()["posts"]}
        self.assertEqual(states["sos_01"], "offline")
        self.assertEqual(states["sos_02"], "never")
        self.poll()
        self.assertIn("back online", self.sent[-1])
        states = {p["post_id"]: p["state"] for p in self.client.get("/api/staff/sos").get_json()["posts"]}
        self.assertEqual(states["sos_01"], "ok")

    def test_never_seen_post_is_not_reported_offline(self):
        self.escalate()
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
