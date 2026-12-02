import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

import anyio
from fastapi import Depends, Request
from pydantic import BaseModel

from app.chat.agent import ChatAgent, ChatAnswerRun, build_chat_agent
from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteBlock,
    ChatAnswerStatus,
    ChatRound,
    add_answer_block,
)
from app.chat.service import ChatQuestionContext
from app.chat.settings import ChatSettings
from app.chat.transcripts import ChatTranscriptsClient
from app.core.metrics import ClaimMetrics, MetricStage

logger = logging.getLogger(__name__)

ANSWER_SAVE_INTERVAL_SECONDS = 2.0
ANSWER_TIME_LIMIT_SECONDS = 90.0

ChatEventName = Literal["question", "text", "quote", "done"]


@dataclass(frozen=True)
class ChatEvent:
    name: ChatEventName
    payload: BaseModel


@dataclass(frozen=True)
class StoredChatQuestion:
    context: ChatQuestionContext
    chat_round: ChatRound
    earlier_rounds: Sequence[ChatRound]


class ChatAnswerStreamer:
    def __init__(
        self,
        transcripts_client: ChatTranscriptsClient,
        agent: ChatAgent,
        metrics: ClaimMetrics,
        *,
        save_interval: float = ANSWER_SAVE_INTERVAL_SECONDS,
        time_limit: float = ANSWER_TIME_LIMIT_SECONDS,
    ) -> None:
        self._transcripts_client = transcripts_client
        self._agent = agent
        self._metrics = metrics
        self._save_interval = save_interval
        self._time_limit = time_limit

    async def store_question(
        self, context: ChatQuestionContext, asked_by: str, question_text: str
    ) -> StoredChatQuestion:
        claim_id = context.claim.claim_id
        conversation = await self._transcripts_client.load_conversation(claim_id)
        round_number = await self._transcripts_client.take_question_slot(claim_id)
        chat_round = await self._transcripts_client.store_question(
            claim_id, round_number, asked_by, question_text
        )
        return StoredChatQuestion(context, chat_round, conversation.rounds)

    async def stream_answer(self, question: StoredChatQuestion) -> AsyncIterator[ChatEvent]:
        yield ChatEvent("question", question.chat_round)
        context = question.context
        chat_round = question.chat_round.model_copy(deep=True)
        run: ChatAnswerRun | None = None
        answer_status = ChatAnswerStatus.INTERRUPTED
        loop = asyncio.get_running_loop()
        started_at = saved_at = loop.time()
        try:
            run = self._agent.start_answer(
                context.claim, context.proposal, question.earlier_rounds, chat_round.question_text
            )
            is_cut = False
            async with aclosing(run.stream_answer()) as answer_blocks:
                async for block in answer_blocks:
                    add_answer_block(chat_round.answer_blocks, block)
                    yield _build_block_event(block)
                    if loop.time() - started_at >= self._time_limit:
                        is_cut = True
                        break
                    if loop.time() - saved_at >= self._save_interval:
                        await self._save_partial_answer(context, chat_round)
                        saved_at = loop.time()
            is_cut = is_cut or run.was_cut
            answer_status = ChatAnswerStatus.INTERRUPTED if is_cut else ChatAnswerStatus.COMPLETE
        except Exception:
            logger.exception(
                "answer %d on claim %s failed", chat_round.number, context.claim.claim_id
            )
            answer_status = ChatAnswerStatus.FAILED
        finally:
            if not chat_round.answer_blocks:
                answer_status = ChatAnswerStatus.FAILED
            chat_round.answer_status = answer_status
            chat_round.answer_updated_at = datetime.now(UTC)
            if run is not None and answer_status is not ChatAnswerStatus.FAILED:
                chat_round.answer_quote_status = run.answer_quote_status
            # a cut stream cancels this generator; the answer is stored anyway
            with anyio.CancelScope(shield=True):
                await self._store_final_answer(context, chat_round, run)
        yield ChatEvent("done", chat_round)

    async def _save_partial_answer(
        self, context: ChatQuestionContext, chat_round: ChatRound
    ) -> None:
        claim_id = context.claim.claim_id
        try:
            await self._transcripts_client.store_answer(
                claim_id, chat_round.number, chat_round.answer_blocks
            )
        except Exception:
            logger.exception("saving answer %d on claim %s failed", chat_round.number, claim_id)

    async def _store_final_answer(
        self, context: ChatQuestionContext, chat_round: ChatRound, run: ChatAnswerRun | None
    ) -> None:
        claim_id = context.claim.claim_id
        try:
            await self._transcripts_client.store_answer(
                claim_id,
                chat_round.number,
                chat_round.answer_blocks,
                chat_round.answer_status,
                chat_round.answer_quote_status,
            )
        except Exception:
            logger.exception("storing answer %d on claim %s failed", chat_round.number, claim_id)
        if run is not None:
            await self._metrics.bedrock_tokens(MetricStage.CHAT, claim_id, run.token_usage)


def _build_block_event(block: ChatAnswerBlock) -> ChatEvent:
    return ChatEvent("quote" if isinstance(block, ChatAnswerQuoteBlock) else "text", block)


def build_chat_answer_streamer(
    settings: ChatSettings, transcripts_client: ChatTranscriptsClient
) -> ChatAnswerStreamer:
    return ChatAnswerStreamer(
        transcripts_client, build_chat_agent(settings), ClaimMetrics(settings.app_env)
    )


def get_chat_answer_streamer(request: Request) -> ChatAnswerStreamer:
    answer_streamer: ChatAnswerStreamer = request.app.state.chat_answer_streamer
    return answer_streamer


ChatAnswerStreamerDep = Annotated[ChatAnswerStreamer, Depends(get_chat_answer_streamer)]
