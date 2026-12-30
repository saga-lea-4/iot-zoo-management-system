"""Small command-line helper.

    python manage.py init-db
    python manage.py create-user ravi staff
    python manage.py create-user director management
    python manage.py test-telegram
"""
import getpass
import sys
from werkzeug.security import generate_password_hash

from app import create_app
from db import get_db, init_db


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    app = create_app()
    with app.app_context():
        if sys.argv[1] == "init-db":
            init_db()
            print("Database ready:", app.config["DATABASE"])
        elif sys.argv[1] == "create-user" and len(sys.argv) == 4:
            username, role = sys.argv[2], sys.argv[3]
            if role not in ("staff", "management"):
                sys.exit("Role must be 'staff' or 'management'")
            password = getpass.getpass("Password: ")
            get_db().execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), role))
            get_db().commit()
            print(f"Created {role} user '{username}'")
        elif sys.argv[1] == "test-telegram":
            import alerts
            ok = alerts.send_telegram("Test message from the zoo system")
            print("Sent" if ok else "Not sent: check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
        else:
            print(__doc__)


if __name__ == "__main__":
    main()
