import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import configure_mappers

from app.auth.cognito import CognitoUserDirectory
from app.auth.tokens import TokenVerifier
from app.chat.answers import build_chat_answer_streamer
from app.chat.router import router as chat_router
from app.chat.settings import get_chat_settings
from app.chat.transcripts import DynamoDbChatTranscriptsClient
from app.claims.router import router as claims_router
from app.claims.router import transition_refused
from app.claims.service import ConcurrentTransitionError, InvalidTransitionError
from app.claims.storage import S3ObjectStorage
from app.core.config import get_settings
from app.core.db import build_engine, build_session_factory
from app.extraction.router import router as extraction_router
from app.health.router import router as health_router
from app.notifications.queue import SqsNotificationService
from app.review.queue import SqsReviewQueue
from app.review.router import router as review_router
from app.users.router import router as users_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    configure_mappers()
    settings = get_settings()
    engine = build_engine(settings)
    app.state.engine = engine
    app.state.session_factory = build_session_factory(engine)
    app.state.token_verifier = TokenVerifier(settings)
    app.state.user_directory = CognitoUserDirectory(settings)
    app.state.storage = S3ObjectStorage(settings)
    app.state.notification_service = SqsNotificationService(settings)
    app.state.review_requests = SqsReviewQueue(settings)

    app.state.chat_transcripts_client = DynamoDbChatTranscriptsClient(get_chat_settings())
    app.state.chat_answer_streamer = build_chat_answer_streamer(
        get_chat_settings(), app.state.chat_transcripts_client
    )
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    """Build the FastAPI app; each feature package contributes a router."""
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    app = FastAPI(
        title="Larkfield",
        version="0.1.0",
        lifespan=lifespan,
        exception_handlers={
            InvalidTransitionError: transition_refused,
            ConcurrentTransitionError: transition_refused,
        },
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.frontend_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(health_router)
    app.include_router(users_router)
    app.include_router(claims_router)
    app.include_router(extraction_router)
    app.include_router(review_router)
    app.include_router(chat_router)
    return app


app = create_app()
