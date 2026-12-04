from typing import Any

import pytest

from app.chat.agent import (
    MAX_ANSWER_TURNS,
    ChatPolicyToolFailedError,
    StrandsChatAgent,
    StrandsChatAnswerRun,
    build_chat_agent,
)
from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatAnswerTextBlock,
    ChatRound,
    add_answer_block,
)
from app.chat.prompts import CHAT_SYSTEM_PROMPT
from app.chat.settings import ChatSettings
from app.core.metrics import TokenUsage
from app.review.policy import PolicyChunk
from app.review.prompts import GET_CLAUSE_TOOL, SEARCH_POLICY_TOOL
from app.review.proposal import ReviewProposal
from tests.chat.fakes import PiecewiseModel, make_chat_round, make_review_proposal
from tests.review.fakes import FakeRetriever, claim_for_case, kb_clause

Q = ChatAnswerQuoteStatus
SOFTWARE = "Software bought personally is not reimbursed"
SOFTWARE_QUOTE = ChatAnswerQuoteBlock(clause_id="4.2", quote=SOFTWARE)
QUOTED_ANSWER = f"Clause 4.2 rules it out.\n> 4.2 | {SOFTWARE}\nThe decision is yours."
GET_4_2 = (GET_CLAUSE_TOOL, {"clause_id": "4.2"})
FAQ_13 = PolicyChunk("FAQ-13", "employee-expenses-faq", "**FAQ-13 Software is fine to buy.**")


def start_answer(
    model: PiecewiseModel,
    retriever: FakeRetriever | None = None,
    proposal: ReviewProposal | None = None,
    earlier_rounds: tuple[ChatRound, ...] = (),
) -> StrandsChatAnswerRun:
    agent = StrandsChatAgent(model, retriever or FakeRetriever())
    no_quotes = make_review_proposal(reasons=(("1.1", "reasonable costs of their work"),))
    return agent.start_answer(
        claim_for_case("D14"), proposal or no_quotes, earlier_rounds, "Why was it rejected?"
    )


async def collect_answer(run: StrandsChatAnswerRun) -> list[ChatAnswerBlock]:
    blocks: list[ChatAnswerBlock] = []
    async for block in run.stream_answer():
        add_answer_block(blocks, block)
    return blocks


async def test_an_answer_streams_in_pieces_and_ends_complete() -> None:
    run = start_answer(PiecewiseModel("It is software, bought privately."))

    pieces = [block async for block in run.stream_answer()]

    assert len(pieces) > 3
    assert all(isinstance(piece, ChatAnswerTextBlock) for piece in pieces)
    assert "".join(p.text for p in pieces if isinstance(p, ChatAnswerTextBlock)) == (
        "It is software, bought privately."
    )
    assert run.was_cut is False
    assert run.answer_quote_status is Q.UNQUOTED


async def test_the_agent_quotes_a_clause_it_retrieved_for_this_question() -> None:
    model = PiecewiseModel(GET_4_2, QUOTED_ANSWER)
    run = start_answer(model)

    answer = await collect_answer(run)

    assert answer == [
        ChatAnswerTextBlock(text="Clause 4.2 rules it out."),
        SOFTWARE_QUOTE,
        ChatAnswerTextBlock(text="The decision is yours."),
    ]
    assert run.answer_quote_status is Q.QUOTED
    assert run.was_cut is False


async def test_a_quote_on_the_answers_last_line_is_checked_too() -> None:
    run = start_answer(PiecewiseModel(GET_4_2, f"It is software.\n> 4.2 | {SOFTWARE}"))

    assert await collect_answer(run) == [
        ChatAnswerTextBlock(text="It is software."),
        SOFTWARE_QUOTE,
    ]
    assert run.answer_quote_status is Q.QUOTED


async def test_a_clause_found_by_search_can_be_quoted() -> None:
    retriever = FakeRetriever([FAQ_13, kb_clause("4.2")])
    run = start_answer(
        PiecewiseModel((SEARCH_POLICY_TOOL, {"query": "software"}), QUOTED_ANSWER), retriever
    )

    assert SOFTWARE_QUOTE in await collect_answer(run)
    assert retriever.queries == ["software"]


async def test_a_clause_that_is_not_binding_cannot_be_quoted() -> None:
    faq = PolicyChunk("4.2", "employee-expenses-faq", f"**4.2 Software.** {SOFTWARE}")
    run = start_answer(
        PiecewiseModel((SEARCH_POLICY_TOOL, {"query": "software"}), QUOTED_ANSWER),
        FakeRetriever([faq]),
    )

    answer = await collect_answer(run)

    assert answer == [ChatAnswerTextBlock(text="Clause 4.2 rules it out.\nThe decision is yours.")]
    assert run.answer_quote_status is Q.UNVERIFIED


async def test_a_quote_from_memory_is_dropped() -> None:
    run = start_answer(PiecewiseModel(QUOTED_ANSWER))

    assert SOFTWARE_QUOTE not in await collect_answer(run)
    assert run.answer_quote_status is Q.UNVERIFIED


async def test_the_proposals_quotes_can_be_quoted_without_a_tool_call() -> None:
    run = start_answer(
        PiecewiseModel(QUOTED_ANSWER), proposal=make_review_proposal(reasons=(("4.2", SOFTWARE),))
    )

    assert SOFTWARE_QUOTE in await collect_answer(run)
    assert run.answer_quote_status is Q.QUOTED


@pytest.mark.parametrize(
    ("status", "quotable"),
    [(ChatAnswerStatus.COMPLETE, True), (ChatAnswerStatus.INTERRUPTED, False)],
)
async def test_quotes_of_earlier_complete_answers_can_be_quoted_again(
    status: ChatAnswerStatus, quotable: bool
) -> None:
    earlier = make_chat_round(1, "Why?", SOFTWARE_QUOTE, status=status)
    run = start_answer(PiecewiseModel(QUOTED_ANSWER), earlier_rounds=(earlier,))

    assert (SOFTWARE_QUOTE in await collect_answer(run)) is quotable


async def test_the_only_tools_are_the_two_policy_tools() -> None:
    model = PiecewiseModel("It is software.")

    await collect_answer(start_answer(model))

    assert model.calls[0].tool_names == [SEARCH_POLICY_TOOL, GET_CLAUSE_TOOL]


async def test_the_model_gets_the_prompt_the_history_and_the_question() -> None:
    model = PiecewiseModel("It is software.")
    earlier = make_chat_round(1, "Is it late?", ChatAnswerTextBlock(text="No."))

    await collect_answer(start_answer(model, earlier_rounds=(earlier,)))

    [call] = model.calls
    assert call.system_blocks == [
        {"text": CHAT_SYSTEM_PROMPT},
        {"cachePoint": {"type": "default"}},
    ]
    assert [message["role"] for message in call.messages] == ["user", "assistant", "user"]
    assert "pre-approved by Finance" in call.messages[0]["content"][0]["text"]
    assert call.messages[0]["content"][1] == {"text": "Is it late?"}
    assert call.messages[1]["content"] == [{"text": "No."}]
    assert call.messages[2]["content"] == [{"text": "Why was it rejected?"}]


async def test_the_turn_limit_cuts_the_answer() -> None:
    model = PiecewiseModel(*[GET_4_2] * MAX_ANSWER_TURNS, "Too late.")
    run = start_answer(model)

    assert await collect_answer(run) == []
    assert run.was_cut is True
    assert len(model.calls) == MAX_ANSWER_TURNS == 4


async def test_the_token_limit_cuts_the_answer_and_keeps_its_text() -> None:
    run = start_answer(PiecewiseModel("It is software, bought", last_stop_reason="max_tokens"))

    assert await collect_answer(run) == [ChatAnswerTextBlock(text="It is software, bought")]
    assert run.was_cut is True


async def test_a_failing_knowledge_base_fails_the_answer() -> None:
    error = RuntimeError("KB is down")
    run = start_answer(PiecewiseModel(GET_4_2, "Never reached."), FakeRetriever(error=error))

    with pytest.raises(ChatPolicyToolFailedError) as raised:
        await collect_answer(run)

    assert raised.value.__cause__ is error


async def test_a_failing_model_fails_the_answer_after_its_first_text() -> None:
    model = PiecewiseModel("It is software.")
    model.error = RuntimeError("stream broke")
    run = start_answer(model)
    blocks: list[ChatAnswerBlock] = []

    with pytest.raises(Exception, match="stream broke"):
        async for block in run.stream_answer():
            blocks.append(block)

    assert "".join(b.text for b in blocks if isinstance(b, ChatAnswerTextBlock)) == (
        "It is software."
    )


async def test_the_usage_adds_up_every_model_call() -> None:
    model = PiecewiseModel(GET_4_2, "It is software.")
    model.call_usage = {
        "inputTokens": 100,
        "outputTokens": 20,
        "totalTokens": 120,
        "cacheReadInputTokens": 70,
        "cacheWriteInputTokens": 3,
    }
    run = start_answer(model)

    await collect_answer(run)

    assert run.token_usage == TokenUsage(200, 40, 140, 6)


async def test_the_bedrock_request(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = ChatSettings()
    agent = build_chat_agent(settings)
    requests: list[dict[str, Any]] = []

    def converse_stream(**request: Any) -> dict[str, Any]:
        requests.append(request)
        return {
            "stream": [
                {"messageStart": {"role": "assistant"}},
                {"contentBlockDelta": {"delta": {"text": "It is software."}}},
                {"contentBlockStop": {}},
                {"messageStop": {"stopReason": "end_turn"}},
            ]
        }

    monkeypatch.setattr(agent._model.client, "converse_stream", converse_stream)  # type: ignore[attr-defined]

    run = agent.start_answer(claim_for_case("D14"), make_review_proposal(), (), "Why?")
    answer = [block async for block in run.stream_answer()]

    assert answer == [ChatAnswerTextBlock(text="It is software.")]
    [request] = requests
    assert request["modelId"] == settings.review_model_id == "eu.anthropic.test-review-model"
    assert request["inferenceConfig"] == {"maxTokens": 800, "temperature": 0}
    assert request["system"] == [
        {"text": CHAT_SYSTEM_PROMPT},
        {"cachePoint": {"type": "default"}},
    ]
    assert [tool["toolSpec"]["name"] for tool in request["toolConfig"]["tools"]] == [
        SEARCH_POLICY_TOOL,
        GET_CLAUSE_TOOL,
    ]
