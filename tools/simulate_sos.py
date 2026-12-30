"""Pretend to be an SOS post (ESP32 + big button + LED + buzzer).

    python tools/simulate_sos.py --key YOUR_DEVICE_KEY --post sos_01

Press Enter in this terminal to "hold the button" for 2 seconds. The post sends the
alert and then shows its LED the way the real post will:
    idle   dim LED
    RED    alert sent, waiting for staff
    GREEN  a staff member acknowledged: help is on the way
Staff acknowledge and close the alert from the dashboard.
Use --press-after 3 to press automatically after 3 seconds (for testing).
Press Ctrl+C to stop.
"""
import argparse
import json
import select
import sys
import time
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--post", default="sos_01")
parser.add_argument("--interval", type=float, default=2.0, help="seconds between check-ins")
parser.add_argument("--press-after", type=float, default=None, help="press the button automatically after N seconds")
parser.add_argument("--max-seconds", type=float, default=0, help="stop after this long (0 = run forever)")
args = parser.parse_args()


def call(path):
    req = urllib.request.Request(args.server + path, data=json.dumps({"post_id": args.post}).encode(), headers={
        "Content-Type": "application/json", "X-Device-Key": args.key})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


LED = {"none": "idle (dim)", "open": "RED  - alert sent, waiting for staff",
       "acknowledged": "GREEN - help is on the way"}
shown = None
auto_pressed = False
start = time.time()
print(f"SOS post {args.post}. Press Enter to hold the button. Ctrl+C to stop.")
try:
    while True:
        press = False
        if args.press_after is not None:
            if not auto_pressed and time.time() - start >= args.press_after:
                auto_pressed = True                      # press automatically, once
                press = True
        elif select.select([sys.stdin], [], [], 0)[0]:
            sys.stdin.readline()
            press = True
        if press:
            for sec in (1, 2):
                print(f"holding the button... {sec}s")
                time.sleep(1)
            try:
                print("sent:", call("/api/device/sos"))
            except Exception as exc:
                print("could not send, the real post would beep and retry:", exc)
        try:
            state = call(f"/api/device/sos/{args.post}/poll")["state"]
        except Exception as exc:
            print("server not reachable:", exc)
            state = shown
        if state != shown and state is not None:
            print("LED:", LED[state])
            shown = state
        if args.max_seconds and time.time() - start >= args.max_seconds:
            break
        time.sleep(args.interval)
except KeyboardInterrupt:
    print("\nStopped.")
