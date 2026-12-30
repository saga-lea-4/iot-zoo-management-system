"""Check the picture counter on its own, without the server.

    python tools/check_counter.py test_photos/people_5_a.jpg

Prints the OpenCV version, which detector is used, and the count. If something is
broken, the full error is printed here, so you can see exactly what failed.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import counter  # noqa: E402

try:
    import cv2
    print("OpenCV:", cv2.__version__)
except Exception as exc:
    raise SystemExit(f"OpenCV could not be imported: {type(exc).__name__}: {exc}")
print("Detector:", counter.detector_name())
for path in sys.argv[1:] or ["(give at least one picture path)"]:
    try:
        with open(path, "rb") as f:
            print(f"{os.path.basename(path)}: {counter.count_people(f.read())} people")
    except Exception:
        import traceback
        print(f"{path}: FAILED")
        traceback.print_exc()
