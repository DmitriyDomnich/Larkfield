"""Streaming and storing an answer, without HTTP, DynamoDB or Bedrock"""

import asyncio
import logging

import pytest

from app.chat.answers import ChatAnswerStreamer, ChatEvent
from app.chat.conversation import (
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatAnswerTextBlock,
)
from app.chat.service import ChatQuestionContext
from app.chat.transcripts import ChatQuestionLimitReachedError
from tests.chat.fakes import (
    FakeAnswerRun,
    FakeChatAgent,
    FakeChatTranscriptsClient,
    make_chat_round,
    make_review_proposal,
)
from tests.core.fakes import RecordingMetrics
from tests.review.fakes import claim_for_case

S = ChatAnswerStatus
IT_IS = ChatAnswerTextBlock(text="It is ")
SOFTWARE = ChatAnswerTextBlock(text="software.")
QUOTE = ChatAnswerQuoteBlock(clause_id="4.2", quote="Software bought personally is not")
FULL_TEXT = ChatAnswerTextBlock(text="It is software.")
CONTEXT = ChatQuestionContext(claim_for_case("D14"), make_review_proposal())
CLAIM_ID = CONTEXT.claim.claim_id


class AnswerBench:
    def __init__(
        self, *runs: FakeAnswerRun, save_interval: float = 0.0, time_limit: float = 90.0
    ) -> None:
        self.transcripts_client = FakeChatTranscriptsClient()
        self.agent = FakeChatAgent(*runs)
        self.metrics = RecordingMetrics()
        self.streamer = ChatAnswerStreamer(
            self.transcripts_client,
            self.agent,
            self.metrics,
            save_interval=save_interval,
            time_limit=time_limit,
        )

    async def ask_and_read(self) -> list[ChatEvent]:
        question = await self.streamer.store_question(CONTEXT, "reviewer-1", "Why?")
        return [event async for event in self.streamer.stream_answer(question)]

    def last_saved_answer(self) -> tuple[list[ChatAnswerTextBlock | ChatAnswerQuoteBlock], S]:
        return self.transcripts_client.saved_answers[-1]


async def test_the_events_of_an_answer_in_order() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, SOFTWARE, QUOTE))

    events = await bench.ask_and_read()

    assert [event.name for event in events] == ["question", "text", "text", "quote", "done"]
    assert [event.payload for event in events[1:4]] == [IT_IS, SOFTWARE, QUOTE]
    question, done = events[0].payload.model_dump(), events[4].payload.model_dump()
    assert (question["question_text"], question["asked_by"]) == ("Why?", "reviewer-1")
    assert (question["answer_status"], question["answer_blocks"]) == (S.STREAMING, [])
    assert done["answer_status"] == S.COMPLETE
    assert done["answer_quote_status"] == ChatAnswerQuoteStatus.QUOTED
    assert done["answer_blocks"] == [FULL_TEXT.model_dump(), QUOTE.model_dump()]


async def test_the_question_is_stored_before_the_model_starts() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS))

    await bench.streamer.store_question(CONTEXT, "reviewer-1", "Why?")

    assert bench.agent.asked == []
    assert bench.transcripts_client.calls == [
        "load_conversation",
        "take_question_slot",
        "store_question",
    ]


async def test_the_agent_gets_the_claim_the_proposal_and_the_earlier_rounds() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS))
    earlier = make_chat_round(1, "Is it late?", ChatAnswerTextBlock(text="No."))
    bench.transcripts_client.rounds.append(earlier)
    bench.transcripts_client.questions_used = 1

    await bench.ask_and_read()

    assert bench.agent.asked == [(CONTEXT.claim, CONTEXT.proposal, [earlier], "Why?")]


async def test_a_refused_question_stores_and_asks_nothing() -> None:
    bench = AnswerBench()
    bench.transcripts_client.questions_used = 10

    with pytest.raises(ChatQuestionLimitReachedError):
        await bench.streamer.store_question(CONTEXT, "reviewer-1", "Why?")

    assert bench.transcripts_client.rounds == []
    assert bench.agent.asked == []


async def test_the_growing_answer_is_saved_and_then_the_final_one() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, SOFTWARE, QUOTE))

    await bench.ask_and_read()

    assert bench.transcripts_client.saved_answers == [
        ([IT_IS], S.STREAMING),
        ([FULL_TEXT], S.STREAMING),
        ([FULL_TEXT, QUOTE], S.STREAMING),
        ([FULL_TEXT, QUOTE], S.COMPLETE),
    ]


async def test_the_answer_is_not_saved_again_within_the_save_interval() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, SOFTWARE), save_interval=60)

    await bench.ask_and_read()

    assert bench.transcripts_client.saved_answers == [([FULL_TEXT], S.COMPLETE)]


@pytest.mark.parametrize(
    ("steps", "status"), [((IT_IS,), S.INTERRUPTED), ((), S.FAILED)], ids=["text", "no-text"]
)
async def test_an_answer_cut_by_a_turn_or_token_limit_is_interrupted_if_it_has_text(
    steps: tuple[ChatAnswerTextBlock, ...], status: ChatAnswerStatus
) -> None:
    bench = AnswerBench(FakeAnswerRun(*steps, was_cut=True))

    await bench.ask_and_read()

    assert bench.last_saved_answer() == (list(steps), status)


async def test_the_time_limit_stops_reading_the_answer() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, SOFTWARE), time_limit=0)

    events = await bench.ask_and_read()

    assert [event.name for event in events] == ["question", "text", "done"]
    assert bench.last_saved_answer() == ([IT_IS], S.INTERRUPTED)


async def test_a_failing_model_ends_the_answer_failed_and_keeps_its_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, error=RuntimeError("stream broke")))

    with caplog.at_level(logging.ERROR):
        events = await bench.ask_and_read()

    done = events[-1].payload.model_dump()
    assert (done["answer_status"], done["answer_quote_status"]) == (S.FAILED, None)
    assert bench.last_saved_answer() == ([IT_IS], S.FAILED)
    assert "stream broke" in caplog.text
    assert "stream broke" not in str([event.payload for event in events])


async def test_an_empty_answer_is_failed() -> None:
    bench = AnswerBench(FakeAnswerRun())

    await bench.ask_and_read()

    assert bench.transcripts_client.saved_answers == [([], S.FAILED)]


async def test_a_failed_partial_save_does_not_end_the_answer() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, SOFTWARE))
    bench.transcripts_client.partial_error = RuntimeError("throttled")

    await bench.ask_and_read()

    assert bench.transcripts_client.saved_answers == [([FULL_TEXT], S.COMPLETE)]


async def test_the_stream_ends_also_when_the_final_answer_cannot_be_stored() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS))
    bench.transcripts_client.final_error = RuntimeError("DynamoDB is down")

    events = await bench.ask_and_read()

    assert events[-1].name == "done"


async def test_a_stream_closed_after_some_text_stores_it_as_interrupted() -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, asyncio.Event(), SOFTWARE), save_interval=60)
    question = await bench.streamer.store_question(CONTEXT, "reviewer-1", "Why?")
    events = bench.streamer.stream_answer(question)
    assert (await anext(events)).name == "question"
    assert (await anext(events)).payload == IT_IS

    await events.aclose()  # type: ignore[attr-defined]

    assert bench.transcripts_client.saved_answers == [([IT_IS], S.INTERRUPTED)]


@pytest.mark.parametrize(
    ("steps", "status"), [((IT_IS,), S.INTERRUPTED), ((), S.FAILED)], ids=["text", "no-text"]
)
async def test_a_stream_cancelled_while_the_model_writes_stores_what_it_has(
    steps: tuple[ChatAnswerTextBlock, ...], status: ChatAnswerStatus
) -> None:
    model_writing = asyncio.Event()
    bench = AnswerBench(FakeAnswerRun(*steps, model_writing), save_interval=60)
    question = await bench.streamer.store_question(CONTEXT, "reviewer-1", "Why?")

    async def read_answer() -> None:
        async for _ in bench.streamer.stream_answer(question):
            pass

    reader = asyncio.create_task(read_answer())
    await asyncio.sleep(0.01)
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader

    assert bench.transcripts_client.saved_answers == [(list(steps), status)]
    assert bench.metrics.values("BedrockInputTokens") == [("chat", str(CLAIM_ID), 100)]


@pytest.mark.parametrize("error", [None, RuntimeError("stream broke")], ids=["ok", "failed"])
async def test_the_tokens_of_every_answer_are_reported(error: Exception | None) -> None:
    bench = AnswerBench(FakeAnswerRun(IT_IS, error=error))

    await bench.ask_and_read()

    claim_id = str(CLAIM_ID)
    assert bench.metrics.values("BedrockInputTokens") == [("chat", claim_id, 100)]
    assert bench.metrics.values("BedrockOutputTokens") == [("chat", claim_id, 20)]
    assert bench.metrics.values("BedrockCacheReadTokens") == [("chat", claim_id, 70)]
    assert bench.metrics.values("BedrockCacheWriteTokens") == [("chat", claim_id, 3)]
