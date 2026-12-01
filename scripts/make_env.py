"""Write .env from .env.example with random secrets (mode 600)."""

import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
values = {
    "INTERNAL_TOKEN": secrets.token_urlsafe(32),
    "AGENT_TOKEN": secrets.token_urlsafe(32),
    "JWT_SECRET": secrets.token_urlsafe(48),
    "ADMIN_USERNAME": "owner",
    "ADMIN_PASSWORD": secrets.token_urlsafe(12),
}
lines = []
for line in (root / ".env.example").read_text().splitlines():
    key = line.split("=", 1)[0]
    lines.append(f"{key}={values[key]}" if key in values else line)
fd = os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("\n".join(lines) + "\n")
print("Wrote .env. The owner's username and password are in it.")
