"""Token counting helper.

Uses ``tiktoken``'s ``cl100k_base`` when available and falls back to a
character-based estimate when the encoding cannot be loaded (for example on a
machine without internet access on first run).
"""

from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _encoding():
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception:  # pragma: no cover - depends on the local tiktoken cache
        return None


def count_tokens(text: str) -> int:
    """Return the number of tokens in ``text``."""
    if not text:
        return 0
    enc = _encoding()
    if enc is None:
        return max(1, len(text) // 4)
    return len(enc.encode(text, disallowed_special=()))
