"""Fase 9: contratti per evidenze, qualità e baseline."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from final_workshop.ingestion.schemas import (
    Identifier,
    NonEmpty,
    Record,
    Sha256,
    check_pages,
    check_utc,
    hash_json,
)

Count = Annotated[int, Field(strict=True, ge=0)]


class TextEvidenceAssertion(Record):
    kind: Literal["text"] = "text"
    terms: Annotated[list[NonEmpty], Field(min_length=1)]


class TableRowEvidenceAssertion(Record):
    kind: Literal["table_row"] = "table_row"
    table_title: NonEmpty | None = None
    row_label: NonEmpty | None = None
    row_label_prefix: NonEmpty | None = None
    terms: list[NonEmpty] = Field(default_factory=list)
    headers: list[NonEmpty] = Field(default_factory=list)
    exact_cells: dict[Annotated[int, Field(ge=0)], str] = Field(default_factory=dict)
    cell_terms: dict[Annotated[int, Field(ge=0)], list[NonEmpty]] = Field(
        default_factory=dict
    )
    table_note_terms: list[NonEmpty] = Field(default_factory=list)

    @model_validator(mode="after")
    def has_row_expectations(self) -> Self:
        if self.row_label and self.row_label_prefix:
            raise ValueError("Usare un solo criterio per l'etichetta della riga")
        if not (
            self.terms or self.exact_cells or self.cell_terms or self.table_note_terms
        ):
            raise ValueError("Una verifica tabellare richiede valori attesi")
        return self


EvidenceAssertion = Annotated[
    TextEvidenceAssertion | TableRowEvidenceAssertion,
    Field(discriminator="kind"),
]


class QualityEvidenceCase(Record):
    case_id: Identifier
    document_id: Identifier
    source_sha256: Sha256
    page_numbers: Annotated[list[int], Field(min_length=1)]
    description: NonEmpty
    assertions: Annotated[list[EvidenceAssertion], Field(min_length=1)]

    @model_validator(mode="after")
    def ordered_pages(self) -> Self:
        check_pages(self.page_numbers)
        return self


class QualityEvidenceSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    cases: Annotated[list[QualityEvidenceCase], Field(min_length=15, max_length=20)]

    @model_validator(mode="after")
    def unique_cases(self) -> Self:
        ids = [case.case_id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case_id duplicato nei casi di qualità")
        return self


CheckStatus = Literal["passed", "failed", "not_run", "not_applicable"]


class QualityIssue(Record):
    code: Identifier
    stage: NonEmpty
    message: NonEmpty
    document_id: Identifier | None = None
    source_path: NonEmpty | None = None
    page_numbers: list[int] = Field(default_factory=list)
    element_id: Identifier | None = None
    chunk_id: Identifier | None = None


class QualityCheck(Record):
    check_id: Identifier
    description: NonEmpty
    status: CheckStatus
    denominator: Count | None = None
    passed_count: Count | None = None
    issues: list[QualityIssue] = Field(default_factory=list)


class EvidenceCaseResult(Record):
    case_id: Identifier
    document_id: Identifier
    status: CheckStatus
    issues: list[QualityIssue] = Field(default_factory=list)


class QualityMetrics(Record):
    expected_document_count: Count
    observed_document_count: Count = 0
    expected_page_count: Count
    observed_page_count: Count = 0
    route_counts: dict[str, Count] = Field(default_factory=dict)
    element_status_counts: dict[str, Count] = Field(default_factory=dict)
    excluded_by_reason: dict[str, Count] = Field(default_factory=dict)
    eligible_element_count: Count = 0
    covered_element_count: Count = 0
    unresolved_element_count: Count = 0
    content_coverage_percent: Annotated[float, Field(ge=0, le=100)] | None = None
    usable_chunk_count: Count = 0
    chunks_by_document: dict[str, Count] = Field(default_factory=dict)
    token_min: Count | None = None
    token_max: Count | None = None
    token_mean: Annotated[float, Field(ge=0)] | None = None
    token_distribution: dict[str, Count] = Field(default_factory=dict)
    metadata_complete_chunk_count: Count = 0
    metadata_coverage_percent: Annotated[float, Field(ge=0, le=100)] | None = None
    exact_duplicates_remaining: Count = 0
    duplicate_chunk_count: Count = 0
    intentional_overlap_chunk_count: Count = 0
    intentional_overlap_tokens: Count = 0
    evidence_case_count: Count = 0
    evidence_case_passed: Count = 0
    evidence_case_failed: Count = 0
    evidence_case_not_run: Count = 0

    @model_validator(mode="after")
    def consistent_metrics(self) -> Self:
        if (
            self.covered_element_count + self.unresolved_element_count
            != self.eligible_element_count
        ):
            raise ValueError("Conteggi di copertura incoerenti")
        if self.metadata_complete_chunk_count > self.usable_chunk_count:
            raise ValueError("Chunk con metadati completi oltre i chunk utilizzabili")
        if (
            self.evidence_case_passed
            + self.evidence_case_failed
            + self.evidence_case_not_run
            != self.evidence_case_count
        ):
            raise ValueError("Conteggi dei casi di evidenza incoerenti")
        if (self.usable_chunk_count == 0) != (self.token_min is None):
            raise ValueError("Minimo token incoerente con i chunk")
        if (self.usable_chunk_count == 0) != (self.token_max is None):
            raise ValueError("Massimo token incoerente con i chunk")
        if (self.usable_chunk_count == 0) != (self.token_mean is None):
            raise ValueError("Media token incoerente con i chunk")
        if (
            self.token_min is not None
            and self.token_max is not None
            and self.token_min > self.token_max
        ):
            raise ValueError("Intervallo token incoerente")
        if sum(self.chunks_by_document.values()) != self.usable_chunk_count:
            raise ValueError("Conteggio chunk per documento incoerente")
        if sum(self.token_distribution.values()) != self.usable_chunk_count:
            raise ValueError("Distribuzione token incoerente con i chunk")
        return self


class BaselineComparison(Record):
    status: Literal["not_available", "comparable", "not_comparable"]
    baseline_fingerprint: Sha256 | None = None
    reasons: list[NonEmpty] = Field(default_factory=list)
    metric_deltas: dict[str, float] = Field(default_factory=dict)
    result_changed: bool = False

    @model_validator(mode="after")
    def fingerprint_matches_status(self) -> Self:
        if (self.status == "not_available") != (self.baseline_fingerprint is None):
            raise ValueError(
                "Fingerprint baseline incoerente con lo stato del confronto"
            )
        return self


class QualityBaseline(Record):
    schema_version: Literal["1.0"] = "1.0"
    baseline_version: Literal["quality-baseline-1.0"] = "quality-baseline-1.0"
    established_at: AwareDatetime
    scope: dict
    corpus_version: NonEmpty
    pipeline_version: NonEmpty
    config_sha256: Sha256
    source_hashes: dict[Identifier, Sha256]
    evidence_sha256: Sha256
    result_fingerprint: Sha256 | None
    metrics: QualityMetrics
    report_fingerprint: Sha256
    fingerprint: Sha256

    @model_validator(mode="after")
    def verify_fingerprint(self) -> Self:
        check_utc(self.established_at)
        expected = hash_json(
            self.model_dump(mode="json", exclude={"fingerprint", "established_at"})
        )
        if self.fingerprint != expected:
            raise ValueError("Fingerprint della baseline incoerente")
        return self


class QualityReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    quality_version: Literal["quality-1.0"] = "quality-1.0"
    checked_at: AwareDatetime
    scope: dict
    corpus_version: NonEmpty
    pipeline_version: NonEmpty
    config_sha256: Sha256
    source_hashes: dict[Identifier, Sha256]
    evidence_sha256: Sha256
    result_fingerprint: Sha256 | None
    metrics: QualityMetrics
    checks: Annotated[list[QualityCheck], Field(min_length=1)]
    evidence_cases: Annotated[list[EvidenceCaseResult], Field(min_length=1)]
    baseline_comparison: BaselineComparison
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    fingerprint: Sha256

    @model_validator(mode="after")
    def verify_report(self) -> Self:
        check_utc(self.checked_at)
        expected = hash_json(
            self.model_dump(mode="json", exclude={"checked_at", "fingerprint"})
        )
        if self.fingerprint != expected:
            raise ValueError("Fingerprint del report qualità incoerente")
        if self.status == "ok" and (
            any(
                check.status not in {"passed", "not_applicable"}
                for check in self.checks
            )
            or any(case.status != "passed" for case in self.evidence_cases)
            or not self.originals_unchanged
        ):
            raise ValueError("Report ok con verifiche o originali non accettati")
        return self
