import pytest

from app.review import worker
from app.review.agent import StrandsReviewAgent
from app.review.agentcore.client import AgentCoreClient
from app.review.prompts import PROPOSAL_TOOL, SEARCH_POLICY_TOOL
from app.review.settings import ReviewWorkerSettings
from app.review.worker import build_review_agent
from tests.review.fakes import (
    CACHED_SYSTEM_BLOCKS,
    RUNTIME_ARN,
    FakeHistory,
    FakeRetriever,
    ScriptedModel,
    claim_for_case,
    kb_clause,
    proposal_input,
)


def test_a_runtime_arn_sends_the_review_to_agentcore() -> None:
    settings = ReviewWorkerSettings(review_agent_runtime_arn=RUNTIME_ARN)

    assert isinstance(build_review_agent(settings, FakeHistory()), AgentCoreClient)


def test_no_runtime_arn_keeps_the_agent_in_process() -> None:
    settings = ReviewWorkerSettings(review_agent_runtime_arn="")

    assert isinstance(build_review_agent(settings, FakeHistory()), StrandsReviewAgent)


async def test_the_workers_agent_caches_the_tools_and_system_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approve = proposal_input("approve", [("2.1", "lunch EUR 25, dinner EUR 45")])
    model = ScriptedModel((SEARCH_POLICY_TOOL, {"query": "lunch limit"}), (PROPOSAL_TOOL, approve))
    monkeypatch.setattr(worker, "BedrockModel", lambda **_: model)
    monkeypatch.setattr(
        worker, "BedrockPolicyRetriever", lambda *_: FakeRetriever([kb_clause("2.1")])
    )
    settings = ReviewWorkerSettings(review_agent_runtime_arn="")

    await build_review_agent(settings, FakeHistory()).review(claim_for_case("D01"))

    assert [call.system_blocks for call in model.calls] == [CACHED_SYSTEM_BLOCKS] * 2


def test_the_runtime_arn_is_empty_unless_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REVIEW_AGENT_RUNTIME_ARN", raising=False)

    assert ReviewWorkerSettings(_env_file=None).review_agent_runtime_arn == ""
