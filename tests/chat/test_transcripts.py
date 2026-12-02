"""The DynamoDB requests, without a table; `test_transcripts_dynamodb.py` runs them"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from app.chat.conversation import ChatConversation
from app.chat.local_table import build_local_client
from app.chat.settings import ChatSettings
from app.chat.transcripts import ChatQuestionLimitReachedError, DynamoDbChatTranscriptsClient

CLAIM_ID = uuid.uuid4()
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def stubbed() -> Iterator[tuple[DynamoDbChatTranscriptsClient, Stubber]]:
    client = boto3.client(
        "dynamodb",
        region_name="eu-north-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",  # noqa: S106
    )
    with Stubber(client) as stubber:
        yield DynamoDbChatTranscriptsClient(ChatSettings(), client, lambda: NOW), stubber
        stubber.assert_no_pending_responses()


async def test_a_question_slot_is_taken_by_one_conditional_update(
    stubbed: tuple[DynamoDbChatTranscriptsClient, Stubber],
) -> None:
    transcripts_client, stubber = stubbed
    stubber.add_response(
        "update_item",
        {"Attributes": {"questions": {"N": "4"}}},
        {
            "TableName": "larkfield-test-chat",
            "Key": {"claim_id": {"S": str(CLAIM_ID)}, "sk": {"S": "COUNTER"}},
            "UpdateExpression": "ADD questions :one",
            "ConditionExpression": "attribute_not_exists(questions) OR questions < :limit",
            "ExpressionAttributeValues": {":one": {"N": "1"}, ":limit": {"N": "10"}},
            "ReturnValues": "UPDATED_NEW",
        },
    )

    assert await transcripts_client.take_question_slot(CLAIM_ID) == 4


async def test_a_refused_condition_is_the_question_limit(
    stubbed: tuple[DynamoDbChatTranscriptsClient, Stubber],
) -> None:
    transcripts_client, stubber = stubbed
    stubber.add_client_error("update_item", "ConditionalCheckFailedException")

    with pytest.raises(ChatQuestionLimitReachedError):
        await transcripts_client.take_question_slot(CLAIM_ID)


async def test_another_dynamodb_error_is_not_the_question_limit(
    stubbed: tuple[DynamoDbChatTranscriptsClient, Stubber],
) -> None:
    transcripts_client, stubber = stubbed
    stubber.add_client_error("update_item", "ResourceNotFoundException")

    with pytest.raises(ClientError, match="ResourceNotFoundException"):
        await transcripts_client.take_question_slot(CLAIM_ID)


async def test_a_conversation_is_one_consistent_query(
    stubbed: tuple[DynamoDbChatTranscriptsClient, Stubber],
) -> None:
    transcripts_client, stubber = stubbed
    stubber.add_response(
        "query",
        {"Items": []},
        {
            "TableName": "larkfield-test-chat",
            "KeyConditionExpression": "claim_id = :claim_id",
            "FilterExpression": "attribute_not_exists(expires_at) OR expires_at > :now",
            "ExpressionAttributeValues": {
                ":claim_id": {"S": str(CLAIM_ID)},
                ":now": {"N": str(int(NOW.timestamp()))},
            },
            "ConsistentRead": True,
        },
    )

    conversation = await transcripts_client.load_conversation(CLAIM_ID)

    assert conversation == ChatConversation(questions_used=0, rounds=[])


def test_the_table_is_never_created_outside_dynamodb_local() -> None:
    settings = ChatSettings().model_copy(update={"dynamodb_endpoint_url": ""})

    with pytest.raises(SystemExit, match="DYNAMODB_ENDPOINT_URL"):
        build_local_client(settings)
