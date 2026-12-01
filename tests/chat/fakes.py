import uuid
from collections.abc import AsyncIterable
from datetime import UTC, datetime
from typing import Any

from strands.types.streaming import StreamEvent

from app.chat.conversation import ChatAnswerBlock, ChatAnswerStatus, ChatRound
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
