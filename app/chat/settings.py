from pydantic import Field

from app.core.config import Settings


class ChatSettings(Settings):
    chat_table_name: str = Field(min_length=1)
    review_model_id: str = Field(min_length=1)
    policy_kb_id: str = Field(min_length=1)

    chat_question_limit: int = Field(default=10, ge=1)
    dynamodb_endpoint_url: str = ""  # empty on AWS
