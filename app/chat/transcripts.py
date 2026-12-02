import asyncio
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Protocol

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from fastapi import Depends, Request

from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatConversation,
    ChatRound,
)
from app.chat.settings import ChatSettings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient

QUESTION_COUNTER_SORT_KEY = "COUNTER"
ROUND_SORT_KEY_PREFIX = "ROUND#"
TRANSCRIPT_RETENTION = timedelta(days=365)
ANSWER_ABANDONED_AFTER = timedelta(minutes=2)

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


class ChatQuestionLimitReachedError(Exception):
    pass


class ChatTranscriptsClient(Protocol):
    async def take_question_slot(self, claim_id: uuid.UUID) -> int:
        """Count one more question on the claim and return its number"""
        ...

    async def store_question(
        self, claim_id: uuid.UUID, round_number: int, asked_by: str, question_text: str
    ) -> ChatRound: ...

    async def store_answer(
        self,
        claim_id: uuid.UUID,
        round_number: int,
        answer_blocks: Sequence[ChatAnswerBlock],
        answer_status: ChatAnswerStatus = ChatAnswerStatus.STREAMING,
        answer_quote_status: ChatAnswerQuoteStatus | None = None,
    ) -> None: ...

    async def load_conversation(self, claim_id: uuid.UUID) -> ChatConversation: ...


def build_round_sort_key(round_number: int) -> str:
    return f"{ROUND_SORT_KEY_PREFIX}{round_number:03}"


class DynamoDbChatTranscriptsClient:
    def __init__(
        self,
        settings: ChatSettings,
        client: "DynamoDBClient | None" = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._table_name = settings.chat_table_name
        self._question_limit = settings.chat_question_limit
        self._now = now
        self._client = client or boto3.client(
            "dynamodb",
            region_name=settings.aws_region,
            endpoint_url=settings.dynamodb_endpoint_url or None,
        )

    async def take_question_slot(self, claim_id: uuid.UUID) -> int:
        try:
            response = await asyncio.to_thread(
                self._client.update_item,
                TableName=self._table_name,
                Key=_serialize_attributes(
                    {"claim_id": str(claim_id), "sk": QUESTION_COUNTER_SORT_KEY}
                ),
                UpdateExpression="ADD questions :one",
                ConditionExpression="attribute_not_exists(questions) OR questions < :limit",
                ExpressionAttributeValues=_serialize_attributes(
                    {":one": 1, ":limit": self._question_limit}
                ),
                ReturnValues="UPDATED_NEW",
            )
        except self._client.exceptions.ConditionalCheckFailedException as exc:
            raise ChatQuestionLimitReachedError(claim_id) from exc
        return int(_deserialize_attributes(response["Attributes"])["questions"])

    async def store_question(
        self, claim_id: uuid.UUID, round_number: int, asked_by: str, question_text: str
    ) -> ChatRound:
        asked_at = self._now()
        chat_round = ChatRound(
            number=round_number,
            question_text=question_text,
            asked_by=asked_by,
            asked_at=asked_at,
            answer_blocks=[],
            answer_status=ChatAnswerStatus.STREAMING,
            answer_updated_at=asked_at,
        )
        await asyncio.to_thread(
            self._client.put_item,
            TableName=self._table_name,
            Item=_serialize_attributes(
                {
                    "claim_id": str(claim_id),
                    "sk": build_round_sort_key(round_number),
                    **chat_round.model_dump(mode="json", exclude={"number", "answer_quote_status"}),
                    "expires_at": int((asked_at + TRANSCRIPT_RETENTION).timestamp()),
                }
            ),
        )
        return chat_round

    async def store_answer(
        self,
        claim_id: uuid.UUID,
        round_number: int,
        answer_blocks: Sequence[ChatAnswerBlock],
        answer_status: ChatAnswerStatus = ChatAnswerStatus.STREAMING,
        answer_quote_status: ChatAnswerQuoteStatus | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._client.update_item,
            TableName=self._table_name,
            Key=_serialize_attributes(
                {"claim_id": str(claim_id), "sk": build_round_sort_key(round_number)}
            ),
            UpdateExpression=(
                "SET answer_blocks = :answer_blocks, answer_status = :answer_status, "
                "answer_quote_status = :answer_quote_status, answer_updated_at = :now"
            ),
            ConditionExpression="answer_status = :streaming",
            ExpressionAttributeValues=_serialize_attributes(
                {
                    ":answer_blocks": [block.model_dump(mode="json") for block in answer_blocks],
                    ":answer_status": answer_status.value,
                    ":answer_quote_status": (
                        answer_quote_status.value if answer_quote_status else None
                    ),
                    ":now": self._now().isoformat(),
                    ":streaming": ChatAnswerStatus.STREAMING.value,
                }
            ),
        )

    async def load_conversation(self, claim_id: uuid.UUID) -> ChatConversation:
        now = self._now()
        response = await asyncio.to_thread(
            self._client.query,
            TableName=self._table_name,
            KeyConditionExpression="claim_id = :claim_id",
            FilterExpression="attribute_not_exists(expires_at) OR expires_at > :now",
            ExpressionAttributeValues=_serialize_attributes(
                {":claim_id": str(claim_id), ":now": int(now.timestamp())}
            ),
            ConsistentRead=True,
        )
        questions_used = 0
        rounds = []
        for item in map(_deserialize_attributes, response["Items"]):
            if item["sk"] == QUESTION_COUNTER_SORT_KEY:
                questions_used = int(item["questions"])
            else:
                rounds.append(_read_round(item, now))
        return ChatConversation(questions_used=questions_used, rounds=rounds)


def _read_round(item: Mapping[str, Any], now: datetime) -> ChatRound:
    number = int(item["sk"].removeprefix(ROUND_SORT_KEY_PREFIX))
    chat_round = ChatRound.model_validate({**item, "number": number})
    is_streaming = chat_round.answer_status is ChatAnswerStatus.STREAMING
    if is_streaming and now - chat_round.answer_updated_at > ANSWER_ABANDONED_AFTER:
        chat_round.answer_status = ChatAnswerStatus.INTERRUPTED
    return chat_round


def _serialize_attributes(values: Mapping[str, Any]) -> dict[str, Any]:
    return {name: _serializer.serialize(value) for name, value in values.items()}


def _deserialize_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    return {name: _deserializer.deserialize(value) for name, value in attributes.items()}


def get_chat_transcripts_client(request: Request) -> ChatTranscriptsClient:
    transcripts_client: ChatTranscriptsClient = request.app.state.chat_transcripts_client
    return transcripts_client


ChatTranscriptsClientDep = Annotated[ChatTranscriptsClient, Depends(get_chat_transcripts_client)]
