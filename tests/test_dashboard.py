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


class DashboardTest(unittest.TestCase):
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
        self._orig = alerts.send_telegram
        alerts.send_telegram = lambda text: True
        self.client.post("/login", data={"username": "ravi", "password": "pw1"})

    def tearDown(self):
        alerts.send_telegram = self._orig
        os.unlink(self.tmp.name)

    def status(self):
        return {e["enclosure_id"]: e for e in self.client.get("/api/staff/enclosures/status").get_json()}

    def test_fresh_reading_is_not_stale(self):
        self.client.post("/api/device/reading", headers=H,
                         json={"enclosure_id": "reptile", "temp": 30, "humidity": 50})
        e = self.status()["reptile"]
        self.assertFalse(e["stale"])
        self.assertLessEqual(e["age_seconds"], 5)

    def test_old_reading_is_stale(self):
        self.client.post("/api/device/reading", headers=H,
                         json={"enclosure_id": "reptile", "temp": 30, "humidity": 50})
        con = sqlite3.connect(self.tmp.name)
        con.execute("UPDATE readings SET recorded_at = '2000-01-01 00:00:00'")
        con.commit()
        con.close()
        self.assertTrue(self.status()["reptile"]["stale"])

    def test_no_reading_counts_as_stale(self):
        e = self.status()["penguin"]
        self.assertIsNone(e["age_seconds"])
        self.assertTrue(e["stale"])

    def test_alert_has_since_seconds(self):
        self.client.post("/api/device/reading", headers=H,
                         json={"enclosure_id": "reptile", "temp": 40, "humidity": 50})
        a = self.client.get("/api/staff/alerts").get_json()[0]
        self.assertGreaterEqual(a["since_seconds"], 0)

    def test_dashboard_page_loads_for_staff(self):
        r = self.client.get("/staff")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Live operations", r.data)

    def test_home_redirects_to_login(self):
        self.assertEqual(self.client.get("/").status_code, 302)


if __name__ == "__main__":
    unittest.main()


class PageScriptTest(unittest.TestCase):
    """The tests do not run a browser, so check that every function the pages call is defined.
    (A lost function once broke the SOS banner without any test failing.)"""

    def check(self, filename):
        import re
        html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "templates", filename), encoding="utf8").read()
        script = html[html.index("<script>"):html.index("</script>")]
        called = set(re.findall(r'onclick="(\w+)\(', html + script))
        called |= set(re.findall(r"^(\w+)\(", script, re.M))
        called |= set(re.findall(r"setInterval\((\w+)", script))
        shared = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "ui.js"), encoding="utf8").read()
        defined = set(re.findall(r"(?:function\s+|const\s+|let\s+)(\w+)", script + shared))
        missing = {n for n in called if n not in defined and n not in ("if", "for", "while", "switch", "catch", "setInterval", "setTimeout", "addEventListener")}
        self.assertEqual(missing, set(), f"{filename} calls functions that do not exist")
        return script

    def test_staff_page_functions_exist(self):
        script = self.check("staff.html")
        for name in ("loadSos", "renderSos", "sosAck", "sosResolve", "load", "renderCrowd", "renderLighting"):
            self.assertIn("function " + name, script)

    def test_management_page_functions_exist(self):
        script = self.check("management.html")
        for name in ("loadOverview", "renderCharts", "columnChart", "showSection", "submitAdd"):
            self.assertIn("function " + name, script)

    def test_enclosure_page_functions_exist(self):
        self.check("enclosure.html")
