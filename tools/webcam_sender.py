import argparse, json, time, urllib.request, urllib.error
import cv2

ap = argparse.ArgumentParser()
ap.add_argument("--key", required=True)
ap.add_argument("--enclosure", required=True)
ap.add_argument("--server", default="http://localhost:5000")
ap.add_argument("--camera", type=int, default=0)
ap.add_argument("--interval", type=float, default=5)
ap.add_argument("--preview", action="store_true")
a = ap.parse_args()

cap = cv2.VideoCapture(a.camera)
if not cap.isOpened():
    raise SystemExit("Could not open the camera. Try --camera 1")
print("Camera opened. Ctrl+C to stop.")
last = 0
try:
    while True:
        ok, frame = cap.read()
        if not ok:
            time.sleep(1)
            continue
        frame = cv2.resize(frame, (640, int(frame.shape[0] * 640 / frame.shape[1])))
        if a.preview:
            cv2.imshow("camera (press q to close)", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
        if time.time() - last < a.interval:
            continue
        last = time.time()
        jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
        req = urllib.request.Request(f"{a.server}/api/device/camera/{a.enclosure}", data=jpeg, method="POST",
                                     headers={"Content-Type": "image/jpeg", "X-Device-Key": a.key})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.loads(r.read())
                print(f"count {d['count']}, steady count {d['smoothed']} ({d['detector']})")
        except urllib.error.HTTPError as e:
            print("HTTP", e.code, e.read().decode()[:200])
        except Exception as e:
            print("Error:", e)
except KeyboardInterrupt:
    pass
cap.release()
