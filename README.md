# IoT-Based Zoo Management System: starter backend (Steps 0 and 1)

Flask + SQLite backend with login, roles and the first device route.

## Run it

```bash
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env                # Windows: copy .env.example .env
# edit .env and set SECRET_KEY and DEVICE_KEY to long random strings

python manage.py init-db
python manage.py create-user ravi staff
python manage.py create-user director management

flask --app app run --host 0.0.0.0 --port 5000
```

`--host 0.0.0.0` lets your ESP32 reach the laptop over WiFi. Find the laptop's IP with `ipconfig` (Windows) or `ifconfig` (Mac/Linux) and use it in the ESP32 firmware.

## Check it works ("Done when")

1. Open http://localhost:5000/health. It should show `{"status":"ok"}`.
2. Open http://localhost:5000/login and log in as `ravi`. You land on the staff placeholder page.
3. While logged out, http://localhost:5000/api/staff/enclosures/status returns 401.
4. Send a fake reading (replace the key with your DEVICE_KEY):

```bash
curl -X POST http://localhost:5000/api/device/reading \
  -H "Content-Type: application/json" -H "X-Device-Key: YOUR_DEVICE_KEY" \
  -d '{"enclosure_id":"reptile","temp":31.2,"humidity":52}'
```

Refresh the staff page and the reptile enclosure shows the reading.

5. Run the tests: `python -m unittest discover -s tests -v`

## Files

| File | Purpose |
|---|---|
| `app.py` | Routes: login, logout, device reading, staff status |
| `auth.py` | `require_role` and `require_device_key` |
| `db.py`, `schema.sql` | SQLite connection and tables (users, enclosures, readings, alerts) |
| `manage.py` | `init-db` and `create-user` commands |
| `config.py`, `.env.example` | Settings and secrets from environment variables |
| `templates/` | Login page and a placeholder dashboard |
| `tests/test_smoke.py` | Checks login, roles and the device key |

## Notes

- The four sample enclosures use illustrative safe ranges. Replace them with values from real care guidelines for your species.
- Never commit `.env` or `zoo.db` to Git (already in `.gitignore`).
- Next, Step 2: the ESP32 + DHT22 firmware posting to `/api/device/reading`, the alert rule and Telegram.

---

# Step 2: environment alerts and the ESP32 node

## What changed in this version

| File | Change |
|---|---|
| `alerts.py` (new) | Safe-range check, alert records, Telegram sender, repeat-message limit |
| `app.py` | Each reading now runs the alert check. New routes: `/api/staff/alerts` and `/api/staff/alerts/summary`. `/` redirects to the login page |
| `config.py`, `.env.example` | New `REMINDER_MINUTES` setting |
| `manage.py` | New command: `python manage.py test-telegram` |
| `tools/fake_node.py` (new) | Pretends to be an ESP32 so you can test alerts without hardware |
| `firmware/env_node/` (new) | ESP32 + DHT22 sketch and `config.h.example` |
| `templates/staff.html` | Placeholder page now also lists active alerts |
| `tests/test_alerts.py` (new) | 8 tests for the alert rules |

Your `.env`, `zoo.db` and `venv` are not part of the update, so copying these files over your folder keeps them.

## How the alert works

1. A reading arrives and is saved.
2. It is compared with that enclosure's safe temperature and humidity range.
3. **First time out of range:** an alert is created and one Telegram message is sent.
4. **Still out of range:** no new message, except a reminder every `REMINDER_MINUTES` (15 by default).
5. **Back in range:** the alert is closed and one "back in the safe range" message is sent.

If Telegram is not set up, alerts are still saved and shown, and the message is printed in the server terminal.

## Test it without hardware

With the server running, in a second terminal (virtual environment active):

```bash
python tools/fake_node.py --key YOUR_DEVICE_KEY
```

It sends 2 normal readings, 3 too-hot readings, then 2 normal ones. Watch:
- the server terminal (or Telegram) shows one alert message, then one recovery message
- while the reading is too hot, the staff page lists an active alert for the reptile house

Try another enclosure with `--enclosure penguin` (a 30 degree reading is too hot for the penguin pool).

## Set up the Telegram bot (about 5 minutes)

1. In Telegram, search for **@BotFather**, send `/newbot` and follow the prompts. It gives you a **bot token**.
2. Open a chat with your new bot and send it any message.
3. In a browser, open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`. Find `"chat":{"id": ...}` in the result. That number is your **chat ID**.
4. Put both in `.env`:
   ```
   TELEGRAM_BOT_TOKEN=your-token
   TELEGRAM_CHAT_ID=your-chat-id
   ```
5. Restart the server, then run `python manage.py test-telegram`. You should receive "Test message from the zoo system".

Treat the token like a password. Don't share it or commit `.env`. For a staff group, add the bot to the group and use the group's chat ID (it starts with a minus sign).

## Flash the ESP32 (when your hardware is ready)

1. Install the Arduino IDE and add ESP32 board support (Boards Manager, "esp32" by Espressif).
2. Install the libraries "DHT sensor library" and "Adafruit Unified Sensor" (Library Manager).
3. Copy `firmware/env_node/config.h.example` to `firmware/env_node/config.h` and fill in your WiFi name and password, your laptop's IP, the same `DEVICE_KEY` as the server's `.env`, and the enclosure ID.
4. Wire the DHT22: VCC to 3V3, GND to GND, DATA to GPIO 4 (a bare 4-pin sensor also needs a 10k resistor between VCC and DATA).
5. Open `env_node.ino`, choose board "ESP32 Dev Module", upload, and open the Serial Monitor at 115200 baud.
6. You should see lines like `{"enclosure_id":"reptile","temp":29.5,"humidity":48.0} -> HTTP 200` every 30 seconds.

The laptop and the ESP32 must be on the same WiFi network, and the laptop's firewall must allow port 5000.

Run the tests any time with `python -m unittest discover -s tests -v`.


---

# Step 3: staff dashboard

| File | Change |
|---|---|
| `templates/staff.html` | The real dashboard: alert strip, four enclosure cards, active alerts list, refreshes every 10 seconds (Bootstrap) |
| `app.py` | The enclosure status now includes `age_seconds` and `stale`, and alerts include `since_seconds` |
| `alerts.py`, `config.py` | `age_seconds()` helper and the `STALE_SECONDS` setting (default 120) |
| `tests/test_dashboard.py` (new) | 6 tests for stale detection, alert age and the page |

## Try it

1. Log in as `ravi` and open http://localhost:5000/staff (the page needs internet once to load the Bootstrap styling).
2. Cards show "No data yet" until a reading arrives.
3. Run `python tools/fake_node.py --key YOUR_DEVICE_KEY --delay 5` in a second terminal. Watch the reptile card turn red with an alert, and turn green again.
4. Stop sending readings and wait 2 minutes. The card shows "No recent data", and the top strip says an enclosure is not reporting.

Card states: Normal (green), Alert (red), No recent data (amber, last reading older than `STALE_SECONDS`), No data yet (grey).

## Step 3 update: status strip and the four-enclosure simulator

- `templates/staff.html`: the top strip no longer says "All enclosures normal" when enclosures are not reporting. It is red for active alerts, amber for "No active alerts" with enclosures not reporting, and green only when every enclosure is reporting and normal.
- `tools/simulate_all.py` (new): pretends to be all four ESP32 nodes, so you can build and test without hardware.

```bash
# normal readings for all four enclosures every 10 seconds
python tools/simulate_all.py --key YOUR_DEVICE_KEY

# the penguin pool overheats for 60 seconds after every 2 minutes (watch the alert)
python tools/simulate_all.py --key YOUR_DEVICE_KEY --incident penguin

# quick test: the incident starts immediately and lasts 30 seconds
python tools/simulate_all.py --key YOUR_DEVICE_KEY --incident penguin --normal 20 --incident-secs 30 --interval 5
```

Press Ctrl+C to stop. When you stop it, the cards change to "No recent data" after 2 minutes.

---

# Step 4: lighting

Each enclosure has a lighting schedule (on and off times, which may cross midnight, for example 18:00 to 06:00). Staff can change the times, or force the light On or Off. A manual override returns to Auto after 3 hours. The light node reports whether the light is on and whether the room is dark, and the server raises a "possible lamp fault" alert if the light is on but the room is dark.

## Update an existing project

1. Stop the server (`Ctrl+C`).
2. Copy these files over your folder: `app.py`, `alerts.py`, `config.py`, `lighting.py` (new), `schema.sql`, `.env.example`, `templates/staff.html`, `tools/simulate_light.py` (new), `tests/test_lighting.py` (new).
3. **Run `python manage.py init-db` once more.** It adds the new lighting tables and the default schedules, and keeps your users and readings.
4. Start the server again.

## Try it without hardware

1. Open http://localhost:5000/staff. A new **Lighting** panel lists the four enclosures. Each shows "Offline" until a light node checks in.
2. In a second terminal (virtual environment active), pretend to be the reptile house's light node:

```bash
python tools/simulate_light.py --key YOUR_DEVICE_KEY --enclosure reptile
```

3. The panel now shows "Light ON" or "Light OFF" depending on the schedule and the current time of your laptop. Set the schedule to a window that includes the current time to see it turn on.
4. Click **On**, **Off** or **Auto**. Within about 5 seconds the simulator prints the change (`light ON -> OFF`) and the panel updates.
5. Change the times and press **Save**. The simulator follows the new schedule.
6. Try the lamp fault: stop the simulator and run it again with `--fault`. A "Lamp fault" badge appears, the strip shows an active alert, and one alert message is produced. Run it without `--fault` and the alert clears.

## Notes

- Schedule times use the server's local time, so set your laptop's time zone to India Standard Time.
- A light node that has not checked in for `LIGHT_OFFLINE_SECONDS` (60) is shown as Offline.
- Settings: `OVERRIDE_HOURS` (default 3) in `.env`.
- The dashboard's time inputs are not redrawn while you are typing in them.
- The real ESP32 lighting firmware comes later, when you have the parts. It follows the same schedule rule as `lighting.py`.

---

# Step 5: SOS

SOS posts (a big button on a post near an enclosure) send an alert with their fixed location. Staff see a red banner above everything on the staff dashboard, with an **Acknowledge** button. The alert is repeated every minute until someone acknowledges it. After acknowledging, staff close it with **Resolved** or **False alarm**. A post that stops checking in is reported as not responding.

Phone SOS from the visitor dashboard comes later, with the visitor dashboard (it needs the geofence check first).

## Update an existing project

1. Stop the server (`Ctrl+C`).
2. Copy these files over your folder: `app.py`, `config.py`, `schema.sql`, `.env.example`, `sos.py` (new), `templates/staff.html`, `tools/simulate_sos.py` (new), `tests/test_sos.py` (new).
3. **Run `python manage.py init-db` once more.** It adds the SOS tables and two sample posts (`sos_01`, `sos_02`) and keeps your data.
4. Start the server again.

## Try it without hardware

1. Open http://localhost:5000/staff. A new **SOS posts** list shows both posts as "Not connected yet".
2. In a second terminal (virtual environment active), run the simulated post:

```bash
python tools/simulate_sos.py --key YOUR_DEVICE_KEY --post sos_01
```

   The post shows "Online" on the dashboard within a few seconds.
3. In that terminal press **Enter** to "hold the button". After 2 seconds the post sends the alert, and its LED shows **RED**.
4. On the dashboard, within 5 seconds, a red SOS banner appears at the top, and the browser tab title shows a warning.
5. Click **Acknowledge**. The simulated LED turns **GREEN** ("help is on the way"), and the banner turns amber with **Resolved** and **False alarm** buttons.
6. Click **Resolved**. The banner disappears and the simulated LED goes back to idle.
7. Repeat alerts: press the button, wait a little over a minute without acknowledging, and the server prints an "UNANSWERED SOS" message. (To test faster, set `SOS_REPEAT_SECONDS=10` in `.env`.)
8. Offline post: press `Ctrl+C` in the simulator and wait 3 minutes. The dashboard shows the post as "Not responding" and the server produces one message about it.

## Notes

- The repeat-alert loop starts with the first request after the server starts, and checks every 10 seconds.
- If the first message does not get through (for example the network drops), it is retried on the next check, not a minute later.
- A second press while an SOS is still open is ignored, so one person pressing repeatedly does not flood staff.
- Settings in `.env`: `SOS_REPEAT_SECONDS` (60) and `SOS_OFFLINE_SECONDS` (180).
- The real SOS post firmware (button hold, LED, buzzer, WiFi) comes later, when you have the parts. It will call the same two routes the simulator uses.

---

# Step 6: crowd counting from camera pictures

An ESP32-CAM will only take pictures and post them. The people counting runs on the laptop. Until you have the camera, `tools/simulate_camera.py` posts picture files the same way.

## Update your project

1. Stop the server (`Ctrl+C`).
2. Copy these over your folder: `app.py`, `config.py`, `schema.sql`, `.env.example`, `crowd.py` (new), `counter.py` (new), `requirements-vision.txt` (new), `models/` (new), `templates/staff.html`, `tools/simulate_camera.py` (new), `tools/simulate_crowd.py` (new), `tests/test_crowd.py` (new).
3. `python manage.py init-db` (adds the `crowd_counts` table, keeps your data).
4. For picture counting only: `pip install -r requirements-vision.txt`. (The simulated counts below do not need it.)
5. Start the server.

## Try it with no pictures

```bash
python tools/simulate_crowd.py --key YOUR_DEVICE_KEY --rush penguin --normal 30 --rush-secs 60
```

Open /staff. The **Crowd** panel shows each enclosure as Low / Medium / High. After about 30 seconds Penguin Pool fills past 75%: the card gets an "Overcrowded" badge, it appears in **Active alerts**, and one Telegram message is sent (or printed in the server window if Telegram is not set up). When the rush ends it clears once the crowd is below 65%.

## Try it with pictures

```bash
python tools/simulate_camera.py --key YOUR_DEVICE_KEY --zone penguin --folder test_photos
```

Pictures are processed in memory and are not saved.

**Measure the accuracy on your own photos.** Take 10-15 photos with a known number of people (0, 2, 5, 10...). Name each file with the true count, for example `people_5_a.jpg`. The script prints the counted number next to the true one and an average error at the end. Put that table in your report. Do not claim an accuracy figure you have not measured.

## Detectors

- **HOG** (default): built into OpenCV, nothing to download. It works best on upright, fully visible people. It misses people who are small, partly hidden or in groups, so it undercounts in a real crowd.
- **MobileNet-SSD** (optional, usually better): download `MobileNetSSD_deploy.prototxt` and `MobileNetSSD_deploy.caffemodel` from a source you trust and put both in `models/`. With `DETECTOR=auto` (default) the server then uses it automatically. Check the files are real: the `.caffemodel` is about 23 MB. A file of a few hundred bytes is an error page, not a model.
- Set `DETECTOR=hog` or `DETECTOR=mobilenet` in `.env` to force one.

## Rules

- Level = count / capacity: Low under 40%, Medium under 75%, High from 75%.
- The dashboard shows the median of the last 3 counts, so one wrong frame does not change it.
- The overcrowding alert opens at High and clears below 65%, so it does not flip on and off around the limit.
- A count older than 2 minutes shows "No recent data" (`CAMERA_STALE_SECONDS`).
- Errors from the picture route: 403 wrong key, 404 unknown zone, 400 empty or unreadable picture, 413 over 2 MB, 503 OpenCV not installed.
- The camera sends to `/api/device/camera/<enclosure_id>` with header `X-Device-Key`, and the picture as the raw body.

---

# Step 7: enclosure details, animals and enclosure management

## What is new

- Click an enclosure card on the dashboard to open its **detail page** with five tabs:
  **Information** (the animals, with photos), **Environment** (temperature and humidity charts for the last 1, 6 or 24 hours),
  **Alerts** (past and current), **Lighting** (the on/off log) and **Crowd** (count history).
- Staff and management can **add, edit and delete animals** and **upload, replace or remove photos**.
- **Management** has a **+ Add enclosure** button, can **archive** an enclosure (and restore it from "Archived enclosures").
  **Staff** can only edit an enclosure's details (name, species, safe ranges, capacity).
- Visitors will see a safe part of the animal information (see below). The visitor page itself comes later,
  but the data route for it already exists: `/api/public/enclosures/<id>/animals`.
- **Fix:** the SOS banner on the staff dashboard was broken by an earlier edit of mine (the page showed no SOS alerts).
  It works again, and a test now checks that every function the pages call exists.

## Update your project

1. Stop the server (`Ctrl+C`).
2. Copy these over your folder: `app.py`, `config.py`, `db.py`, `schema.sql`, `crowd.py`, `requirements.txt`,
   `detail.py` (new), `photos.py` (new), `templates/staff.html`, `templates/enclosure.html` (new),
   `tests/test_detail.py` (new), `tests/test_dashboard.py`, `tests/test_crowd.py`.
   (Or unzip the whole step 7 zip over your folder. It does not touch `.env` or `zoo.db`.)
3. Install the new package: `pip install -r requirements.txt` (adds Pillow, used for photos).
4. **Run `python manage.py init-db`.** It adds the animals table, the "archived" column, and five sample animals. Your data is kept.
5. Start the server again.

If you forget step 4, the dashboard now says "The database is out of date..." instead of failing silently.

## Try it

1. Log in as `director` (management) and open http://localhost:5000/management. Each card now ends with "Animals & history".
2. Click **Penguin Pool**. Two sample animals appear. One (Pebble) is marked **Hidden from visitors**.
3. Click **Edit** on Snowy, change something, choose a JPEG or PNG photo and **Save**.
4. Open the **Environment** tab. With `simulate_all.py` running for a while you will see the chart fill in. Try Last 1 h / 6 h / 24 h.
5. Back on the dashboard click **+ Add enclosure**, fill in the form and save. A new card appears with "No data yet".
   The message tells you its ID. A sensor board for it must use that ID in its firmware settings.
6. Open the new enclosure and click **Archive enclosure** twice (the second click confirms). It disappears from the dashboard and appears under
   **Archived enclosures**, where **Restore** brings it back.
7. Log in as `ravi` (staff): there is no Add or Archive button, but **Edit details** and the animal editing work.

## What visitors will and will not see

| Visitors see | Only staff and management see |
|---|---|
| Photo, name, species, sex, age, origin, arrival date, fun fact | Staff notes (health, diet, behaviour) |
| Only animals that are not hidden | Hidden animals and their photos |

Test it yourself: `http://localhost:5000/api/public/enclosures/penguin/animals` works without logging in and shows no notes.

## Rules and limits

- Photos: JPEG or PNG, up to 3 MB. Each is re-saved as a JPEG (largest side 1024 px). GPS and camera data in the original are dropped.
  The file name you chose is never used: files are stored as random names in `uploads/animals/`.
- Archiving keeps all readings, alerts and animals. The enclosure's open alerts are closed, and its sensor node gets "unknown enclosure" until it is restored.
- Changing safe ranges applies from the next reading, which re-checks any open alert.
- Your 4-channel relay board controls four lights. A fifth enclosure needs a second relay board.

# Step 8: Management dashboard

Log in as a management user and open `/management`. It has four parts:

- **Overview**: a status band (all clear / needs attention / SOS), visitor numbers, age groups, busiest enclosures
  (from the real crowd counts), alerts per day, SOS response time and report fix time. Switch between the last 7 and 30 days.
  Every chart has a **Table view** button, and there is a light/dark theme switch.
- **Enclosures**: the list, **Add enclosure**, and Restore for archived ones. Open an enclosure to edit it or archive it.
- **Visitor reports**: reports from visitors, with Mark resolved.
- **Live operations**: the staff dashboard (SOS, lighting, crowd, alerts).

## Update your project
1. Stop the server, copy the new files over the old ones.
2. Run `python manage.py init-db` (adds the tables `visits`, `visitor_reports`, `app_meta`; your data is kept).
3. Start the server again.

Visitor numbers and reports stay empty (with a short message) until the visitor page is built. They are the only
parts that need it. Everything else uses your real data already.

## See it filled, with demo data
The demo data goes into a **separate** file, so your real `zoo.db` is never touched:

    python tools/seed_demo.py                # creates demo.db
    DATABASE=demo.db python app.py           # Windows PowerShell:  $env:DATABASE="demo.db"; python app.py

Log in as `demo-director` / `demo1234`. A yellow "Demo data" label shows on every page of the demo. Day totals use UTC days.

# Step 9: one design for every page

The staff dashboard (Live operations), the enclosure page and the login page now use the same design as the
management page. The shared parts are in `static/ui.css` (look), `static/ui.js` (small helpers, dark theme switch)
and `templates/base.html` (side menu). Nothing about how the system works changed; only how it looks.

## Update your project
Copy the files over the old ones (do not skip the new `static/` folder), then start the server again.
No `init-db` is needed for this step. If the page looks unstyled, the `static/` folder was not copied.
Staff users see Live operations only. Management users also see Overview, Enclosures and Visitor reports.

# Step 10: first real enclosure (ESP32 + DHT22 + ESP32-CAM)

One enclosure, real hardware. Use the enclosure ID `reptile` (or any ID shown on your dashboard) for both boards.

1. Server: `python app.py --host 0.0.0.0` (see "How to run"). Note your laptop's IP and the `DEVICE_KEY` in `.env`.
2. Sensor board: flash `firmware/env_node/` (ESP32 + DHT22). Watch the Serial Monitor for `HTTP 200`.
3. Camera board: copy `firmware/cam_node/config.h.example` to `config.h`, fill it in, choose board **AI Thinker ESP32-CAM**, upload.
   The Serial Monitor prints one line per picture, for example `31245 bytes -> HTTP 200 {"count":3,...}`.
4. Open the dashboard: the enclosure card shows the temperature, and the Crowd panel shows the people count.

Both boards and the laptop must be on the same 2.4 GHz WiFi, and the laptop's firewall must allow port 5000.

## Step 11: Visitor dashboard (no login)

Open `http://<laptop-ip>:5000/visit` on a phone (a QR code can point here). Try it from your laptop with `http://localhost:5000/visit?demo=1`.

What it does: location check (the live map opens only inside the zoo), a one-time group check-in, a map with pins coloured by crowd level, walking directions drawn along the paths with progress, a crowd list, animal information, a report form (photo optional), and an SOS tab that alerts staff with the visitor's location.

Copy these over your project, then run `python manage.py init-db` once (it adds a few columns) and restart the server:
`visitor.py`, `zoomap.py` (new), `app.py`, `db.py`, `sos.py`, `management.py`, `config.py`, `templates/visitor.html` (new), `templates/staff.html`, `templates/management.html`, `static/visitor.css`, `static/visitor.js` (new), `static/ui.css`, `tests/test_visitor.py` (new).

Set your real zoo location in `.env` (otherwise the default is a point on the RVCE campus):
`ZOO_LAT=...`, `ZOO_LNG=...`, `ZOO_RADIUS_M=350`.
The pin and path positions are in `zoomap.py` (metres from the centre). Phone location needs HTTPS on a real phone; for the demo use the demo location button.

## Step 12: Combined firmware

- `firmware/enclosure_node/` replaces `env_node`: DHT22 + lamp (relay or LED) + optional LDR on one ESP32. It follows the server's schedule and the staff On/Off override.
- `firmware/sos_node/`: the SOS post (button held 2 s, red and green LEDs, buzzer).
Each folder has a `config.h.example`. Copy it to `config.h`, edit it, and open the `.ino` in the Arduino IDE (board "ESP32 Dev Module").

## Step 13: real map and fuller animal cards

**Real map.** The visitor page now shows an OpenStreetMap map (Leaflet, stored in `static/vendor/leaflet`). Pins, the walking route and your own dot are drawn on top of it, and your phone's GPS moves the dot. The pins sit at the metre offsets from `ZOO_LAT` and `ZOO_LNG` in `zoomap.py`, so set those two values in `.env` to your real zoo and adjust the numbers in `zoomap.py` to match its paths. The phone needs internet for the map pictures. If they cannot load, the page falls back to the drawn map by itself.

**Animal cards.** Each animal now has a scientific (biological) name. Visitors see the given name, species, scientific name, age, the date it came to the zoo and how long ago that was, plus sex, origin and the fun fact. Staff set the scientific name in the animal form. After copying the files, run `python manage.py init-db` once; it adds the column and fills in the sample animals.

**Map pins from the website.** Management has a new **Map pins** page (`/management/map`). Choose a type (enclosure, restrooms, cafe or first aid), tap the real map where it is and press **Add to map**. Drag any pin to move it; built-in pins can be reset. Visitors get the new pin and a walking path to it at once. To add a new enclosure, first create it on the **Enclosures** page, then give it a pin here. Run `python manage.py init-db` once after copying the files; it adds the `map_pins` table.

**Guided setup for a new enclosure.** On management's **Enclosures** page, choose **Guided setup: animals, map pin, monitoring**. One page takes the name, safe ranges, capacity and lamp times, a tap on the map for the pin, and any animals (given name, species, scientific name, sex, birth and arrival dates, origin, fun fact). Nothing is saved if any part is wrong. When it is saved, the page shows the exact `ENCLOSURE_ID` lines for the sensor board, a test command that sends a reading without hardware, and the camera command for crowd counting.
