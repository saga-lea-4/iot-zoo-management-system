"""Send made-up crowd counts, so the dashboard and alerts can be tried with no camera
and no pictures.

    python tools/simulate_crowd.py --key YOUR_DEVICE_KEY
    python tools/simulate_crowd.py --key YOUR_DEVICE_KEY --rush penguin --normal 30 --rush-secs 40

Counts drift gently in each zone. With --rush, that zone fills past its capacity for
--rush-secs seconds after every --normal seconds, so you can watch the overcrowding
alert open, remind, and clear. Press Ctrl+C to stop.
"""
import argparse
import json
import random
import time
import urllib.request

CAPACITY = {"reptile": 30, "penguin": 40, "frog": 25, "owl": 20}   # same as schema.sql

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--interval", type=float, default=5.0)
parser.add_argument("--rush", choices=sorted(CAPACITY), help="zone that periodically fills up")
parser.add_argument("--normal", type=float, default=30.0)
parser.add_argument("--rush-secs", type=float, default=40.0)
parser.add_argument("--count", type=int, default=0, help="stop after this many rounds (0 = forever)")
args = parser.parse_args()
if args.rush and args.normal < 5:
    print("Note: --normal below 5 would make the rush permanent. Using 20 instead.")
    args.normal = 20.0

level = {z: c * 0.3 for z, c in CAPACITY.items()}
start = time.time()
rounds = 0
print("Simulating crowd counts. Press Ctrl+C to stop.")
try:
    while True:
        rush_now = bool(args.rush) and ((time.time() - start) % (args.normal + args.rush_secs)) >= args.normal
        for zone, cap in CAPACITY.items():
            level[zone] = max(0, min(cap * 0.6, level[zone] + random.uniform(-2, 2)))
            n = round(cap * 0.95) if (rush_now and zone == args.rush) else round(level[zone])
            body = json.dumps({"zone_id": zone, "count": n}).encode()
            req = urllib.request.Request(args.server + "/api/device/crowd", data=body, headers={
                "Content-Type": "application/json", "X-Device-Key": args.key})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    print(f"{zone:8s} {n:3d} / {cap:<3d} -> {r.status}{'  <-- rush' if rush_now and zone == args.rush else ''}")
            except Exception as exc:
                print(f"{zone:8s} failed: {exc}")
        rounds += 1
        if args.count and rounds >= args.count:
            break
        time.sleep(args.interval)
except KeyboardInterrupt:
    print("\nStopped.")
