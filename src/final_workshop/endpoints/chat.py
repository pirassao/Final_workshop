
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel

from ..agent.orchestrator import Orchestrator
from ..dependencies import get_orchestrator


router = APIRouter()


class ChatRequest(BaseModel):
    message: str


@router.post("/chat")
def chat(
    request: ChatRequest,
    response: Response,
    chat_id: str | None = Cookie(default=None),
    orchestrator: Orchestrator = Depends(get_orchestrator),
):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    # Reuse the conversation ID from the cookie,
    # or create a new conversation.
    if chat_id is None:
        chat_id = str(uuid4())

    # Send the message to the orchestration layer.
    reply = orchestrator.handle_message(
        conversation_id=chat_id,
        message=message,
    )

    # Preserve the conversation ID for the next request.
    response.set_cookie(
        key="chat_id",
        value=chat_id,
        httponly=True,
        samesite="lax",
    )

    return {
        "reply": reply,
        "citations": orchestrator.citations,
    }
