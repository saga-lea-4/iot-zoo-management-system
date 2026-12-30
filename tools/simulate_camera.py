"""Send picture files to the server, the way an ESP32-CAM will.

    python tools/simulate_camera.py --key YOUR_DEVICE_KEY --zone penguin --folder test_photos
    python tools/simulate_camera.py --key YOUR_DEVICE_KEY --zone penguin --image crowd1.jpg --interval 5 --loop

Each JPEG is posted as the raw request body. The server counts the people and prints
the count here. Put 10-15 photos with a known number of people in a folder, and compare
the printed counts with the real ones to see how accurate the detector is on YOUR pictures.
Name files with the true count to get a comparison automatically, e.g. people_5_front.jpg.
Press Ctrl+C to stop.
"""
import argparse
import glob
import json
import os
import re
import time
import urllib.error
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--zone", required=True, help="enclosure id, e.g. penguin")
parser.add_argument("--image", help="one JPEG file")
parser.add_argument("--folder", help="a folder of JPEG files")
parser.add_argument("--interval", type=float, default=5.0, help="seconds between pictures")
parser.add_argument("--loop", action="store_true", help="repeat forever")
args = parser.parse_args()

files = []
if args.image:
    files.append(args.image)
if args.folder:
    for pattern in ("*.jpg", "*.jpeg", "*.JPG", "*.JPEG"):
        files += sorted(glob.glob(os.path.join(args.folder, pattern)))
if not files:
    raise SystemExit("Give --image or --folder with at least one JPEG.")


def send(path):
    with open(path, "rb") as f:
        body = f.read()
    req = urllib.request.Request(f"{args.server}/api/device/camera/{args.zone}", data=body, headers={
        "Content-Type": "image/jpeg", "X-Device-Key": args.key})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp), None
    except urllib.error.HTTPError as exc:
        return None, f"{exc.code} {exc.read().decode(errors='replace')}"
    except Exception as exc:
        return None, str(exc)


errors = 0
total_diff = 0
checked = 0
try:
    while True:
        for path in files:
            result, err = send(path)
            name = os.path.basename(path)
            if err:
                errors += 1
                print(f"{name:30s} failed: {err}")
            else:
                line = f"{name:30s} counted {result['count']:3d}   (shown on dashboard: {result['smoothed']})  [{result.get('detector', '?')}]"
                m = re.search(r"(?:^|_)(\d+)(?:_|\.|$)", name)
                if m:
                    truth = int(m.group(1))
                    checked += 1
                    total_diff += abs(result["count"] - truth)
                    line += f"   true {truth}"
                print(line)
            time.sleep(args.interval)
        if not args.loop:
            break
except KeyboardInterrupt:
    print("\nStopped.")
if checked:
    print(f"\nAverage error on {checked} labelled pictures: {total_diff / checked:.1f} people")
if errors:
    print(f"{errors} picture(s) failed.")
