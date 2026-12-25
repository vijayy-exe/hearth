from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Protocol, runtime_checkable

from ..store.db import Store


@runtime_checkable
class Inbox(Protocol):
    def wait(self, kind: str, payload: dict, show: str) -> bool: ...


class NotApproved(Exception):
    pass


def digest(kind: str, payload: dict) -> str:
    return hashlib.sha256(json.dumps([kind, payload], sort_keys=True).encode()).hexdigest()


class Approval:
    """A single use approval for one exact action. Any change to the payload voids it."""

    def __init__(self, hash_: str):
        self._hash: str | None = hash_

    def spend(self, kind: str, payload: dict) -> None:
        if self._hash != digest(kind, payload):
            raise NotApproved("this exact action was not approved")
        self._hash = None


def request(kind: str, payload: dict, show: str, confirm: Callable[[str], bool] | Inbox, store: Store) -> Approval:
    h = digest(kind, payload)
    if not (confirm.wait(kind, payload, show) if isinstance(confirm, Inbox) else confirm(show)):
        store.audit(f"denied {kind} {h}")
        raise NotApproved(f"{kind} not approved")
    store.audit(f"approved {kind} {h}")
    return Approval(h)
