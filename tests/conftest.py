"""Shared fixtures for the offline test suite (no network, no browser, no API keys)."""

from __future__ import annotations

import asyncio

import pytest

from leadforge.agent import Enricher
from leadforge.config import Settings
from leadforge.fixtures import load_fixture
from leadforge.models import PageContent, RunReport


async def _enrich_offline(domains: list[str]) -> RunReport:
    async with Enricher(Settings(), offline=True, use_browser=False) as enricher:
        return await enricher.enrich_all(domains)


@pytest.fixture(scope="session")
def postman_pages() -> list[PageContent]:
    pages = load_fixture("postman.com")
    if not pages:
        pytest.skip("fixtures/postman.com.json is missing")
    return pages


@pytest.fixture(scope="session")
def vapi_pages() -> list[PageContent]:
    pages = load_fixture("vapi.ai")
    if not pages:
        pytest.skip("fixtures/vapi.ai.json is missing")
    return pages


@pytest.fixture(scope="session")
def offline_report() -> RunReport:
    """A real end-to-end offline run over two fixtures, reused by reporter tests."""
    return asyncio.run(_enrich_offline(["postman.com", "vapi.ai"]))
