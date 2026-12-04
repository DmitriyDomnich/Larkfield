from typing import TYPE_CHECKING

import boto3

from app.chat.settings import ChatSettings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb import DynamoDBClient


def build_local_client(settings: ChatSettings) -> "DynamoDBClient":
    if not settings.dynamodb_endpoint_url:
        raise SystemExit("set DYNAMODB_ENDPOINT_URL: the table is created in DynamoDB Local only")
    return boto3.client(
        "dynamodb",
        region_name=settings.aws_region,
        endpoint_url=settings.dynamodb_endpoint_url,
        aws_access_key_id="local",
        aws_secret_access_key="local",  # noqa: S106
    )


def create_chat_table(client: "DynamoDBClient", table_name: str) -> bool:
    try:
        client.create_table(
            TableName=table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "claim_id", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "claim_id", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
        )
    except client.exceptions.ResourceInUseException:
        return False
    return True


if __name__ == "__main__":
    settings = ChatSettings()
    created = create_chat_table(build_local_client(settings), settings.chat_table_name)
    print(f"{settings.chat_table_name}: {'created' if created else 'already exists'}")
