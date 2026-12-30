"""Accuracy test for the people counter, on a folder of photos.

Step 1: make a list of the photos (one row each) with an empty true_count column:

    python tools/accuracy_test.py test_photos --make-list

  This writes test_photos/labels.csv. Open it in a spreadsheet or text editor and
  type the real number of people for each photo, then save.

Step 2: run the test:

    python tools/accuracy_test.py test_photos

  It prints one line per photo (true count, detected count, error), then the
  average error and how often the count was exactly right.

Shortcut: a photo named like people_5_a.jpg is read as 5 people, so no list is needed.
"""
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

EXT = (".jpg", ".jpeg", ".png")


def photos(folder):
    return sorted(f for f in os.listdir(folder) if f.lower().endswith(EXT))


def count_from_name(name):
    m = re.match(r"people_(\d+)", name, re.I)
    return int(m.group(1)) if m else None


def read_labels(folder):
    path = os.path.join(folder, "labels.csv")
    labels = {}
    if os.path.exists(path):
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                v = (row.get("true_count") or "").strip()
                if v.isdigit():
                    labels[row["file"]] = int(v)
    return labels


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    folder = sys.argv[1]
    if not os.path.isdir(folder):
        raise SystemExit(f"Folder not found: {folder}")
    files = photos(folder)
    if not files:
        raise SystemExit(f"No .jpg or .png photos in {folder}")

    if "--make-list" in sys.argv:
        path = os.path.join(folder, "labels.csv")
        old = read_labels(folder)
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["file", "true_count"])
            for name in files:
                known = old.get(name, count_from_name(name))
                w.writerow([name, "" if known is None else known])
        print(f"Wrote {path} with {len(files)} photos. Fill in true_count, save, then run without --make-list.")
        return

    import counter
    labels = read_labels(folder)
    rows = []
    detail = []
    print(f"Detector: {counter.detector_name()}\n")
    print(f"{'photo':32} {'true':>5} {'found':>6} {'error':>6}")
    for name in files:
        true = labels.get(name, count_from_name(name))
        if true is None:
            print(f"{name:32} {'?':>5}   (no true count, skipped)")
            continue
        with open(os.path.join(folder, name), "rb") as f:
            found = counter.count_people(f.read())
        rows.append((true, found))
        detail.append((name, true, found))
        print(f"{name:32} {true:>5} {found:>6} {found - true:>+6}")
    if not rows:
        raise SystemExit("\nNo photos had a true count. Run with --make-list first.")
    n = len(rows)
    mae = sum(abs(f - t) for t, f in rows) / n
    exact = sum(1 for t, f in rows if t == f)
    print(f"\nPhotos tested:        {n}")
    print(f"Average error:        {mae:.2f} people per photo")
    print(f"Exactly right:        {exact} of {n} ({100 * exact / n:.0f}%)")
    print(f"Missed people:        {sum(max(0, t - f) for t, f in rows)} of {sum(t for t, _ in rows)}")

    # Results file and a table that can be pasted into the report or the slides.
    out = os.path.join(folder, "accuracy_results.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "true_count", "detected", "error"])
        for name, t, fnd in detail:
            w.writerow([name, t, fnd, fnd - t])
    groups = [("1 to 3 people", 1, 3), ("4 to 6 people", 4, 6), ("7 to 10 people", 7, 10), ("11 or more", 11, 10**6)]
    print("\nTable for the report (copy this):\n")
    print("| Crowd size | Photos | Average error | Exactly right | Missed people |")
    print("|---|---|---|---|---|")
    for label, lo, hi in groups + [("All photos", 0, 10**6)]:
        g = [(t, f) for t, f in rows if lo <= t <= hi]
        if not g:
            continue
        gm = sum(abs(f - t) for t, f in g) / len(g)
        ge = sum(1 for t, f in g if t == f)
        miss = sum(max(0, t - f) for t, f in g)
        print(f"| {label} | {len(g)} | {gm:.2f} | {ge} of {len(g)} ({100 * ge / len(g):.0f}%) | {miss} of {sum(t for t, _ in g)} |")
    print(f"\nPer-photo results saved to {out}")


if __name__ == "__main__":
    main()
