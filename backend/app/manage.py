"""Server-side administration commands.

    python -m app.manage create-admin --email you@example.org --name "Имя"

The password is read from ADMIN_PASSWORD or typed interactively; it is never a CLI argument.
For an existing user the role is raised to admin and the password is left unchanged.
"""

from __future__ import annotations

import argparse
import getpass
import os

from sqlalchemy import select

from .db import SessionLocal, init_db
from .models import User
from .security import hash_password


def create_admin(email: str, name: str) -> str:
    init_db()
    email = email.lower().strip()
    with SessionLocal() as db:
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user:
            user.role, user.is_active = "admin", True
            db.commit()
            return "Existing user is now admin."
        password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("New admin password: ")
        if len(password) < 10:
            raise SystemExit("Password must be at least 10 characters.")
        db.add(User(email=email, full_name=name, password_hash=hash_password(password), role="admin"))
        db.commit()
        return "Admin created."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("create-admin")
    cmd.add_argument("--email", required=True)
    cmd.add_argument("--name", default="Administrator")
    args = parser.parse_args()
    print(create_admin(args.email, args.name))


if __name__ == "__main__":
    main()
