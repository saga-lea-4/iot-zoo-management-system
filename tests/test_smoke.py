import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from werkzeug.security import generate_password_hash  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            init_db()
            db = get_db()
            db.execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                       ("ravi", generate_password_hash("pw1"), "staff"))
            db.execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                       ("boss", generate_password_hash("pw2"), "management"))
            db.commit()
        self.client = self.app.test_client()

    def tearDown(self):
        os.unlink(self.tmp.name)

    def login(self, user, pw):
        return self.client.post("/login", data={"username": user, "password": pw})

    def test_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_visitor_cannot_open_staff_api(self):
        self.assertEqual(self.client.get("/api/staff/enclosures/status").status_code, 401)

    def test_wrong_password(self):
        self.assertEqual(self.login("ravi", "nope").status_code, 401)

    def test_staff_login_and_status(self):
        r = self.login("ravi", "pw1")
        self.assertEqual(r.status_code, 302)
        r = self.client.get("/api/staff/enclosures/status")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.get_json()), 4)

    def test_staff_cannot_open_management_page(self):
        self.login("ravi", "pw1")
        self.assertEqual(self.client.get("/management").status_code, 302)

    def test_management_can_open_management_page(self):
        self.login("boss", "pw2")
        self.assertEqual(self.client.get("/management").status_code, 200)

    def test_device_needs_key(self):
        body = {"enclosure_id": "reptile", "temp": 30.1, "humidity": 50}
        self.assertEqual(self.client.post("/api/device/reading", json=body).status_code, 403)

    def test_device_reading_flow(self):
        body = {"enclosure_id": "reptile", "temp": 30.1, "humidity": 50}
        r = self.client.post("/api/device/reading", json=body,
                             headers={"X-Device-Key": "test-device-key"})
        self.assertEqual(r.status_code, 200)
        self.login("ravi", "pw1")
        data = {e["enclosure_id"]: e for e in self.client.get("/api/staff/enclosures/status").get_json()}
        self.assertEqual(data["reptile"]["temp"], 30.1)
        self.assertTrue(data["reptile"]["temp_ok"])
        self.assertIsNone(data["penguin"]["temp"])

    def test_bad_reading_rejected(self):
        h = {"X-Device-Key": "test-device-key"}
        self.assertEqual(self.client.post("/api/device/reading", headers=h,
                         json={"enclosure_id": "reptile", "temp": "abc", "humidity": 50}).status_code, 400)
        self.assertEqual(self.client.post("/api/device/reading", headers=h,
                         json={"enclosure_id": "nope", "temp": 20, "humidity": 50}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
