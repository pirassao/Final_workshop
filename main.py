from fastapi import FastAPI

# Initialize the FastAPI application
app = FastAPI(
    title="AI Document Assistant",
    description="AI-powered document question-answering API",
    version="1.0.0"
)


# Health endpoint
@app.get("/health")
def health():
    return {
        "status": "ok"
    }
