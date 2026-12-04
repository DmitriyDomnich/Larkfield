import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser
from app.claims.models import Claim
from app.claims.service import get_claim
from app.claims.status import ClaimStatus
from app.review.claim_data import ClaimUnderReview, load_claim_of_any_status
from app.review.decisions import find_undecided_proposal
from app.review.proposal import Reason, ReviewProposal


class ChatOwnClaimError(Exception):
    """The reviewer submitted this claim."""


class ChatClosedError(Exception):
    """The claim is not in review, or has no undecided proposal."""


@dataclass(frozen=True)
class ChatQuestionContext:
    claim: ClaimUnderReview
    proposal: ReviewProposal


async def load_chat_claim(
    session: AsyncSession, reviewer: CurrentUser, claim_id: uuid.UUID
) -> Claim:
    claim = await get_claim(session, reviewer, claim_id)
    if claim.employee_sub == reviewer.sub:
        raise ChatOwnClaimError(claim_id)
    return claim


async def load_question_context(
    session: AsyncSession, reviewer: CurrentUser, claim_id: uuid.UUID
) -> ChatQuestionContext:
    claim = await load_chat_claim(session, reviewer, claim_id)
    proposal = await find_undecided_proposal(session, claim_id)
    claim_under_review = await load_claim_of_any_status(session, claim_id)
    if claim.status is not ClaimStatus.IN_REVIEW or proposal is None or claim_under_review is None:
        raise ChatClosedError(claim_id)
    return ChatQuestionContext(
        claim_under_review,
        ReviewProposal(
            decision=proposal.decision,
            reasons=[Reason.model_validate(reason) for reason in proposal.reasons],
            missing_information=proposal.missing_information,
            duplicate_of=proposal.duplicate_of,
        ),
    )
