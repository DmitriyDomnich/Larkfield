"""The chat transcripts against DynamoDB Local (`docker compose up -d dynamodb`)"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.chat.conversation import (
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatAnswerTextBlock,
)
from app.chat.local_table import build_local_client, create_chat_table
from app.chat.settings import ChatSettings
from app.chat.transcripts import ChatQuestionLimitReachedError, DynamoDbChatTranscriptsClient

pytestmark = pytest.mark.integration

ASKED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
REVIEWER = "reviewer-1"
TEXT = ChatAnswerTextBlock(text="The total is over the limit.")
QUOTE = ChatAnswerQuoteBlock(clause_id="2.1", quote="lunch EUR 25, dinner EUR 45")


class Clock:
    def __init__(self) -> None:
        self.now = ASKED_AT

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def chat_settings() -> ChatSettings:
    return ChatSettings().model_copy(
        update={"chat_table_name": f"chat-{uuid.uuid4()}", "chat_question_limit": 3}
    )


@pytest.fixture
def client(chat_settings: ChatSettings) -> Iterator[Any]:
    local_client = build_local_client(chat_settings)
    create_chat_table(local_client, chat_settings.chat_table_name)
    yield local_client
    local_client.delete_table(TableName=chat_settings.chat_table_name)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def transcripts_client(
    chat_settings: ChatSettings, client: Any, clock: Clock
) -> DynamoDbChatTranscriptsClient:
    return DynamoDbChatTranscriptsClient(chat_settings, client, clock)


@pytest.fixture
def claim_id() -> uuid.UUID:
    return uuid.uuid4()


def stored_item(client: Any, settings: ChatSettings, claim_id: uuid.UUID, sk: str) -> Any:
    response = client.get_item(
        TableName=settings.chat_table_name,
        Key={"claim_id": {"S": str(claim_id)}, "sk": {"S": sk}},
        ConsistentRead=True,
    )
    return response.get("Item")


async def test_slots_count_up_to_the_limit_and_then_are_refused(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID
) -> None:
    numbers = [await transcripts_client.take_question_slot(claim_id) for _ in range(3)]
    with pytest.raises(ChatQuestionLimitReachedError):
        await transcripts_client.take_question_slot(claim_id)

    assert numbers == [1, 2, 3]
    assert (await transcripts_client.load_conversation(claim_id)).questions_used == 3


async def test_of_two_concurrent_questions_at_the_last_slot_exactly_one_passes(
    transcripts_client: DynamoDbChatTranscriptsClient,
) -> None:
    for _ in range(20):
        claim_id = uuid.uuid4()
        await transcripts_client.take_question_slot(claim_id)
        await transcripts_client.take_question_slot(claim_id)

        results = await asyncio.gather(
            transcripts_client.take_question_slot(claim_id),
            transcripts_client.take_question_slot(claim_id),
            return_exceptions=True,
        )

        passed = [result for result in results if result == 3]
        refused = [
            result for result in results if isinstance(result, ChatQuestionLimitReachedError)
        ]
        assert (len(passed), len(refused)) == (1, 1), results
        assert (await transcripts_client.load_conversation(claim_id)).questions_used == 3


async def test_the_limit_is_per_claim(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID
) -> None:
    for _ in range(3):
        await transcripts_client.take_question_slot(claim_id)

    assert await transcripts_client.take_question_slot(uuid.uuid4()) == 1


async def test_a_question_is_stored_before_there_is_an_answer(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID
) -> None:
    number = await transcripts_client.take_question_slot(claim_id)
    stored = await transcripts_client.store_question(claim_id, number, REVIEWER, "Why?")

    conversation = await transcripts_client.load_conversation(claim_id)

    assert conversation.questions_used == 1
    assert conversation.rounds == [stored]
    assert stored.model_dump() == {
        "number": 1,
        "question_text": "Why?",
        "asked_by": REVIEWER,
        "asked_at": ASKED_AT,
        "answer_blocks": [],
        "answer_status": ChatAnswerStatus.STREAMING,
        "answer_quote_status": None,
        "answer_updated_at": ASKED_AT,
    }


async def test_an_answer_grows_and_becomes_final(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID, clock: Clock
) -> None:
    await transcripts_client.store_question(claim_id, 1, REVIEWER, "Why?")

    clock.now = ASKED_AT + timedelta(seconds=2)
    await transcripts_client.store_answer(claim_id, 1, [TEXT])
    [partial] = (await transcripts_client.load_conversation(claim_id)).rounds
    clock.now = ASKED_AT + timedelta(seconds=9)
    await transcripts_client.store_answer(
        claim_id, 1, [TEXT, QUOTE], ChatAnswerStatus.COMPLETE, ChatAnswerQuoteStatus.QUOTED
    )
    [final] = (await transcripts_client.load_conversation(claim_id)).rounds

    assert (partial.answer_blocks, partial.answer_status, partial.answer_quote_status) == (
        [TEXT],
        ChatAnswerStatus.STREAMING,
        None,
    )
    assert partial.answer_updated_at == ASKED_AT + timedelta(seconds=2)
    assert (final.answer_blocks, final.answer_status, final.answer_quote_status) == (
        [TEXT, QUOTE],
        ChatAnswerStatus.COMPLETE,
        ChatAnswerQuoteStatus.QUOTED,
    )
    assert final.answer_updated_at == ASKED_AT + timedelta(seconds=9)
    assert (final.question_text, final.asked_by, final.asked_at) == ("Why?", REVIEWER, ASKED_AT)


async def test_a_late_partial_write_does_not_replace_the_final_answer(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID
) -> None:
    await transcripts_client.store_question(claim_id, 1, REVIEWER, "Why?")
    await transcripts_client.store_answer(
        claim_id, 1, [TEXT, QUOTE], ChatAnswerStatus.INTERRUPTED, ChatAnswerQuoteStatus.QUOTED
    )

    with pytest.raises(ClientError, match="ConditionalCheckFailed"):
        await transcripts_client.store_answer(claim_id, 1, [TEXT])

    [chat_round] = (await transcripts_client.load_conversation(claim_id)).rounds
    assert (chat_round.answer_blocks, chat_round.answer_status) == (
        [TEXT, QUOTE],
        ChatAnswerStatus.INTERRUPTED,
    )


async def test_rounds_come_back_in_the_order_they_were_asked(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID
) -> None:
    for number in (10, 2, 11, 1, 9):
        await transcripts_client.store_question(claim_id, number, REVIEWER, f"Question {number}")
    await transcripts_client.store_question(uuid.uuid4(), 3, REVIEWER, "Another claim's question")

    rounds = (await transcripts_client.load_conversation(claim_id)).rounds

    assert [(chat_round.number, chat_round.question_text) for chat_round in rounds] == [
        (number, f"Question {number}") for number in (1, 2, 9, 10, 11)
    ]


async def test_a_round_expires_after_365_days_and_the_counter_never(
    transcripts_client: DynamoDbChatTranscriptsClient,
    claim_id: uuid.UUID,
    client: Any,
    chat_settings: ChatSettings,
) -> None:
    number = await transcripts_client.take_question_slot(claim_id)
    await transcripts_client.store_question(claim_id, number, REVIEWER, "Why?")
    await transcripts_client.store_answer(claim_id, number, [TEXT], ChatAnswerStatus.COMPLETE)

    stored_round = stored_item(client, chat_settings, claim_id, "ROUND#001")
    counter = stored_item(client, chat_settings, claim_id, "COUNTER")

    in_365_days = int((ASKED_AT + timedelta(days=365)).timestamp())
    assert stored_round["expires_at"] == {"N": str(in_365_days)}
    assert counter == {
        "claim_id": {"S": str(claim_id)},
        "sk": {"S": "COUNTER"},
        "questions": {"N": "1"},
    }


async def test_an_expired_round_that_is_still_in_the_table_is_left_out_and_still_counts(
    transcripts_client: DynamoDbChatTranscriptsClient,
    claim_id: uuid.UUID,
    client: Any,
    chat_settings: ChatSettings,
    clock: Clock,
) -> None:
    await transcripts_client.take_question_slot(claim_id)
    await transcripts_client.store_question(claim_id, 1, REVIEWER, "Expired")
    clock.now = ASKED_AT + timedelta(days=1)
    await transcripts_client.take_question_slot(claim_id)
    await transcripts_client.store_question(claim_id, 2, REVIEWER, "Still kept")

    clock.now = ASKED_AT + timedelta(days=365) - timedelta(seconds=1)
    before = await transcripts_client.load_conversation(claim_id)
    clock.now = ASKED_AT + timedelta(days=365)
    after = await transcripts_client.load_conversation(claim_id)

    assert [chat_round.question_text for chat_round in before.rounds] == ["Expired", "Still kept"]
    assert [chat_round.question_text for chat_round in after.rounds] == ["Still kept"]
    assert after.questions_used == 2
    assert stored_item(client, chat_settings, claim_id, "ROUND#001") is not None


async def test_an_answer_not_updated_for_two_minutes_is_interrupted(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID, clock: Clock
) -> None:
    await transcripts_client.store_question(claim_id, 1, REVIEWER, "Why?")
    clock.now = ASKED_AT + timedelta(seconds=30)
    await transcripts_client.store_answer(claim_id, 1, [TEXT])

    clock.now = ASKED_AT + timedelta(seconds=150)
    [live] = (await transcripts_client.load_conversation(claim_id)).rounds
    clock.now = ASKED_AT + timedelta(seconds=151)
    [abandoned] = (await transcripts_client.load_conversation(claim_id)).rounds

    assert live.answer_status is ChatAnswerStatus.STREAMING
    assert (abandoned.answer_status, abandoned.answer_blocks) == (
        ChatAnswerStatus.INTERRUPTED,
        [TEXT],
    )


async def test_an_old_final_answer_keeps_its_status(
    transcripts_client: DynamoDbChatTranscriptsClient, claim_id: uuid.UUID, clock: Clock
) -> None:
    await transcripts_client.store_question(claim_id, 1, REVIEWER, "Why?")
    await transcripts_client.store_answer(
        claim_id, 1, [TEXT], ChatAnswerStatus.COMPLETE, ChatAnswerQuoteStatus.UNQUOTED
    )

    clock.now = ASKED_AT + timedelta(days=30)
    [chat_round] = (await transcripts_client.load_conversation(claim_id)).rounds

    assert (chat_round.answer_status, chat_round.answer_quote_status) == (
        ChatAnswerStatus.COMPLETE,
        ChatAnswerQuoteStatus.UNQUOTED,
    )


async def test_creating_the_local_table_again_keeps_it(
    transcripts_client: DynamoDbChatTranscriptsClient,
    claim_id: uuid.UUID,
    client: Any,
    chat_settings: ChatSettings,
) -> None:
    await transcripts_client.take_question_slot(claim_id)

    assert create_chat_table(client, chat_settings.chat_table_name) is False
    assert (await transcripts_client.load_conversation(claim_id)).questions_used == 1
