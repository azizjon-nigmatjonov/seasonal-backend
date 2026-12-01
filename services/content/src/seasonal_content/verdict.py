"""What the agent answers about a submission (``POST /agent/review``)."""

import logging

from pydantic import BaseModel, Field
from seasonal_common.settings import get_settings
from seasonal_common.siblings import call

log = logging.getLogger("seasonal.content")


class Verdict(BaseModel):
    on_topic: bool
    reason: str = ""
    title: str = ""
    summary: str = ""
    category: str = "other"
    language: str = "uz"
    severity: str = "warning"
    resort: str | None = None
    days_valid: int = 1
    # Things the voters should check, e.g. "price has no source".
    concerns: list[str] = Field(default_factory=list)


def ask_agent(kind: str, text: str, source_url: str | None, resort: str | None) -> Verdict:
    body = {"kind": kind, "text": text, "source_url": source_url, "resort": resort}
    data = call("POST", f"{get_settings().agent_url}/agent/review", json=body, timeout=90)
    return Verdict.model_validate(data)
