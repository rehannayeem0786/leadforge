"""Cost and token ledger.

Prices are USD per million tokens (input, output) and were taken from each
provider's public pricing page. Unknown models cost 0.0 and are still counted
in the token totals, so the ledger never breaks on a new model name.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: model name -> (input $/1M tokens, output $/1M tokens). Figures verified against
#: each vendor's public pricing / ``/models`` endpoint; OpenRouter values are the
#: routed-provider average.
PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    # --- OpenRouter slugs ---
    "meta-llama/llama-3.3-70b-instruct": (0.59, 0.79),
    "meta-llama/llama-3.1-8b-instruct": (0.05, 0.08),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-oss-120b": (0.037, 0.17),
    "openai/gpt-oss-20b": (0.03, 0.13),
    "qwen/qwen-2.5-72b-instruct": (0.36, 0.40),
    "qwen/qwen3.8-27b": (0.06, 1.96),
    # --- deterministic / zero-cost modes ---
    "heuristic": (0.0, 0.0),
}

#: A few ids are sold by both vendors at different prices, so the ledger keys
#: those on ``(provider, model)`` instead of guessing.
PROVIDER_PRICES: dict[tuple[str, str], tuple[float, float]] = {
    ("groq", "openai/gpt-oss-120b"): (0.15, 0.75),
    ("groq", "openai/gpt-oss-20b"): (0.10, 0.50),
}


def price_for(model: str, provider: str | None = None) -> tuple[float, float]:
    """Look up (input, output) price per 1M tokens, tolerating dated suffixes."""
    name = model.lower()
    if provider and (provider.lower(), name) in PROVIDER_PRICES:
        return PROVIDER_PRICES[(provider.lower(), name)]
    if name.endswith(":free"):
        return (0.0, 0.0)  # OpenRouter free-tier variants cost nothing
    if name in PRICING_PER_MTOK:
        return PRICING_PER_MTOK[name]
    for known, price in PRICING_PER_MTOK.items():
        if name.startswith(known):
            return price
    return (0.0, 0.0)


@dataclass
class LLMCall:
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    attempt: int = 1

    @property
    def cost_usd(self) -> float:
        p_in, p_out = price_for(self.model, self.provider)
        return (self.tokens_in * p_in + self.tokens_out * p_out) / 1_000_000


@dataclass
class CostLedger:
    """Accumulates LLM usage. One ledger per run, sliced by call order per domain."""

    calls: list[LLMCall] = field(default_factory=list)

    def record(
        self, provider: str, model: str, tokens_in: int, tokens_out: int, attempt: int = 1
    ) -> LLMCall:
        call = LLMCall(provider, model, tokens_in, tokens_out, attempt)
        self.calls.append(call)
        return call

    def snapshot(self, cursor: int = 0) -> tuple[int, int, int, float]:
        """Return (calls, tokens_in, tokens_out, cost_usd) for calls after ``cursor``."""
        recent = self.calls[cursor:]
        return (
            len(recent),
            sum(c.tokens_in for c in recent),
            sum(c.tokens_out for c in recent),
            round(sum(c.cost_usd for c in recent), 6),
        )

    def totals(self) -> tuple[int, int, int, float]:
        return self.snapshot(0)
