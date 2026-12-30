"""Environment alert rules and the Telegram sender (Step 2).

How it works for each reading:
  - Out of range and no open alert  -> create the alert, send Telegram once.
  - Still out of range              -> update the value; remind every REMINDER_MINUTES.
  - Back in range                   -> resolve the alert, send one "back to normal" message.
"""
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import config

FMT = "%Y-%m-%d %H:%M:%S"


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def age_seconds(ts):
    """Seconds since a stored UTC timestamp string, or None if there is none."""
    if not ts:
        return None
    return max(0, int((utcnow() - datetime.strptime(ts, FMT)).total_seconds()))


def now_str():
    return utcnow().strftime(FMT)


def telegram_configured():
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def notify(text):
    """True when the message counts as handled: sent, or Telegram is not set up at all.
    A real send failure (network down) returns False so the next reading retries."""
    sent = send_telegram(text)
    return sent or not telegram_configured()


def send_telegram(text):
    """Send a Telegram message. Returns True if it was sent."""
    if not telegram_configured():
        print("[telegram not configured]", text)
        return False
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": config.TELEGRAM_CHAT_ID, "text": text}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=5) as resp:
            return resp.status == 200
    except Exception as exc:                      # network down, bad token, etc.
        print("[telegram failed]", type(exc).__name__)
        return False


def check_environment(db, enc, temp, humidity):
    """Compare one reading with the enclosure's safe ranges and raise or clear alerts."""
    checks = [
        ("temperature", temp, enc["temp_min"], enc["temp_max"], "\u00b0C"),
        ("humidity", humidity, enc["hum_min"], enc["hum_max"], "%"),
    ]
    for kind, value, lo, hi, unit in checks:
        out_of_range = not (lo <= value <= hi)
        open_alert = db.execute(
            "SELECT * FROM alerts WHERE enclosure_id=? AND alert_type=? AND resolved_at IS NULL",
            (enc["enclosure_id"], kind)).fetchone()
        name = enc["name"]
        rng = f"{lo:g}-{hi:g}{unit}"

        if out_of_range and open_alert is None:
            cur = db.execute(
                "INSERT INTO alerts (enclosure_id, alert_type, value, triggered_at) VALUES (?,?,?,?)",
                (enc["enclosure_id"], kind, value, now_str()))
            if notify(f"\u26a0\ufe0f {name}: {kind} {value:g}{unit} is outside the safe range {rng}"):
                db.execute("UPDATE alerts SET last_notified_at=? WHERE id=?", (now_str(), cur.lastrowid))

        elif out_of_range:
            db.execute("UPDATE alerts SET value=? WHERE id=?", (value, open_alert["id"]))
            last = open_alert["last_notified_at"]
            due = last is None or (utcnow() - datetime.strptime(last, FMT)).total_seconds() >= config.REMINDER_MINUTES * 60
            if due and notify(
                    f"\u26a0\ufe0f Still out of range - {name}: {kind} {value:g}{unit} (safe {rng})"):
                db.execute("UPDATE alerts SET last_notified_at=? WHERE id=?", (now_str(), open_alert["id"]))

        elif open_alert is not None:
            db.execute("UPDATE alerts SET resolved_at=?, value=? WHERE id=?",
                       (now_str(), value, open_alert["id"]))
            send_telegram(f"\u2705 {name}: {kind} is back in the safe range ({value:g}{unit})")
    db.commit()


def open_alert(db, enc, kind, value, message, reminder_message):
    """Open an alert of any kind (or remind about an open one), with the same
    send-once-then-remind rule as the environment alerts."""
    existing = db.execute(
        "SELECT * FROM alerts WHERE enclosure_id=? AND alert_type=? AND resolved_at IS NULL",
        (enc["enclosure_id"], kind)).fetchone()
    if existing is None:
        cur = db.execute(
            "INSERT INTO alerts (enclosure_id, alert_type, value, triggered_at) VALUES (?,?,?,?)",
            (enc["enclosure_id"], kind, value, now_str()))
        if notify(message):
            db.execute("UPDATE alerts SET last_notified_at=? WHERE id=?", (now_str(), cur.lastrowid))
    else:
        db.execute("UPDATE alerts SET value=? WHERE id=?", (value, existing["id"]))
        last = existing["last_notified_at"]
        due = last is None or (utcnow() - datetime.strptime(last, FMT)).total_seconds() >= config.REMINDER_MINUTES * 60
        if due and notify(reminder_message):
            db.execute("UPDATE alerts SET last_notified_at=? WHERE id=?", (now_str(), existing["id"]))
    db.commit()


def close_alert(db, enc, kind, recovery_message):
    existing = db.execute(
        "SELECT * FROM alerts WHERE enclosure_id=? AND alert_type=? AND resolved_at IS NULL",
        (enc["enclosure_id"], kind)).fetchone()
    if existing is not None:
        db.execute("UPDATE alerts SET resolved_at=? WHERE id=?", (now_str(), existing["id"]))
        notify(recovery_message)
        db.commit()
