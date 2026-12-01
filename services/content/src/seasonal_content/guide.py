"""The mountain guide: trails, prices, places, gear, channels.

Checked facts with sources, kept as JSON in the repository so a change is a
reviewable diff. Read once at start.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from seasonal_common.caller import InternalOnly

router = APIRouter(prefix="/guide", tags=["guide"], dependencies=[InternalOnly])
_DIR = Path(__file__).parent / "data"


@lru_cache
def load(name: str) -> Any:
    return json.loads((_DIR / f"{name}.json").read_text(encoding="utf-8"))


@router.get("/resorts")
def resorts() -> list[dict]:
    return load("resorts")


@router.get("/resorts/{slug}")
def resort(slug: str) -> dict:
    found = next((r for r in load("resorts") if r["slug"] == slug), None)
    if found is None:
        raise HTTPException(404, detail="not_found")
    return found


@router.get("/trails")
def trails(resort: str = "amirsoy", level: str | None = None) -> list[dict]:
    return [
        t
        for t in load("trails")
        if t["resort"] == resort and (level is None or t["level"] == level)
    ]


@router.get("/places")
def places(kind: str | None = None) -> list[dict]:
    """Where to rent (``rent``), buy (``buy``) or repair (``repair``) gear."""
    return [p for p in load("places") if kind is None or kind in p["kinds"]]


@router.get("/gear")
def gear(discipline: str | None = None) -> list[dict]:
    return [g for g in load("gear") if discipline is None or discipline in g["for"]]


@router.get("/channels")
def channels() -> list[dict]:
    return load("channels")


@router.get("/prices")
def prices(resort: str = "amirsoy") -> dict:
    found = load("prices").get(resort)
    if found is None:
        raise HTTPException(404, detail="not_found")
    return found
