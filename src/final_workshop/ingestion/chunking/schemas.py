"""Contratti fase 7: chunking misurato, ripetibile e risolto sulla fase 6."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from final_workshop.ingestion.config import ChunkingConfig
from final_workshop.ingestion.extraction.normalization_schemas import NormalizationBundle
from final_workshop.ingestion.schemas import (
    Record,
    RecordSet,
    Sha256,
    check_utc,
)


class ChunkingIssue(Record):
    code: Literal[
        "document_not_ready",
        "element_not_usable",
        "context_too_large",
        "table_row_too_large",
        "table_cell_unresolved",
    ]
    document_id: str
    element_id: str | None = None
    row_id: str | None = None
    message: str


class ChunkingReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    chunking_version: Literal["chunk-1.0", "chunk-1.1"] = "chunk-1.0"
    checked_at: AwareDatetime
    scope: dict
    pipeline_version: str
    source_config_sha256: Sha256
    chunking_config_sha256: Sha256
    tokenizer: str
    tokenizer_library: Literal["tiktoken"]
    tokenizer_version: str
    target_tokens: Annotated[int, Field(gt=0)]
    max_tokens: Annotated[int, Field(gt=0)]
    overlap_tokens: Annotated[int, Field(ge=0)]
    input_element_count: Annotated[int, Field(ge=0)]
    eligible_element_count: Annotated[int, Field(ge=0)]
    chunked_element_count: Annotated[int, Field(ge=0)]
    skipped_element_count: Annotated[int, Field(ge=0)]
    chunk_count: Annotated[int, Field(ge=0)]
    table_count: Annotated[int, Field(ge=0)]
    table_chunk_count: Annotated[int, Field(ge=0)]
    source_row_count: Annotated[int, Field(ge=0)]
    chunked_row_count: Annotated[int, Field(ge=0)]
    token_min: Annotated[int, Field(gt=0)] | None
    token_max: Annotated[int, Field(gt=0)] | None
    token_mean: Annotated[float, Field(gt=0)] | None
    target_exceeded_count: Annotated[int, Field(ge=0)]
    token_distribution: dict[str, Annotated[int, Field(ge=0)]]
    document_statuses: dict[str, str]
    issues: list[ChunkingIssue]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    notes: list[str]

    @model_validator(mode="after")
    def internally_consistent(self) -> Self:
        check_utc(self.checked_at)
        if sum(self.token_distribution.values()) != self.chunk_count:
            raise ValueError("Distribuzione token incoerente con chunk_count")
        if (self.chunk_count == 0) != (self.token_min is None):
            raise ValueError("Statistiche token vuote incoerenti")
        if (self.chunk_count == 0) != (self.token_max is None):
            raise ValueError("Statistiche token massime incoerenti")
        if (self.chunk_count == 0) != (self.token_mean is None):
            raise ValueError("Statistiche token medie incoerenti")
        if self.chunked_element_count > self.eligible_element_count:
            raise ValueError("Elementi chunked oltre gli elementi idonei")
        if (
            self.skipped_element_count
            != self.input_element_count - self.chunked_element_count
        ):
            raise ValueError("Conteggio elementi saltati incoerente")
        if (
            self.chunked_row_count > self.source_row_count
            or self.table_chunk_count > self.chunk_count
        ):
            raise ValueError("Conteggio tabellare incoerente")
        return self


class ChunkingBundle(Record):
    source: NormalizationBundle
    config: ChunkingConfig
    records: RecordSet
    report: ChunkingReport

    @model_validator(mode="after")
    def verify_replayed_chunks(self) -> Self:
        from final_workshop.ingestion.chunking import (
            build_chunk_records,
            chunking_config_hash,
        )

        if self.report.scope != self.source.report.scope:
            raise ValueError("Scope chunk diverso dalla fonte normalizzata")
        if self.report.pipeline_version != self.source.report.pipeline_version:
            raise ValueError("Versione pipeline diversa dalla fonte")
        if self.report.source_config_sha256 != self.source.report.config_sha256:
            raise ValueError("Hash configurazione sorgente incoerente")
        if self.report.chunking_config_sha256 != chunking_config_hash(self.config):
            raise ValueError("Hash della configurazione chunking incoerente")
        if (
            self.report.tokenizer != self.config.tokenizer
            or self.report.tokenizer_version != self.config.tokenizer_version
        ):
            raise ValueError("Tokenizer diverso dalla configurazione")
        if (
            self.report.target_tokens,
            self.report.max_tokens,
            self.report.overlap_tokens,
        ) != (
            self.config.target_tokens,
            self.config.max_tokens,
            self.config.overlap_tokens,
        ):
            raise ValueError("Budget diverso dalla configurazione")
        records, report = build_chunk_records(self.source, self.config)
        if records != self.records:
            raise ValueError("Chunk o record diversi dalla costruzione deterministica")
        if report.model_dump(
            mode="json", exclude={"checked_at"}
        ) != self.report.model_dump(mode="json", exclude={"checked_at"}):
            raise ValueError("Metriche o anomalie del chunking alterate")
        tables = {table.table_id: table for table in self.source.tables}
        for chunk in self.records.chunks:
            if chunk.source_row_ids:
                if len(chunk.element_ids) != 1:
                    raise ValueError("Un chunk di righe cita una sola tabella")
                table = tables.get(chunk.element_ids[0])
                if table is None:
                    raise ValueError("Chunk tabellare senza tabella di origine")
                row_ids = {row.row_id for row in table.rows}
                if not set(chunk.source_row_ids).issubset(row_ids):
                    raise ValueError("source_row_ids non risolvibili nella tabella")
            elif chunk.metadata.element_type == "table":
                raise ValueError("Un chunk tabellare deve citare le proprie righe")
        return self
