"""Create the API_TOKEN for the iOS Shortcut.

    uv run python scripts/make_token.py

Prints one line for .env on the server. The same value goes into the Shortcut's
"Authorization: Bearer ..." header. Treat it like a password.
"""
import secrets

print(f"API_TOKEN='{secrets.token_urlsafe(48)}'")
