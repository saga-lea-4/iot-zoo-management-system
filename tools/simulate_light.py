"""Pretend to be an enclosure's lighting node (ESP32 + RTC + MOSFET + LED strip + LDR).

    python tools/simulate_light.py --key YOUR_DEVICE_KEY --enclosure reptile
    python tools/simulate_light.py --key YOUR_DEVICE_KEY --enclosure reptile --fault

Every few seconds it reports its state to the server and receives the schedule
and mode, then switches its pretend light exactly as the real firmware will:
it follows the schedule in Auto mode, and obeys Force ON / Force OFF.
With --fault the pretend lamp is broken: it is switched on but the room stays dark,
so the server raises a "lamp fault" alert.
Press Ctrl+C to stop.
"""
import argparse
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lighting  # noqa: E402  (the same schedule rule the firmware uses)

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--enclosure", default="reptile")
parser.add_argument("--interval", type=float, default=5.0)
parser.add_argument("--fault", action="store_true", help="the lamp is broken: on, but the room stays dark")
parser.add_argument("--count", type=int, default=0, help="stop after this many check-ins (0 = run forever)")
args = parser.parse_args()

state = "off"
settings = {"on_time": "07:00", "off_time": "19:00", "mode": "auto"}
rounds = 0
print(f"Pretending to be the {args.enclosure} lighting node. Press Ctrl+C to stop.")
try:
    while True:
        dark = True if state == "off" else args.fault        # a working lamp lights the room
        body = json.dumps({"state": state, "ldr_dark": dark}).encode()
        req = urllib.request.Request(f"{args.server}/api/device/light/{args.enclosure}", data=body, headers={
            "Content-Type": "application/json", "X-Device-Key": args.key})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                settings = json.loads(resp.read().decode())
        except Exception as exc:
            print("server not reachable, keeping the last settings:", exc)

        wanted = lighting.desired_on(settings["mode"], settings["on_time"], settings["off_time"],
                                     lighting.local_minutes())
        new_state = "on" if wanted else "off"
        if new_state != state:
            print(f"light {state.upper()} -> {new_state.upper()}  "
                  f"(mode {settings['mode']}, schedule {settings['on_time']}-{settings['off_time']})")
            state = new_state
        rounds += 1
        if args.count and rounds >= args.count:
            break
        time.sleep(args.interval)
except KeyboardInterrupt:
    print("\nStopped.")
