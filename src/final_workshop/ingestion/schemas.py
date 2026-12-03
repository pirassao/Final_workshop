"""Contratti comuni: provenienza L13.2 e metadati L13.7, attach_metadata.

Gli esempi delle lezioni sono estesi con validazione degli stati, date
esplicite, pagine da 1 e riferimenti fra documenti, elementi e chunk.
"""

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from final_workshop.ingestion.config import NonEmpty, PositiveInt, relative_path

Identifier = Annotated[
    str, StringConstraints(min_length=1, pattern=r"^[a-z0-9][a-z0-9._-]*$")
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
PageNumbers = Annotated[list[PositiveInt], Field(min_length=1)]
Labels = Annotated[list[NonEmpty], Field(min_length=1)]
ElementType = Literal["text", "heading", "list", "table", "image", "boilerplate"]
ExtractionMethod = Literal["native", "ocr", "vision", "manual", "not_extracted"]
ExtractionStatus = Literal[
    "pending", "ok", "excluded", "empty", "needs_review", "extraction_failed"
]


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_json(value: dict) -> str:
    """Hash deterministico di dati/configurazione, indipendente dall'indentazione."""
    return hash_text(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    )


def check_pages(pages: list[int]) -> list[int]:
    if pages != sorted(set(pages)):
        raise ValueError("Le pagine devono essere ordinate, uniche e numerate da 1")
    return pages


def check_utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("Il timestamp deve essere UTC")
    return value


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)


class DateEvidence(Record):
    status: Literal["known", "unknown"]
    source: NonEmpty | None = None
    reason: NonEmpty | None = None

    @model_validator(mode="after")
    def explain_date(self) -> Self:
        if self.status == "known" and self.source is None:
            raise ValueError("Una data conosciuta richiede la sua fonte")
        if self.status == "unknown" and self.reason is None:
            raise ValueError("Una data sconosciuta richiede una motivazione")
        return self


class DateStatus(Record):
    published_at: DateEvidence
    updated_at: DateEvidence


class Document(Record):
    document_id: Identifier
    title: NonEmpty
    source_url: NonEmpty
    source_path: NonEmpty
    publisher: NonEmpty
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")]
    topic: NonEmpty
    audience: Labels
    geographic_scope: NonEmpty
    source_sha256: Sha256
    document_version: NonEmpty
    corpus_version: NonEmpty
    page_count: PositiveInt
    published_at: date | None
    updated_at: date | None
    acquired_at: AwareDatetime
    acquired_at_source: NonEmpty
    date_status: DateStatus
    status: Literal[
        "pending", "ok", "partial", "needs_review", "extraction_failed", "excluded"
    ]

    _relative_source = field_validator("source_path")(relative_path)
    _acquired_utc = field_validator("acquired_at")(check_utc)

    @field_validator("source_url")
    @classmethod
    def official_url(cls, value: str) -> str:
        from urllib.parse import urlsplit

        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or parts.hostname
            not in {"www.fife.gov.uk", "fife.gov.uk", "civic.latentia.example"}
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {None, 443}
            or not parts.path
        ):
            raise ValueError(
                "source_url deve essere un URL HTTPS ufficiale Fife Council "
                "o del corpus didattico civic.latentia.example"
            )
        return value

    @field_validator("published_at", "updated_at", mode="before")
    @classmethod
    def iso_date(cls, value: object) -> object:
        if value is None or (type(value) is date):
            return value
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Le date della fonte devono usare YYYY-MM-DD o null")
        return value

    @model_validator(mode="after")
    def validate_dates_and_version(self) -> Self:
        for field in ("published_at", "updated_at"):
            known = getattr(self, field) is not None
            evidence = getattr(self.date_status, field)
            if known != (evidence.status == "known"):
                raise ValueError(f"{field} non è coerente con date_status")
        if self.document_version != f"sha256:{self.source_sha256}":
            raise ValueError("document_version deve identificare l'hash dei byte PDF")
        return self


class TreatmentPlan(Record):
    native_text_pages: list[PositiveInt] = Field(default_factory=list)
    native_table_pages: list[PositiveInt] = Field(default_factory=list)
    image_text_pages: list[PositiveInt] = Field(default_factory=list)
    image_table_pages: list[PositiveInt] = Field(default_factory=list)
    footer_only_pages: list[PositiveInt] = Field(default_factory=list)
    decorative_visual_pages: list[PositiveInt] = Field(default_factory=list)
    notes: NonEmpty

    @model_validator(mode="after")
    def ordered_pages(self) -> Self:
        for key, pages in self.model_dump().items():
            if key != "notes":
                check_pages(pages)
        return self


class ExpectedDocument(Document):
    size_bytes: PositiveInt
    source_url_origin: NonEmpty
    treatment: TreatmentPlan

    @model_validator(mode="after")
    def valid_treatment_pages(self) -> Self:
        for key, pages in self.treatment.model_dump().items():
            if key != "notes" and any(page > self.page_count for page in pages):
                raise ValueError(f"{key} cita pagine fuori dal documento")
        return self


class ExpectedManifest(Record):
    schema_version: Literal["1.0"]
    corpus_version: NonEmpty
    expected_document_count: PositiveInt
    expected_page_count: PositiveInt
    documents: Annotated[list[ExpectedDocument], Field(min_length=1)]

    @model_validator(mode="after")
    def consistent_inventory(self) -> Self:
        unique_index(self.documents, "document_id")
        unique_index(self.documents, "source_path")
        if len(self.documents) != self.expected_document_count:
            raise ValueError("Il conteggio dei documenti attesi non coincide")
        if sum(doc.page_count for doc in self.documents) != self.expected_page_count:
            raise ValueError("Il conteggio delle pagine attese non coincide")
        if any(doc.corpus_version != self.corpus_version for doc in self.documents):
            raise ValueError("Le versioni del corpus non coincidono")
        return self


class BoundingBox(Record):
    page_number: PositiveInt
    coordinates: tuple[float, float, float, float]
    unit: Literal["pdf_points", "pixels"]

    @model_validator(mode="after")
    def valid_coordinates(self) -> Self:
        import math

        x0, y0, x1, y1 = self.coordinates
        if (
            not all(math.isfinite(v) and v >= 0 for v in self.coordinates)
            or x0 >= x1
            or y0 >= y1
        ):
            raise ValueError("bbox richiede coordinate finite x0 < x1, y0 < y1")
        return self


class SourceReference(Record):
    """Intervallo inclusivo di linee, numerate da 1 nel blocco dello step 2."""

    page_number: PositiveInt
    block_id: Identifier
    line_start: PositiveInt
    line_end: PositiveInt

    @model_validator(mode="after")
    def ordered_lines(self) -> Self:
        if self.line_end < self.line_start:
            raise ValueError("line_end deve essere >= line_start")
        return self


class OcrSourceReference(Record):
    page_number: PositiveInt
    region_id: Identifier
    line_ids: Annotated[list[Identifier], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_lines(self) -> Self:
        if len(self.line_ids) != len(set(self.line_ids)):
            raise ValueError("Riferimenti OCR duplicati")
        return self


class LinkReference(Record):
    link_id: Identifier
    page_number: PositiveInt
    bbox: BoundingBox
    label: str
    kind: Literal["uri", "internal", "unsupported", "label_only"]
    target: str | None = None
    target_page: PositiveInt | None = None
    xref: int | None = None
    status: Literal["resolved", "unresolved", "unassociated"]
    reason: NonEmpty | None = None

    @model_validator(mode="after")
    def consistent_target(self) -> Self:
        if self.bbox.page_number != self.page_number:
            raise ValueError("Link e bbox devono citare la stessa pagina")
        if self.status == "resolved":
            if self.kind == "uri" and not self.target:
                raise ValueError("Un link URI risolto richiede target")
            if self.kind == "internal" and self.target_page is None:
                raise ValueError("Un link interno risolto richiede target_page")
            if self.kind in {"unsupported", "label_only"}:
                raise ValueError("Questo tipo di link non può essere resolved")
        elif not self.reason:
            raise ValueError("Un link non risolto/associato richiede reason")
        return self


class MetadataEvidence(Record):
    field: Literal["topic", "audience", "geographic_scope"]
    origin: Literal["manifest", "section_annotation"]
    reference: NonEmpty
    reason: NonEmpty
    annotation_id: Identifier | None = None

    @model_validator(mode="after")
    def annotation_origin(self) -> Self:
        if (self.origin == "section_annotation") != (self.annotation_id is not None):
            raise ValueError("Evidenza di sezione richiede annotation_id")
        return self


class ElementMetadata(Record):
    topic: NonEmpty
    audience: Labels
    geographic_scope: NonEmpty
    evidence: Annotated[list[MetadataEvidence], Field(min_length=3, max_length=3)]

    @model_validator(mode="after")
    def complete_evidence(self) -> Self:
        if {e.field for e in self.evidence} != {
            "topic",
            "audience",
            "geographic_scope",
        }:
            raise ValueError("Ogni metadato richiede una sola evidenza")
        return self


class Element(Record):
    element_id: Identifier
    document_id: Identifier
    page_numbers: PageNumbers
    bbox: list[BoundingBox] = Field(default_factory=list)
    section_id: Identifier
    section_path: Labels
    element_type: ElementType
    text: str
    metadata: ElementMetadata | None = None
    raw_text: str | None = None
    headers: Annotated[list[str], Field(min_length=1)] | None = None
    rows: list[list[str | None]] | None = None
    extraction_method: ExtractionMethod
    extraction_status: ExtractionStatus
    exclusion_reason: NonEmpty | None = None
    review_notes: list[NonEmpty] = Field(default_factory=list)
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    reading_order: PositiveInt | None = None
    source_refs: list[SourceReference] = Field(default_factory=list)
    ocr_source_refs: list[OcrSourceReference] = Field(default_factory=list)
    heading_level: Annotated[int, Field(strict=True, ge=1, le=6)] | None = None
    list_id: Identifier | None = None
    list_marker: str | None = None
    list_level: PositiveInt | None = None
    links: list[LinkReference] = Field(default_factory=list)

    _ordered_pages = field_validator("page_numbers")(check_pages)

    @model_validator(mode="after")
    def validate_content_and_state(self) -> Self:
        if any(
            ref.page_number not in self.page_numbers for ref in self.ocr_source_refs
        ):
            raise ValueError("ocr_source_refs cita una pagina esterna all’elemento")
        if any(ref.page_number not in self.page_numbers for ref in self.source_refs):
            raise ValueError("source_refs cita una pagina esterna all'elemento")
        if any(link.page_number not in self.page_numbers for link in self.links):
            raise ValueError("links cita una pagina esterna all'elemento")
        if self.heading_level is not None and self.element_type != "heading":
            raise ValueError("heading_level è ammesso soltanto per heading")
        if (
            any(
                v is not None for v in (self.list_id, self.list_marker, self.list_level)
            )
            and self.element_type != "list"
        ):
            raise ValueError("Metadati elenco ammessi soltanto per list")
        if (self.list_id is None) != (self.list_level is None):
            raise ValueError("list_id e list_level devono essere presenti insieme")
        if any(box.page_number not in self.page_numbers for box in self.bbox):
            raise ValueError("bbox cita una pagina esterna all'elemento")
        if (self.extraction_status == "excluded") != (
            self.exclusion_reason is not None
        ):
            raise ValueError("exclusion_reason è obbligatorio soltanto per excluded")
        if self.extraction_status in {"needs_review", "extraction_failed"}:
            if not self.review_notes:
                raise ValueError("Fallimenti e revisioni richiedono review_notes")
        if self.element_type in {"image", "boilerplate"}:
            if self.extraction_status == "ok":
                raise ValueError(
                    "Immagini escluse/boilerplate non sono contenuto utilizzabile"
                )
        if self.element_type != "table" and (
            self.headers is not None or self.rows is not None
        ):
            raise ValueError("headers e rows sono ammessi soltanto per table")
        if self.extraction_status == "ok":
            if not self.text.strip() or self.extraction_method == "not_extracted":
                raise ValueError(
                    "Un elemento ok richiede testo e un metodo di estrazione"
                )
            if self.element_type == "table" and (not self.headers or not self.rows):
                raise ValueError("Una tabella ok richiede intestazioni e righe")
        if self.extraction_status == "empty" and (self.text.strip() or self.rows):
            raise ValueError("Un elemento empty non può contenere testo o righe")
        if self.rows is not None:
            if self.headers is None or any(
                len(row) != len(self.headers) for row in self.rows
            ):
                raise ValueError("Ogni riga deve avere una cella per intestazione")
            if self.extraction_status == "ok" and any(
                cell is None for row in self.rows for cell in row
            ):
                raise ValueError("Celle illeggibili (null) richiedono needs_review")
        return self


class ChunkMetadata(Record):
    document_id: Identifier
    document_version: NonEmpty
    corpus_version: NonEmpty
    source_sha256: Sha256
    source_url: NonEmpty
    source_path: NonEmpty
    publisher: NonEmpty
    page_numbers: PageNumbers
    section_id: Identifier
    section_path: Labels
    topic: NonEmpty
    audience: Labels
    geographic_scope: NonEmpty
    language: NonEmpty
    element_type: Literal["text", "heading", "list", "table", "mixed"]
    extraction_method: Literal["native", "ocr", "vision", "manual", "mixed"]
    extraction_status: Literal["ok"]
    ingested_at: AwareDatetime
    pipeline_version: NonEmpty
    config_sha256: Sha256

    _ordered_pages = field_validator("page_numbers")(check_pages)
    _relative_source = field_validator("source_path")(relative_path)
    _ingested_utc = field_validator("ingested_at")(check_utc)


def chunk_identifier(
    metadata: ChunkMetadata,
    content_hash: str,
    element_ids: list[str],
    source_row_ids: list[str] | None = None,
) -> str:
    """Identità di fonte/versione/configurazione/contenuto; timestamp escluso."""
    identity = metadata.model_dump(mode="json", exclude={"ingested_at"})
    identity.update(content_hash=content_hash, element_ids=element_ids)
    if source_row_ids:
        identity["source_row_ids"] = source_row_ids
    return "chunk-" + hash_json(identity)


class Chunk(Record):
    chunk_id: Identifier
    text: NonEmpty
    token_count: PositiveInt
    content_hash: Sha256
    element_ids: Annotated[list[Identifier], Field(min_length=1)]
    metadata: ChunkMetadata
    source_row_ids: list[Identifier] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_identity(self) -> Self:
        if len(self.element_ids) != len(set(self.element_ids)):
            raise ValueError("element_ids contiene duplicati")
        if self.content_hash != hash_text(self.text):
            raise ValueError("content_hash non corrisponde al testo UTF-8")
        if len(self.source_row_ids) != len(set(self.source_row_ids)):
            raise ValueError("source_row_ids contiene duplicati")
        if self.source_row_ids and self.metadata.element_type != "table":
            raise ValueError("source_row_ids ammessi soltanto nei chunk tabellari")
        if self.chunk_id != chunk_identifier(
            self.metadata, self.content_hash, self.element_ids, self.source_row_ids
        ):
            raise ValueError("chunk_id non corrisponde all'identità deterministica")
        return self


def unique_index(records: list, field: str) -> dict:
    index = {getattr(record, field): record for record in records}
    if len(index) != len(records):
        raise ValueError(f"Valori duplicati in {field}")
    return index


class RecordSet(Record):
    """Validazione congiunta: gli schemi singoli non risolvono riferimenti esterni."""

    documents: Annotated[list[Document], Field(min_length=1)]
    elements: list[Element]
    chunks: list[Chunk]

    @model_validator(mode="after")
    def resolve_references(self) -> Self:
        docs = unique_index(self.documents, "document_id")
        elements = unique_index(self.elements, "element_id")
        unique_index(self.chunks, "chunk_id")
        orders: set[tuple[str, int]] = set()
        for element in self.elements:
            if element.reading_order is not None:
                key = (element.document_id, element.reading_order)
                if key in orders:
                    raise ValueError("reading_order duplicato nel documento")
                orders.add(key)
            doc = docs.get(element.document_id)
            if doc is None:
                raise ValueError(f"Documento inesistente: {element.document_id}")
            if any(page > doc.page_count for page in element.page_numbers):
                raise ValueError(f"Pagina inesistente: {element.element_id}")
            if element.metadata:
                for evidence in element.metadata.evidence:
                    if evidence.origin == "manifest" and (
                        getattr(element.metadata, evidence.field)
                        != getattr(doc, evidence.field)
                    ):
                        raise ValueError("Metadato ereditato diverso dal documento")
        for chunk in self.chunks:
            meta = chunk.metadata
            doc = docs.get(meta.document_id)
            if doc is None:
                raise ValueError(f"Documento inesistente: {meta.document_id}")
            if doc.status in {"excluded", "extraction_failed", "needs_review"}:
                raise ValueError(
                    "Un documento bloccato non può fornire chunk utilizzabili"
                )
            for field in (
                "document_version",
                "corpus_version",
                "source_sha256",
                "source_url",
                "source_path",
                "publisher",
                "language",
            ):
                if getattr(meta, field) != getattr(doc, field):
                    raise ValueError(f"Metadato {field} non coerente con la fonte")
            source_elements = []
            for element_id in chunk.element_ids:
                element = elements.get(element_id)
                if element is None:
                    raise ValueError(f"Elemento inesistente: {element_id}")
                if element.document_id != doc.document_id:
                    raise ValueError("Un chunk cita un elemento di un altro documento")
                if element.extraction_status != "ok":
                    raise ValueError("Un chunk cita un elemento non utilizzabile")
                if (
                    element.section_id != meta.section_id
                    or element.section_path != meta.section_path
                    or (
                        meta.element_type != "mixed"
                        and element.element_type != meta.element_type
                    )
                ):
                    raise ValueError("Sezione o tipo non coerente con gli elementi")
                if not set(meta.page_numbers).intersection(element.page_numbers):
                    raise ValueError(
                        "Un elemento citato non contribuisce alle pagine del chunk"
                    )
                source_elements.append(element)
            source_types = {element.element_type for element in source_elements}
            expected_type = (
                next(iter(source_types)) if len(source_types) == 1 else "mixed"
            )
            if meta.element_type != expected_type:
                raise ValueError("Tipo del chunk non coerente con gli elementi")
            for field in ("topic", "audience", "geographic_scope"):
                for element in source_elements:
                    effective = element.metadata or doc
                    if getattr(meta, field) != getattr(effective, field):
                        raise ValueError(f"Metadato {field} non coerente con la fonte")
            source_pages = {page for e in source_elements for page in e.page_numbers}
            if not set(meta.page_numbers).issubset(source_pages):
                raise ValueError("Le pagine del chunk non hanno elementi di origine")
            methods = {e.extraction_method for e in source_elements}
            expected_method = next(iter(methods)) if len(methods) == 1 else "mixed"
            if meta.extraction_method != expected_method:
                raise ValueError("Metodo del chunk non coerente con gli elementi")
        return self
