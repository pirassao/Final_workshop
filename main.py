
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, UploadFile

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


@app.post("/chat")
def chat(request: ChatRequest):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty",
        )

    return {
        "reply": f"You said: {message}",
        "citations": [],
    }
