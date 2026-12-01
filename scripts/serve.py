"""Run the five services for real visitors on this computer.

Reads .env.production. Uses ports 9420-9424, so `make dev` can run next to it,
and listens only on 127.0.0.1: a tunnel to the gateway (9420) is the way in. If
one service stops, all stop, and launchd starts them again.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = Path(os.environ.get("SEASONAL_ENV_FILE", ROOT / ".env.production")).resolve()
PORTS = {"identity": 9421, "content": 9422, "market": 9423, "community": 9424, "gateway": 9420}

if not ENV_FILE.exists():
    sys.exit("No .env.production. Run: make server-env SITE=https://your-site")

env = os.environ | {"SEASONAL_ENV_FILE": str(ENV_FILE), "AGENT_URL": "http://127.0.0.1:9430"}
env |= {f"{n.upper()}_URL": f"http://127.0.0.1:{p}" for n, p in PORTS.items() if n != "gateway"}
stopping = False
procs = [
    subprocess.Popen(
        [sys.executable, "-m", "uvicorn", f"seasonal_{name}.main:app"]
        + ["--host", "127.0.0.1", "--port", str(port), "--no-proxy-headers", "--no-access-log"],
        env=env,
        cwd=ROOT,
    )
    for name, port in PORTS.items()
]


def stop(*_: object) -> None:
    global stopping
    stopping = True


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
while not stopping and all(p.poll() is None for p in procs):
    time.sleep(1)
for p in procs:
    p.terminate()
for p in procs:
    p.wait()
sys.exit(0 if stopping else 1)
