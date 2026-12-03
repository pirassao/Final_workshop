from unittest.mock import Mock

from fastapi.testclient import TestClient

from final_workshop.agent.intent import Intent, IntentResult
from final_workshop.agent.llm_intent import ChatResponse
from final_workshop.serve import app


def test_operator_interface_and_live_api(monkeypatch):
    monkeypatch.setattr('final_workshop.serve.LLMClient', Mock())
    with TestClient(app) as client:
        page = client.get('/')
        assert page.status_code == 200
        assert 'Your documents' in page.text
        assert client.get('/assets/app.js').status_code == 200
        assert client.get('/assets/style.css').status_code == 200
        assert client.get('/health').json() == {'status': 'ok'}

        recognizer = Mock()
        recognizer.recognize.return_value = IntentResult(Intent.GENERAL_CHAT, 'Ciao')
        recognizer.respond.return_value = ChatResponse(
            in_scope=True,
            reply='Ciao operatore',
        )
        app.state.intent_recognizer = recognizer
        reply = client.post('/chat', json={'message': 'Ciao'})
        assert reply.status_code == 200
        assert reply.json()['reply'] == 'Ciao operatore'
        assert client.cookies.get('chat_id')

        app.state.document_indexer = Mock()
        app.state.document_indexer.ingest_and_index.return_value = {
            'document_id': 'doc-1', 'status': 'completed', 'index_status': 'indexed',
            'duplicate': False, 'warnings': [], 'indexed_chunk_count': 1,
        }
        upload = client.post('/documents', files={'file': ('test.pdf', b'%PDF-test', 'application/pdf')})
        assert upload.status_code == 201
        assert upload.json()['status'] == 'ready'
        assert upload.json()['index_status'] == 'indexed'
