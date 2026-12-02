"""The chat against a real PostgreSQL and DynamoDB Local; only the model is scripted"""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_token_verifier
from app.chat.agent import StrandsChatAgent
from app.chat.answers import ChatAnswerStreamer, get_chat_answer_streamer
from app.chat.local_table import build_local_client, create_chat_table
from app.chat.settings import ChatSettings
from app.chat.transcripts import DynamoDbChatTranscriptsClient, get_chat_transcripts_client
from app.claims.models import Claim
from app.claims.service import transition
from app.claims.status import ClaimStatus as S
from app.core.config import Settings
from app.core.db import get_session
from app.main import create_app
from app.notifications.queue import get_notification_service
from app.review.models import Decision, Proposal, ReviewerDecision
from app.review.prompts import CLAIM_DATA_TAG
from tests.chat.fakes import PiecewiseModel
from tests.claims.fakes import auth
from tests.core.fakes import RecordingMetrics
from tests.notifications.fakes import FakeNotificationService
from tests.review.db import extracted_claim
from tests.review.fakes import FakeRetriever
from tests.tokens import make_verifier

pytestmark = pytest.mark.integration

REVIEWER = "reviewer-1"
SOFTWARE = "Software bought personally is not reimbursed"
ANSWER = f"Clause 4.2 rules it out.\n> 4.2 | {SOFTWARE}"
QUESTION = {"question_text": "Why?"}


@pytest.fixture
def chat_settings() -> ChatSettings:
    return ChatSettings().model_copy(update={"chat_table_name": f"chat-{uuid.uuid4()}"})


@pytest.fixture
def transcripts_client(chat_settings: ChatSettings) -> Iterator[DynamoDbChatTranscriptsClient]:
    client = build_local_client(chat_settings)
    create_chat_table(client, chat_settings.chat_table_name)
    yield DynamoDbChatTranscriptsClient(chat_settings, client)
    client.delete_table(TableName=chat_settings.chat_table_name)


@pytest.fixture
def model() -> PiecewiseModel:
    return PiecewiseModel(ANSWER, "No, it is not late.")


@pytest.fixture
async def api(
    db_session: AsyncSession,
    settings: Settings,
    transcripts_client: DynamoDbChatTranscriptsClient,
    model: PiecewiseModel,
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    answer_streamer = ChatAnswerStreamer(
        transcripts_client, StrandsChatAgent(model, FakeRetriever()), RecordingMetrics()
    )
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_token_verifier] = lambda: make_verifier(settings)
    app.dependency_overrides[get_chat_transcripts_client] = lambda: transcripts_client
    app.dependency_overrides[get_chat_answer_streamer] = lambda: answer_streamer
    app.dependency_overrides[get_notification_service] = lambda: FakeNotificationService()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.fixture
def as_(settings: Settings) -> Any:
    def make_headers(sub: str = REVIEWER, role: str = "reviewer") -> dict[str, str]:
        return auth(settings, sub=sub, role=role)

    return make_headers


async def create_claim(
    session: AsyncSession,
    *,
    employee_sub: str = "employee-1",
    reviewer_sub: str | None = REVIEWER,
    status: S = S.IN_REVIEW,
    with_proposal: bool = True,
) -> uuid.UUID:
    claim_id = await extracted_claim(session, "D14", employee_sub=employee_sub)
    if with_proposal:
        session.add(
            Proposal(
                claim_id=claim_id,
                decision=Decision.REJECT,
                reasons=[{"clause_id": "4.2", "quote": SOFTWARE, "explanation": "Software."}],
                ai_model="eu.anthropic.test-review-model",
            )
        )
    claim = await session.get_one(Claim, claim_id)
    claim.reviewer_sub = reviewer_sub
    await session.flush()
    if status is S.IN_REVIEW:
        await transition(session, claim_id, S.IN_REVIEW)
    await session.commit()
    return claim_id


async def read_claim_tables(session: AsyncSession, claim_id: uuid.UUID) -> list[Any]:
    """Every row a decision or a new proposal would touch, as stored"""
    queries = [
        "SELECT claims::text FROM claims WHERE id = :id",
        "SELECT proposals::text FROM proposals WHERE claim_id = :id",
        "SELECT count(*) FROM reviewer_decisions",
        "SELECT count(*) FROM claim_answers",
        "SELECT extractions::text FROM extractions",
    ]
    return [(await session.execute(text(query), {"id": claim_id})).all() for query in queries]


async def post_question(api: AsyncClient, claim_id: uuid.UUID, headers: dict[str, str]) -> Any:
    return await api.post(f"/claims/{claim_id}/chat/questions", json=QUESTION, headers=headers)


async def test_a_question_is_answered_from_the_stored_claim_and_proposal_and_changes_nothing(
    api: AsyncClient, db_session: AsyncSession, as_: Any, model: PiecewiseModel
) -> None:
    claim_id = await create_claim(db_session)
    before = await read_claim_tables(db_session, claim_id)

    response = await post_question(api, claim_id, as_())

    assert response.status_code == 200
    assert "event: quote" in response.text
    assert response.text.rstrip().split("\n\n")[-1].startswith("event: done")
    context = model.calls[0].messages[0]["content"][0]["text"]
    assert f"<{CLAIM_DATA_TAG}>" in context
    assert "pre-approved by Finance" in context
    assert SOFTWARE in context
    assert await read_claim_tables(db_session, claim_id) == before


async def test_reopening_the_claim_shows_the_conversation_in_order(
    api: AsyncClient, db_session: AsyncSession, as_: Any, model: PiecewiseModel
) -> None:
    claim_id = await create_claim(db_session)
    await post_question(api, claim_id, as_())
    await api.post(
        f"/claims/{claim_id}/chat/questions",
        json={"question_text": "Is it late?"},
        headers=as_(),
    )

    body = (await api.get(f"/claims/{claim_id}/chat", headers=as_())).json()

    assert (body["questions_used"], body["question_limit"]) == (2, 10)
    first, second = body["rounds"]
    assert (first["question_text"], first["asked_by"]) == ("Why?", REVIEWER)
    assert first["answer_blocks"] == [
        {"type": "text", "text": "Clause 4.2 rules it out."},
        {"type": "quote", "clause_id": "4.2", "quote": SOFTWARE},
    ]
    assert (first["answer_status"], first["answer_quote_status"]) == ("complete", "quoted")
    assert second["question_text"] == "Is it late?"
    assert second["answer_blocks"] == [{"type": "text", "text": "No, it is not late."}]
    assert second["answer_quote_status"] == "unquoted"
    assert [message["role"] for message in model.calls[1].messages] == [
        "user",
        "assistant",
        "user",
    ]


async def test_saved_corrections_reach_the_agent(
    api: AsyncClient, db_session: AsyncSession, as_: Any, model: PiecewiseModel
) -> None:
    claim_id = await create_claim(db_session)
    [first_proposal] = await db_session.scalars(
        select(Proposal).where(Proposal.claim_id == claim_id)
    )
    db_session.add(
        ReviewerDecision(
            proposal_id=first_proposal.id,
            reviewer_sub=REVIEWER,
            decision=Decision.NEEDS_INFO,
            comment="Which client?",
            corrected_fields={"vendor_name": "Pixelform GmbH (corrected)"},
        )
    )
    db_session.add(
        Proposal(
            claim_id=claim_id,
            decision=Decision.REJECT,
            reasons=[{"clause_id": "4.2", "quote": SOFTWARE, "explanation": "Second round."}],
            ai_model="eu.anthropic.test-review-model",
        )
    )
    await db_session.commit()

    await post_question(api, claim_id, as_())

    context = model.calls[0].messages[0]["content"][0]["text"]
    assert "Pixelform GmbH (corrected)" in context
    assert "Second round." in context


async def test_an_unassigned_claim_is_open_to_every_reviewer_in_one_conversation(
    api: AsyncClient, db_session: AsyncSession, as_: Any
) -> None:
    claim_id = await create_claim(db_session, reviewer_sub=None)
    await post_question(api, claim_id, as_())
    await post_question(api, claim_id, as_("reviewer-2"))

    body = (await api.get(f"/claims/{claim_id}/chat", headers=as_("reviewer-3"))).json()

    assert [r["asked_by"] for r in body["rounds"]] == [REVIEWER, "reviewer-2"]
    assert body["questions_used"] == 2


@pytest.mark.parametrize("method", ["POST", "GET"])
async def test_another_reviewers_claim_is_indistinguishable_from_a_missing_one(
    api: AsyncClient, db_session: AsyncSession, as_: Any, method: str
) -> None:
    claim_id = await create_claim(db_session, reviewer_sub="reviewer-2")
    body = QUESTION if method == "POST" else None
    suffix = "/questions" if method == "POST" else ""

    theirs = await api.request(method, f"/claims/{claim_id}/chat{suffix}", json=body, headers=as_())
    missing = await api.request(
        method, f"/claims/{uuid.uuid4()}/chat{suffix}", json=body, headers=as_()
    )

    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json() == {"detail": "Claim not found"}


@pytest.mark.parametrize("assigned_to", ["reviewer-2", None])
@pytest.mark.parametrize("method", ["POST", "GET"])
async def test_the_claims_own_submitter_gets_403(
    api: AsyncClient,
    db_session: AsyncSession,
    as_: Any,
    model: PiecewiseModel,
    method: str,
    assigned_to: str | None,
) -> None:
    claim_id = await create_claim(db_session, employee_sub=REVIEWER, reviewer_sub=assigned_to)
    body = QUESTION if method == "POST" else None
    suffix = "/questions" if method == "POST" else ""

    response = await api.request(
        method, f"/claims/{claim_id}/chat{suffix}", json=body, headers=as_()
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "A reviewer cannot use the chat of their own claim"}
    assert model.calls == []


@pytest.mark.parametrize(
    "claim",
    [
        pytest.param({"status": S.EXTRACTED}, id="not-in-review"),
        pytest.param({"with_proposal": False}, id="no-proposal"),
    ],
)
async def test_a_question_needs_a_claim_in_review_with_a_proposal(
    api: AsyncClient,
    db_session: AsyncSession,
    as_: Any,
    model: PiecewiseModel,
    claim: dict[str, Any],
) -> None:
    claim_id = await create_claim(db_session, **claim)

    asked = await post_question(api, claim_id, as_())
    conversation = await api.get(f"/claims/{claim_id}/chat", headers=as_())

    assert asked.status_code == 409
    assert asked.json() == {"detail": "Questions can be asked while the claim is in review."}
    assert conversation.json()["questions_used"] == 0
    assert model.calls == []


async def test_a_decided_claims_conversation_stays_readable_and_closed(
    api: AsyncClient, db_session: AsyncSession, as_: Any
) -> None:
    claim_id = await create_claim(db_session)
    await post_question(api, claim_id, as_())
    decided = await api.post(
        f"/claims/{claim_id}/decision",
        json={"decision": "reject", "comment": "Software."},
        headers=as_(),
    )
    assert decided.status_code == 201

    asked = await post_question(api, claim_id, as_())
    conversation = await api.get(f"/claims/{claim_id}/chat", headers=as_())

    assert asked.status_code == 409
    assert conversation.status_code == 200
    assert [r["question_text"] for r in conversation.json()["rounds"]] == ["Why?"]


async def test_the_eleventh_question_is_refused(
    api: AsyncClient,
    db_session: AsyncSession,
    as_: Any,
    transcripts_client: DynamoDbChatTranscriptsClient,
    model: PiecewiseModel,
) -> None:
    claim_id = await create_claim(db_session)
    for _ in range(10):
        await transcripts_client.take_question_slot(claim_id)

    response = await post_question(api, claim_id, as_())

    assert response.status_code == 409
    assert response.json() == {"detail": "This claim has no questions left."}
    assert (await transcripts_client.load_conversation(claim_id)).rounds == []
    assert model.calls == []
