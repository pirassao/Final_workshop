"""Deduplicazione esatta; riuso adattato L12.3, L13.5, L13.6/L13.8.

Nessuna similarità, cambio di testo o aggiornamento implicito del manifest.
"""

from datetime import UTC, datetime
from pathlib import Path

from final_workshop.ingestion.chunking import build_chunk_records
from final_workshop.ingestion.chunking_schemas import ChunkingBundle
from final_workshop.ingestion.config import PipelineConfig, resolve_path
from final_workshop.ingestion.deduplication_schemas import (
    CorpusRegistry,
    DeduplicationBundle,
    DeduplicationReport,
    DuplicateChunkGroup,
    OverlapTrace,
    RegistryDocument,
)
from final_workshop.ingestion.schemas import Chunk, RecordSet, hash_json
from final_workshop.reporting.artifacts import report_scope_name

CHANGE_TYPES = ("added", "modified", "removed", "reprocessed", "unchanged")


def duplicate_key(chunk: Chunk) -> tuple:
    metadata = chunk.metadata
    return (
        chunk.content_hash,
        metadata.document_id,
        metadata.document_version,
        metadata.corpus_version,
        metadata.section_id,
        tuple(metadata.section_path),
        metadata.topic,
        tuple(metadata.audience),
        metadata.geographic_scope,
        metadata.language,
        metadata.element_type,
        tuple(chunk.source_row_ids),
    )


def deduplicate_records(
    source: RecordSet,
) -> tuple[RecordSet, list[DuplicateChunkGroup]]:
    retained = []
    first = {}
    groups = {}
    for chunk in source.chunks:
        key = duplicate_key(chunk)
        canonical = first.get(key)
        if canonical is None:
            first[key] = chunk.chunk_id
            retained.append(chunk)
        else:
            groups.setdefault(canonical, []).append(chunk.chunk_id)
    records = RecordSet(
        documents=source.documents, elements=source.elements, chunks=retained
    )
    return records, [
        DuplicateChunkGroup(
            canonical_chunk_id=canonical,
            duplicate_chunk_ids=others,
        )
        for canonical, others in groups.items()
    ]


def scoped_aliases(source: ChunkingBundle):
    inventory = source.source.source.source.native.report.inspection.inventory
    document_ids = {d.document_id for d in source.records.documents}
    return [
        alias
        for alias in inventory.file_aliases
        if document_ids.intersection(alias.document_ids)
    ]


def registry_for(source: ChunkingBundle, records: RecordSet) -> CorpusRegistry:
    entries = []
    for document in sorted(records.documents, key=lambda d: d.document_id):
        chunks = [
            chunk
            for chunk in records.chunks
            if chunk.metadata.document_id == document.document_id
        ]
        # Date di esecuzione/acquisizione escluse; i valori documentali restano.
        result = {
            "document": document.model_dump(mode="json", exclude={"acquired_at"}),
            "chunks": [
                chunk.model_dump(mode="json", exclude={"metadata": {"ingested_at"}})
                for chunk in chunks
            ],
        }
        entries.append(
            RegistryDocument(
                document_id=document.document_id,
                document_version=document.document_version,
                source_sha256=document.source_sha256,
                source_path=document.source_path,
                result_sha256=hash_json(result),
                chunk_ids=[c.chunk_id for c in chunks],
            )
        )
    data = {
        "schema_version": "1.0",
        "deduplication_version": "dedup-1.0",
        "scope": source.report.scope,
        "pipeline_version": source.report.pipeline_version,
        "config_sha256": source.report.source_config_sha256,
        "corpus_version": records.documents[0].corpus_version,
        "documents": [entry.model_dump(mode="json") for entry in entries],
        "file_aliases": [a.model_dump(mode="json") for a in scoped_aliases(source)],
    }
    return CorpusRegistry(**data, fingerprint=hash_json(data))


def registry_changes(current: CorpusRegistry | None, previous: CorpusRegistry | None):
    changes = {kind: [] for kind in CHANGE_TYPES}
    if current is None:
        return changes
    before = {d.document_id: d for d in previous.documents} if previous else {}
    after = {d.document_id: d for d in current.documents}
    for key in sorted(before.keys() | after.keys()):
        if key not in before:
            kind = "added"
        elif key not in after:
            kind = "removed"
        elif before[key].document_version != after[key].document_version:
            kind = "modified"
        elif before[key].result_sha256 != after[key].result_sha256:
            kind = "reprocessed"
        else:
            kind = "unchanged"
        changes[kind].append(key)
    return changes


def build_deduplicated(source: ChunkingBundle, previous: CorpusRegistry | None = None):
    if source.report.scope.get("page_number") is not None:
        raise ValueError("La fase 8 richiede documenti completi, senza --page")
    if previous and previous.scope != source.report.scope:
        raise ValueError("Scope del registro precedente diverso dalla fase corrente")
    ready = source.report.status == "ok" and source.report.originals_unchanged
    trace = []
    if ready:
        records, groups = deduplicate_records(source.records)
        replayed, _ = build_chunk_records(
            source.source, source.config, overlap_trace=trace
        )
        if replayed != source.records:
            raise ValueError("Traccia overlap diversa dai chunk sorgente")
        registry = registry_for(source, records)
    else:
        records = RecordSet(
            documents=source.records.documents,
            elements=source.records.elements,
            chunks=[],
        )
        groups, registry = [], None
    overlaps = [OverlapTrace.model_validate(item) for item in trace]
    source_rows = sum(len(t.rows) for t in source.source.tables)
    physical = sum(
        len(f.cells) for t in source.source.source.tables for f in t.fragments
    )
    removed = sum(len(g.duplicate_chunk_ids) for g in groups)
    report = DeduplicationReport(
        checked_at=datetime.now(UTC),
        scope=source.report.scope,
        pipeline_version=source.report.pipeline_version,
        config_sha256=source.report.source_config_sha256,
        document_count=len(records.documents),
        element_count=len(records.elements),
        excluded_element_count=sum(
            e.extraction_status == "excluded" for e in records.elements
        ),
        input_chunk_count=len(source.records.chunks),
        retained_chunk_count=len(records.chunks),
        duplicate_chunk_count=removed,
        unavailable_chunk_count=0 if ready else len(source.records.chunks),
        duplicate_group_count=len(groups),
        file_alias_count=len(scoped_aliases(source)),
        intentional_overlap_chunk_count=len(overlaps),
        intentional_overlap_tokens=sum(item.token_count for item in overlaps),
        table_count=len(source.source.tables),
        source_row_count=source_rows,
        retained_row_count=len(
            {key for c in records.chunks for key in c.source_row_ids}
        ),
        physical_cell_count=physical,
        fingerprint=registry.fingerprint if registry else None,
        changes=registry_changes(registry, previous),
        originals_unchanged=source.report.originals_unchanged,
        status="ok"
        if ready
        else "blocked"
        if not source.report.originals_unchanged
        else source.report.status,
        issues=[]
        if ready
        else [
            {
                "phase": "chunking",
                "code": "upstream_not_ready",
                "message": (
                    "Fonte incompleta: nessun chunk utilizzabile o registro aggiornato."
                ),
                "upstream_issues": [
                    issue.model_dump(mode="json") for issue in source.report.issues
                ],
            }
        ],
    )
    return records, groups, registry, overlaps, report


def create_deduplication_bundle(
    source: ChunkingBundle, previous: CorpusRegistry | None = None
):
    records, groups, registry, overlaps, report = build_deduplicated(source, previous)
    return DeduplicationBundle(
        source=source,
        previous_registry=previous,
        registry=registry,
        records=records,
        duplicates=groups,
        overlaps=overlaps,
        report=report,
    )


def load_previous_registry(root: Path, config: PipelineConfig, scope: dict):
    path = resolve_path(
        root,
        f"{config.directories.output}/deduplicated/"
        f"{report_scope_name(scope)}/registry.json",
    )
    if not path.exists():
        return None
    registry = CorpusRegistry.model_validate_json(path.read_text(encoding="utf-8"))
    if registry.scope != scope:
        raise ValueError("Registro precedente salvato nello scope errato")
    return registry
