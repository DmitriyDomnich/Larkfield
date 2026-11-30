from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.core.metrics import TokenUsage
from evals.extraction.pricing import MODEL_PRICES, ModelPrice
from evals.review.results import RunResults

TOKENS_PER_PRICE = 1_000_000


@dataclass(frozen=True)
class RunCost:
    claim_count: int
    tokens: TokenUsage
    price: ModelPrice | None
    measured_per_claim: Decimal | None
    cold_per_claim: Decimal | None

    @property
    def cached_input_share(self) -> float | None:
        tokens = self.tokens
        all_input = tokens.input_tokens + tokens.cache_read_tokens + tokens.cache_write_tokens
        return tokens.cache_read_tokens / all_input if all_input else None


def run_cost(results: RunResults) -> RunCost | None:
    """None when a case has no recorded usage; the costs are None for a model without a price"""
    usages = [case.usage for case in results.cases if case.usage is not None]
    if not usages or len(usages) < len(results.cases):
        return None
    tokens = sum(usages, TokenUsage())
    price = MODEL_PRICES.get(results.model)
    if price is None:
        return RunCost(len(usages), tokens, None, None, None)
    measured = usage_cost(tokens, price) / len(usages)
    extra = cold_start_cost(usages, price)
    cold = None if extra is None else measured + extra / len(usages)
    return RunCost(len(usages), tokens, price, measured, cold)


def usage_cost(usage: TokenUsage, price: ModelPrice) -> Decimal:
    return (
        usage.input_tokens * price.input_per_mtok
        + usage.output_tokens * price.output_per_mtok
        + usage.cache_write_tokens * price.cache_write_per_mtok
        + usage.cache_read_tokens * price.cache_read_per_mtok
    ) / TOKENS_PER_PRICE


def cold_start_cost(usages: Sequence[TokenUsage], price: ModelPrice) -> Decimal | None:
    """What the run would cost more if every claim's first call wrote the cached prefix instead of
    reading the previous claim's; None when no call wrote it, so its size is unknown"""
    cache_writes = [u.cache_write_tokens for u in usages if u.cache_write_tokens > 0]
    if not cache_writes:
        return None
    prefix_tokens = min(cache_writes)  # a claim may write the prefix more than once
    warm_claims = sum(u.cache_write_tokens == 0 and u.cache_read_tokens > 0 for u in usages)
    write_instead_of_read = price.cache_write_per_mtok - price.cache_read_per_mtok
    return warm_claims * prefix_tokens * write_instead_of_read / TOKENS_PER_PRICE
