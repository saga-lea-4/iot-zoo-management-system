"""Lighting schedule logic. The ESP32 firmware uses the same rule."""
import re
from datetime import datetime

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def valid_hhmm(value):
    return isinstance(value, str) and bool(_HHMM.match(value))


def to_minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def should_be_on(now_min, on_time, off_time):
    """True if `now_min` (minutes since midnight) is inside the on-period.
    Handles schedules that cross midnight, such as 18:00 to 06:00."""
    on, off = to_minutes(on_time), to_minutes(off_time)
    if on == off:
        return False
    if on < off:
        return on <= now_min < off
    return now_min >= on or now_min < off


def local_minutes(now=None):
    now = now or datetime.now()          # the server's local time (set your laptop to IST)
    return now.hour * 60 + now.minute


def desired_on(mode, on_time, off_time, now_min):
    if mode == "force_on":
        return True
    if mode == "force_off":
        return False
    return should_be_on(now_min, on_time, off_time)
