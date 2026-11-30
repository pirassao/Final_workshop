from contextlib import asynccontextmanager

from fastapi import FastAPI

from .agent.conversation import ConversationManager
from .services.case_client import CaseClient
from .endpoints import chat, health, upload



@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.case_client = CaseClient()
    app.state.conversation_manager = ConversationManager()

    try:
        yield
    finally:
        app.state.case_client.close()


app = FastAPI(
    title="AI Document Assistant",
    description="AI-powered document question-answering API",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(upload.router)
app.include_router(chat.router)
