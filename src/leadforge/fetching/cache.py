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

    def get_entry(self, url: str) -> tuple[str, str] | None:
        """Return ``(html, final_url)`` from cache, preserving redirects when stored."""
        if not self.enabled:
            return None
        path = self.root / f"{self._key(url)}.html.gz"
        if not path.exists():
            return None
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                html = handle.read()
        except OSError:
            return None
        final_url = url
        meta_path = self.root / f"{self._key(url)}.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                final_url = str(meta.get("final_url") or url)
            except (OSError, ValueError):
                pass
        return html, final_url

    def get(self, url: str) -> str | None:
        entry = self.get_entry(url)
        return entry[0] if entry is not None else None

    def put(self, url: str, html: str, final_url: str | None = None) -> None:
        if not self.enabled or not html:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        key = self._key(url)
        try:
            with gzip.open(self.root / f"{key}.html.gz", "wt", encoding="utf-8") as handle:
                handle.write(html)
            (self.root / f"{key}.json").write_text(
                json.dumps(
                    {"url": url, "final_url": final_url or url, "stored_at": time.time()},
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:  # cache is an optimisation, never a failure mode
            pass
