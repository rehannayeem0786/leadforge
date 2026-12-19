"""The single result type returned by every fetcher."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class FetchResult:
    url: str
    final_url: str = ""
    status: int | None = None
    html: str = ""
    via: str = ""  # browser | http | cache | fixture
    elapsed_ms: int = 0
    error: str | None = None
    blocked: str | None = None  # reason string when bot protection was detected

    @property
    def ok(self) -> bool:
        return bool(self.html) and self.error is None and self.blocked is None
