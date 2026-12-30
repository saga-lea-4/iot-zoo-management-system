"""The gateway's batch route: live readings and catch-up after an outage."""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

import alerts  # noqa: E402
from app import create_app  # noqa: E402
from db import init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            init_db()
        self.client = self.app.test_client()
        self.sent = []
        self._orig, self._cfg = alerts.send_telegram, alerts.telegram_configured
        alerts.telegram_configured = lambda: True
        alerts.send_telegram = lambda text: (self.sent.append(text) or True)
        self.now = int(time.time())

    def tearDown(self):
        alerts.send_telegram, alerts.telegram_configured = self._orig, self._cfg
        os.unlink(self.tmp.name)

    def item(self, ago, temp=30.0, enc="reptile", hum=50.0):
        return {"enclosure_id": enc, "temp": temp, "humidity": hum, "utc": self.now - ago}

    def post(self, items, headers=H):
        return self.client.post("/api/device/readings", headers=headers, json={"readings": items})

    def rows(self, sql):
        con = sqlite3.connect(self.tmp.name)
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def test_needs_device_key(self):
        self.assertEqual(self.post([self.item(0)], headers={}).status_code, 403)

    def test_keeps_the_measured_time(self):
        self.assertEqual(self.post([self.item(600)]).get_json()["stored"], 1)
        want = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(self.now - 600))
        self.assertEqual(self.rows("SELECT recorded_at FROM readings"), [(want,)])

    def test_same_batch_twice_is_stored_once(self):
        batch = [self.item(20), self.item(10)]
        self.post(batch)
        self.assertEqual(self.post(batch).get_json(),
                         {"status": "stored", "stored": 0, "duplicates": 2, "skipped": 0})
        self.assertEqual(len(self.rows("SELECT id FROM readings")), 2)

    def test_bad_items_do_not_block_good_ones(self):
        bad = [self.item(0, enc="nope"), self.item(0, temp=200), self.item(-3600), self.item(9 * 86400),
               {"enclosure_id": "reptile"}, "text", self.item(0, temp=float("nan")),
               {"enclosure_id": ["x"], "temp": 1, "humidity": 1, "utc": self.now}]
        r = self.post(bad + [self.item(5)]).get_json()
        self.assertEqual((r["stored"], r["skipped"]), (1, len(bad)))

    def test_wrong_shape_is_refused(self):
        for body in ([], [self.item(i) for i in range(101)], "x"):
            self.assertEqual(self.post(body).status_code, 400)

    def test_old_reading_makes_no_alert(self):
        self.post([self.item(3600, temp=45)])
        self.assertEqual((self.sent, self.rows("SELECT id FROM alerts")), ([], []))

    def test_current_reading_makes_alert(self):
        self.post([self.item(3600), self.item(0, temp=45)])
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
