from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

TargetType = Literal["article", "alert", "comment", "listing", "instructor", "meetup", "review"]


class SubmissionIn(BaseModel):
    kind: Literal["article", "alert"]
    text: str = Field(min_length=10, max_length=8000)
    source_url: HttpUrl | None = None
    resort: str | None = Field(default=None, max_length=40)

    @field_validator("text")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 10:
            raise ValueError("too short")
        return v


class SubmissionOut(BaseModel):
    kind: str
    id: int
    status: str
    tracking: str
    reason: str | None = None


class ArticleCard(BaseModel):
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
    debate_ends_at: datetime | None
    published_at: datetime | None
    created_at: datetime


class ArticleOut(ArticleCard):
    text: str
    source_url: str | None
    agent_notes: list[str]
    my_vote: Literal["approve", "reject"] | None = None


class Page[T](BaseModel):
    items: list[T]
    total: int


class VoteIn(BaseModel):
    value: Literal["approve", "reject"]


class CommentIn(BaseModel):
    body: str = Field(min_length=2, max_length=1000)


class CommentOut(BaseModel):
    id: int
    username: str
    body: str
    created_at: datetime


class AlertOut(BaseModel):
    id: int
    title: str
    text: str
    severity: str
    lang: str
    resort: str | None
    author: str | None
    status: str
    confirmations: int
    needed: int
    confirmed_by_me: bool
    expires_at: datetime | None
    created_at: datetime


class ComplaintIn(BaseModel):
    target_type: TargetType
    target_id: int
    reason: str = Field(min_length=5, max_length=300)


class ComplaintVoteIn(BaseModel):
    support: bool


class ComplaintOut(BaseModel):
    id: int
    target_type: str
    target_id: int
    target_title: str
    reason: str
    status: str
    supporters: int
    opponents: int
    needed: int
    my_vote: bool | None
    resolution: str | None
    closes_at: datetime
    created_at: datetime
