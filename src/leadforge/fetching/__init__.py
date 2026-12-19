"""Fetch layer: a headless-browser fetcher with an HTTP fallback."""

from __future__ import annotations

from leadforge.fetching.base import FetchResult
from leadforge.fetching.browser import BrowserFetcher
from leadforge.fetching.http import HttpFetcher
from leadforge.fetching.robots import RobotsGate

__all__ = ["BrowserFetcher", "FetchResult", "HttpFetcher", "RobotsGate"]
