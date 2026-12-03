import pytest
from final_workshop.retrieval.policy import QdrantPolicyRetriever, similarity_threshold


def test_filters_low_and_missing_scores_including_boundary():
    payload = {'document_id': 'a', 'chunk_id': 'c', 'pages': [1], 'text': 'Testo',
               'usage_contract_version': '1.0', 'usage_status': 'usable_with_checks',
               'needs_review': False, 'reason_codes': [], 'warnings': [], 'conflicts': []}
    class Search:
        def search(self, query, limit):
            return [{'score': value, 'payload': payload} for value in (0.9, 0.30, 0.29, None, float('nan'))]
    result = QdrantPolicyRetriever(Search(), min_score=.30).search('domanda')
    assert [c.score for c in result] == [.9, .3]


def test_config_validation(tmp_path):
    config = tmp_path / '.env'
    config.write_text('RAG_SIMILARITY_THRESHOLD=0.42\n')
    assert similarity_threshold(config) == .42
    config.write_text('RAG_SIMILARITY_THRESHOLD=nan\n')
    with pytest.raises(ValueError):
        similarity_threshold(config)
