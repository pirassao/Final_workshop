
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi import Cookie, Response

from pydantic import BaseModel

app = FastAPI(
    title="AI Document Assistant",
    description="AI-powered document question-answering API",
    version="1.0.0",
)

UPLOAD_DIR = Path("data")
UPLOAD_DIR.mkdir(exist_ok=True)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/documents", status_code=201)
async def upload_document(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="No filename provided",
        )

    if Path(file.filename).suffix.lower() != ".pdf":
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted",
        )

    content = await file.read()

    if not content.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is not a valid PDF",
        )

    document_id = str(uuid4())

    file_path = UPLOAD_DIR / f"{document_id}.pdf"
    file_path.write_bytes(content)

    return {
        "document_id": document_id,
        "status": "uploaded",
        "detail": "PDF saved. Text extraction and indexing are not implemented yet.",
    }



class ChatRequest(BaseModel):
    message: str



# Temporary in-memory conversation storage
chat_histories = {}


@app.post("/chat")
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

    # Retrieve this conversation's history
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
