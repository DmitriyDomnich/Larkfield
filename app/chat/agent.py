from collections.abc import AsyncGenerator, Sequence
from typing import Protocol

from botocore.config import Config
from strands import Agent
from strands.models.bedrock import BedrockModel
from strands.models.model import Model
from strands.types.content import SystemContentBlock
from strands.types.exceptions import MaxTokensReachedException

from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatRound,
)
from app.chat.prompts import CHAT_SYSTEM_PROMPT, get_chat_messages
from app.chat.quotes import ChatAnswerParser, ChatQuoteChecker
from app.chat.settings import ChatSettings
from app.core.metrics import TokenUsage
from app.review.agent import CLAIM_TOOLS, ReviewRun, get_spent_tokens
from app.review.claim_data import ClaimUnderReview
from app.review.claims_history import PrefetchedHistory
from app.review.policy import BedrockPolicyRetriever, PolicyRetriever
from app.review.proposal import ReviewProposal

MAX_ANSWER_TOKENS = 800
MAX_ANSWER_TURNS = 4
END_TURN_STOP_REASON = "end_turn"


class ChatPolicyToolFailedError(Exception):
    """A policy tool could not get its data from the knowledge base"""


class ChatAnswerRun(Protocol):
    """One answer while it is generated"""

    def stream_answer(self) -> AsyncGenerator[ChatAnswerBlock]:
        """Text in pieces and verified quotes, in order; raises when the model or a tool fails"""
        ...

    @property
    def was_cut(self) -> bool:
        """A turn or token limit ended the answer before the model did"""
        ...

    @property
    def answer_quote_status(self) -> ChatAnswerQuoteStatus: ...

    @property
    def token_usage(self) -> TokenUsage: ...


class ChatAgent(Protocol):
    def start_answer(
        self,
        claim: ClaimUnderReview,
        proposal: ReviewProposal,
        earlier_rounds: Sequence[ChatRound],
        question_text: str,
    ) -> ChatAnswerRun: ...


class StrandsChatAgent:
    def __init__(self, model: Model, retriever: PolicyRetriever) -> None:
        self._model = model
        self._retriever = retriever

    def start_answer(
        self,
        claim: ClaimUnderReview,
        proposal: ReviewProposal,
        earlier_rounds: Sequence[ChatRound],
        question_text: str,
    ) -> "StrandsChatAnswerRun":
        return StrandsChatAnswerRun(
            self._model, self._retriever, claim, proposal, earlier_rounds, question_text
        )


class StrandsChatAnswerRun:
    def __init__(
        self,
        model: Model,
        retriever: PolicyRetriever,
        claim: ClaimUnderReview,
        proposal: ReviewProposal,
        earlier_rounds: Sequence[ChatRound],
        question_text: str,
    ) -> None:
        self._policy_run = ReviewRun(claim, retriever, PrefetchedHistory([], []))
        *chat_history, self._question_message = get_chat_messages(
            claim, proposal, earlier_rounds, question_text
        )
        # cache tools + system prompt
        system_prompt: list[SystemContentBlock] = [
            {"text": CHAT_SYSTEM_PROMPT},
            {"cachePoint": {"type": "default"}},
        ]
        self._agent = Agent(
            model=model,
            messages=chat_history,
            tools=[
                policy_tool
                for policy_tool in self._policy_run.tools()
                if policy_tool.tool_name not in CLAIM_TOOLS
            ],
            system_prompt=system_prompt,
            callback_handler=None,
        )
        known_quotes = [(reason.clause_id, reason.quote) for reason in proposal.reasons] + [
            (block.clause_id, block.quote)
            for chat_round in earlier_rounds
            if chat_round.answer_status is ChatAnswerStatus.COMPLETE
            for block in chat_round.answer_blocks
            if isinstance(block, ChatAnswerQuoteBlock)
        ]
        checker = ChatQuoteChecker(known_quotes, self._policy_run.quotable_clauses)
        self._parser = ChatAnswerParser(checker.is_verified)
        self._was_cut = False

    async def stream_answer(self) -> AsyncGenerator[ChatAnswerBlock]:
        try:
            async for event in self._agent.stream_async(
                [self._question_message], limits={"turns": MAX_ANSWER_TURNS}
            ):
                if "data" in event:
                    for block in self._parser.parse_text(event["data"]):
                        yield block
                elif "messageStart" in event.get("event", {}) or "result" in event:
                    for block in self._parser.end_model_turn():
                        yield block
                if "result" in event:
                    self._was_cut = event["result"].stop_reason != END_TURN_STOP_REASON
        except MaxTokensReachedException:
            self._was_cut = True
        if self._policy_run.failure is not None:
            raise ChatPolicyToolFailedError from self._policy_run.failure

    @property
    def was_cut(self) -> bool:
        return self._was_cut

    @property
    def answer_quote_status(self) -> ChatAnswerQuoteStatus:
        return self._parser.answer_quote_status

    @property
    def token_usage(self) -> TokenUsage:
        return get_spent_tokens(self._agent)


def build_chat_agent(settings: ChatSettings) -> StrandsChatAgent:
    return StrandsChatAgent(
        BedrockModel(
            model_id=settings.review_model_id,
            region_name=settings.aws_region,
            boto_client_config=Config(read_timeout=60),
            max_tokens=MAX_ANSWER_TOKENS,
            temperature=0,
        ),
        BedrockPolicyRetriever(settings.policy_kb_id, settings.aws_region),
    )
