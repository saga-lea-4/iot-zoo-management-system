"""Build a labeled test folder for the people counter from the COCO dataset.

COCO already has every person labeled, so nobody has to count or rename photos by hand.
This script picks photos with 1 to 10 clearly visible people and copies them into
test_photos/ with the true count in the name (people_5_000000123456.jpg), and writes
test_photos/labels.csv. Then tools/accuracy_test.py can score the detectors.

SMALL DOWNLOAD (recommended, about 250 MB once, then 8 MB):
    1. Download http://images.cocodataset.org/annotations/annotations_trainval2017.zip
    2. Take out the one small file you need, then delete the zip:
           unzip -j annotations_trainval2017.zip annotations/instances_val2017.json
    3. Run (it downloads only the photos it picks, from the web address in the label file):
           python tools/make_test_set.py --download --annotations instances_val2017.json

FULL DOWNLOAD (if you already have the 780 MB photo folder val2017):
    python tools/make_test_set.py --images ~/Downloads/val2017 \
        --annotations ~/Downloads/annotations/instances_val2017.json

Options: --per-count 5 (photos per count from 1 to 10), --min-area 2000 (smallest person
that counts, in pixels; photos that also contain smaller people are skipped, because
nobody can say whether those should be counted).

COCO labels are CC BY 4.0 (cite: Lin et al., "Microsoft COCO: Common Objects in Context",
ECCV 2014). The photos come from Flickr under their own licences: use them for testing only.
"""
import argparse
import csv
import json
import os
import random
import shutil
import sys
import urllib.request

PERSON = 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", help="folder with the COCO photos (val2017); not needed with --download")
    ap.add_argument("--download", action="store_true", help="download only the chosen photos from the web")
    ap.add_argument("--annotations", required=True, help="path to instances_val2017.json")
    ap.add_argument("--out", default="test_photos", help="output folder (default test_photos)")
    ap.add_argument("--per-count", type=int, default=5, help="photos for each count 1..10 (default 5)")
    ap.add_argument("--max-count", type=int, default=10)
    ap.add_argument("--min-area", type=float, default=2000.0)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()

    if not a.download and not (a.images and os.path.isdir(a.images)):
        sys.exit("Give --images FOLDER (photos already on disk) or use --download.")
    if not os.path.isfile(a.annotations):
        sys.exit(f"Annotation file not found: {a.annotations}")
    with open(a.annotations) as f:
        data = json.load(f)

    names = {im["id"]: im["file_name"] for im in data["images"]}
    urls = {im["id"]: im.get("coco_url") for im in data["images"]}
    big, ambiguous = {}, set()
    for an in data["annotations"]:
        if an["category_id"] != PERSON:
            continue
        i = an["image_id"]
        if an.get("iscrowd", 0) or an["area"] < a.min_area:
            ambiguous.add(i)                    # crowd blob or tiny person: true count is unclear
        else:
            big[i] = big.get(i, 0) + 1

    by_count = {}
    for i, n in big.items():
        if i in ambiguous or not 1 <= n <= a.max_count:
            continue
        if a.download and urls[i] or (a.images and os.path.isfile(os.path.join(a.images, names[i]))):
            by_count.setdefault(n, []).append(i)

    random.seed(a.seed)
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for n in range(1, a.max_count + 1):
        pool = by_count.get(n, [])
        for i in random.sample(pool, min(a.per_count, len(pool))):
            new = f"people_{n}_{os.path.splitext(names[i])[0]}.jpg"
            dest = os.path.join(a.out, new)
            local = os.path.join(a.images, names[i]) if a.images else None
            if local and os.path.isfile(local):
                shutil.copyfile(local, dest)
            else:
                try:
                    urllib.request.urlretrieve(urls[i], dest)
                except Exception as exc:
                    print(f"  could not download {urls[i]}: {exc}")
                    continue
            rows.append((new, n))
        print(f"{n:2d} people: {min(a.per_count, len(pool))} photos (of {len(pool)} available)")
    with open(os.path.join(a.out, "labels.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "true_count"])
        w.writerows(rows)
    print(f"\nCopied {len(rows)} photos into {a.out}/ with labels.csv")
    print(f"Next: python tools/accuracy_test.py {a.out}")


if __name__ == "__main__":
    main()
