"""Copy every production database and photo to <data>/backups/<date>; keep 14 days."""

import shutil
import sqlite3
import sys
from datetime import date
from pathlib import Path

from seasonal_common.settings import get_settings

data = Path(get_settings().data_dir)
if not data.is_dir():
    sys.exit(f"No data in {data}")
target = data / "backups" / date.today().isoformat()
target.mkdir(parents=True, exist_ok=True)
for db in data.glob("*.db"):
    with sqlite3.connect(db) as src, sqlite3.connect(target / db.name) as dst:
        src.backup(dst)
for folder in data.iterdir():
    if folder.is_dir() and folder.name != "backups":
        shutil.copytree(folder, target / folder.name, dirs_exist_ok=True)
for old in sorted((data / "backups").iterdir())[:-14]:
    shutil.rmtree(old)
print(f"Backed up to {target}")
