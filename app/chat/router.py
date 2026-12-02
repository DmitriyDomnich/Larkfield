import uuid
from collections.abc import AsyncIterable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.auth.dependencies import ReviewerUser
from app.chat.answers import ChatAnswerStreamerDep, StoredChatQuestion
from app.chat.schemas import ChatConversationRead, ChatQuestionCreate
from app.chat.service import (
    ChatClosedError,
    ChatOwnClaimError,
    ChatQuestionContext,
    load_chat_claim,
    load_question_context,
)
from app.chat.settings import ChatSettingsDep
from app.chat.transcripts import ChatQuestionLimitReachedError, ChatTranscriptsClientDep
from app.claims.router import ErrorDetail, claim_not_found
from app.claims.service import ClaimNotFoundError
from app.core.db import FunctionSessionDep, SessionDep

ERROR_DESCRIPTIONS = {
    401: "Missing or invalid access token",
    403: "The caller is not a reviewer, or submitted this claim",
    404: "No such claim, or the caller may not see it (the two are indistinguishable)",
    409: "The claim is not in review, or has no questions left",
    422: "Invalid request",
}


def _errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": ErrorDetail, "description": ERROR_DESCRIPTIONS[code]} for code in codes}


router = APIRouter(prefix="/claims", tags=["chat"], responses=_errors(401, 403, 404))


def build_own_claim_error() -> HTTPException:
    return HTTPException(
        status.HTTP_403_FORBIDDEN, "A reviewer cannot use the chat of their own claim"
    )


async def get_question_context(
    claim_id: uuid.UUID, reviewer: ReviewerUser, session: FunctionSessionDep
) -> ChatQuestionContext:
    try:
        return await load_question_context(session, reviewer, claim_id)
    except ClaimNotFoundError:
        raise claim_not_found() from None
    except ChatOwnClaimError:
        raise build_own_claim_error() from None
    except ChatClosedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Questions can be asked while the claim is in review."
        ) from None


async def check_chat_readable(
    claim_id: uuid.UUID, reviewer: ReviewerUser, session: SessionDep
) -> None:
    try:
        await load_chat_claim(session, reviewer, claim_id)
    except ClaimNotFoundError:
        raise claim_not_found() from None
    except ChatOwnClaimError:
        raise build_own_claim_error() from None


async def store_chat_question(
    body: ChatQuestionCreate,
    context: Annotated[ChatQuestionContext, Depends(get_question_context)],
    reviewer: ReviewerUser,
    answer_streamer: ChatAnswerStreamerDep,
) -> StoredChatQuestion:
    try:
        return await answer_streamer.store_question(context, reviewer.sub, body.question_text)
    except ChatQuestionLimitReachedError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This claim has no questions left.") from None


@router.post(
    "/{claim_id}/chat/questions",
    response_class=EventSourceResponse,
    summary="Ask the agent about a claim's proposal",
    description=(
        "Reviewers only, never on their own claim, while it is `in_review`. The answer streams as "
        "server-sent events: `question` (the stored round), `text` and `quote` (checked against "
        "the policy) as they are written, and `done` (the final round). A cut connection ends "
        "the answer: it is stored as `interrupted` with the text written so far."
    ),
    responses=_errors(409, 422),
)
async def ask_chat_question(
    question: Annotated[StoredChatQuestion, Depends(store_chat_question)],
    answer_streamer: ChatAnswerStreamerDep,
) -> AsyncIterable[ServerSentEvent]:
    async for event in answer_streamer.stream_answer(question):
        yield ServerSentEvent(event=event.name, data=event.payload)


@router.get(
    "/{claim_id}/chat",
    response_model=ChatConversationRead,
    summary="Get the conversation about a claim",
    description="Reviewers only, never on their own claim; in any status.",
    dependencies=[Depends(check_chat_readable)],
)
async def get_chat_conversation(
    claim_id: uuid.UUID,
    transcripts_client: ChatTranscriptsClientDep,
    chat_settings: ChatSettingsDep,
) -> ChatConversationRead:
    conversation = await transcripts_client.load_conversation(claim_id)
    return ChatConversationRead(
        questions_used=conversation.questions_used,
        question_limit=chat_settings.chat_question_limit,
        rounds=conversation.rounds,
    )
