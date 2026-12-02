"""API price table (USD per 1M tokens) and cost calculation."""

from __future__ import annotations

from dataclasses import dataclass

# input, output, cache read, cache write (5-minute TTL = 1.25x input)
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-sonnet-5": (2.00, 10.00, 0.20, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}
DEFAULT_PRICE = PRICES["claude-sonnet-5-5"]


@dataclass
class Usage:
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0

    def cost_usd(self, model: str) -> float:
        p_in, p_out, p_read, p_write = PRICES.get(model, DEFAULT_PRICE)
        return (
            self.input_tokens * p_in
            + self.output_tokens * p_out
            + self.cache_read_tokens * p_read
            + self.cache_write_tokens * p_write
        ) / 1_000_000
