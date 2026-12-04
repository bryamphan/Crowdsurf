"""Creates .env with a new random JWT_SECRET. Run this once: python3 setup_env.py"""

import secrets
from pathlib import Path

root = Path(__file__).resolve().parent
env_file = root / ".env"

if env_file.exists():
    print(".env already exists so nothing was changed.")
else:
    settings = (root / ".env.example").read_text()
    secret = secrets.token_urlsafe(48)
    env_file.write_text(settings.replace("JWT_SECRET=\n", f"JWT_SECRET={secret}\n"))
    print("Created .env with a new secret.")
