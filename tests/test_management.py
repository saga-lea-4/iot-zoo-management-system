import os, sqlite3, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from werkzeug.security import generate_password_hash

from app import create_app
from db import get_db, init_db


class ManagementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False); self.tmp.close()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            init_db()
            for n, r in (("ravi", "staff"), ("director", "management")):
                get_db().execute("INSERT INTO users (username,password_hash,role) VALUES (?,?,?)",
                                 (n, generate_password_hash("pw1"), r))
            get_db().commit()
        self.mgmt = self.login("director"); self.staff = self.login("ravi"); self.anon = self.app.test_client()

    def tearDown(self):
        os.unlink(self.tmp.name)

    def login(self, u):
        c = self.app.test_client(); c.post("/login", data={"username": u, "password": "pw1"}); return c

    def sql(self, q, a=()):
        con = sqlite3.connect(self.tmp.name); con.execute(q, a); con.commit(); con.close()

    def test_access(self):
        self.assertEqual(self.anon.get("/api/management/overview").status_code, 401)
        self.assertEqual(self.staff.get("/api/management/overview").status_code, 403)
        self.assertEqual(self.staff.get("/management").status_code, 302)
        self.assertEqual(self.mgmt.get("/management").status_code, 200)
        self.assertIn('id="add-enclosure"', self.mgmt.get("/management").get_data(as_text=True))

    def test_empty_database_gives_zeros_not_errors(self):
        d = self.mgmt.get("/api/management/overview?days=30").get_json()
        self.assertEqual(len(d["visitors"]["per_day"]), 30)
        self.assertEqual(d["visitors"]["people"], 0)
        self.assertIsNone(d["visitors"]["avg_group"])
        self.assertIsNone(d["operations"]["sos_ack_seconds"])
        self.assertFalse(d["demo"])
        self.assertEqual(len(d["enclosures"]), 4)

    def test_visits_and_reports_are_counted(self):
        from alerts import now_str
        n = now_str()
        self.sql("INSERT INTO visits (checked_in_at,children,teens,adults,seniors) VALUES (?,1,0,2,1)", (n,))
        self.sql("INSERT INTO visits (checked_in_at,children,teens,adults,seniors) VALUES (?,0,0,2,0)", (n,))
        self.sql("INSERT INTO visitor_reports (created_at,category,message) VALUES (?,'broken','x')", (n,))
        d = self.mgmt.get("/api/management/overview").get_json()
        self.assertEqual((d["visitors"]["people"], d["visitors"]["groups"], d["visitors"]["avg_group"]), (6, 2, 3.0))
        self.assertEqual(d["attention"]["reports"], 1)
        self.assertEqual({a["key"]: a["count"] for a in d["visitors"]["ages"]}["adults"], 4)

    def test_bad_days_value_falls_back_to_7(self):
        self.assertEqual(self.mgmt.get("/api/management/overview?days=abc").get_json()["days"], 7)
        self.assertEqual(self.mgmt.get("/api/management/overview?days=999").get_json()["days"], 7)

    def test_resolve_report(self):
        from alerts import now_str
        self.sql("INSERT INTO visitor_reports (created_at,category) VALUES (?,'dirty')", (now_str(),))
        self.assertEqual(self.anon.post("/api/management/reports/1/resolve").status_code, 401)
        self.assertEqual(self.mgmt.post("/api/management/reports/1/resolve").status_code, 200)
        self.assertEqual(self.mgmt.post("/api/management/reports/1/resolve").status_code, 404)
        self.assertEqual(self.mgmt.get("/api/management/overview").get_json()["attention"]["reports"], 0)

    def test_archived_enclosure_not_in_overview(self):
        self.mgmt.post("/api/staff/enclosures/owl/archive")
        names = [e["enclosure_id"] for e in self.mgmt.get("/api/management/overview").get_json()["enclosures"]]
        self.assertNotIn("owl", names)

    def test_old_database_is_upgraded(self):
        self.sql("DROP TABLE visits"); self.sql("DROP TABLE app_meta"); self.sql("DROP TABLE visitor_reports")
        with self.app.app_context():
            init_db()
        self.assertEqual(self.mgmt.get("/api/management/overview").status_code, 200)
