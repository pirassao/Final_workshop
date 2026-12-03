"""Contratti intermedi dello step 3: fonti grezze, revisioni e copertura."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from final_workshop.ingestion.config import NonEmpty, PositiveInt
from final_workshop.ingestion.extraction.inspection_schemas import (
    InspectionReport,
    PageInspection,
)
from final_workshop.ingestion.schemas import (
    Identifier,
    LinkReference,
    Record,
    RecordSet,
    Sha256,
    SourceReference,
)


class StructureSegment(Record):
    source_refs: Annotated[list[SourceReference], Field(min_length=1)]
    element_type: Literal["text", "heading", "list"]
    heading_level: Annotated[int, Field(strict=True, ge=1, le=6)] | None = None
    list_id: Identifier | None = None
    list_marker: str | None = None
    list_level: PositiveInt | None = None

    @model_validator(mode="after")
    def metadata_for_type(self) -> Self:
        if (self.element_type == "heading") != (self.heading_level is not None):
            raise ValueError("Un segmento heading richiede heading_level")
        if self.element_type != "list" and any(
            x is not None for x in (self.list_id, self.list_marker, self.list_level)
        ):
            raise ValueError("Metadati elenco soltanto per list")
        return self


class TableReview(Record):
    candidate_id: Identifier
    bbox: Annotated[list[float], Field(min_length=4, max_length=4)]
    classification: Literal["table", "not_table"]
    reason: NonEmpty


class NativeAnnotation(Record):
    document_id: Identifier
    source_sha256: Sha256
    page_number: PositiveInt
    reason: NonEmpty
    evidence: NonEmpty
    segments: list[StructureSegment] = Field(default_factory=list)
    # Permutazione completa delle linee informative, prima della segmentazione.
    line_order: list[Identifier] | None = None
    tables: list[TableReview] = Field(default_factory=list)


class NativeAnnotationSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    annotations: list[NativeAnnotation] = Field(default_factory=list)


class NativePageResult(Record):
    document_id: Identifier
    page_number: PositiveInt
    inspection: PageInspection
    lines: list[dict]
    element_ids: list[Identifier]
    links: list[LinkReference]
    raw_links: list[dict]
    table_reviews: list[dict]
    deferred_regions: list[dict]
    issues: list[dict]
    native_status: Literal[
        "ok", "deferred", "excluded", "needs_review", "extraction_failed"
    ]
    layout: list[dict]
    coverage: dict[str, int]


class NativeExtractionReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    extraction_version: NonEmpty
    checked_at: NonEmpty
    engine: NonEmpty
    engine_version: NonEmpty
    annotations_sha256: Sha256
    inspection: InspectionReport
    scope: dict
    page_count: int
    element_counts: dict[str, int]
    deferred_counts: dict[str, int]
    document_statuses: dict[str, str]
    issues: list[dict]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    notes: list[str]


class NativeBundle(Record):
    report: NativeExtractionReport
    records: RecordSet
    pages: list[NativePageResult]

    @model_validator(mode="after")
    def resolve_lines_and_coverage(self) -> Self:
        elements = {e.element_id: e for e in self.records.elements}
        line_index = {}
        for page in self.pages:
            key = (page.document_id, page.page_number)
            if key in line_index:
                raise ValueError("Pagina nativa duplicata")
            line_index[key] = {line["line_id"]: line for line in page.lines}
            if len(line_index[key]) != len(page.lines):
                raise ValueError("Linea sorgente duplicata")
            if (page.inspection.document_id, page.inspection.page_number) != key:
                raise ValueError("Osservazione di una pagina diversa")
            if len(set(page.element_ids)) != len(page.element_ids):
                raise ValueError("Riferimenti elemento duplicati nella pagina")
            for element_id in page.element_ids:
                element = elements.get(element_id)
                if element is None or element.document_id != page.document_id:
                    raise ValueError("Riferimento elemento della pagina non valido")
                if page.page_number not in element.page_numbers:
                    raise ValueError("Elemento estraneo alla pagina")
            if page.coverage != {
                "informative_lines": len(page.lines),
                "assigned_lines": sum(
                    ref.line_end - ref.line_start + 1
                    for eid in page.element_ids
                    for ref in elements[eid].source_refs
                    if ref.page_number == page.page_number
                ),
            }:
                raise ValueError("Contatori di copertura incoerenti")
        owners = {}
        for element in self.records.elements:
            source_text = []
            for ref in element.source_refs:
                key = (element.document_id, ref.page_number)
                lines = line_index.get(key)
                if lines is None:
                    raise ValueError("Pagina sorgente non risolvibile")
                for number in range(ref.line_start, ref.line_end + 1):
                    line_id = f"{ref.block_id}.l{number}"
                    if line_id not in lines:
                        raise ValueError("Linea sorgente non risolvibile")
                    owner_key = (*key, line_id)
                    if owner_key in owners:
                        raise ValueError("Linea informativa duplicata negli elementi")
                    owners[owner_key] = element.element_id
                    source_text.append(lines[line_id]["text"])
                page = next(
                    p for p in self.pages if (p.document_id, p.page_number) == key
                )
                if element.element_id not in page.element_ids:
                    raise ValueError("Elemento assente dai riferimenti di pagina")
            if element.raw_text != "\n".join(source_text):
                raise ValueError("Testo grezzo incoerente con le linee sorgente")
        for key, lines in line_index.items():
            if any((*key, line_id) not in owners for line_id in lines):
                raise ValueError("Linea informativa persa nell'estrazione")
        return self
