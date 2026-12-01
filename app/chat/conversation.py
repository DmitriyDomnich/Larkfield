from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class ChatAnswerStatus(StrEnum):
    STREAMING = "streaming"
    COMPLETE = "complete"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class ChatAnswerQuoteStatus(StrEnum):
    QUOTED = "quoted"
    UNVERIFIED = "unverified"
    UNQUOTED = "unquoted"


class ChatAnswerTextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ChatAnswerQuoteBlock(BaseModel):
    """A quote that was found verbatim in its clause"""

    type: Literal["quote"] = "quote"
    clause_id: str
    quote: str


ChatAnswerBlock = Annotated[ChatAnswerTextBlock | ChatAnswerQuoteBlock, Field(discriminator="type")]


class ChatRound(BaseModel):
    number: int
    question_text: str
    asked_by: str
    asked_at: datetime
    answer_blocks: list[ChatAnswerBlock]
    answer_status: ChatAnswerStatus
    answer_quote_status: ChatAnswerQuoteStatus | None = None
    answer_updated_at: datetime


class ChatConversation(BaseModel):
    questions_used: int
    rounds: list[ChatRound] = Field(description="In the order they were asked")


def add_answer_block(answer_blocks: list[ChatAnswerBlock], block: ChatAnswerBlock) -> None:
    last = answer_blocks[-1] if answer_blocks else None
    if isinstance(last, ChatAnswerTextBlock) and isinstance(block, ChatAnswerTextBlock):
        last.text += block.text
    else:
        answer_blocks.append(block.model_copy())
