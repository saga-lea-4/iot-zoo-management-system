"""Attach photos to animals in one go.

    python tools/attach_animal_photos.py [folder]

1. Put the pictures in one folder (default: animal_photos/ inside the project).
2. Name each file after the animal it shows: naga.jpg, simba.png, mayura.jpeg, ...
   (not case sensitive; .jpg, .jpeg and .png work. Convert .webp pictures first.)
3. Run the command. It prints which animals got a photo and which have none yet.

Each picture is re-saved safely, exactly as when staff upload it on the website, and it replaces
the animal's old photo. Use your own pictures, or ones whose licence allows it (for example from
Wikimedia Commons) and keep the credit in your report."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import alerts                      # noqa: E402
import config                      # noqa: E402
import detail                      # noqa: E402
import photos                      # noqa: E402
from app import create_app         # noqa: E402
from db import get_db, init_db     # noqa: E402

EXTENSIONS = (".jpg", ".jpeg", ".png")


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else "animal_photos"
    if not os.path.isdir(folder):
        print(f"Folder '{folder}' not found. Create it and put the pictures inside, named after the animals.")
        return 1
    app = create_app()
    with app.app_context():
        init_db()
        db = get_db()
        target = detail._photo_folder()
        done, unmatched = [], []
        for fname in sorted(os.listdir(folder)):
            stem, ext = os.path.splitext(fname)
            if ext.lower() not in EXTENSIONS:
                continue
            rows = db.execute("SELECT * FROM animals WHERE lower(name)=? ORDER BY id", (stem.strip().lower(),)).fetchall()
            if not rows:
                unmatched.append(fname)
                continue
            with open(os.path.join(folder, fname), "rb") as fh:
                data = fh.read()
            if len(data) > config.PHOTO_MAX_BYTES:
                print(f"Skipped {fname}: larger than {config.PHOTO_MAX_BYTES // 1_000_000} MB")
                continue
            for row in rows:
                try:
                    saved = photos.save_animal_photo(data, target)
                except ValueError as exc:
                    print(f"Skipped {fname}: {exc}")
                    break
                db.execute("UPDATE animals SET photo=?, updated_by=?, updated_at=? WHERE id=?",
                           (saved, "demo", alerts.now_str(), row["id"]))
                photos.remove_photo(target, row["photo"])
                done.append(f"{row['name']} ({fname})")
        db.commit()
        print(f"Photos added: {len(done)}")
        for d in done:
            print("   ", d)
        if unmatched:
            print("No animal with these names (check the spelling):", ", ".join(unmatched))
        missing = [r["name"] for r in db.execute("SELECT name FROM animals WHERE photo IS NULL ORDER BY name")]
        if missing:
            print("Still without a photo:", ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
