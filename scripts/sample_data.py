"""Fill a local copy with people and posts that are clearly samples, to see the
pages with content. Never in production. Remove it all: stop the services, then
`rm -rf data`."""

import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
from seasonal_common.caller import Caller, internal_headers
from seasonal_common.settings import get_settings

s = get_settings()
if s.env == "production":
    sys.exit("Sample data is for local copies only.")

NAMES = {9001: "sample_one", 9002: "sample_two", 9003: "sample_three"}
NAMES |= {9004: "sample_four", 9005: "sample_five", 9006: "sample_six"}
http = httpx.Client(headers=internal_headers(), timeout=60)


def call(method: str, service: str, path: str, uid: int | None = None, **kw):
    who = Caller(user_id=uid, username=NAMES[uid], role="user") if uid else Caller(ip="9.9.9.9")
    r = http.request(method, getattr(s, f"{service}_url") + path, headers=who.headers(), **kw)
    if r.is_error:
        sys.exit(f"{method} {path}: {r.status_code} {r.text[:300]}")
    return r.json() if r.content else None


if call("GET", "market", "/listings")["total"]:
    sys.exit("There is data already; nothing was added.")

GEAR = [
    ("sale", "snowboard", "All-mountain board with bindings", "158 cm", "good", 3_900_000),
    ("rent", "ski", "Carving skis, set to your weight", "170 cm", "good", 120_000),
    ("sale", "boots", "Snowboard boots, one season", "EU 42", "like_new", 1_400_000),
    ("sale", "goggles", "Goggles with a spare lens", None, "like_new", 650_000),
    ("rent", "jacket", "Waterproof jacket", "L", "good", 60_000),
    ("sale", "helmet", "Helmet, never crashed", "56-58", "good", 400_000),
    ("sale", "gloves", "Mittens with wrist guards", "M", "new", 250_000),
    ("sale", "poles", "Poles, aluminium", "120 cm", "used", 150_000),
]
for n, (mode, category, title, size, condition, price) in enumerate(GEAR):
    body = {"mode": mode, "category": category, "title": f"Sample: {title}", "size": size}
    body |= {"condition": condition, "price_uzs": price, "city": "Toshkent"}
    body |= {"phone": "+998 00 000 00 00", "description": "A sample listing. Not for sale."}
    call("POST", "market", "/listings", 9001 + n % 6, json=body)

PEOPLE = [
    ("A", ["snowboard"], ["uz", "ru"], 8, 500_000, "available", (5, 5, 4)),
    ("B", ["ski"], ["ru", "en"], 14, 700_000, "busy", (5, 4)),
    ("C", ["ski", "snowboard"], ["uz"], 4, 350_000, "available", ()),
]
for n, (letter, teaches, speaks, years, hourly, state, stars) in enumerate(PEOPLE):
    rows = [("1 soat", 1, 1, 1.0), ("2 soat", 2, 1, 1.8), ("Guruh", 2, 4, 3.0)]
    body = {"name": f"Sample Instructor {letter}", "disciplines": teaches, "languages": speaks}
    body |= {"experience_years": years, "phone": "+998 00 000 00 00", "hourly_uzs": hourly}
    body |= {"availability": state, "bio": "A sample profile. This person does not exist."}
    body["prices"] = [
        {"title": t, "hours": h, "people": p, "price_uzs": int(hourly * k)} for t, h, p, k in rows
    ]
    i = call("PUT", "community", "/instructors/me", 9001 + n, json=body)
    for k, value in enumerate(stars):
        review = {"stars": value, "text": "Sample review."}
        call("PUT", "community", f"/instructors/{i['id']}/reviews", 9004 + k, json=review)

tz = timezone(timedelta(hours=5))
start = datetime.now(tz).replace(hour=6, minute=30, second=0, microsecond=0)
for days, place, seats, share in (
    (3, "Buyuk Ipak Yo‘li metro", 3, 70_000),
    (4, "Chilonzor", 2, 80_000),
):
    body = {"kind": "ride", "title": f"Sample: {place} - Amirsoy", "meeting_point": place}
    body |= {"starts_at": (start + timedelta(days=days)).isoformat(), "seats": seats}
    call("POST", "community", "/meetups", 9001 + days, json=body | {"share_uzs": share})

# These go through the agent, like everybody's.
SENT = [
    ("alert", "Sample: upper gondola at Amirsoy is closed today, strong wind.", 4),
    ("alert", "Sample: Tango trail is bare ice today below the trees, take Papa.", 6),
    ("article", "Sample: used snowboard, seven things to check before you pay.", 0),
    ("article", "Sample: beginners should ski Oscar before Papa. It is long.", 0),
]
for kind, text, confirm in SENT:
    who = 9006 if kind == "article" else None
    body = {"kind": kind, "text": text, "resort": "amirsoy"}
    made = call("POST", "content", "/submissions", who, json=body)
    for _ in range(40):
        made = call("GET", "content", f"/submissions/{kind}/{made['tracking']}")
        if made["status"] != "pending_agent":
            break
        time.sleep(0.5)
    print(kind, made["id"], made["status"])
    for k in range(confirm if made["status"] == "unconfirmed" else 0):
        call("POST", "content", f"/alerts/{made['id']}/confirm", 9001 + k)
for debate, votes in zip(call("GET", "content", "/debates"), (4, 2), strict=False):
    for k in range(votes):
        vote = {"value": "reject" if k == 3 else "approve"}
        call("POST", "content", f"/articles/{debate['id']}/vote", 9001 + k, json=vote)
print("Sample data added.")
