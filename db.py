import sqlite3
from datetime import datetime, timezone
from flask import current_app, g

# Sample animals, added once when the animals table is first created.
SAMPLE_ANIMALS = [
    # enclosure, name, species, sex, born_on, origin, arrived_on, fun_fact, notes, visible
    ("reptile", "Iggy", "Green iguana (sample)", "male", "2021-03-10", "Zoo-bred (sample)", "2021-09-01",
     "Green iguanas are strong swimmers.", "Eats twice a day. Sample note.", 1),
    ("penguin", "Snowy", "Humboldt penguin (sample)", "female", "2019-05-02", "Rescued and rehomed (sample)",
     "2020-01-15", "A penguin's flippers work like wings underwater.", "Sample note: check feathers weekly.", 1),
    ("penguin", "Pebble", "Humboldt penguin (sample)", "male", "2024-08-20", "Zoo-bred (sample)", "2024-08-20",
     "Penguins can drink salt water.", "New arrival, settling in. Hidden from visitors for now (sample).", 0),
    ("frog", "Lily", "Tree frog (sample)", "female", "2023-06-01", "Zoo-bred (sample)", "2023-06-01",
     "Tree frogs have sticky toe pads for climbing.", "", 1),
    ("owl", "Luna", "Barn owl (sample)", "unknown", None, "Rescued (sample)", "2022-11-05",
     "Owls can turn their heads about 270 degrees.", "Sample note: prefers a dim corner.", 1),
]


SAMPLE_SCIENTIFIC = {"Iggy": "Iguana iguana", "Snowy": "Spheniscus humboldti", "Pebble": "Spheniscus humboldti",
                     "Lily": "Hyla arborea", "Luna": "Tyto alba"}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Create missing tables and upgrade an older database. Safe to run again at any time."""
    db = get_db()
    had_animals = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='animals'").fetchone() is not None
    with current_app.open_resource("schema.sql") as f:
        db.executescript(f.read().decode("utf8"))
    # Upgrade from Step 6 and earlier: enclosures gained an archived_at column.
    cols = {r["name"] for r in db.execute("PRAGMA table_info(enclosures)")}
    if "archived_at" not in cols:
        db.execute("ALTER TABLE enclosures ADD COLUMN archived_at TIMESTAMP")
    # Upgrade for the visitor dashboard: extra columns on tables that already exist.
    def add_cols(table, wanted):
        have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
        for name, ddl in wanted:
            if name not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    add_cols("visits", [("visitor_id", "TEXT")])
    add_cols("visitor_reports", [("visitor_id", "TEXT"), ("lat", "REAL"), ("lng", "REAL"),
                                 ("photo", "TEXT"), ("urgent", "INTEGER NOT NULL DEFAULT 0"),
                                 ("in_progress_at", "TIMESTAMP"), ("handled_by", "TEXT")])
    add_cols("sos_events", [("visitor_id", "TEXT")])
    add_cols("animals", [("scientific_name", "TEXT")])
    if not had_animals:
        now = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        for enc, name, species, sex, born, origin, arrived, fact, notes, visible in SAMPLE_ANIMALS:
            if db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=?", (enc,)).fetchone():
                db.execute("""INSERT INTO animals (enclosure_id, name, species, sex, born_on, origin,
                              arrived_on, fun_fact, notes, visible, updated_by, updated_at)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (enc, name, species, sex, born, origin, arrived, fact, notes, visible,
                            "system", now))
    # Scientific names for the sample animals, also for a database made before this column existed.
    for name, sci in SAMPLE_SCIENTIFIC.items():
        db.execute("UPDATE animals SET scientific_name=? WHERE name=? AND scientific_name IS NULL AND updated_by='system'",
                   (sci, name))
    db.commit()
