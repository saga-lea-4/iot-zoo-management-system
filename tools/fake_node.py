"""Pretend to be an ESP32 node, so you can test alerts without hardware.

    python tools/fake_node.py --key YOUR_DEVICE_KEY
    python tools/fake_node.py --key YOUR_DEVICE_KEY --enclosure penguin --delay 1

It sends 2 normal readings, 3 too-hot readings, then 2 normal ones.
Expected: one alert (and one Telegram message), then "back in the safe range".
"""
import argparse
import json
import time
import urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("--server", default="http://localhost:5000")
parser.add_argument("--key", required=True)
parser.add_argument("--enclosure", default="reptile")
parser.add_argument("--delay", type=float, default=2.0)
args = parser.parse_args()

sequence = [(30.0, 50)] * 2 + [(40.0, 50)] * 3 + [(30.0, 50)] * 2
for temp, hum in sequence:
    body = json.dumps({"enclosure_id": args.enclosure, "temp": temp, "humidity": hum}).encode()
    req = urllib.request.Request(args.server + "/api/device/reading", data=body, headers={
        "Content-Type": "application/json", "X-Device-Key": args.key})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"sent {temp} C / {hum} %  ->  {resp.status} {resp.read().decode()}")
    except Exception as exc:
        print("failed:", exc)
    time.sleep(args.delay)
