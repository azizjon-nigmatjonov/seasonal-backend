"""Write .env.production with new secrets (mode 600). Never overwrites."""

import os
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
site = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else ""
if not site.startswith("https://"):
    sys.exit("Give the public address: make server-env SITE=https://your-site")
values = {
    "ENV": "production",
    "APP_URL": site,
    "COOKIE_SECURE": "true",
    "DATA_DIR": f'"{Path.home() / "Library/Application Support/Seasonal"}"',
    "INTERNAL_TOKEN": secrets.token_urlsafe(32),
    "AGENT_TOKEN": secrets.token_urlsafe(32),
    "EDGE_TOKEN": secrets.token_urlsafe(32),
    "JWT_SECRET": secrets.token_urlsafe(48),
    "ADMIN_USERNAME": "owner",
    "ADMIN_PASSWORD": secrets.token_urlsafe(16),
}
fd = os.open(root / ".env.production", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.writelines(f"{k}={v}\n" for k, v in values.items())
print("Wrote .env.production. The owner's login and EDGE_TOKEN (for Vercel) are in it.")
