"""Fill the demo zoo with animals that match what Bannerghatta Biological Park (Bengaluru) shows.

    python tools/load_bannerghatta_demo.py

Run it from the project folder with the virtual environment active. It
  - renames three enclosures: reptile -> Reptile House, frog -> Lion Den, owl -> Bird Aviary
    (the IDs stay the same, so the sensor boards keep working) and sets their safe ranges;
  - leaves the Penguin Pool as it is;
  - replaces the built-in sample animals (and any earlier run of this script) in those three
    enclosures with the animals below. Animals that staff added by hand are not touched.

The species are ones Bannerghatta shows (lions, king cobra, Indian rock python, crocodiles, monitor
lizards, peafowl, hornbills, parakeets and owls). The given names, birth and arrival dates and
origins are SAMPLE data for the project, not records of real animals. Safe to run again."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import alerts                      # noqa: E402
from app import create_app         # noqa: E402
from db import get_db, init_db     # noqa: E402

ENCLOSURES = {
    # id: (name, species, temp_min, temp_max, hum_min, hum_max, capacity or None to keep)
    "reptile": ("Reptile House", "Indian reptiles", 22, 34, 40, 80, None),
    "frog": ("Lion Den", "Lion", 15, 32, 30, 70, 30),
    "owl": ("Bird Aviary", "Indian birds", 18, 32, 40, 75, 30),
}

# enclosure, name, species, scientific name, sex, born_on, origin, arrived_on, fun fact
ANIMALS = [
    ("reptile", "Naga", "King cobra", "Ophiophagus hannah", "male", "2016-05-12", "Rescued by the Forest Department", "2018-03-04",
     "The king cobra is the world's longest venomous snake, and it eats other snakes."),
    ("reptile", "Kaveri", "Indian rock python", "Python molurus", "female", "2015-08-20", "Rescued by the Forest Department", "2017-01-18",
     "After a big meal, an Indian rock python can go for weeks without eating."),
    ("reptile", "Goda", "Bengal monitor lizard", "Varanus bengalensis", "male", "2019-02-10", "Rescued by the Forest Department", "2020-07-22",
     "A monitor lizard flicks its forked tongue to smell the air around it."),
    ("reptile", "Magar", "Mugger crocodile", "Crocodylus palustris", "male", "2012-06-30", "Transferred from another Indian zoo", "2014-09-09",
     "Mugger crocodiles dig burrows to escape the summer heat."),
    ("frog", "Simba", "Lion", "Panthera leo", "male", "2018-04-03", "Zoo-bred", "2019-02-14",
     "A lion's roar can be heard from about 8 km away."),
    ("frog", "Nala", "Lion", "Panthera leo", "female", "2019-09-15", "Zoo-bred", "2020-05-20",
     "Lionesses do most of the hunting for the pride."),
    ("frog", "Kesari", "Lion", "Panthera leo", "female", "2024-06-18", "Zoo-bred", "2024-06-18",
     "Lion cubs are born with spots that fade as they grow up."),
    ("owl", "Mayura", "Indian peafowl", "Pavo cristatus", "male", "2020-03-08", "Zoo-bred", "2021-01-10",
     "Only the male peacock has the long, colourful train. It is India's national bird."),
    ("owl", "Garuda", "Great hornbill", "Buceros bicornis", "male", "2017-04-20", "Rescued by the Forest Department", "2019-11-02",
     "The big yellow casque on a hornbill's bill is hollow."),
    ("owl", "Mithu", "Rose-ringed parakeet", "Psittacula krameri", "unknown", "2022-07-01", "Rescued by the Forest Department", "2023-02-14",
     "Rose-ringed parakeets can copy human speech."),
    ("owl", "Chinnu", "Spotted owlet", "Athene brama", "unknown", None, "Rescued by the Forest Department", "2023-10-05",
     "An owl cannot move its eyes, so it turns its head up to about 270 degrees instead."),
]


def main():
    app = create_app()
    with app.app_context():
        init_db()
        db = get_db()
        now = alerts.now_str()
        for eid, (name, species, tmin, tmax, hmin, hmax, cap) in ENCLOSURES.items():
            if not db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=?", (eid,)).fetchone():
                print(f"Skipped {eid}: this enclosure does not exist in your database")
                continue
            db.execute("UPDATE enclosures SET name=?, species=?, temp_min=?, temp_max=?, hum_min=?, hum_max=? WHERE enclosure_id=?",
                       (name, species, tmin, tmax, hmin, hmax, eid))
            if cap:
                db.execute("UPDATE enclosures SET capacity=? WHERE enclosure_id=?", (cap, eid))
            db.execute("DELETE FROM animals WHERE enclosure_id=? AND updated_by IN ('system', 'demo')", (eid,))
        added = 0
        for eid, name, species, sci, sex, born, origin, arrived, fact in ANIMALS:
            if eid not in ENCLOSURES or not db.execute("SELECT 1 FROM enclosures WHERE enclosure_id=?", (eid,)).fetchone():
                continue
            db.execute("""INSERT INTO animals (enclosure_id, name, species, scientific_name, sex, born_on, origin, arrived_on,
                                               fun_fact, notes, visible, updated_by, updated_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,1,'demo',?)""",
                       (eid, name, species, sci, sex, born, origin, arrived, fact, "Demo data for the project.", now))
            added += 1
        db.commit()
        print(f"Done. Renamed {len(ENCLOSURES)} enclosures and added {added} animals.")
        for r in db.execute("SELECT enclosure_id, name FROM enclosures WHERE archived_at IS NULL ORDER BY name"):
            print("  ", r["enclosure_id"], "->", r["name"])


if __name__ == "__main__":
    main()
