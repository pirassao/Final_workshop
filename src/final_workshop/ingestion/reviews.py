"""Persist operator decisions against the exact document and detected area."""
import hashlib
import json
from final_workshop.ingestion.uploads import _now, _write_json


def regions_for(ingestion, record):
    relative = record.get('artifacts', {}).get('pages')
    if not relative:
        return []
    path = (ingestion.storage / relative).resolve()
    if not path.is_relative_to(ingestion.storage):
        raise ValueError('Invalid pages path')
    pages = json.loads(path.read_text(encoding='utf-8'))
    regions = []
    for page in pages:
        for area in page.get('unreadable_regions', []):
            identity = json.dumps([record['sha256'], page['page'], area['bbox'], area['reason']], separators=(',', ':'))
            region_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
            regions.append({'region_id': region_id, 'page': page['page'], **area})
    return regions


def review_path(ingestion, record):
    return ingestion.storage / 'results' / record['document_id'] / 'reviews.json'


def reviews_for(ingestion, record):
    path = review_path(ingestion, record)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    return data.get('decisions', {}) if data.get('sha256') == record['sha256'] else {}


def save_decision(ingestion, record, region_id, decision, description='', transcription='', notes=''):
    if region_id not in {r['region_id'] for r in regions_for(ingestion, record)}:
        raise ValueError('Unknown region')
    if decision not in {'needed', 'not_needed'}:
        raise ValueError('Invalid decision')
    description, transcription, notes = (s.strip() for s in (description, transcription, notes))
    if decision == 'needed' and not (description or transcription):
        raise ValueError('Provide a description or transcription')
    decisions = reviews_for(ingestion, record)
    decisions[region_id] = {'decision': decision, 'description': description if decision == 'needed' else '',
                            'transcription': transcription if decision == 'needed' else '',
                            'notes': notes if decision == 'needed' else '', 'updated_at': _now()}
    _write_json(review_path(ingestion, record), {'sha256': record['sha256'], 'decisions': decisions})


def manual_chunks(ingestion, record):
    from final_workshop.ingestion.chunking.text import token_chunks
    from final_workshop.ingestion.config import load_config
    import tiktoken

    regions = regions_for(ingestion, record)
    decisions = reviews_for(ingestion, record)
    config = load_config(ingestion.root / 'config/latentia-document-preparation.json')
    encoding = tiktoken.get_encoding(config.chunking.tokenizer)
    output = []
    for region in regions:
        decision = decisions.get(region['region_id'], {})
        if decision.get('decision') != 'needed':
            continue
        text = '\n'.join(f'{label}: {decision[key]}' for key, label in
                         [('description', 'Operator description'), ('transcription', 'Operator transcription'),
                          ('notes', 'Operator notes')] if decision.get(key))
        for index, part in enumerate(token_chunks(text, encoding, config.chunking)):
            output.append({'chunk_id': f"manual-{region['region_id']}-{index}", 'document_id': record['document_id'],
                           'pages': [region['page']], 'region_id': region['region_id'], 'type': 'operator_entry',
                           'text': part, 'usage_contract_version': '1.0', 'usage_status': 'review_required',
                           'needs_review': True, 'reason_codes': ['operator_supplied_content'],
                           'warnings': ['Operator-supplied description or transcription; verify the original.']})
    return output
