"""Small on-disk HTML cache.

Repeat runs (and demos) become much faster, and a cached page can still be
replayed when a site is temporarily down. Disable with ``--no-cache`` or
``CACHE_ENABLED=false``.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from pathlib import Path


class PageCache:
    def __init__(self, root: Path, enabled: bool = True) -> None:
        self.root = Path(root)
        self.enabled = enabled

    def _key(self, url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]

    def get(self, url: str) -> str | None:
        if not self.enabled:
            return None
        path = self.root / f"{self._key(url)}.html.gz"
        if not path.exists():
            return None
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return None

    def put(self, url: str, html: str) -> None:
        if not self.enabled or not html:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        key = self._key(url)
        try:
            with gzip.open(self.root / f"{key}.html.gz", "wt", encoding="utf-8") as handle:
                handle.write(html)
            (self.root / f"{key}.json").write_text(
                json.dumps({"url": url, "stored_at": time.time()}, indent=2), encoding="utf-8"
            )
        except OSError:  # cache is an optimisation, never a failure mode
            pass
