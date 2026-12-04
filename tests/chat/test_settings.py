import pytest
from pydantic import ValidationError

from app.chat.settings import ChatSettings


@pytest.mark.parametrize("name", ["CHAT_TABLE_NAME", "REVIEW_MODEL_ID", "POLICY_KB_ID"])
def test_the_chat_refuses_an_empty_table_model_or_kb(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "")

    with pytest.raises(ValidationError, match=name.lower()):
        ChatSettings(_env_file=None)


def test_the_question_limit_is_10_and_dynamodb_is_the_one_on_aws_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CHAT_QUESTION_LIMIT", raising=False)
    monkeypatch.delenv("DYNAMODB_ENDPOINT_URL")

    settings = ChatSettings(_env_file=None)

    assert settings.chat_question_limit == 10
    assert settings.dynamodb_endpoint_url == ""


def test_the_question_limit_is_at_least_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_QUESTION_LIMIT", "0")

    with pytest.raises(ValidationError, match="chat_question_limit"):
        ChatSettings(_env_file=None)
