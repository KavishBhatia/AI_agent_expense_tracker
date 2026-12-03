"""Create the login settings for .env.

    uv run python scripts/hash_password.py

Asks for a password (not shown, never stored) and prints the APP_PASSWORD_HASH line plus a fresh
SECRET_KEY line to paste into .env. The values are in single quotes so docker compose and dotenv
do not treat the `$` signs of the hash as variables.
"""
import getpass
import secrets
import sys

from werkzeug.security import generate_password_hash

MIN_LENGTH = 12


def main() -> int:
    password = getpass.getpass("Password: ")
    if len(password) < MIN_LENGTH:
        print(f"Use at least {MIN_LENGTH} characters (a few random words work well).", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("The passwords do not match.", file=sys.stderr)
        return 1
    print("\nAdd these to .env (APP_USERNAME is your choice):\n")
    print("APP_USERNAME=your-username")
    print(f"APP_PASSWORD_HASH='{generate_password_hash(password)}'")
    print(f"SECRET_KEY='{secrets.token_hex(32)}'  # only if you do not have one yet; keeps logins valid across restarts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
