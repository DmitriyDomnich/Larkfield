import asyncio
import uuid
from collections.abc import AsyncGenerator, AsyncIterable, Sequence
from datetime import UTC, datetime
from typing import Any

from strands.types.streaming import StreamEvent

from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatConversation,
    ChatRound,
)
from app.chat.transcripts import ChatQuestionLimitReachedError
from app.core.metrics import TokenUsage
from app.review.claim_data import ClaimUnderReview
from app.review.proposal import ReviewProposal
from tests.review.fakes import ScriptedModel, Turn, proposal_input

ASKED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class PiecewiseModel(ScriptedModel):
    """Streams its text a few characters at a time; `last_stop_reason` ends the last text turn"""

    def __init__(self, *turns: Turn, last_stop_reason: str = "end_turn", piece: int = 5) -> None:
        super().__init__(*turns)
        self._last_stop_reason = last_stop_reason
        self._piece = piece
        self.error: Exception | None = None

    async def stream(self, *args: Any, **kwargs: Any) -> AsyncIterable[StreamEvent]:
        async for event in super().stream(*args, **kwargs):
            delta: Any = event.get("contentBlockDelta", {}).get("delta", {})
            if "text" in delta:
                text = delta["text"]
                for start in range(0, len(text), self._piece):
                    piece = text[start : start + self._piece]
                    yield {"contentBlockDelta": {"delta": {"text": piece}}}
                if self.error is not None:
                    raise self.error
            elif event.get("messageStop", {}).get("stopReason") == "end_turn":
                yield {"messageStop": {"stopReason": self._last_stop_reason}}  # type: ignore[typeddict-item]
            else:
                yield event


def make_chat_round(
    number: int,
    question_text: str,
    *answer_blocks: ChatAnswerBlock,
    status: ChatAnswerStatus = ChatAnswerStatus.COMPLETE,
) -> ChatRound:
    return ChatRound(
        number=number,
        question_text=question_text,
        asked_by="reviewer-1",
        asked_at=ASKED_AT,
        answer_blocks=list(answer_blocks),
        answer_status=status,
        answer_updated_at=ASKED_AT,
    )


def make_review_proposal(
    decision: str = "reject",
    reasons: tuple[tuple[str, str], ...] = (("4.2", "Software bought personally"),),
    duplicate_of: uuid.UUID | None = None,
) -> ReviewProposal:
    return ReviewProposal.model_validate(
        proposal_input(decision, reasons, duplicate_of=duplicate_of)
    )


class FakeChatTranscriptsClient:
    """Rounds in memory; `saved_answers` lists every answer write in order"""

    def __init__(self, question_limit: int = 10) -> None:
        self.question_limit = question_limit
        self.questions_used = 0
        self.rounds: list[ChatRound] = []
        self.saved_answers: list[tuple[list[ChatAnswerBlock], ChatAnswerStatus]] = []
        self.calls: list[str] = []
        self.partial_error: Exception | None = None
        self.final_error: Exception | None = None

    async def take_question_slot(self, claim_id: uuid.UUID) -> int:
        self.calls.append("take_question_slot")
        if self.questions_used >= self.question_limit:
            raise ChatQuestionLimitReachedError(claim_id)
        self.questions_used += 1
        return self.questions_used

    async def store_question(
        self, claim_id: uuid.UUID, round_number: int, asked_by: str, question_text: str
    ) -> ChatRound:
        self.calls.append("store_question")
        chat_round = make_chat_round(round_number, question_text, status=ChatAnswerStatus.STREAMING)
        chat_round.asked_by = asked_by
        self.rounds.append(chat_round)
        return chat_round.model_copy(deep=True)

    async def store_answer(
        self,
        claim_id: uuid.UUID,
        round_number: int,
        answer_blocks: Sequence[ChatAnswerBlock],
        answer_status: ChatAnswerStatus = ChatAnswerStatus.STREAMING,
        answer_quote_status: ChatAnswerQuoteStatus | None = None,
    ) -> None:
        await asyncio.sleep(0)  # a real write waits for DynamoDB, where a cancellation can land
        is_partial = answer_status is ChatAnswerStatus.STREAMING
        error = self.partial_error if is_partial else self.final_error
        if error is not None:
            raise error
        blocks = [block.model_copy() for block in answer_blocks]
        self.saved_answers.append((blocks, answer_status))
        [chat_round] = [r for r in self.rounds if r.number == round_number]
        chat_round.answer_blocks = blocks
        chat_round.answer_status = answer_status
        chat_round.answer_quote_status = answer_quote_status

    async def load_conversation(self, claim_id: uuid.UUID) -> ChatConversation:
        self.calls.append("load_conversation")
        return ChatConversation(
            questions_used=self.questions_used,
            rounds=[chat_round.model_copy(deep=True) for chat_round in self.rounds],
        )


class FakeAnswerRun:
    """Yields `steps`: a block, or an event to wait for; then raises `error` if there is one"""

    token_usage = TokenUsage(100, 20, 70, 3)

    def __init__(
        self,
        *steps: ChatAnswerBlock | asyncio.Event,
        error: Exception | None = None,
        was_cut: bool = False,
        answer_quote_status: ChatAnswerQuoteStatus = ChatAnswerQuoteStatus.QUOTED,
    ) -> None:
        self._steps = steps
        self._error = error
        self.was_cut = was_cut
        self.answer_quote_status = answer_quote_status

    async def stream_answer(self) -> AsyncGenerator[ChatAnswerBlock]:
        for step in self._steps:
            if isinstance(step, asyncio.Event):
                await step.wait()
            else:
                yield step
        if self._error is not None:
            raise self._error


class FakeChatAgent:
    def __init__(self, *runs: FakeAnswerRun) -> None:
        self.runs = list(runs)
        self.asked: list[tuple[ClaimUnderReview, ReviewProposal, list[ChatRound], str]] = []

    def start_answer(
        self,
        claim: ClaimUnderReview,
        proposal: ReviewProposal,
        earlier_rounds: Sequence[ChatRound],
        question_text: str,
    ) -> FakeAnswerRun:
        self.asked.append((claim, proposal, list(earlier_rounds), question_text))
        return self.runs.pop(0)
