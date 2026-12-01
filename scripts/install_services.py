"""Start the live backend, agent and a daily backup at login (macOS launchd).

python scripts/install_services.py            install and start
python scripts/install_services.py remove     stop and remove
"""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
AGENT = BACKEND.parent / "seasonal-agent"
AGENTS = Path.home() / "Library/LaunchAgents"
LOGS = Path.home() / "Library/Logs/Seasonal"
DOMAIN = f"gui/{os.getuid()}"


def job(folder: Path, args: list[str], **extra) -> dict:
    return {
        "ProgramArguments": args,
        "WorkingDirectory": str(folder),
        "EnvironmentVariables": {
            "SEASONAL_ENV_FILE": str(folder / ".env.production"),
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
        },
        **extra,
    }


always = {"RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10}
JOBS = {
    "com.seasonal.backend": job(
        BACKEND, [f"{BACKEND}/.venv/bin/python", "scripts/serve.py"], **always
    ),
    "com.seasonal.agent": job(AGENT, [f"{AGENT}/.venv/bin/seasonal-agent"], **always),
    "com.seasonal.backup": job(
        BACKEND,
        [f"{BACKEND}/.venv/bin/python", "scripts/backup.py"],
        StartCalendarInterval={"Hour": 4, "Minute": 30},
    ),
}

remove = sys.argv[1:] == ["remove"]
if not remove:
    for folder in (BACKEND, AGENT):
        if not (folder / ".env.production").exists():
            sys.exit(f"{folder.name}/.env.production is missing: run make server-env there.")
    LOGS.mkdir(parents=True, exist_ok=True)
for label, spec in JOBS.items():
    path = AGENTS / f"{label}.plist"
    subprocess.run(["launchctl", "bootout", f"{DOMAIN}/{label}"], capture_output=True)
    if remove:
        path.unlink(missing_ok=True)
        continue
    log = str(LOGS / f"{label.rsplit('.', 1)[1]}.log")
    out = {"Label": label, "StandardOutPath": log, "StandardErrorPath": log}
    path.write_bytes(plistlib.dumps(out | spec))
    subprocess.run(["launchctl", "bootstrap", DOMAIN, str(path)], check=True)
    print("started" if spec.get("KeepAlive") else "scheduled", label)
