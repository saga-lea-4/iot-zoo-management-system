import os
from dotenv import load_dotenv

load_dotenv()

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
DEVICE_KEY = os.environ.get("DEVICE_KEY", "dev-device-key")
DATABASE = os.environ.get("DATABASE", "zoo.db")
SESSION_HOURS = int(os.environ.get("SESSION_HOURS", "10"))
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
# While a reading stays out of range, remind staff this often (minutes)
REMINDER_MINUTES = int(os.environ.get("REMINDER_MINUTES", "15"))

# A node counts as "not reporting" if its last reading is older than this (seconds)
STALE_SECONDS = int(os.environ.get("STALE_SECONDS", "120"))

# Lighting: a manual On/Off override returns to Auto after this many hours,
# and a light node that has not checked in for this long is shown as offline.
OVERRIDE_HOURS = float(os.environ.get("OVERRIDE_HOURS", "3"))
LIGHT_OFFLINE_SECONDS = int(os.environ.get("LIGHT_OFFLINE_SECONDS", "60"))

# SOS: an unanswered alert is repeated this often (seconds), and a post that has not
# checked in for SOS_OFFLINE_SECONDS is reported as not responding.
SOS_REPEAT_SECONDS = int(os.environ.get("SOS_REPEAT_SECONDS", "60"))
SOS_OFFLINE_SECONDS = int(os.environ.get("SOS_OFFLINE_SECONDS", "180"))

# Crowd counting (Step 6)
# Counts older than this are shown as "no recent data" (seconds).
# How many recent pictures the steady count uses (median). 1 = no smoothing, 3 = default, 5 = very steady.
CROWD_WINDOW = max(1, int(os.environ.get("CROWD_WINDOW", "3")))
CAMERA_STALE_SECONDS = int(os.environ.get("CAMERA_STALE_SECONDS", "120"))
# 'auto' = MobileNet-SSD if its files are in models/, otherwise OpenCV's built-in HOG detector.
DETECTOR = os.environ.get("DETECTOR", "auto").lower()          # auto / hog / mobilenet / yolo
MAX_FRAME_BYTES = int(os.environ.get("MAX_FRAME_BYTES", str(2_000_000)))
# Privacy: snapshots are analysed in memory and thrown away. Turn this on only while
# tuning the detector; the last frame per zone is then saved to debug_frames/.
SAVE_DEBUG_FRAMES = os.environ.get("SAVE_DEBUG_FRAMES", "0") == "1"
# Crowd level = count / capacity. Overcrowding alert opens at HIGH and clears below CLEAR.
CROWD_MEDIUM_PCT = 40
CROWD_HIGH_PCT = 75
CROWD_CLEAR_PCT = 65

# Animal photos (Step 7). Photos are re-saved as JPEG (max 1024 px, no GPS or camera data)
# under a random file name inside UPLOAD_DIR/animals/.
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "uploads")
PHOTO_MAX_BYTES = int(os.environ.get("PHOTO_MAX_BYTES", str(3_000_000)))

# Visitor dashboard. The zoo's centre point and the radius inside which the live map unlocks.
# Default is a point on the RVCE campus; set your own with ZOO_LAT / ZOO_LNG in .env.
ZOO_LAT = float(os.environ.get("ZOO_LAT", "12.9237"))
ZOO_LNG = float(os.environ.get("ZOO_LNG", "77.4989"))
ZOO_RADIUS_M = float(os.environ.get("ZOO_RADIUS_M", "350"))
# Visitor map: "drawn" = the zoo's own illustrated map (no campus or street names), "street" = OpenStreetMap.
MAP_STYLE = os.environ.get("MAP_STYLE", "drawn").strip().lower()
