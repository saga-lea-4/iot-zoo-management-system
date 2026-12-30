import hmac
from functools import wraps
from flask import jsonify, request, session
import config


def require_role(*allowed):
    """Allow only logged-in users whose role is in `allowed`."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                return jsonify({"error": "Please log in"}), 401
            if session.get("role") not in allowed:
                return jsonify({"error": "Not allowed"}), 403
            return f(*args, **kwargs)
        return wrapped
    return decorator


def require_device_key(f):
    """ESP32 devices send the secret key in the X-Device-Key header."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        sent = request.headers.get("X-Device-Key", "")
        if not hmac.compare_digest(sent, config.DEVICE_KEY):
            return jsonify({"error": "unauthorized"}), 403
        return f(*args, **kwargs)
    return wrapped
