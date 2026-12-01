
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .services.case_client import CaseClient
from .services.llm_client import LLMClient
from .agent.conversation import ConversationManager
from .agent.llm_intent import LLMIntentRecognizer
from .endpoints import chat, health, upload, cases


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.case_client = CaseClient()
    app.state.llm_client = LLMClient()
    app.state.intent_recognizer = LLMIntentRecognizer(
        app.state.llm_client
    )
    app.state.conversation_manager = ConversationManager()

    try:
        yield
    finally:
        app.state.case_client.close()
        app.state.llm_client.close()


app = FastAPI(
    title="AI Document Assistant",
    description="AI-powered housing repairs staff assistant",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(upload.router)
app.include_router(chat.router)
app.include_router(cases.router)
