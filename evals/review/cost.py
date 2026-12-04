from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from evals.extraction.pricing import MODEL_PRICES, ModelPrice
from evals.review.results import CaseResult, RunResults

TOKENS_PER_PRICE = 1_000_000


@dataclass(frozen=True)
class ClaimTokens:
    input: int
    output: int
    cache_read: int
    cache_write: int


@dataclass(frozen=True)
class RunCost:
    claim_count: int
    tokens: ClaimTokens
    price: ModelPrice | None
    measured_per_claim: Decimal | None
    cold_per_claim: Decimal | None

    @property
    def cached_input_share(self) -> float | None:
        all_input = self.tokens.input + self.tokens.cache_read + self.tokens.cache_write
        return self.tokens.cache_read / all_input if all_input else None


def claim_tokens(case: CaseResult) -> ClaimTokens | None:
    usage = case.usage
    if usage is None or usage.cache_read_tokens is None or usage.cache_write_tokens is None:
        return None
    return ClaimTokens(
        usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens
    )


def cases_with_unknown_tokens(results: RunResults) -> list[str]:
    return [case.case_id for case in results.cases if claim_tokens(case) is None]


def run_cost(results: RunResults) -> RunCost | None:
    """None when a case's tokens are unknown; the costs are None for a model without a price"""
    claims = [tokens for case in results.cases if (tokens := claim_tokens(case)) is not None]
    if not claims or len(claims) < len(results.cases):
        return None
    total = ClaimTokens(
        sum(claim.input for claim in claims),
        sum(claim.output for claim in claims),
        sum(claim.cache_read for claim in claims),
        sum(claim.cache_write for claim in claims),
    )
    price = MODEL_PRICES.get(results.model)
    if price is None:
        return RunCost(len(claims), total, None, None, None)
    measured = tokens_cost(total, price) / len(claims)
    extra = cold_start_cost(claims, price)
    cold = None if extra is None else measured + extra / len(claims)
    return RunCost(len(claims), total, price, measured, cold)


def tokens_cost(tokens: ClaimTokens, price: ModelPrice) -> Decimal:
    return (
        tokens.input * price.input_per_mtok
        + tokens.output * price.output_per_mtok
        + tokens.cache_write * price.cache_write_per_mtok
        + tokens.cache_read * price.cache_read_per_mtok
    ) / TOKENS_PER_PRICE


def cold_start_cost(claims: Sequence[ClaimTokens], price: ModelPrice) -> Decimal | None:
    """What the run would cost more if every claim's first call wrote the cached prefix instead of
    reading the previous claim's. A claim's totals don't say which of its calls wrote, so it is
    known only when the run's first claim wrote the prefix once and every other call read it."""
    first_claim, *later_claims = claims
    prefix_tokens = first_claim.cache_write
    if prefix_tokens == 0 or any(claim.cache_write for claim in later_claims):
        return None
    if any(claim.cache_read % prefix_tokens for claim in claims):
        return None  # written more than once: not the size of one prefix
    warm_claims = sum(claim.cache_read > 0 for claim in later_claims)
    write_instead_of_read = price.cache_write_per_mtok - price.cache_read_per_mtok
    return warm_claims * prefix_tokens * write_instead_of_read / TOKENS_PER_PRICE
