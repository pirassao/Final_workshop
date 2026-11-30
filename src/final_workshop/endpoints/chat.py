from uuid import uuid4

from fastapi import APIRouter, Cookie, HTTPException, Response
from pydantic import BaseModel


router = APIRouter()


class ChatRequest(BaseModel):
    message: str


# Temporary in-memory conversation storage
chat_histories = {}


@router.post("/chat")
def chat(
    request: ChatRequest,
    response: Response,
    chat_id: str | None = Cookie(default=None),
):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    # Create a new conversation if no valid cookie exists
    if chat_id is None or chat_id not in chat_histories:
        chat_id = str(uuid4())
        chat_histories[chat_id] = []

    # Retrieve conversation history
    history = chat_histories[chat_id]

    # Temporary placeholder reply
    reply = f"You said: {message}"

    # Store the message and reply
    history.append({
        "user": message,
        "assistant": reply,
    })

    # Send the conversation ID as an HTTP cookie
    response.set_cookie(
        key="chat_id",
        value=chat_id,
        httponly=True,
        samesite="lax",
    )

    return {
        "reply": reply,
        "citations": [],
    }

