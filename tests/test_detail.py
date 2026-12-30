import io
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVICE_KEY"] = "test-device-key"
os.environ["SECRET_KEY"] = "test-secret"

from PIL import Image  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402
import alerts  # noqa: E402
import detail  # noqa: E402
import photos  # noqa: E402
from app import create_app  # noqa: E402
from db import get_db, init_db  # noqa: E402

H = {"X-Device-Key": "test-device-key"}


def image_bytes(fmt="PNG", size=(40, 30), mode="RGB", exif=False):
    img = Image.new(mode, size, "green")
    buf = io.BytesIO()
    kwargs = {}
    if exif:
        e = Image.Exif()
        e[0x010F] = "SecretCameraMaker"          # 'Make' tag, stands in for GPS and camera data
        kwargs["exif"] = e
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


class DetailBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.uploads = tempfile.TemporaryDirectory()
        self.app = create_app(self.tmp.name)
        self.app.config["UPLOAD_DIR"] = self.uploads.name
        with self.app.app_context():
            init_db()
            for name, role in (("ravi", "staff"), ("director", "management")):
                get_db().execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                                 (name, generate_password_hash("pw1"), role))
            get_db().commit()
        self.sent = []
        self._orig = (alerts.send_telegram, alerts.telegram_configured)
        alerts.send_telegram = lambda text: (self.sent.append(text) or True)
        alerts.telegram_configured = lambda: True
        self.staff = self.login("ravi")
        self.mgmt = self.login("director")
        self.anon = self.app.test_client()

    def tearDown(self):
        alerts.send_telegram, alerts.telegram_configured = self._orig
        self.uploads.cleanup()
        os.unlink(self.tmp.name)

    def login(self, user):
        c = self.app.test_client()
        c.post("/login", data={"username": user, "password": "pw1"})
        return c

    def sql(self, query, args=()):
        con = sqlite3.connect(self.tmp.name)
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def animal_id(self, name):
        return self.sql("SELECT id FROM animals WHERE name=?", (name,))[0][0]

    def upload(self, client, animal_id, data, filename="a.png"):
        return client.post(f"/api/staff/animals/{animal_id}/photo",
                           data={"photo": (io.BytesIO(data), filename)}, content_type="multipart/form-data")

    def files(self):
        folder = os.path.join(self.uploads.name, "animals")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class AnimalApiTest(DetailBase):
    def test_sample_animals_exist(self):
        names = {a["name"] for a in self.staff.get("/api/staff/enclosures/penguin/animals").get_json()}
        self.assertEqual(names, {"Snowy", "Pebble"})

    def test_init_db_twice_does_not_duplicate_samples(self):
        with self.app.app_context():
            init_db()
        self.assertEqual(self.sql("SELECT COUNT(*) FROM animals"), [(5,)])

    def test_staff_see_notes_and_hidden_animals(self):
        rows = self.staff.get("/api/staff/enclosures/penguin/animals").get_json()
        pebble = next(a for a in rows if a["name"] == "Pebble")
        self.assertFalse(pebble["visible"])
        self.assertIn("settling in", pebble["notes"])

    def test_public_view_needs_no_login_and_hides_private_data(self):
        r = self.anon.get("/api/public/enclosures/penguin/animals")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual([a["name"] for a in data], ["Snowy"])        # Pebble is hidden
        for a in data:
            for secret in ("notes", "visible", "born_on", "updated_by", "updated_at"):
                self.assertNotIn(secret, a)
        self.assertNotIn("settling in", r.get_data(as_text=True))
        self.assertNotIn("check feathers", r.get_data(as_text=True))   # Snowy's staff note

    def test_public_unknown_enclosure(self):
        self.assertEqual(self.anon.get("/api/public/enclosures/nowhere/animals").status_code, 404)

    def test_hiding_an_animal_removes_it_from_public_view(self):
        aid = self.animal_id("Snowy")
        self.staff.patch(f"/api/staff/animals/{aid}", json={"visible": False})
        self.assertEqual(self.anon.get("/api/public/enclosures/penguin/animals").get_json(), [])

    def test_staff_api_needs_login(self):
        self.assertEqual(self.anon.get("/api/staff/enclosures/penguin/animals").status_code, 401)
        self.assertEqual(self.anon.post("/api/staff/enclosures/penguin/animals", json={"name": "x"}).status_code, 401)
        self.assertEqual(self.anon.delete("/api/staff/animals/1").status_code, 401)

    def test_create_update_delete(self):
        r = self.staff.post("/api/staff/enclosures/owl/animals", json={
            "name": "  Hedwig ", "species": "Snowy owl", "sex": "female", "born_on": "2022-02-01",
            "origin": "Zoo-bred", "notes": "likes mice", "visible": True})
        self.assertEqual(r.status_code, 201)
        a = r.get_json()
        self.assertEqual(a["name"], "Hedwig")
        self.assertEqual(a["updated_by"], "ravi")
        self.assertTrue(a["age"])
        r = self.mgmt.patch(f"/api/staff/animals/{a['id']}", json={"origin": "Rescued"})
        self.assertEqual(r.get_json()["origin"], "Rescued")
        self.assertEqual(r.get_json()["name"], "Hedwig")               # fields not sent are kept
        self.assertEqual(r.get_json()["updated_by"], "director")
        self.assertEqual(self.staff.delete(f"/api/staff/animals/{a['id']}").status_code, 200)
        self.assertEqual(self.staff.delete(f"/api/staff/animals/{a['id']}").status_code, 404)

    def test_validation(self):
        bad = [
            {"name": ""}, {"name": "x" * 61}, {"name": "A", "sex": "robot"},
            {"name": "A", "born_on": "last week"},
            {"name": "A", "born_on": (date.today() + timedelta(days=2)).isoformat()},
            {"name": "A", "born_on": "2024-05-01", "arrived_on": "2023-01-01"},
            {"name": "A", "notes": "n" * 1001}, {"name": "A", "fun_fact": "f" * 201},
            {"name": "A", "visible": "yes"}, {"name": 5},
        ]
        for body in bad:
            r = self.staff.post("/api/staff/enclosures/owl/animals", json=body)
            self.assertEqual(r.status_code, 400, body)
            self.assertTrue(r.get_json()["error"])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM animals WHERE enclosure_id='owl'"), [(1,)])

    def test_unknown_enclosure_and_animal(self):
        self.assertEqual(self.staff.post("/api/staff/enclosures/zz/animals", json={"name": "A"}).status_code, 404)
        self.assertEqual(self.staff.patch("/api/staff/animals/9999", json={"name": "B"}).status_code, 404)

    def test_age_text(self):
        today = date(2026, 11, 18)
        self.assertIsNone(detail.age_text(None))
        self.assertEqual(detail.age_text("2023-09-18", today), "3 years 2 months")
        self.assertEqual(detail.age_text("2025-11-18", today), "1 year")
        self.assertEqual(detail.age_text("2026-06-30", today), "4 months")
        self.assertEqual(detail.age_text("2026-11-01", today), "Under 1 month")


class PhotoTest(DetailBase):
    def test_upload_stores_a_clean_random_jpeg(self):
        aid = self.animal_id("Iggy")
        r = self.upload(self.staff, aid, image_bytes("JPEG", size=(2000, 1500), exif=True), "../../evil name.jpg")
        self.assertEqual(r.status_code, 200)
        files = self.files()
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0], r"^[0-9a-f]{32}\.jpg$")              # the given file name is never used
        saved = Image.open(os.path.join(self.uploads.name, "animals", files[0]))
        self.assertEqual(saved.format, "JPEG")
        self.assertLessEqual(max(saved.size), 1024)
        self.assertEqual(len(saved.getexif()), 0)                       # camera and GPS data is gone
        self.assertEqual(r.get_json()["photo_url"], "/media/animals/" + files[0])

    def test_png_with_transparency_works(self):
        aid = self.animal_id("Iggy")
        self.assertEqual(self.upload(self.staff, aid, image_bytes("PNG", mode="RGBA")).status_code, 200)

    def test_rejects_things_that_are_not_jpeg_or_png(self):
        aid = self.animal_id("Iggy")
        for data in (b"plain text pretending to be a photo", image_bytes("GIF", mode="P"), b"", b"\x89PNG broken"):
            self.assertEqual(self.upload(self.staff, aid, data, "x.jpg").status_code, 400, data[:12])
        self.assertEqual(self.files(), [])

    def test_rejects_missing_file(self):
        aid = self.animal_id("Iggy")
        r = self.staff.post(f"/api/staff/animals/{aid}/photo", data={}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)

    def test_rejects_oversized_upload(self):
        aid = self.animal_id("Iggy")
        r = self.upload(self.staff, aid, b"x" * 3_500_000)
        self.assertEqual(r.status_code, 413)
        r = self.upload(self.staff, aid, b"x" * 5_000_000)             # over the whole-request limit
        self.assertEqual(r.status_code, 413)
        self.assertEqual(self.files(), [])

    def test_rejects_huge_dimensions(self):
        aid = self.animal_id("Iggy")
        old = photos.MAX_PIXELS
        photos.MAX_PIXELS = 1000
        try:
            self.assertEqual(self.upload(self.staff, aid, image_bytes("PNG", size=(100, 100))).status_code, 400)
        finally:
            photos.MAX_PIXELS = old

    def test_upload_needs_login_and_a_real_animal(self):
        aid = self.animal_id("Iggy")
        self.assertEqual(self.upload(self.anon, aid, image_bytes()).status_code, 401)
        self.assertEqual(self.upload(self.staff, 9999, image_bytes()).status_code, 404)

    def test_replace_deletes_the_old_file(self):
        aid = self.animal_id("Iggy")
        self.upload(self.staff, aid, image_bytes())
        first = self.files()
        self.upload(self.staff, aid, image_bytes(size=(50, 50)))
        second = self.files()
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first, second)

    def test_remove_photo_and_delete_animal_delete_the_file(self):
        aid = self.animal_id("Iggy")
        self.upload(self.staff, aid, image_bytes())
        self.assertEqual(self.staff.delete(f"/api/staff/animals/{aid}/photo").status_code, 200)
        self.assertEqual(self.files(), [])
        self.upload(self.staff, aid, image_bytes())
        self.staff.delete(f"/api/staff/animals/{aid}")
        self.assertEqual(self.files(), [])

    def test_visible_photo_is_public_hidden_photo_is_staff_only(self):
        snowy, pebble = self.animal_id("Snowy"), self.animal_id("Pebble")
        self.upload(self.staff, snowy, image_bytes())
        self.upload(self.staff, pebble, image_bytes())
        urls = {a["name"]: a["photo_url"] for a in self.staff.get("/api/staff/enclosures/penguin/animals").get_json()}
        self.assertEqual(self.anon.get(urls["Snowy"]).status_code, 200)
        self.assertEqual(self.anon.get(urls["Snowy"]).mimetype, "image/jpeg")
        self.assertEqual(self.anon.get(urls["Pebble"]).status_code, 404)    # hidden animal
        self.assertEqual(self.staff.get(urls["Pebble"]).status_code, 200)
        public = self.anon.get("/api/public/enclosures/penguin/animals").get_json()
        self.assertEqual(public[0]["photo_url"], urls["Snowy"])

    def test_photo_route_rejects_odd_names(self):
        for path in ("/media/animals/../app.py", "/media/animals/..%2Fapp.py", "/media/animals/notes.txt",
                     "/media/animals/" + "0" * 32 + ".jpg"):
            self.assertEqual(self.staff.get(path).status_code, 404, path)


class EnclosureAdminTest(DetailBase):
    NEW = {"name": "Lion Den", "species": "Lion", "temp_min": 15, "temp_max": 30,
           "hum_min": 30, "hum_max": 60, "capacity": 25}

    def test_only_management_can_add(self):
        self.assertEqual(self.staff.post("/api/staff/enclosures", json=self.NEW).status_code, 403)
        self.assertEqual(self.anon.post("/api/staff/enclosures", json=self.NEW).status_code, 401)
        self.assertEqual(self.mgmt.post("/api/staff/enclosures", json=self.NEW).status_code, 201)

    def test_add_creates_everything_the_system_needs(self):
        r = self.mgmt.post("/api/staff/enclosures", json=self.NEW)
        self.assertEqual(r.get_json()["enclosure_id"], "lion_den")
        status = {e["enclosure_id"]: e for e in self.staff.get("/api/staff/enclosures/status").get_json()}
        self.assertIn("lion_den", status)
        self.assertIsNone(status["lion_den"]["temp"])                   # "No data yet" until a node reports
        self.assertEqual(self.sql("SELECT on_time, off_time, mode FROM light_settings WHERE enclosure_id='lion_den'"),
                         [("07:00", "19:00", "auto")])
        self.assertEqual(self.client_reading("lion_den", 20, 40).status_code, 200)
        self.assertIn("lion_den", [c["zone_id"] for c in self.staff.get("/api/staff/crowd").get_json()])
        self.assertIn("lion_den", [l["enclosure_id"] for l in self.staff.get("/api/staff/lighting").get_json()])
        self.assertEqual(self.staff.post("/api/device/crowd", json={"zone_id": "lion_den", "count": 3},
                                         headers=H).status_code, 200)

    def client_reading(self, enclosure, temp, humidity):
        return self.anon.post("/api/device/reading", headers=H,
                              json={"enclosure_id": enclosure, "temp": temp, "humidity": humidity})

    def test_ids_are_unique_and_custom_ids_are_checked(self):
        first = self.mgmt.post("/api/staff/enclosures", json=self.NEW).get_json()["enclosure_id"]
        second = self.mgmt.post("/api/staff/enclosures", json=self.NEW).get_json()["enclosure_id"]
        self.assertEqual((first, second), ("lion_den", "lion_den_2"))
        ok = self.mgmt.post("/api/staff/enclosures", json={**self.NEW, "enclosure_id": "lion_a"})
        self.assertEqual(ok.get_json()["enclosure_id"], "lion_a")
        self.assertEqual(self.mgmt.post("/api/staff/enclosures", json={**self.NEW, "enclosure_id": "lion_a"}).status_code, 409)
        self.assertEqual(self.mgmt.post("/api/staff/enclosures", json={**self.NEW, "enclosure_id": "Bad ID!"}).status_code, 400)
        odd = self.mgmt.post("/api/staff/enclosures", json={**self.NEW, "name": "!!!"})
        self.assertEqual(odd.status_code, 201)
        self.assertRegex(odd.get_json()["enclosure_id"], r"^[a-z0-9_]{2,30}$")

    def test_validation(self):
        bad = [{"name": ""}, {"temp_min": 30, "temp_max": 15}, {"temp_min": 15, "temp_max": 15},
               {"hum_min": 70, "hum_max": 30}, {"hum_max": 150}, {"temp_max": 500}, {"capacity": 0},
               {"capacity": 2.5}, {"capacity": "lots"}, {"temp_min": True}, {"temp_min": "nan"},
               {"temp_min": None}]
        for change in bad:
            r = self.mgmt.post("/api/staff/enclosures", json={**self.NEW, **change})
            self.assertEqual(r.status_code, 400, change)
            self.assertTrue(r.get_json()["error"])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM enclosures"), [(4,)])

    def test_staff_can_edit_details_but_not_archive(self):
        r = self.staff.patch("/api/staff/enclosures/penguin", json={"temp_max": 12, "capacity": 50})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["temp_max"], 12.0)
        self.assertEqual(r.get_json()["name"], "Penguin Pool")          # unchanged fields are kept
        self.assertEqual(self.staff.patch("/api/staff/enclosures/penguin", json={"temp_max": 1}).status_code, 400)
        self.assertEqual(self.staff.post("/api/staff/enclosures/penguin/archive").status_code, 403)
        self.assertEqual(self.staff.post("/api/staff/enclosures/penguin/restore").status_code, 403)
        self.assertEqual(self.staff.get("/api/staff/enclosures/archived").status_code, 403)

    def test_new_range_is_used_by_the_next_reading(self):
        self.staff.patch("/api/staff/enclosures/penguin", json={"temp_max": 8})
        self.client_reading("penguin", 10, 60)
        types = [a["alert_type"] for a in self.staff.get("/api/staff/alerts").get_json()]
        self.assertIn("temperature", types)

    def test_archive_hides_the_enclosure_everywhere_and_closes_its_alerts(self):
        self.client_reading("penguin", 19, 60)                          # opens a temperature alert
        self.staff.post("/api/device/crowd", headers=H, json={"zone_id": "penguin", "count": 5})
        self.assertEqual(self.mgmt.post("/api/staff/enclosures/penguin/archive").status_code, 200)
        ids = lambda rows, key: [r[key] for r in rows]                 # noqa: E731
        self.assertNotIn("penguin", ids(self.staff.get("/api/staff/enclosures/status").get_json(), "enclosure_id"))
        self.assertNotIn("penguin", ids(self.staff.get("/api/staff/crowd").get_json(), "zone_id"))
        self.assertNotIn("penguin", ids(self.staff.get("/api/staff/lighting").get_json(), "enclosure_id"))
        self.assertEqual(self.staff.get("/api/staff/alerts").get_json(), [])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM alerts WHERE enclosure_id='penguin' AND resolved_at IS NULL"), [(0,)])
        self.assertEqual(self.client_reading("penguin", 10, 60).status_code, 404)
        self.assertEqual(self.anon.post("/api/device/light/penguin", headers=H, json={"state": "on"}).status_code, 404)
        self.assertEqual(self.anon.post("/api/device/camera/penguin", headers=H, data=b"x").status_code, 404)
        self.assertEqual(self.anon.post("/api/device/crowd", headers=H, json={"zone_id": "penguin", "count": 1}).status_code, 404)
        self.assertEqual(self.anon.get("/api/public/enclosures/penguin/animals").status_code, 404)
        self.assertEqual(self.mgmt.post("/api/staff/enclosures/penguin/animals", json={"name": "A"}).status_code, 404)

    def test_archived_data_is_kept_and_visible_to_management(self):
        self.client_reading("penguin", 10, 60)
        self.mgmt.post("/api/staff/enclosures/penguin/archive")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM readings WHERE enclosure_id='penguin'"), [(1,)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM animals WHERE enclosure_id='penguin'"), [(2,)])
        listing = self.mgmt.get("/api/staff/enclosures/archived").get_json()
        self.assertEqual([e["enclosure_id"] for e in listing], ["penguin"])
        self.assertTrue(self.mgmt.get("/api/staff/enclosures/penguin").get_json()["archived"])
        self.assertEqual(self.mgmt.get("/api/staff/enclosures/penguin/history").status_code, 200)

    def test_restore(self):
        self.mgmt.post("/api/staff/enclosures/penguin/archive")
        self.assertEqual(self.mgmt.post("/api/staff/enclosures/penguin/restore").status_code, 200)
        self.assertIn("penguin", [e["enclosure_id"] for e in self.staff.get("/api/staff/enclosures/status").get_json()])
        self.assertEqual(self.client_reading("penguin", 10, 60).status_code, 200)
        self.assertEqual(self.mgmt.post("/api/staff/enclosures/penguin/restore").status_code, 404)   # not archived now
        self.assertEqual(self.mgmt.post("/api/staff/enclosures/nowhere/archive").status_code, 404)

    def test_archived_animal_photo_is_not_served(self):
        aid = self.animal_id("Snowy")
        self.upload(self.staff, aid, image_bytes())
        url = self.staff.get("/api/staff/enclosures/penguin/animals").get_json()[1]["photo_url"] or \
            self.staff.get("/api/staff/enclosures/penguin/animals").get_json()[0]["photo_url"]
        self.assertEqual(self.anon.get(url).status_code, 200)
        self.mgmt.post("/api/staff/enclosures/penguin/archive")
        self.assertEqual(self.anon.get(url).status_code, 404)


class HistoryTest(DetailBase):
    def add_reading(self, minutes_ago, temp, humidity, enclosure="penguin"):
        ts = (alerts.utcnow() - timedelta(minutes=minutes_ago)).strftime(alerts.FMT)
        self.sql("INSERT INTO readings (enclosure_id, temp, humidity, recorded_at) VALUES (?,?,?,?)",
                 (enclosure, temp, humidity, ts))

    def test_history_window_and_format(self):
        self.add_reading(30, 9.5, 60)
        self.add_reading(300, 8.0, 55)            # 5 hours ago
        h1 = self.staff.get("/api/staff/enclosures/penguin/history?hours=1").get_json()
        h6 = self.staff.get("/api/staff/enclosures/penguin/history?hours=6").get_json()
        self.assertEqual(len(h1["points"]), 1)
        self.assertEqual(len(h6["points"]), 2)
        self.assertTrue(h6["points"][0]["t"].endswith("Z"))
        self.assertEqual(h6["safe_temp"], [5.0, 15.0])
        self.assertEqual([p["temp"] for p in h6["points"]], [8.0, 9.5])  # oldest first

    def test_history_is_downsampled(self):
        for i in range(700):
            self.add_reading(i * 0.1, 10, 60)
        pts = self.staff.get("/api/staff/enclosures/penguin/history?hours=1").get_json()["points"]
        self.assertLessEqual(len(pts), 301)
        self.assertGreater(len(pts), 100)
        newest = max(p["t"] for p in pts)
        self.assertEqual(newest, pts[-1]["t"])                          # the latest reading is always kept

    def test_history_only_for_this_enclosure(self):
        self.add_reading(5, 10, 60, "penguin")
        self.add_reading(5, 30, 50, "reptile")
        pts = self.staff.get("/api/staff/enclosures/penguin/history").get_json()["points"]
        self.assertEqual([p["temp"] for p in pts], [10.0])

    def test_bad_hours_and_unknown_enclosure(self):
        self.assertEqual(self.staff.get("/api/staff/enclosures/penguin/history?hours=99").status_code, 400)
        self.assertEqual(self.staff.get("/api/staff/enclosures/penguin/history?hours=abc").status_code, 400)
        self.assertEqual(self.staff.get("/api/staff/enclosures/penguin/crowd?hours=2").status_code, 400)
        for tail in ("history", "alerts", "lightlog", "crowd", "animals", ""):
            self.assertEqual(self.staff.get(f"/api/staff/enclosures/nowhere/{tail}".rstrip("/")).status_code, 404, tail)

    def test_history_needs_login(self):
        for tail in ("history", "alerts", "lightlog", "crowd"):
            self.assertEqual(self.anon.get(f"/api/staff/enclosures/penguin/{tail}").status_code, 401)

    def test_alert_history_includes_resolved_alerts(self):
        post = lambda t: self.anon.post("/api/device/reading", headers=H,   # noqa: E731
                                        json={"enclosure_id": "penguin", "temp": t, "humidity": 60})
        post(19)
        post(10)
        post(19)
        rows = self.staff.get("/api/staff/enclosures/penguin/alerts").get_json()
        self.assertEqual([r["active"] for r in rows], [True, False])    # newest first
        self.assertTrue(rows[1]["ended"])
        self.assertIsNone(rows[0]["ended"])
        self.assertGreaterEqual(rows[1]["duration_seconds"], 0)
        self.assertEqual(self.staff.get("/api/staff/enclosures/reptile/alerts").get_json(), [])

    def test_light_log_for_one_enclosure(self):
        self.staff.post("/api/staff/lighting/penguin/mode", json={"mode": "force_on"})
        self.staff.post("/api/staff/lighting/reptile/mode", json={"mode": "force_off"})
        d = self.staff.get("/api/staff/enclosures/penguin/lightlog").get_json()
        self.assertEqual(len(d["log"]), 1)
        self.assertEqual(d["log"][0]["changed_by"], "ravi")
        self.assertEqual(d["settings"]["mode"], "force_on")

    def test_crowd_history(self):
        for n in (5, 9):
            self.staff.post("/api/device/crowd", headers=H, json={"zone_id": "penguin", "count": n})
        d = self.staff.get("/api/staff/enclosures/penguin/crowd?hours=1").get_json()
        self.assertEqual(d["capacity"], 40)
        self.assertEqual([p["count"] for p in d["points"]], [5, 9])


class PageTest(DetailBase):
    def test_detail_page_access(self):
        self.assertEqual(self.anon.get("/staff/enclosure/penguin").status_code, 302)
        r = self.staff.get("/staff/enclosure/penguin")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        for tab in ("Information", "Environment", "Alerts", "Lighting", "Crowd"):
            self.assertIn(tab, html)
        self.assertEqual(self.staff.get("/staff/enclosure/nowhere").status_code, 404)

    def test_enclosure_id_in_page_is_escaped(self):
        # the id comes from the URL, and unknown ids are refused before anything is rendered
        self.assertEqual(self.staff.get("/staff/enclosure/%3Cscript%3E").status_code, 404)

    def test_add_button_only_for_management(self):
        self.assertIn('id="add-enclosure"', self.mgmt.get("/management").get_data(as_text=True))
        self.assertNotIn('id="add-enclosure"', self.staff.get("/staff").get_data(as_text=True))
        self.assertIn("/staff/enclosure/", self.staff.get("/staff").get_data(as_text=True))

    def test_old_database_is_upgraded(self):
        """A Step 6 database has no archived_at column and no animals table: init-db must add both."""
        con = sqlite3.connect(self.tmp.name)
        con.execute("DROP TABLE animals")
        con.execute("ALTER TABLE enclosures DROP COLUMN archived_at")
        con.commit()
        con.close()
        with self.app.app_context():
            init_db()
        cols = [r[1] for r in self.sql("PRAGMA table_info(enclosures)")]
        self.assertIn("archived_at", cols)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM animals"), [(5,)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM enclosures"), [(4,)])

    def test_new_code_on_old_database_gives_a_clear_message(self):
        con = sqlite3.connect(self.tmp.name)
        con.execute("ALTER TABLE enclosures DROP COLUMN archived_at")
        con.commit()
        con.close()
        r = self.staff.get("/api/staff/enclosures/status")
        self.assertEqual(r.status_code, 503)
        self.assertIn("init-db", r.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
