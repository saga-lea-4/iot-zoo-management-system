CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('staff', 'management'))
);

CREATE TABLE IF NOT EXISTS enclosures (
    enclosure_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    species TEXT,
    temp_min REAL, temp_max REAL,
    hum_min REAL,  hum_max REAL,
    capacity INTEGER,
    archived_at TIMESTAMP             -- UTC; set when management archives the enclosure (Step 7)
);

CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enclosure_id TEXT NOT NULL,
    temp REAL,
    humidity REAL,
    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (enclosure_id) REFERENCES enclosures(enclosure_id)
);
CREATE INDEX IF NOT EXISTS idx_readings_enc_time ON readings(enclosure_id, recorded_at);

-- Used from Step 2 (environment alerts)
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enclosure_id TEXT NOT NULL,
    alert_type TEXT NOT NULL,        -- 'temperature' / 'humidity' / ...
    value REAL,
    triggered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_notified_at TIMESTAMP,
    resolved_at TIMESTAMP,
    FOREIGN KEY (enclosure_id) REFERENCES enclosures(enclosure_id)
);

-- Sample enclosures. The safe ranges are illustrative: replace them with
-- values from real care guidelines for your chosen species, and cite them.
INSERT OR IGNORE INTO enclosures
 (enclosure_id, name, species, temp_min, temp_max, hum_min, hum_max, capacity) VALUES
 ('reptile',  'Reptile House',    'Iguana (sample)',     26, 35, 40, 60, 30),
 ('penguin',  'Penguin Pool',     'Penguin (sample)',     5, 15, 50, 70, 40),
 ('frog',     'Rainforest House', 'Tree frog (sample)',  22, 28, 70, 90, 25),
 ('owl',      'Nocturnal House',  'Owl (sample)',        18, 24, 40, 60, 20);

-- Lighting (Step 4). Schedule times are local time, HH:MM, and may cross midnight.
CREATE TABLE IF NOT EXISTS light_settings (
    enclosure_id TEXT PRIMARY KEY,
    on_time TEXT NOT NULL,
    off_time TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto', 'force_on', 'force_off')),
    override_until TIMESTAMP,         -- UTC; a manual override ends here
    actual_state TEXT,                -- what the light node last reported: 'on' / 'off'
    last_seen TIMESTAMP,              -- UTC, last check-in from the light node
    FOREIGN KEY (enclosure_id) REFERENCES enclosures(enclosure_id)
);

CREATE TABLE IF NOT EXISTS light_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enclosure_id TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    action TEXT NOT NULL,
    at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO light_settings (enclosure_id, on_time, off_time) VALUES
 ('reptile', '07:00', '19:00'),
 ('penguin', '07:00', '19:00'),
 ('frog',    '07:00', '19:00'),
 ('owl',     '18:00', '06:00');

-- SOS (Step 5)
CREATE TABLE IF NOT EXISTS sos_posts (
    post_id TEXT PRIMARY KEY,
    location_name TEXT NOT NULL,
    last_heartbeat TIMESTAMP,         -- UTC, last time the post checked in
    offline_notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sos_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'post',      -- 'post' (phone SOS is added with the visitor dashboard)
    post_id TEXT,
    lat REAL, lng REAL,
    triggered_at TIMESTAMP NOT NULL,
    last_notified_at TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved')),
    acknowledged_by TEXT, acknowledged_at TIMESTAMP,
    resolved_at TIMESTAMP,
    resolution TEXT,                           -- 'resolved' or 'false_alarm'
    FOREIGN KEY (post_id) REFERENCES sos_posts(post_id)
);

INSERT OR IGNORE INTO sos_posts (post_id, location_name) VALUES
 ('sos_01', 'Near the Penguin Pool'),
 ('sos_02', 'Near the Reptile House');

-- Crowd counting (Step 6). One row per count; source is 'camera' or 'manual'.
CREATE TABLE IF NOT EXISTS crowd_counts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zone_id TEXT NOT NULL,            -- same ids as enclosures.enclosure_id
    count INTEGER NOT NULL,
    recorded_at TIMESTAMP NOT NULL,   -- UTC
    source TEXT NOT NULL DEFAULT 'camera',
    FOREIGN KEY (zone_id) REFERENCES enclosures(enclosure_id)
);
CREATE INDEX IF NOT EXISTS idx_crowd_zone_time ON crowd_counts(zone_id, recorded_at);

-- Animals (Step 7). Visitors see: name, species, sex, age, origin, arrived_on, fun_fact, photo.
-- Only staff and management see: notes (health, diet, behaviour) and hidden animals.
CREATE TABLE IF NOT EXISTS animals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enclosure_id TEXT NOT NULL,
    name TEXT NOT NULL,
    species TEXT,
    sex TEXT NOT NULL DEFAULT 'unknown' CHECK (sex IN ('male', 'female', 'unknown')),
    born_on TEXT,                     -- YYYY-MM-DD, optional (age is worked out from it)
    origin TEXT,                      -- where the animal came from
    arrived_on TEXT,                  -- YYYY-MM-DD, optional
    fun_fact TEXT,                    -- public
    notes TEXT,                       -- STAFF ONLY
    photo TEXT,                       -- file name inside uploads/animals/
    visible INTEGER NOT NULL DEFAULT 1,   -- 0 = hidden from visitors
    updated_by TEXT,
    updated_at TIMESTAMP,
    FOREIGN KEY (enclosure_id) REFERENCES enclosures(enclosure_id)
);
CREATE INDEX IF NOT EXISTS idx_animals_enclosure ON animals(enclosure_id);

-- Visits and visitor reports (Step 8). Filled by the visitor dashboard (a later step);
-- until then they stay empty and the management page shows honest empty states.
-- A visit is one anonymous group check-in: no names, no phone numbers.
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_in_at TIMESTAMP NOT NULL,     -- UTC
    children INTEGER NOT NULL DEFAULT 0,
    teens INTEGER NOT NULL DEFAULT 0,
    adults INTEGER NOT NULL DEFAULT 0,
    seniors INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_visits_time ON visits(checked_in_at);

CREATE TABLE IF NOT EXISTS visitor_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TIMESTAMP NOT NULL,        -- UTC
    category TEXT NOT NULL DEFAULT 'other',
    enclosure_id TEXT,
    message TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    resolved_at TIMESTAMP
);

-- Small key/value settings. 'demo' = '1' marks a database filled by tools/seed_demo.py.
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Map pins added or moved by management (Step 13). Positions are GPS points.
CREATE TABLE IF NOT EXISTS map_pins (
    id TEXT PRIMARY KEY,              -- a built-in pin id (an override), an enclosure id, or p_<name> for a new place
    kind TEXT NOT NULL,               -- enclosure / restroom / food / aid
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    enclosure_id TEXT,
    updated_by TEXT,
    updated_at TIMESTAMP
);
