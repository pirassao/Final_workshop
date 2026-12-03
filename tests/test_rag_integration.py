from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from final_workshop.agent.conversation import ConversationManager
from final_workshop.agent.intent import Intent, IntentResult
from final_workshop.agent.orchestrator import Orchestrator
from final_workshop.endpoints.upload import router
from final_workshop.ingestion.indexing.service import DocumentIndexer
from final_workshop.retrieval.policy import QdrantPolicyRetriever
from final_workshop.retrieval.search import DocumentSearch


def test_upload_reports_ready_after_successful_indexing():
    app = FastAPI()
    app.include_router(router)
    app.state.document_indexer = Mock()
    app.state.document_indexer.ingest_and_index.return_value = {
        'document_id': 'doc-1', 'status': 'completed', 'index_status': 'indexed',
        'duplicate': False, 'warnings': [], 'indexed_chunk_count': 1,
    }
    with TestClient(app) as client:
        response = client.post('/documents', files={'file': ('test.pdf', b'%PDF-test', 'application/pdf')})
        invalid = client.post('/documents', files={'file': ('test.pdf', b'not pdf', 'application/pdf')})
    assert response.status_code == 201
    assert response.json()['status'] == 'ready'
    assert response.json()['index_status'] == 'indexed'
    assert invalid.status_code == 400
    assert app.state.document_indexer.ingest_and_index.call_count == 1


def test_upload_does_not_report_ready_without_searchable_chunks():
    app = FastAPI()
    app.include_router(router)
    app.state.document_indexer = Mock()
    app.state.document_indexer.ingest_and_index.return_value = {
        'document_id': 'doc-1', 'status': 'completed', 'index_status': 'not_indexed',
        'duplicate': False, 'warnings': [], 'indexed_chunk_count': 0,
    }

    with TestClient(app) as client:
        response = client.post('/documents', files={'file': ('test.pdf', b'%PDF-test', 'application/pdf')})

    assert response.status_code == 503
    assert 'not searchable' in response.json()['detail']


def test_search_filters_manifest_and_preserves_quality_and_citations():
    from contextlib import nullcontext
    ingestion = SimpleNamespace(_lock=lambda: nullcontext(), _read=lambda: {'documents': [
        {'document_id': 'ready', 'original_filename': 'repairs.pdf', 'status': 'completed', 'index_status': 'indexed',
         'index_collection': 'current', 'indexed_chunk_count': 1},
        {'document_id': 'stale', 'status': 'completed', 'index_status': 'stale',
         'index_collection': 'current', 'indexed_chunk_count': 1},
    ]})
    embedding = Mock()
    embedding.embed.return_value = [[0.1, 0.2]]
    store = Mock(collection='current')
    payload = {'document_id': 'ready', 'pages': [2], 'text': 'Relevant rule',
               'usage_contract_version': '1.0', 'usage_status': 'usable_with_checks',
               'needs_review': False, 'reason_codes': [], 'warnings': []}
    store.search.return_value = [{'payload': payload, 'score': 0.9}]
    retriever = QdrantPolicyRetriever(DocumentSearch(DocumentIndexer(ingestion, embedding, store)))
    recognizer = Mock()
    recognizer.recognize.return_value = IntentResult(Intent.POLICY_QUESTION, 'What is the rule?')
    recognizer.llm_client.generate.return_value = 'The relevant rule applies.'
    agent = Orchestrator(Mock(), ConversationManager(), recognizer, retriever)
    assert agent.handle_message('conversation', 'What is the rule?') == 'The relevant rule applies.'
    store.search.assert_called_once_with([0.1, 0.2], ['ready'], 5)
    assert agent.citations == [{'document_id': 'ready', 'page': 2, 'document_name': 'repairs.pdf'}]
    prompt = recognizer.llm_client.generate.call_args.kwargs['prompt']
    assert 'repairs.pdf' in prompt and 'document_id' not in prompt and 'ready' not in prompt
    store.search.return_value = [{'payload': {**payload, 'usage_status': 'unknown'}}]
    assert retriever.search('question') == []


def test_uncertain_example_reaches_agent_and_original_preview(tmp_path):
    import json
    from pathlib import Path
    from final_workshop.ingestion.uploads import UploadIngestion

    root = Path(__file__).resolve().parents[1]
    ingestion = UploadIngestion(tmp_path / 'store', root=root)
    record = ingestion.ingest_document(root / 'StdForQuality_RAG/documents/native_tables/11_tabella_matrice_senza_bordi.pdf')
    chunks = json.loads((ingestion.storage / record['artifacts']['chunks']).read_text())
    uncertain = next(c for c in chunks if c['type'] == 'unstructured_table')
    search = Mock()
    search.search.return_value = [{'payload': uncertain, 'score': 0.9}]
    retriever = QdrantPolicyRetriever(search)
    recognizer = Mock()
    recognizer.recognize.return_value = IntentResult(Intent.POLICY_QUESTION, 'Communal pipes?')
    recognizer.llm_client.generate.return_value = 'The passage may concern communal pipes.'
    agent = Orchestrator(Mock(), ConversationManager(), recognizer, retriever)
    reply = agent.handle_message('conversation', 'Communal pipes?')
    assert 'require review' in reply
    prompt = json.loads(recognizer.llm_client.generate.call_args.kwargs['prompt'])
    assert prompt['passages'][0]['usage_status'] == 'review_required'
    assert 'table_structure_unverified' in prompt['passages'][0]['reason_codes']
    citation = agent.citations[0]
    assert citation['table_id'] in uncertain['table_ids']

    app = FastAPI()
    app.include_router(router)
    app.state.document_indexer = SimpleNamespace(_indexer=lambda: SimpleNamespace(ingestion=ingestion))
    with TestClient(app) as client:
        url = f"/documents/{record['document_id']}/pages/1/preview"
        page = client.get(url)
        crop = client.get(url, params={'table_id': citation['table_id']})
        missing = client.get(url, params={'table_id': 'other'})
    assert page.status_code == crop.status_code == 200
    assert crop.headers['content-type'] == 'image/png'
    assert len(crop.content) > 0 and missing.status_code == 404


def test_list_and_remove_index_endpoints():
    indexer = Mock()
    indexer.list_documents.return_value = [{'document_id': 'doc-1', 'original_filename': 'a.pdf',
                                             'page_count': 3, 'index_status': 'indexed'}]
    indexer.remove_from_index.return_value = {'document_id': 'doc-1', 'index_status': 'not_indexed'}
    app = FastAPI(); app.include_router(router)
    app.state.document_indexer = SimpleNamespace(_indexer=lambda: indexer)
    with TestClient(app) as client:
        assert client.get('/documents').json()['documents'][0]['original_filename'] == 'a.pdf'
        response = client.delete('/documents/doc-1/index')
    assert response.status_code == 200 and response.json()['index_status'] == 'not_indexed'
    indexer.remove_from_index.assert_called_once_with('doc-1')


def test_structured_intent_routes_uncertain_document_and_preserves_scope_gate():
    from final_workshop.agent.llm_intent import ChatResponse, IntentExtraction, LLMIntentRecognizer
    llm = Mock()
    classifier_result = {'case_reference': None, 'title': None, 'report': None, 'note': None}
    llm.generate_structured.side_effect = [
        IntentExtraction(intent='policy_question', **classifier_result),
        IntentExtraction(intent='out_of_scope', **classifier_result),
        IntentExtraction(intent='general_chat', **classifier_result),
        ChatResponse(in_scope=False, reply='This response should not be shown.'),
    ]
    llm.generate.return_value = 'The source may describe a repair deadline.'
    payload = {'document_id': 'doc-1', 'pages': [2], 'text': 'Deadline: four hours',
               'usage_contract_version': '1.0', 'usage_status': 'review_required',
               'needs_review': True, 'reason_codes': ['table_structure_unverified'],
               'warnings': ['Check the table'], 'table_ids': ['table-1']}
    search = Mock(); search.search.return_value = [{'payload': payload, 'score': 0.9}]
    agent = Orchestrator(Mock(), ConversationManager(), LLMIntentRecognizer(llm), QdrantPolicyRetriever(search))
    answer = agent.handle_message('user', 'What is the repair deadline?')
    assert 'require review' in answer
    assert agent.citations[0]['table_id'] == 'table-1'
    assert 'table_structure_unverified' in agent.citations[0]['reason_codes']
    policy_prompt = llm.generate.call_args.kwargs['prompt']
    assert 'review_required' in policy_prompt
    assert 'unrelated topics' in agent.handle_message('user', 'Write code')
    assert agent.citations == []
    assert 'unrelated topics' in agent.handle_message('user', 'Hello')
    assert llm.generate.call_count == 1
