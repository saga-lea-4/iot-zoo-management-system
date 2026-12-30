"""Simulate all four enclosure nodes, so you can build and test without hardware.

    python tools/simulate_all.py --key YOUR_DEVICE_KEY
    python tools/simulate_all.py --key YOUR_DEVICE_KEY --incident penguin --normal 20 --incident-secs 30

Readings drift gently inside each enclosure's safe range, one round every
--interval seconds. With --incident, that enclosure goes too warm for
--incident-secs seconds after every --normal seconds, so you can watch an alert
appear, send a Telegram message, and clear again.
Press Ctrl+C to stop.
"""
import argparse
import json
import random
import time
import urllib.request

# enclosure: ((temp_min, temp_max), (humidity_min, humidity_max)), same as schema.sql
RANGES = {
    "reptile": ((26, 35), (40, 60)),
    "penguin": ((5, 15), (50, 70)),
    "frog":    ((22, 28), (70, 90)),
    "owl":     ((18, 24), (40, 60)),
}

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--interval", type=float, default=10.0, help="seconds between rounds")
parser.add_argument("--incident", choices=sorted(RANGES), help="enclosure that periodically overheats")
parser.add_argument("--normal", type=float, default=120.0, help="normal seconds before each incident")
parser.add_argument("--incident-secs", type=float, default=60.0)
parser.add_argument("--skip", nargs="*", default=[], choices=sorted(RANGES), help="enclosures that have a real board, so do not simulate them")
parser.add_argument("--count", type=int, default=0, help="stop after this many rounds (0 = run forever)")
args = parser.parse_args()

if args.incident and args.normal < 5:
    # With no normal period the incident would never end, and the alert would never clear.
    print(f"Note: --normal {args.normal:g} would make the incident permanent. Using --normal 20 instead.")
    args.normal = 20.0


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


state = {k: [sum(t) / 2, sum(h) / 2] for k, (t, h) in RANGES.items()}
start = time.time()
rounds = 0
print("Simulating", ", ".join(k for k in RANGES if k not in args.skip), "- press Ctrl+C to stop.")
try:
    while True:
        elapsed = time.time() - start
        incident_now = bool(args.incident) and (elapsed % (args.normal + args.incident_secs)) >= args.normal
        for name, ((t_lo, t_hi), (h_lo, h_hi)) in RANGES.items():
            if name in args.skip:
                continue
            t, h = state[name]
            # drift gently, staying in the middle half of the safe range
            t = clamp(t + random.uniform(-0.3, 0.3), t_lo + (t_hi - t_lo) * 0.25, t_hi - (t_hi - t_lo) * 0.25)
            h = clamp(h + random.uniform(-1.0, 1.0), h_lo + (h_hi - h_lo) * 0.25, h_hi - (h_hi - h_lo) * 0.25)
            state[name] = [t, h]
            send_t = t_hi + 4 if (incident_now and name == args.incident) else t
            body = json.dumps({"enclosure_id": name, "temp": round(send_t, 1), "humidity": round(h, 1)}).encode()
            req = urllib.request.Request(args.server + "/api/device/reading", data=body, headers={
                "Content-Type": "application/json", "X-Device-Key": args.key})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    flag = "  <-- too warm" if send_t != t else ""
                    print(f"{name:8s} {send_t:5.1f} C  {h:4.0f} %  -> {resp.status}{flag}")
            except Exception as exc:
                print(f"{name:8s} failed: {exc}")
        rounds += 1
        if args.count and rounds >= args.count:
            break
        time.sleep(args.interval)
except KeyboardInterrupt:
    print("\nStopped.")
