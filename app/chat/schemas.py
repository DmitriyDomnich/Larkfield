from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.chat.conversation import ChatRound

MAX_QUESTION_LENGTH = 500


class ChatQuestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_LENGTH),
    ]


class ChatConversationRead(BaseModel):
    questions_used: int
    question_limit: int
    rounds: list[ChatRound] = Field(description="In the order they were asked")
