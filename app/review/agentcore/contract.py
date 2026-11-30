from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, TypeAdapter

from app.core.metrics import TokenUsage
from app.review.claim_data import ClaimUnderReview
from app.review.claims_history import PossibleClaimDuplicate, TrainingClaim
from app.review.proposal import ReviewProposal


class ReviewRequest(BaseModel):
    claim: ClaimUnderReview
    possible_duplicates: list[PossibleClaimDuplicate]
    training_claims: list[TrainingClaim]


def _unreported_cache_tokens_are_unknown(usage: Any) -> Any:
    if not isinstance(usage, dict):
        return usage
    return {"cache_read_tokens": None, "cache_write_tokens": None} | usage


class RuntimeResponse(BaseModel):
    usage: Annotated[TokenUsage, BeforeValidator(_unreported_cache_tokens_are_unknown)]


class ProposalResponse(RuntimeResponse):
    outcome: Literal["proposal"] = "proposal"
    proposal: ReviewProposal
    retrieved_clauses: list[str]
    model: str


class NoProposalResponse(RuntimeResponse):
    outcome: Literal["no_proposal"] = "no_proposal"
    detail: str


class ErrorResponse(RuntimeResponse):
    """A Bedrock, KB or tool failure after spending `usage` tokens"""

    outcome: Literal["error"] = "error"


ReviewResponse = Annotated[
    ProposalResponse | NoProposalResponse | ErrorResponse, Field(discriminator="outcome")
]
REVIEW_RESPONSE: TypeAdapter[ReviewResponse] = TypeAdapter(ReviewResponse)
