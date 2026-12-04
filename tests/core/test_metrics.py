import json
import uuid

import pytest

from app.core.metrics import ClaimMetrics, MetricStage, TokenUsage
from tests.core.fakes import RecordingMetrics

CLAIM_ID = uuid.UUID("6f1c2a52-0d43-4e5b-9a7e-1c8b2f3d4e5f")


async def test_a_failed_claim_is_one_emf_line_with_the_stage_dimension() -> None:
    metrics = RecordingMetrics()

    await metrics.claim_failed(MetricStage.EXTRACTION, CLAIM_ID)

    [line] = metrics.lines()
    [directive] = line["_aws"]["CloudWatchMetrics"]
    assert directive == {
        "Namespace": "Larkfield/test",
        "Dimensions": [["Stage"]],
        "Metrics": [{"Name": "ClaimsFailed", "Unit": "Count"}],
    }
    assert isinstance(line["_aws"]["Timestamp"], int)
    assert line["Stage"] == "extraction"
    assert line["ClaimsFailed"] == 1
    # a property, searchable in Logs Insights, not a dimension
    assert line["claim_id"] == str(CLAIM_ID)


async def test_bedrock_tokens_are_four_metrics_in_one_line() -> None:
    metrics = RecordingMetrics()

    await metrics.bedrock_tokens(MetricStage.REVIEW, CLAIM_ID, TokenUsage(4000, 600, 6600, 2200))

    [line] = metrics.lines()
    [directive] = line["_aws"]["CloudWatchMetrics"]
    assert directive["Metrics"] == [
        {"Name": "BedrockInputTokens", "Unit": "Count"},
        {"Name": "BedrockOutputTokens", "Unit": "Count"},
        {"Name": "BedrockCacheReadTokens", "Unit": "Count"},
        {"Name": "BedrockCacheWriteTokens", "Unit": "Count"},
    ]
    assert line["Stage"] == "review"
    assert (
        line["BedrockInputTokens"],
        line["BedrockOutputTokens"],
        line["BedrockCacheReadTokens"],
        line["BedrockCacheWriteTokens"],
    ) == (4000, 600, 6600, 2200)


async def test_a_stage_without_caching_writes_zero_cache_tokens() -> None:
    metrics = RecordingMetrics()

    await metrics.bedrock_tokens(MetricStage.EXTRACTION, CLAIM_ID, TokenUsage(4000, 600))

    [line] = metrics.lines()
    assert (line["BedrockCacheReadTokens"], line["BedrockCacheWriteTokens"]) == (0, 0)


async def test_unknown_cache_tokens_are_left_out_instead_of_written_as_zero() -> None:
    metrics = RecordingMetrics()

    await metrics.bedrock_tokens(MetricStage.REVIEW, CLAIM_ID, TokenUsage(4000, 600, None, None))

    [line] = metrics.lines()
    [directive] = line["_aws"]["CloudWatchMetrics"]
    assert [metric["Name"] for metric in directive["Metrics"]] == [
        "BedrockInputTokens",
        "BedrockOutputTokens",
    ]
    assert "BedrockCacheReadTokens" not in line
    assert "BedrockCacheWriteTokens" not in line


@pytest.mark.parametrize("app_env", ["dev", "prod"])
def test_the_namespace_is_per_environment(app_env: str) -> None:
    assert ClaimMetrics(app_env).namespace == f"Larkfield/{app_env}"


async def test_lines_go_to_stdout_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    await ClaimMetrics("dev").claim_failed(MetricStage.REVIEW, CLAIM_ID)

    [line] = capsys.readouterr().out.splitlines()
    assert json.loads(line)["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Larkfield/dev"


def test_token_usage_adds_up() -> None:
    assert TokenUsage(10, 5, 100, 20) + TokenUsage(3, 2, 50, 8) == TokenUsage(13, 7, 150, 28)


def test_adding_an_unknown_count_leaves_it_unknown() -> None:
    known, unknown = TokenUsage(10, 5, 100, 20), TokenUsage(3, 2, None, None)

    assert known + unknown == TokenUsage(13, 7, None, None)
    assert unknown + known == TokenUsage(13, 7, None, None)
