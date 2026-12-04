"""In-memory sliding-window rate limiting (single instance; use Redis when scaling out)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import get_settings

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def rate_limit(action: str, per_minute: int):
    """FastAPI dependency: at most `per_minute` calls per client IP for this action."""

    def check(request: Request) -> None:
        if not get_settings().rate_limit_enabled:
            return
        key = f"{action}:{request.client.host if request.client else 'unknown'}"
        now = time.monotonic()
        with _lock:
            queue = _hits[key]
            while queue and now - queue[0] > 60:
                queue.popleft()
            if len(queue) >= per_minute:
                raise HTTPException(status_code=429, detail="Слишком много запросов. Повторите через минуту.",
                                    headers={"Retry-After": "60"})
            queue.append(now)

    return check
