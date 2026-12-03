"""Contratti fase 6: sorgente immutata, trasformazioni riproducibili e metadati."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from final_workshop.ingestion.config import NonEmpty
from final_workshop.ingestion.schemas import (
    Identifier,
    Labels,
    Record,
    RecordSet,
    Sha256,
    check_utc,
    hash_json,
)
from final_workshop.ingestion.extraction.table_schemas import (
    TableBundle,
    TableNote,
    TableRow,
)


class MetadataOverride(Record):
    topic: NonEmpty | None = None
    audience: Labels | None = None
    geographic_scope: NonEmpty | None = None

    @model_validator(mode="after")
    def not_empty(self) -> Self:
        if not self.model_dump(exclude_none=True):
            raise ValueError("Precisazione dei metadati vuota")
        return self


class NormalizationAnnotation(Record):
    annotation_id: Identifier
    document_id: Identifier
    source_sha256: Sha256
    element_id: Identifier | None = None
    section_id: Identifier | None = None
    action: Literal["replace", "exclude", "keep", "metadata"]
    field: NonEmpty = "text"
    expected_text: str
    replacement: str | None = None
    metadata: MetadataOverride | None = None
    reason: NonEmpty
    evidence: NonEmpty

    @model_validator(mode="after")
    def appropriate_target(self) -> Self:
        if self.action == "metadata":
            if not self.section_id or self.element_id or not self.metadata:
                raise ValueError("metadata richiede section_id e precisazioni")
            if self.field != "text" or self.replacement is not None:
                raise ValueError("Annotazione metadati con sostituzione testuale")
        else:
            if not self.element_id or self.section_id or self.metadata:
                raise ValueError("La pulizia richiede un elemento preciso")
            if self.action == "replace" and self.replacement is None:
                raise ValueError("replace richiede replacement")
            if self.action != "replace" and (
                self.field != "text" or self.replacement is not None
            ):
                raise ValueError("keep/exclude si applicano all'intero elemento")
        return self


class NormalizationAnnotationSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    annotations: list[NormalizationAnnotation] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_ids(self) -> Self:
        ids = [a.annotation_id for a in self.annotations]
        if len(ids) != len(set(ids)):
            raise ValueError("annotation_id duplicato")
        return self


class Transformation(Record):
    transformation_id: Identifier
    element_id: Identifier
    field: NonEmpty
    before: str | list | dict | None
    after: str | list | dict | None
    rule: NonEmpty
    annotation_id: Identifier | None = None
    reason: NonEmpty

    @model_validator(mode="after")
    def deterministic_identity(self) -> Self:
        identity = self.model_dump(exclude={"transformation_id"})
        if self.transformation_id != "normalization." + hash_json(identity)[:24]:
            raise ValueError("Identità trasformazione incoerente")
        return self


class NormalizedTable(Record):
    """Valori logici normalizzati; le celle fisiche rimangono in source."""

    table_id: Identifier
    document_id: Identifier
    title: NonEmpty
    title_origin: Literal["source", "technical"]
    headers: list[str]
    header_origin: Literal["source", "generated", "unresolved"]
    header_cell_ids: list[list[Identifier]]
    rows: list[TableRow]
    notes: list[TableNote]
    markdown: str
    status: Literal["ok", "needs_review", "extraction_failed"]


class NormalizationReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    normalization_version: Literal["normalize-1.0"] = "normalize-1.0"
    checked_at: AwareDatetime
    annotations_sha256: Sha256
    config_sha256: Sha256
    pipeline_version: NonEmpty
    manifest_path: NonEmpty
    scope: dict
    page_count: Annotated[int, Field(ge=0)]
    element_count: Annotated[int, Field(ge=0)]
    element_counts: dict[str, int]
    table_count: Annotated[int, Field(ge=0)]
    row_count: Annotated[int, Field(ge=0)]
    source_cell_count: Annotated[int, Field(ge=0)]
    transformation_count: Annotated[int, Field(ge=0)]
    document_statuses: dict[str, str]
    issues: list[dict]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    notes: list[str]

    @model_validator(mode="after")
    def utc_timestamp(self) -> Self:
        check_utc(self.checked_at)
        return self


class NormalizationBundle(Record):
    source: TableBundle
    annotations: NormalizationAnnotationSet
    report: NormalizationReport
    records: RecordSet
    tables: list[NormalizedTable]
    transformations: list[Transformation]

    @model_validator(mode="after")
    def verify_transformation_chain(self) -> Self:
        from final_workshop.ingestion.extraction.normalize import (
            normalization_metrics,
            normalize_records,
        )

        if self.report.annotations_sha256 != hash_json(
            self.annotations.model_dump(mode="json")
        ):
            raise ValueError("Hash annotazioni incoerente")
        if set(self.report.scope) != {"document_id", "page_number"}:
            raise ValueError("Campi dello scope normalizzazione invalidi")
        if self.source.report.scope.get("page_number") is not None:
            raise ValueError(
                "Fonte normalizzazione filtrata prima del documento completo"
            )
        if self.report.scope.get("document_id") != self.source.report.scope.get(
            "document_id"
        ):
            raise ValueError("Documento dello scope diverso dalla fonte")
        page_number = self.report.scope.get("page_number")
        if page_number is not None and (
            type(page_number) is not int
            or not self.report.scope.get("document_id")
            or len(self.source.records.documents) != 1
            or not 1 <= page_number <= self.source.records.documents[0].page_count
        ):
            raise ValueError("Scope pagina invalido")
        expected = normalize_records(
            self.source,
            self.annotations,
            manifest_path=self.report.manifest_path,
            page_number=self.report.scope.get("page_number"),
        )
        records, tables, transformations, issues = expected
        if self.records != records or self.tables != tables:
            raise ValueError("Record normalizzati diversi dalle trasformazioni ammesse")
        if self.transformations != transformations:
            raise ValueError("Registro trasformazioni incompleto o alterato")
        if any(issue not in self.report.issues for issue in issues):
            raise ValueError("Anomalie della normalizzazione perse")
        metrics = normalization_metrics(self.source, records, tables, transformations)
        for field, value in metrics.items():
            if getattr(self.report, field) != value:
                raise ValueError(f"Conteggio incoerente: {field}")
        blocked = (
            not self.report.originals_unchanged
            or self.source.report.status == "blocked"
            or any(
                i.get("code") in {"annotations_changed", "source_changed"}
                for i in self.report.issues
            )
        )
        expected_status = (
            "blocked"
            if blocked
            else "needs_review"
            if self.report.issues
            or self.source.report.status != "ok"
            or any(
                d.status != "ok" and d.status != "excluded" for d in records.documents
            )
            else "ok"
        )
        if self.report.status != expected_status:
            raise ValueError("Stato complessivo normalizzazione incoerente")
        if self.records.chunks:
            raise ValueError("La fase 6 non produce chunk")
        return self


def report_timestamp() -> datetime:
    from datetime import UTC

    return datetime.now(UTC)
