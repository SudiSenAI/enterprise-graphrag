"""Create .env from .env.example with fresh random local secrets. Needs only the Python standard library.

python scripts/create_env.py
"""

import hashlib
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists and was left alone. Delete it first if you want new secrets.")
        return 1
    api_key = f"rcc_{secrets.token_urlsafe(32)}"
    digest = hashlib.sha256(api_key.encode()).hexdigest()
    keys = json.dumps([{"id": "local", "sha256": digest, "role": "admin"}])
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for old, new in (
        ("RCC_NEO4J_PASSWORD=CHANGE_ME", f"RCC_NEO4J_PASSWORD={secrets.token_urlsafe(24)}"),
        ("RCC_CUSTOMER_KEY=CHANGE_ME", f"RCC_CUSTOMER_KEY={secrets.token_urlsafe(48)}"),
        ("RCC_API_KEYS='[]'", f"RCC_API_KEYS='{keys}'"),
    ):
        if old not in text:
            raise SystemExit(f".env.example no longer contains {old!r}")
        text = text.replace(old, new)
    target.write_text(text, encoding="utf-8", newline="\n")
    print("Created .env. It is git-ignored; keep it private.")
    print(f"Your API key, shown once. Send it as the X-API-Key header:\n  {api_key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
