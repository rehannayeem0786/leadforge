"""Offline fixtures: cleaned page snapshots bundled with the repo.

They exist so ``--offline`` (and CI) can reproduce the exact same enrichment
without touching the network. Each file is ``fixtures/<domain>.json`` holding a
list of :class:`~leadforge.models.PageContent` snapshots captured by
``scripts/capture_fixtures.py``.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from leadforge.models import PageContent

logger = logging.getLogger("leadforge.fixtures")

#: ``src/leadforge/fixtures.py`` -> repo root -> ``fixtures/``
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "fixtures"


def fixture_root(root: Path | str | None = None) -> Path:
    """Resolve the fixtures directory (explicit arg > env var > repo default)."""
    if root is not None:
        return Path(root)
    env = os.environ.get("LEADFORGE_FIXTURES")
    return Path(env) if env else DEFAULT_ROOT


def fixture_path(domain: str, root: Path | str | None = None) -> Path:
    slug = domain.strip().lower().removeprefix("www.")
    return fixture_root(root) / f"{slug}.json"


def available_domains(root: Path | str | None = None) -> list[str]:
    """Domains that have a bundled fixture, sorted alphabetically."""
    base = fixture_root(root)
    if not base.is_dir():
        return []
    return sorted(path.stem for path in base.glob("*.json"))


def load_fixture(domain: str, root: Path | str | None = None) -> list[PageContent] | None:
    """Return the fixture pages for ``domain``, or ``None`` when there is no fixture."""
    path = fixture_path(domain, root)
    if not path.exists():
        logger.debug("no fixture at %s", path)
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("fixture %s is unreadable: %s", path, exc)
        return None
    raw_pages = payload.get("pages") if isinstance(payload, dict) else payload
    if not isinstance(raw_pages, list) or not raw_pages:
        logger.warning("fixture %s contains no pages", path)
        return None
    pages: list[PageContent] = []
    for item in raw_pages:
        try:
            page = PageContent.model_validate(item)
        except Exception as exc:  # noqa: BLE001 - one bad page should not kill the fixture
            logger.warning("skipping invalid fixture page in %s: %s", path, exc)
            continue
        if not page.via or page.via == "http":
            page.via = "fixture"
        pages.append(page)
    return pages or None
