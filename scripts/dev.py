"""Run all five services. Ctrl+C stops them."""

import signal
import subprocess
import sys

SERVICES = {"identity": 8421, "content": 8422, "market": 8423, "community": 8424, "gateway": 8420}

procs = [
    subprocess.Popen(
        [sys.executable, "-m", "uvicorn", f"seasonal_{name}.main:app", "--port", str(port)]
        + ([] if "--no-reload" in sys.argv else ["--reload"])
    )
    for name, port in SERVICES.items()
]


def stop(*_: object) -> None:
    for p in procs:
        p.terminate()


signal.signal(signal.SIGTERM, stop)
try:
    for p in procs:
        p.wait()
except KeyboardInterrupt:
    stop()
