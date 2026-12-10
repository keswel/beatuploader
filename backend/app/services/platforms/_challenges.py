"""In-memory store for in-flight logins waiting on user input (BeatStars SMS codes).

When BeatStars asks for an SMS code, the login blocks on `code_queue.get()` in
a worker thread while the API endpoint returns a `challenge_id` to the
frontend. The frontend POSTs the code, which goes on the queue and lets the
login finish.

The queue is the thread-safe handoff between the asyncio side and the waiting
thread. Challenges expire after `_TTL` so abandoned logins don't pile up.
"""

from __future__ import annotations

import asyncio
import queue
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

_TTL = timedelta(minutes=10)
_CANCEL_SENTINEL = object()


@dataclass
class BeatStarsChallenge:
    id: str
    user_id: int
    created_at: datetime
    code_queue: queue.Queue[Any] = field(default_factory=lambda: queue.Queue(maxsize=1))
    sms_event: asyncio.Event = field(default_factory=asyncio.Event)
    sms_hint: str | None = None
    worker_task: asyncio.Task | None = None
    # Set when BeatStars rejects a code but the login waits for another.
    rejected_event: asyncio.Event = field(default_factory=asyncio.Event)
    tries_left: int | None = None

    @property
    def expired(self) -> bool:
        return datetime.now(UTC) - self.created_at > _TTL


_challenges: dict[str, BeatStarsChallenge] = {}
_lock = threading.Lock()


def create_challenge(*, user_id: int) -> BeatStarsChallenge:
    challenge = BeatStarsChallenge(
        id=secrets.token_urlsafe(16),
        user_id=user_id,
        created_at=datetime.now(UTC),
    )
    with _lock:
        _drop_expired_locked()
        _challenges[challenge.id] = challenge
    return challenge


def get_challenge(challenge_id: str) -> BeatStarsChallenge | None:
    with _lock:
        c = _challenges.get(challenge_id)
        if c is None:
            return None
        if c.expired:
            _challenges.pop(challenge_id, None)
            return None
        return c


def remove_challenge(challenge_id: str) -> None:
    with _lock:
        _challenges.pop(challenge_id, None)


def cancel_challenge(challenge_id: str) -> bool:
    """Signal the worker to abort. Returns True if the challenge existed."""
    with _lock:
        c = _challenges.get(challenge_id)
        if c is None:
            return False
    try:
        c.code_queue.put_nowait(_CANCEL_SENTINEL)
    except queue.Full:
        pass
    return True


def is_cancel_sentinel(value: Any) -> bool:
    return value is _CANCEL_SENTINEL


def _drop_expired_locked() -> None:
    expired = [k for k, v in _challenges.items() if v.expired]
    for k in expired:
        _challenges.pop(k, None)
