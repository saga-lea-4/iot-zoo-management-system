"""People counting on a JPEG snapshot (Step 6).

The ESP32-CAM only takes pictures. The counting happens here, on the laptop.
OpenCV is imported only when the first picture arrives, so the rest of the system
runs without it. Two detectors:

  hog        OpenCV's built-in people detector. Needs no download. Works best on
             upright, fully visible people from a high or mid-height camera.
             It misses people who are partly hidden or very small, and it can
             count objects that are not people. Expect to calibrate it.
  mobilenet  MobileNet-SSD (person class). Usually better. Put these two files in
             models/ yourself (see README):
               MobileNetSSD_deploy.prototxt  (or .prototxt.txt)
               MobileNetSSD_deploy.caffemodel

  yolo       YOLO (Ultralytics), pre-trained on COCO, no training needed. The most
             reliable of the three. Needs: pip install ultralytics (see README).
             Choose it with DETECTOR=yolo in .env. Model: YOLO_MODEL (default yolo11s.pt,
             downloaded automatically the first time), YOLO_CONFIDENCE (default 0.35).

DETECTOR=auto uses mobilenet when both files exist, otherwise hog.
DETECTOR=yolo is never picked automatically, so installing it cannot change anything by surprise.
Pictures are processed in memory and are not saved.
"""
import os

import config

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
PERSON_CLASS_ID = 15          # in the MobileNet-SSD (VOC) label list
MIN_CONFIDENCE = float(os.environ.get("MIN_CONFIDENCE", "0.5"))   # lower = finds more people, more false hits


class CounterUnavailable(Exception):
    """OpenCV or the requested model is not installed."""


_state = {}


def _cv2():
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise CounterUnavailable(
            "OpenCV is not installed. Run: pip install -r requirements-vision.txt") from exc
    return cv2, np


def _mobilenet_files():
    proto = next((p for p in (os.path.join(MODEL_DIR, "MobileNetSSD_deploy.prototxt"),
                              os.path.join(MODEL_DIR, "MobileNetSSD_deploy.prototxt.txt"))
                  if os.path.exists(p)), None)
    model = os.path.join(MODEL_DIR, "MobileNetSSD_deploy.caffemodel")
    return (proto, model) if proto and os.path.exists(model) else None


def detector_name():
    want = config.DETECTOR
    if want == "yolo":
        return "yolo"
    if want == "mobilenet":
        return "mobilenet"
    if want == "hog":
        return "hog"
    return "mobilenet" if _mobilenet_files() else "hog"


def decode(jpeg_bytes):
    cv2, np = _cv2()
    img = cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a readable image")
    return img


def count_hog(img):
    cv2, np = _cv2()
    if "hog" not in _state:
        if not hasattr(cv2, "HOGDescriptor"):
            raise CounterUnavailable(
                f"This OpenCV ({cv2.__version__}) has no built-in people detector (HOG). "
                "Fix: pip uninstall -y opencv-python-headless && "
                "pip install -r requirements-vision.txt   (it installs OpenCV 4)")
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        _state["hog"] = hog
    h, w = img.shape[:2]
    if w > 640:                                   # smaller picture = faster, and HOG likes ~640 px
        img = cv2.resize(img, (640, int(h * 640 / w)))
    rects, weights = _state["hog"].detectMultiScale(img, winStride=(8, 8), padding=(8, 8), scale=1.05)
    if len(rects) == 0:
        return 0
    boxes = [[int(x), int(y), int(rw), int(rh)] for (x, y, rw, rh) in rects]
    scores = [float(s) for s in np.array(weights).reshape(-1)]
    keep = cv2.dnn.NMSBoxes(boxes, scores, 0.0, 0.4)      # merge overlapping boxes
    return len(keep)


def count_mobilenet(img):
    cv2, np = _cv2()
    if "net" not in _state:
        files = _mobilenet_files()
        if not files:
            raise CounterUnavailable("MobileNet-SSD files not found in models/")
        _state["net"] = cv2.dnn.readNetFromCaffe(*files)
    blob = cv2.dnn.blobFromImage(cv2.resize(img, (300, 300)), 0.007843, (300, 300), 127.5)
    net = _state["net"]
    net.setInput(blob)
    det = net.forward()
    n = 0
    for i in range(det.shape[2]):
        if int(det[0, 0, i, 1]) == PERSON_CLASS_ID and float(det[0, 0, i, 2]) >= MIN_CONFIDENCE:
            n += 1
    return n


def count_yolo(img):
    """People in one picture with a pre-trained YOLO model (class 0 = person in COCO)."""
    if "yolo" not in _state:
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise CounterUnavailable(
                "YOLO is not installed. Run: pip install ultralytics   "
                "(or use DETECTOR=mobilenet in .env)") from exc
        _state["yolo"] = YOLO(os.environ.get("YOLO_MODEL", "yolo11s.pt"))
    conf = float(os.environ.get("YOLO_CONFIDENCE", "0.35"))
    result = _state["yolo"].predict(img, classes=[0], conf=conf, imgsz=640, verbose=False)[0]
    return len(result.boxes)


def count_people(jpeg_bytes):
    """Number of people in one JPEG. Raises ValueError for a bad image and
    CounterUnavailable when OpenCV or the model is missing."""
    img = decode(jpeg_bytes)
    name = detector_name()
    if name == "yolo":
        return count_yolo(img)
    return count_mobilenet(img) if name == "mobilenet" else count_hog(img)
