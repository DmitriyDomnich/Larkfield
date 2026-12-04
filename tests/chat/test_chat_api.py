"""The chat endpoints without a database, DynamoDB or Bedrock"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import fastapi.sse
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_token_verifier
from app.chat.answers import ChatAnswerStreamer, get_chat_answer_streamer
from app.chat.conversation import (
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerStatus,
    ChatAnswerTextBlock,
)
from app.chat.router import check_chat_readable, get_question_context
from app.chat.service import ChatQuestionContext
from app.chat.settings import ChatSettings, get_chat_settings
from app.chat.transcripts import get_chat_transcripts_client
from app.core.config import Settings
from app.core.db import get_session
from app.main import create_app
from tests.chat.fakes import (
    ASKED_AT,
    FakeAnswerRun,
    FakeChatAgent,
    FakeChatTranscriptsClient,
    make_chat_round,
    make_review_proposal,
)
from tests.claims.fakes import auth
from tests.core.fakes import RecordingMetrics
from tests.review.fakes import claim_for_case
from tests.tokens import make_verifier

CHAT_PATH = "/claims/00000000-0000-0000-0000-000000000000/chat"
QUESTIONS_PATH = f"{CHAT_PATH}/questions"
QUESTION = {"question_text": "Why?"}
TEXT = ChatAnswerTextBlock(text="It is software.")
QUOTE = ChatAnswerQuoteBlock(clause_id="4.2", quote="Software bought personally is not")


class ChatBackend:
    def __init__(self, *runs: FakeAnswerRun) -> None:
        self.transcripts_client = FakeChatTranscriptsClient()
        self.agent = FakeChatAgent(*runs)
        self.answer_streamer = ChatAnswerStreamer(
            self.transcripts_client, self.agent, RecordingMetrics()
        )

    def override_dependencies(self, app: FastAPI, settings: Settings) -> None:
        overrides = app.dependency_overrides
        overrides[get_token_verifier] = lambda: make_verifier(settings)
        overrides[get_chat_transcripts_client] = lambda: self.transcripts_client
        overrides[get_chat_answer_streamer] = lambda: self.answer_streamer


@pytest.fixture
def backend() -> ChatBackend:
    return ChatBackend(FakeAnswerRun(TEXT, QUOTE))


@pytest.fixture
def api(client: TestClient, settings: Settings, backend: ChatBackend) -> TestClient:
    app: FastAPI = client.app  # type: ignore[assignment]
    backend.override_dependencies(app, settings)
    app.dependency_overrides[get_question_context] = make_question_context
    app.dependency_overrides[check_chat_readable] = lambda: None
    return client


@pytest.fixture
def reviewer(settings: Settings) -> dict[str, str]:
    return auth(settings, sub="reviewer-1", role="reviewer")


def make_question_context() -> ChatQuestionContext:
    return ChatQuestionContext(claim_for_case("D14"), make_review_proposal())


def parse_events(body: str) -> list[tuple[str, Any]]:
    events = []
    for chunk in body.strip().split("\n\n"):
        name, data = chunk.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_an_answer_streams_as_server_sent_events(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    response = api.post(QUESTIONS_PATH, json=QUESTION, headers=reviewer)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    events = parse_events(response.text)
    assert [name for name, _ in events] == ["question", "text", "quote", "done"]
    question, text, quote, done = [payload for _, payload in events]
    assert (question["number"], question["question_text"]) == (1, "Why?")
    assert (question["asked_by"], question["answer_status"]) == ("reviewer-1", "streaming")
    assert text == {"type": "text", "text": "It is software."}
    assert quote == {
        "type": "quote",
        "clause_id": "4.2",
        "quote": "Software bought personally is not",
    }
    assert (done["answer_status"], done["answer_quote_status"]) == ("complete", "quoted")
    assert done["answer_blocks"] == [text, quote]


def test_the_stored_round_matches_the_streamed_one(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    api.post(QUESTIONS_PATH, json=QUESTION, headers=reviewer)

    [chat_round] = backend.transcripts_client.rounds
    assert chat_round.answer_status is ChatAnswerStatus.COMPLETE
    assert chat_round.answer_quote_status is ChatAnswerQuoteStatus.QUOTED
    assert chat_round.answer_blocks == [TEXT, QUOTE]
    assert chat_round.asked_by == "reviewer-1"


def test_the_conversation_is_listed_with_the_limit(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    app: FastAPI = api.app  # type: ignore[assignment]
    app.dependency_overrides[get_chat_settings] = lambda: ChatSettings().model_copy(
        update={"chat_question_limit": 7}
    )
    backend.transcripts_client.rounds = [
        make_chat_round(1, "Why?", TEXT),
        make_chat_round(2, "Late?"),
    ]
    backend.transcripts_client.questions_used = 2

    response = api.get(CHAT_PATH, headers=reviewer)

    assert response.status_code == 200
    body = response.json()
    assert (body["questions_used"], body["question_limit"]) == (2, 7)
    assert [chat_round["question_text"] for chat_round in body["rounds"]] == ["Why?", "Late?"]
    assert body["rounds"][0] == {
        "number": 1,
        "question_text": "Why?",
        "asked_by": "reviewer-1",
        "asked_at": ASKED_AT.isoformat().replace("+00:00", "Z"),
        "answer_blocks": [{"type": "text", "text": "It is software."}],
        "answer_status": "complete",
        "answer_quote_status": None,
        "answer_updated_at": ASKED_AT.isoformat().replace("+00:00", "Z"),
    }


def test_a_question_over_the_limit_is_409_and_asks_nothing(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    backend.transcripts_client.questions_used = 10

    response = api.post(QUESTIONS_PATH, json=QUESTION, headers=reviewer)

    assert response.status_code == 409
    assert response.json() == {"detail": "This claim has no questions left."}
    assert backend.agent.asked == []
    assert backend.transcripts_client.rounds == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="missing"),
        pytest.param({"question_text": ""}, id="empty"),
        pytest.param({"question_text": "  \n "}, id="blank"),
        pytest.param({"question_text": "x" * 501}, id="too-long"),
        pytest.param({"question_text": "Why?", "asked_by": "reviewer-2"}, id="extra-field"),
    ],
)
def test_an_invalid_question_is_422_and_costs_no_slot(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend, body: dict[str, str]
) -> None:
    response = api.post(QUESTIONS_PATH, json=body, headers=reviewer)

    assert response.status_code == 422
    assert backend.transcripts_client.calls == []


def test_the_longest_question_is_accepted(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    response = api.post(QUESTIONS_PATH, json={"question_text": "x" * 500}, headers=reviewer)

    assert response.status_code == 200


@pytest.mark.parametrize(("method", "path"), [("POST", QUESTIONS_PATH), ("GET", CHAT_PATH)])
@pytest.mark.parametrize("role", ["employee", "admin"])
def test_only_reviewers_use_the_chat(
    client: TestClient,
    settings: Settings,
    backend: ChatBackend,
    method: str,
    path: str,
    role: str,
) -> None:
    backend.override_dependencies(client.app, settings)  # type: ignore[arg-type]
    body = QUESTION if method == "POST" else None

    assert client.request(method, path, json=body).status_code == 401
    response = client.request(method, path, json=body, headers=auth(settings, role=role))

    assert response.status_code == 403
    assert backend.transcripts_client.calls == []


def test_a_failing_model_shows_no_exception_text(
    api: TestClient, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    backend.agent.runs = [FakeAnswerRun(TEXT, error=RuntimeError("arn:aws:bedrock secret"))]

    response = api.post(QUESTIONS_PATH, json=QUESTION, headers=reviewer)

    assert "secret" not in response.text
    name, done = parse_events(response.text)[-1]
    assert (name, done["answer_status"]) == ("done", "failed")


class RawRequest:
    """One POST sent to the app as raw ASGI, so the test sees each chunk and can disconnect"""

    def __init__(self, app: FastAPI, headers: dict[str, str]) -> None:
        self._body_sent = False
        self._disconnected = asyncio.Event()
        self.sent: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": QUESTIONS_PATH,
            "raw_path": QUESTIONS_PATH.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"content-type", b"application/json"),
                *[(name.lower().encode(), value.encode()) for name, value in headers.items()],
            ],
            "client": ("test", 1),
            "server": ("test", 80),
            "state": {},
        }
        self.task = asyncio.create_task(app(scope, self._receive, self._send))

    async def _receive(self) -> dict[str, Any]:
        if not self._body_sent:
            self._body_sent = True
            return {"type": "http.request", "body": json.dumps(QUESTION).encode()}
        await self._disconnected.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: Any) -> None:
        self.sent.put_nowait(dict(message))

    async def read_until(self, text: str) -> None:
        async with asyncio.timeout(3):
            while text not in (await self.sent.get()).get("body", b"").decode():
                pass

    async def disconnect(self) -> None:
        self._disconnected.set()
        async with asyncio.timeout(3):
            await self.task


@pytest.fixture
def raw_app(settings: Settings, backend: ChatBackend) -> FastAPI:
    app = create_app()
    backend.override_dependencies(app, settings)
    app.dependency_overrides[get_question_context] = make_question_context
    return app


async def test_each_event_is_sent_while_the_answer_is_still_being_written(
    raw_app: FastAPI, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    paused = asyncio.Event()
    backend.agent.runs = [FakeAnswerRun(TEXT, paused, QUOTE)]
    request = RawRequest(raw_app, reviewer)

    await request.read_until("event: question")
    await request.read_until("event: text")
    assert request.sent.empty()
    paused.set()

    await request.read_until("event: quote")
    await request.read_until("event: done")


async def test_a_disconnect_ends_the_answer_and_stores_its_text_as_interrupted(
    raw_app: FastAPI, reviewer: dict[str, str], backend: ChatBackend
) -> None:
    model_writing = asyncio.Event()
    backend.agent.runs = [FakeAnswerRun(TEXT, model_writing, QUOTE)]
    request = RawRequest(raw_app, reviewer)
    await request.read_until("event: text")

    await request.disconnect()

    [chat_round] = backend.transcripts_client.rounds
    assert chat_round.answer_status is ChatAnswerStatus.INTERRUPTED
    assert chat_round.answer_blocks == [TEXT]


async def test_a_silent_stream_is_kept_open_with_pings(
    raw_app: FastAPI,
    reviewer: dict[str, str],
    backend: ChatBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert fastapi.sse._PING_INTERVAL == 15.0
    monkeypatch.setattr("fastapi.routing._PING_INTERVAL", 0.05)
    paused = asyncio.Event()
    backend.agent.runs = [FakeAnswerRun(TEXT, paused)]
    request = RawRequest(raw_app, reviewer)

    await request.read_until(": ping")
    paused.set()

    await request.read_until("event: done")


async def test_the_database_session_is_closed_while_the_answer_streams(
    settings: Settings,
    reviewer: dict[str, str],
    backend: ChatBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_states: list[str] = []

    async def get_tracked_session() -> AsyncIterator[str]:
        session_states.append("open")
        yield "session"
        session_states.append("closed")

    async def load_fake_context(*_: Any) -> ChatQuestionContext:
        return make_question_context()

    monkeypatch.setattr("app.chat.router.load_question_context", load_fake_context)
    app = create_app()
    backend.override_dependencies(app, settings)
    app.dependency_overrides[get_session] = get_tracked_session
    paused = asyncio.Event()
    backend.agent.runs = [FakeAnswerRun(TEXT, paused)]
    request = RawRequest(app, reviewer)

    await request.read_until("event: text")
    states_while_streaming = list(session_states)
    paused.set()
    await request.read_until("event: done")

    assert states_while_streaming == ["open", "closed"]


def test_the_api_builds_the_chat_from_its_settings(client: TestClient) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]
    assert isinstance(app.state.chat_answer_streamer, ChatAnswerStreamer)
    answer_streamer: Any = app.state.chat_answer_streamer

    assert answer_streamer._transcripts_client is app.state.chat_transcripts_client
    assert app.state.chat_transcripts_client._table_name == "larkfield-test-chat"
    assert app.state.chat_transcripts_client._client.meta.endpoint_url == "http://localhost:8001"
    assert (
        answer_streamer._agent._model.get_config()["model_id"] == "eu.anthropic.test-review-model"
    )
    assert (answer_streamer._save_interval, answer_streamer._time_limit) == (2.0, 90.0)


def test_uvicorn_closes_open_streams_after_5_seconds() -> None:
    with open("Dockerfile", encoding="utf-8") as dockerfile:
        api_command = dockerfile.read().rstrip().splitlines()[-1]

    assert '"--timeout-graceful-shutdown", "5"' in api_command


def test_openapi_documents_the_chat(api: TestClient) -> None:
    paths = api.get("/openapi.json").json()["paths"]
    ask = paths["/claims/{claim_id}/chat/questions"]["post"]
    conversation = paths["/claims/{claim_id}/chat"]["get"]

    assert "text/event-stream" in ask["responses"]["200"]["content"]
    assert {"401", "403", "404", "409", "422"} <= set(ask["responses"])
    assert {"200", "401", "403", "404"} <= set(conversation["responses"])
