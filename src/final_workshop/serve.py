
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from dotenv import dotenv_values
from urllib.parse import urlsplit

from .services.case_client import CaseClient
from .services.llm_client import LLMClient
from .agent.conversation import ConversationManager
from .agent.llm_intent import LLMIntentRecognizer
from .endpoints import chat, health, upload, cases
from . import config
from .ingestion.indexing.qdrant import QdrantConfig
from .ingestion.indexing.service import DocumentIndexer
from .ingestion.indexing.local_qdrant import ensure_local_qdrant
from .retrieval.policy import QdrantPolicyRetriever, similarity_threshold
from .retrieval.search import DocumentSearch


class LazyIndexer:
    def _indexer(self):
        return DocumentIndexer.from_env_file(config.RAG_STORAGE, root=config.PROJECT_ROOT,
                                             config_path=config.RAG_CONFIG)

    def search(self, query, limit=5):
        return DocumentSearch(self._indexer()).search(query, limit)

    def ingest_and_index(self, path, filename):
        return self._indexer().ingest_and_index(path, filename)


def prepare_qdrant_backend(config_path):
    values = dotenv_values(config_path)
    if (values.get('RAG_INDEX_BACKEND') or 'local').lower() != 'qdrant':
        return

    qdrant_config = QdrantConfig.from_env_file(config_path)
    hostname = urlsplit(qdrant_config.url).hostname
    if hostname in {'localhost', '127.0.0.1'}:
        ensure_local_qdrant(qdrant_config.url, 'operational')


@asynccontextmanager
async def lifespan(app: FastAPI):
    prepare_qdrant_backend(config.RAG_CONFIG)
    app.state.case_client = CaseClient()
    app.state.llm_client = LLMClient()
    app.state.intent_recognizer = LLMIntentRecognizer(
        app.state.llm_client
    )
    app.state.conversation_manager = ConversationManager()
    app.state.document_indexer = LazyIndexer()
    app.state.policy_retriever = QdrantPolicyRetriever(app.state.document_indexer, min_score=similarity_threshold(config.RAG_CONFIG))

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

WEB_DIR = Path(__file__).parent / 'web'
app.mount('/assets', StaticFiles(directory=WEB_DIR), name='assets')


@app.get('/', include_in_schema=False)
def operator_interface():
    return FileResponse(WEB_DIR / 'index.html')
