from fastapi import FastAPI

from .endpoints import chat, health, upload

app = FastAPI(
    title="AI Document Assistant",
    description="AI-powered document question-answering API",
    version="1.0.0",
)

# Register API endpoints
app.include_router(health.router)
app.include_router(upload.router)
app.include_router(chat.router)