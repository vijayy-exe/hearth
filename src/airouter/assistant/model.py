"""What the assistant knows about. All text in here was written by other people, so it is data."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field


def cut(n: int) -> BeforeValidator:
    return BeforeValidator(lambda v: "" if v is None else str(v)[:n])


Line = Annotated[str, cut(300)]


class Mail(BaseModel):
    id: Line
    mid: Line = ""  # the message's own id, to open it in Mail
    name: Line = ""
    address: Line = ""
    reply_to: Line = ""
    to: list[Line] = Field(default_factory=list, max_length=100)
    subject: Line = ""
    ts: float
    read: bool = False
    flagged: bool = False
    replied: bool = False
    bulk: bool = False  # sent to a list
    sent: bool = False  # written by the account holder
    text: Annotated[str, cut(4000)] = ""
    box: Line = ""  # which of Mail's mailboxes it is in
    tries: int = 0  # how often it came without a text

    @property
    def who(self) -> str:
        return self.name or self.address


class Event(BaseModel):
    id: Line
    title: Line = ""
    start: float
    end: float
    all_day: bool = False
    where: Line = ""
    notes: Annotated[str, cut(1500)] = ""
    calendar: Line = ""
    people: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class Todo(BaseModel):
    """An item from Apple Reminders."""

    id: Line
    title: Line = ""
    due: float | None = None
    list: Line = ""
