"""Fase 8: deduplicazione esatta e registro locale verificabile."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, field_validator, model_validator

from final_workshop.ingestion.chunking.schemas import ChunkingBundle
from final_workshop.ingestion.inventory import FileAlias
from final_workshop.ingestion.schemas import (
    Identifier,
    NonEmpty,
    Record,
    RecordSet,
    Sha256,
    check_utc,
    hash_json,
    relative_path,
)

Count = Annotated[int, Field(strict=True, ge=0)]


class DuplicateChunkGroup(Record):
    canonical_chunk_id: Identifier
    duplicate_chunk_ids: list[Identifier] = Field(min_length=1)


class OverlapTrace(Record):
    previous_chunk_id: Identifier
    chunk_id: Identifier
    text: str
    token_count: Annotated[int, Field(strict=True, gt=0)]
    element_ids: list[Identifier] = Field(min_length=1)


class RegistryDocument(Record):
    document_id: Identifier
    document_version: NonEmpty
    source_sha256: Sha256
    source_path: str
    result_sha256: Sha256
    chunk_ids: list[Identifier]

    @field_validator("source_path")
    @classmethod
    def validate_source_path(cls, value: str) -> str:
        return relative_path(value)


class CorpusRegistry(Record):
    schema_version: Literal["1.0"] = "1.0"
    deduplication_version: Literal["dedup-1.0"] = "dedup-1.0"
    scope: dict
    pipeline_version: NonEmpty
    config_sha256: Sha256
    corpus_version: NonEmpty
    documents: list[RegistryDocument]
    file_aliases: list[FileAlias]
    fingerprint: Sha256

    @model_validator(mode="after")
    def verify_fingerprint(self) -> Self:
        if self.scope.get("page_number") is not None:
            raise ValueError("Il registro richiede documenti completi")
        ids = [d.document_id for d in self.documents]
        chunks = [key for d in self.documents for key in d.chunk_ids]
        if len(set(ids)) != len(ids) or len(set(chunks)) != len(chunks):
            raise ValueError("Identificativi duplicati nel registro")
        for document in self.documents:
            if document.document_version != f"sha256:{document.source_sha256}":
                raise ValueError("Versione PDF incoerente nel registro")
        if self.fingerprint != hash_json(
            self.model_dump(mode="json", exclude={"fingerprint"})
        ):
            raise ValueError("Fingerprint del registro incoerente")
        return self


class DeduplicationReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    deduplication_version: Literal["dedup-1.0"] = "dedup-1.0"
    checked_at: AwareDatetime
    scope: dict
    pipeline_version: NonEmpty
    config_sha256: Sha256
    document_count: Count
    element_count: Count
    excluded_element_count: Count
    input_chunk_count: Count
    retained_chunk_count: Count
    duplicate_chunk_count: Count
    unavailable_chunk_count: Count
    duplicate_group_count: Count
    file_alias_count: Count
    intentional_overlap_chunk_count: Count
    intentional_overlap_tokens: Count
    table_count: Count
    source_row_count: Count
    retained_row_count: Count
    physical_cell_count: Count
    fingerprint: Sha256 | None
    changes: dict[str, list[Identifier]]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    issues: list[dict]

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        check_utc(self.checked_at)
        if self.input_chunk_count != (
            self.retained_chunk_count
            + self.duplicate_chunk_count
            + self.unavailable_chunk_count
        ):
            raise ValueError("Conteggio chunk incoerente")
        return self


class DeduplicationBundle(Record):
    source: ChunkingBundle
    previous_registry: CorpusRegistry | None = None
    registry: CorpusRegistry | None
    records: RecordSet
    duplicates: list[DuplicateChunkGroup]
    overlaps: list[OverlapTrace]
    report: DeduplicationReport

    @model_validator(mode="after")
    def verify_replay(self) -> Self:
        from final_workshop.ingestion.deduplicate import build_deduplicated

        records, groups, registry, overlaps, report = build_deduplicated(
            self.source, self.previous_registry
        )
        if (records, groups, registry, overlaps) != (
            self.records,
            self.duplicates,
            self.registry,
            self.overlaps,
        ):
            raise ValueError(
                "Deduplicazione, provenienze o registro diversi dal replay"
            )
        if report.model_dump(
            mode="json", exclude={"checked_at"}
        ) != self.report.model_dump(mode="json", exclude={"checked_at"}):
            raise ValueError("Metriche o cambiamenti diversi dal replay")
        return self
