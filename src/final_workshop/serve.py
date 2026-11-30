from contextlib import asynccontextmanager

from fastapi import FastAPI

from .services.case_client import CaseClient
from .endpoints import chat, health, upload


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create one shared case-service client when the app starts.
    app.state.case_client = CaseClient()

    yield

    # Close the client cleanly when the app shuts down.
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
