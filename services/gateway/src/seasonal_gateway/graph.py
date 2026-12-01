"""GraphQL for the agent: many services in one round trip, only asked fields.

REST stays the API for people and for every write. This schema is read-only.
"""

import asyncio
from typing import Any

import httpx
import strawberry
from fastapi import HTTPException, Request
from seasonal_common.caller import internal_headers
from seasonal_common.settings import get_settings
from strawberry.extensions import MaxAliasesLimiter, MaxTokensLimiter, QueryDepthLimiter
from strawberry.fastapi import GraphQLRouter
from strawberry.scalars import JSON
from strawberry.types import Info

from .session import caller_of, is_agent

MAX_LIMIT = 20


async def get(info: Info, service: str, path: str, **params: Any) -> Any:
    ctx = info.context
    url = f"{getattr(get_settings(), f'{service}_url')}{path}"
    params = {k: v for k, v in params.items() if v is not None}
    try:
        r = await ctx["http"].get(url, params=params, headers=internal_headers(ctx["caller"]))
    except httpx.RequestError as exc:
        raise ValueError(f"{service} is not available") from exc
    if r.status_code == 404:
        return None
    if r.status_code == 422:
        raise ValueError(f"wrong arguments for {path}")
    r.raise_for_status()
    return r.json()


def build(cls: type, row: dict) -> Any:
    names = {f.python_name for f in cls.__strawberry_definition__.fields}
    return cls(**{k: v for k, v in row.items() if k in names})


def build_all(cls: type, rows: list[dict] | None) -> list[Any]:
    return [build(cls, r) for r in rows or []]


def cap(limit: int) -> int:
    return max(1, min(limit, MAX_LIMIT))


@strawberry.type
class Article:
    id: int
    title: str
    summary: str
    category: str
    lang: str
    resort: str | None
    author: str | None
    status: str
    approvals: int
    rejections: int
    needed: int
    debate_ends_at: str | None
    published_at: str | None
    text: str | None = None
    source_url: str | None = None


@strawberry.type
class ArticlePage:
    total: int
    items: list[Article]


@strawberry.type
class Alert:
    id: int
    title: str
    text: str
    severity: str
    resort: str | None
    status: str
    confirmations: int
    needed: int
    expires_at: str | None
    created_at: str


@strawberry.type
class Listing:
    id: int
    owner: str
    mode: str
    category: str
    title: str
    description: str
    brand: str | None
    size: str | None
    condition: str
    price_uzs: int
    price_unit: str
    city: str
    status: str


@strawberry.type
class ListingPage:
    total: int
    items: list[Listing]


@strawberry.type
class Instructor:
    id: int
    name: str
    disciplines: list[str]
    languages: list[str]
    resorts: list[str]
    experience_years: int
    bio: str
    hourly_uzs: int
    prices: JSON
    availability: str
    verified: bool
    rating: float | None
    reviews_count: int


@strawberry.type
class InstructorPage:
    total: int
    items: list[Instructor]


@strawberry.type
class Meetup:
    id: int
    host: str
    kind: str
    title: str
    text: str
    resort: str
    starts_at: str
    meeting_point: str
    seats: int
    seats_left: int
    share_uzs: int


@strawberry.type
class Trail:
    number: int
    name: str
    level: str
    length_m: int
    drop_m: int
    gradient_pct: int
    desc: JSON
    note: str | None


@strawberry.type
class Place:
    name: str
    kinds: list[str]
    where: str
    area: str
    about: str
    phone: str | None = None
    telegram: str | None = None
    instagram: str | None = None
    website: str | None = None
    hours: str | None = None


@strawberry.type
class GearItem:
    slug: str
    name: JSON
    need: str
    how: str
    tip: str
    # "for" is a Python keyword; the REST field is filled in by ``gear``.
    disciplines: list[str]


@strawberry.type
class Channel:
    network: str
    handle: str
    name: str
    type: str
    members: int | None
    about: str
    url: str


@strawberry.type
class MountainToday:
    """What somebody asks before leaving home."""

    alerts: list[Alert]
    meetups: list[Meetup]
    news: list[Article]
    resort: JSON


@strawberry.type
class Query:
    @strawberry.field
    async def mountain_today(self, info: Info, resort: str = "amirsoy") -> MountainToday:
        alerts, meetups, news, facts = await asyncio.gather(
            get(info, "content", "/alerts", resort=resort),
            get(info, "community", "/meetups", resort=resort, limit=5),
            get(info, "content", "/articles", category="news", limit=5),
            get(info, "content", f"/guide/resorts/{resort}"),
        )
        return MountainToday(
            alerts=build_all(Alert, alerts),
            meetups=build_all(Meetup, meetups),
            news=build_all(Article, (news or {}).get("items")),
            resort=facts,
        )

    @strawberry.field
    async def articles(
        self,
        info: Info,
        q: str | None = None,
        category: str | None = None,
        lang: str | None = None,
        limit: int = 5,
    ) -> ArticlePage:
        page = await get(
            info, "content", "/articles", q=q, category=category, lang=lang, limit=cap(limit)
        )
        return ArticlePage(total=page["total"], items=build_all(Article, page["items"]))

    @strawberry.field
    async def article(self, info: Info, id: int) -> Article | None:
        row = await get(info, "content", f"/articles/{id}")
        return build(Article, row) if row else None

    @strawberry.field
    async def debates(self, info: Info, limit: int = 5) -> list[Article]:
        return build_all(Article, await get(info, "content", "/debates", limit=cap(limit)))

    @strawberry.field
    async def similar_content(self, info: Info, text: str, limit: int = 5) -> list[Article]:
        rows = await get(info, "content", "/articles/similar", q=text[:400], limit=cap(limit))
        return build_all(Article, rows)

    @strawberry.field
    async def alerts(
        self, info: Info, resort: str | None = None, history: bool = False
    ) -> list[Alert]:
        return build_all(
            Alert, await get(info, "content", "/alerts", resort=resort, history=history)
        )

    @strawberry.field
    async def trails(
        self, info: Info, resort: str = "amirsoy", level: str | None = None
    ) -> list[Trail]:
        rows = await get(info, "content", "/guide/trails", resort=resort, level=level)
        return build_all(Trail, rows)

    @strawberry.field
    async def prices(self, info: Info, resort: str = "amirsoy") -> JSON | None:
        return await get(info, "content", "/guide/prices", resort=resort)

    @strawberry.field
    async def resort(self, info: Info, slug: str) -> JSON | None:
        return await get(info, "content", f"/guide/resorts/{slug}")

    @strawberry.field
    async def places(self, info: Info, kind: str | None = None) -> list[Place]:
        return build_all(Place, await get(info, "content", "/guide/places", kind=kind))

    @strawberry.field
    async def gear(self, info: Info, discipline: str | None = None) -> list[GearItem]:
        rows = await get(info, "content", "/guide/gear", discipline=discipline)
        return [build(GearItem, {**r, "disciplines": r["for"]}) for r in rows]

    @strawberry.field
    async def channels(self, info: Info) -> list[Channel]:
        return build_all(Channel, await get(info, "content", "/guide/channels"))

    @strawberry.field
    async def listings(
        self,
        info: Info,
        q: str | None = None,
        mode: str | None = None,
        category: str | None = None,
        max_price: int | None = None,
        sort: str = "new",
        limit: int = 8,
    ) -> ListingPage:
        page = await get(
            info,
            "market",
            "/listings",
            q=q,
            mode=mode,
            category=category,
            max_price=max_price,
            sort=sort,
            limit=cap(limit),
        )
        return ListingPage(total=page["total"], items=build_all(Listing, page["items"]))

    @strawberry.field
    async def instructors(
        self,
        info: Info,
        discipline: str | None = None,
        language: str | None = None,
        max_hourly: int | None = None,
        available: bool = False,
        sort: str = "rating",
        limit: int = 5,
    ) -> InstructorPage:
        page = await get(
            info,
            "community",
            "/instructors",
            discipline=discipline,
            language=language,
            max_hourly=max_hourly,
            available=available,
            sort=sort,
            limit=cap(limit),
        )
        return InstructorPage(total=page["total"], items=build_all(Instructor, page["items"]))

    @strawberry.field
    async def meetups(
        self, info: Info, kind: str | None = None, resort: str | None = None, limit: int = 8
    ) -> list[Meetup]:
        rows = await get(info, "community", "/meetups", kind=kind, resort=resort, limit=cap(limit))
        return build_all(Meetup, rows)


async def context(request: Request) -> dict:
    if not is_agent(request):
        raise HTTPException(401, detail="agent_only")
    http = request.app.state.http
    return {"http": http, "caller": await caller_of(request, http)}


schema = strawberry.Schema(
    Query,
    extensions=[
        QueryDepthLimiter(max_depth=5),
        MaxAliasesLimiter(max_alias_count=8),
        MaxTokensLimiter(max_token_count=800),
    ],
)
graphql = GraphQLRouter(schema, context_getter=context, graphql_ide=None)
