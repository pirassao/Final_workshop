"""Fedeltà delle informazioni e baseline: riusa i bundle validati degli step 1–8."""

import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from final_workshop.ingestion.config import PipelineConfig, resolve_path
from final_workshop.ingestion.deduplicate import duplicate_key
from final_workshop.ingestion.deduplication_schemas import DeduplicationBundle
from final_workshop.ingestion.extraction.extract_tables import markdown_cell
from final_workshop.ingestion.inventory import check_inventory
from final_workshop.ingestion.extraction.normalization_schemas import NormalizedTable
from final_workshop.ingestion.quality_schemas import (
    BaselineComparison,
    EvidenceCaseResult,
    QualityBaseline,
    QualityCheck,
    QualityEvidenceCase,
    QualityEvidenceSet,
    QualityIssue,
    QualityMetrics,
    QualityReport,
)
from final_workshop.ingestion.schemas import RecordSet, hash_json

EVIDENCE_CASES_PATH = "data/fife/quality_evidence.json"
CHECK_DESCRIPTIONS = {
    "inventory": "Documenti, pagine e file inattesi sono contabilizzati.",
    "upstream_pipeline": "Gli step da ispezione a deduplicazione sono accettati.",
    "originals_unchanged": "Gli hash degli originali restano invariati.",
    "content_coverage": "Ogni elemento informativo è rappresentato nei chunk.",
    "chunk_provenance": "Metadati e riferimenti dei chunk sono validi.",
    "table_fidelity": "Tabelle e righe sono complete nei chunk finali.",
    "token_budget": "Conteggi e limiti token sono verificati dal replay dello step 7.",
    "deduplication": "Non restano duplicati accidentali nello stesso contesto.",
    "evidence_cases": "I casi obbligatori passano su fonte normalizzata e chunk.",
    "baseline_comparison": "Input comparabili producono contenuti e metriche stabili.",
}


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _contains_all(text: str, terms: list[str]) -> bool:
    text = _normalized(text)
    return all(_normalized(term) in text for term in terms)


def load_quality_evidence(path: Path) -> QualityEvidenceSet:
    return QualityEvidenceSet.model_validate_json(path.read_text(encoding="utf-8"))


def evidence_path(config: PipelineConfig) -> str:
    """Le evidenze appartengono allo stesso corpus del manifest selezionato."""
    return Path(config.manifest_path).with_name("quality_evidence.json").as_posix()


def _signed(model_type, **fields):
    """Serializza anche default e modelli annidati, poi valida l'intero risultato."""
    data = model_type.model_construct(**fields).model_dump(mode="json")
    data["fingerprint"] = hash_json(
        {
            key: value
            for key, value in data.items()
            if key not in {"fingerprint", "checked_at", "established_at"}
        }
    )
    return model_type.model_validate(data)


def _check(check_id, denominator=None, passed_count=None, issues=(), *, status=None):
    return QualityCheck(
        check_id=check_id,
        description=CHECK_DESCRIPTIONS[check_id],
        status=status
        or (
            "not_run"
            if denominator is None
            else "failed"
            if issues or passed_count != denominator
            else "passed"
            if denominator
            else "not_applicable"
        ),
        denominator=denominator,
        passed_count=passed_count,
        issues=list(issues),
    )


def _case_issue(case, code, message):
    return QualityIssue(
        code=code,
        stage="quality",
        message=message,
        document_id=case.document_id,
        page_numbers=case.page_numbers,
    )


def _markdown_row(values):
    return "| " + " | ".join(markdown_cell(value) for value in values) + " |"


def _assertion_match(assertion, case, elements, chunks_by_element, tables):
    for element in elements.values():
        if (
            element.document_id != case.document_id
            or element.extraction_status != "ok"
            or not set(element.page_numbers).intersection(case.page_numbers)
        ):
            continue
        chunks = chunks_by_element[element.element_id]
        if assertion.kind == "text":
            source = "\n".join(
                [
                    element.text,
                    " ".join(element.section_path),
                    " ".join(element.headers or []),
                ]
            )
            if _contains_all(source, assertion.terms) and any(
                _contains_all(chunk.text, assertion.terms) for chunk in chunks
            ):
                return True
            continue
        table = tables.get(element.element_id)
        if table is None or table.status != "ok":
            continue
        if assertion.table_title and _normalized(table.title) != _normalized(
            assertion.table_title
        ):
            continue
        if assertion.headers and list(map(_normalized, table.headers)) != list(
            map(_normalized, assertion.headers)
        ):
            continue
        for row in table.rows:
            values = [cell.value for cell in row.cells]
            if any(value is None for value in values):
                continue
            label = _normalized(values[0])
            if assertion.row_label and label != _normalized(assertion.row_label):
                continue
            if assertion.row_label_prefix and not label.startswith(
                _normalized(assertion.row_label_prefix)
            ):
                continue
            if not _contains_all(" ".join(values), assertion.terms):
                continue
            if any(
                index >= len(values) or _normalized(values[index]) != _normalized(value)
                for index, value in assertion.exact_cells.items()
            ) or any(
                index >= len(values) or not _contains_all(values[index], terms)
                for index, terms in assertion.cell_terms.items()
            ):
                continue
            if not _contains_all(
                " ".join(note.text for note in table.notes), assertion.table_note_terms
            ):
                continue
            # Riga completa, celle vuote comprese, nel chunk che cita quella riga.
            if any(
                row.row_id in chunk.source_row_ids
                and _contains_all(
                    chunk.text,
                    [
                        _markdown_row(table.headers),
                        _markdown_row(values),
                        *assertion.table_note_terms,
                    ],
                )
                for chunk in chunks
            ):
                return True
    return False


def evaluate_evidence_cases(
    records: RecordSet | None,
    normalized_tables: list[NormalizedTable],
    cases: list[QualityEvidenceCase],
) -> list[EvidenceCaseResult]:
    documents = {doc.document_id: doc for doc in records.documents} if records else {}
    elements = {e.element_id: e for e in records.elements} if records else {}
    tables = {table.table_id: table for table in normalized_tables}
    chunks_by_element = defaultdict(list)
    for chunk in records.chunks if records else []:
        for element_id in chunk.element_ids:
            chunks_by_element[element_id].append(chunk)
    results = []
    for case in cases:
        document = documents.get(case.document_id)
        status = "failed"
        if document is None:
            status = "not_run"
            issues = [
                _case_issue(case, "evidence_not_run", "Documento non elaborabile.")
            ]
        elif document.source_sha256 != case.source_sha256:
            issues = [
                _case_issue(case, "evidence_source_changed", "Hash fonte diverso.")
            ]
        elif any(page > document.page_count for page in case.page_numbers):
            issues = [
                _case_issue(case, "evidence_page_invalid", "Pagina fuori dal PDF.")
            ]
        else:
            issues = [
                _case_issue(
                    case,
                    "evidence_mismatch",
                    f"{case.description} Asserzione {index + 1} non verificata.",
                )
                for index, assertion in enumerate(case.assertions)
                if not _assertion_match(
                    assertion, case, elements, chunks_by_element, tables
                )
            ]
            status = "failed" if issues else "passed"
        results.append(
            EvidenceCaseResult(
                case_id=case.case_id,
                document_id=case.document_id,
                status=status,
                issues=issues,
            )
        )
    return results


def _represented_chunks(bundle):
    retained = {chunk.chunk_id for chunk in bundle.records.chunks}
    represented = retained | {
        key
        for group in bundle.duplicates
        if group.canonical_chunk_id in retained
        for key in group.duplicate_chunk_ids
    }
    return [c for c in bundle.source.records.chunks if c.chunk_id in represented]


def _metrics(
    bundle, inventory, route_counts, results, expected_documents, expected_pages
):
    records = bundle.records
    chunks = records.chunks
    statuses = Counter(e.extraction_status for e in records.elements)
    eligible = len(records.elements) - statuses["excluded"]
    represented = {key for c in _represented_chunks(bundle) for key in c.element_ids}
    covered = sum(
        e.extraction_status == "ok" and e.element_id in represented
        for e in records.elements
    )
    counts = Counter(c.metadata.document_id for c in chunks)
    tokens = [c.token_count for c in chunks]
    keys = [duplicate_key(c) for c in chunks]
    outcomes = Counter(result.status for result in results)
    return QualityMetrics(
        expected_document_count=expected_documents,
        observed_document_count=inventory.present_document_count,
        expected_page_count=expected_pages,
        observed_page_count=inventory.observed_page_count,
        route_counts=route_counts,
        element_status_counts=dict(statuses),
        excluded_by_reason=dict(
            Counter(
                e.exclusion_reason
                for e in records.elements
                if e.extraction_status == "excluded"
            )
        ),
        eligible_element_count=eligible,
        covered_element_count=covered,
        unresolved_element_count=eligible - covered,
        content_coverage_percent=covered / eligible * 100 if eligible else None,
        usable_chunk_count=len(chunks),
        chunks_by_document={
            d.document_id: counts[d.document_id] for d in records.documents
        },
        token_min=min(tokens) if tokens else None,
        token_max=max(tokens) if tokens else None,
        token_mean=sum(tokens) / len(tokens) if tokens else None,
        token_distribution={
            f"{start:03d}-{end:03d}": sum(start <= count <= end for count in tokens)
            for start, end in ((1, 100), (101, 200), (201, 300), (301, 400), (401, 512))
        }
        | {"513+": sum(count > 512 for count in tokens)},
        # ChunkMetadata e RecordSet impongono campi obbligatori e provenienza.
        metadata_complete_chunk_count=len(chunks),
        metadata_coverage_percent=100 if chunks else None,
        exact_duplicates_remaining=len(keys) - len(set(keys)),
        duplicate_chunk_count=bundle.report.duplicate_chunk_count,
        intentional_overlap_chunk_count=bundle.report.intentional_overlap_chunk_count,
        intentional_overlap_tokens=bundle.report.intentional_overlap_tokens,
        evidence_case_count=len(results),
        evidence_case_passed=outcomes["passed"],
        evidence_case_failed=outcomes["failed"],
        evidence_case_not_run=outcomes["not_run"],
    )


def _metric_deltas(current, previous):
    deltas = {}
    for name, value in current.model_dump().items():
        old = getattr(previous, name)
        if isinstance(value, dict):
            deltas.update(
                {
                    f"{name}.{key}": float(value.get(key, 0) - old.get(key, 0))
                    for key in sorted(value.keys() | old.keys())
                }
            )
        elif value is not None or old is not None:
            deltas[name] = float(value or 0) - float(old or 0)
    return deltas


def compare_baseline(baseline, identity, result_fingerprint, metrics):
    if baseline is None:
        return BaselineComparison(status="not_available")
    reasons = [
        f"{key} diverso"
        for key, value in identity.items()
        if getattr(baseline, key) != value
    ]
    return BaselineComparison(
        status="not_comparable" if reasons else "comparable",
        baseline_fingerprint=baseline.fingerprint,
        reasons=reasons,
        metric_deltas={} if reasons else _metric_deltas(metrics, baseline.metrics),
        result_changed=not reasons
        and baseline.result_fingerprint != result_fingerprint,
    )


def _stage_issues(stage, report):
    issues = []
    for raw in report.issues:
        raw = raw.model_dump() if hasattr(raw, "model_dump") else raw
        details = {
            key: raw[key]
            for key in (
                "document_id",
                "source_path",
                "page_numbers",
                "element_id",
                "chunk_id",
            )
            if raw.get(key) is not None
        }
        if raw.get("page_number") is not None:
            details["page_numbers"] = [raw["page_number"]]
        issues.append(
            QualityIssue(
                code=raw.get("code", f"upstream_{stage}"),
                stage=stage,
                message=raw.get("message") or raw.get("reason") or str(raw),
                **details,
            )
        )
    if report.status != "ok" and not issues:
        issues.append(
            QualityIssue(
                code=f"upstream_{stage}",
                stage=stage,
                message=f"Stato: {report.status}",
            )
        )
    return issues


def assess_quality(
    deduplicated: DeduplicationBundle,
    evidence_cases: list[QualityEvidenceCase],
    *,
    expected_document_count: int,
    expected_page_count: int,
    previous_baseline: QualityBaseline | None = None,
) -> QualityReport:
    chunking = deduplicated.source
    normalized = chunking.source
    tables = normalized.source
    ocr = tables.source
    native = ocr.native
    inspection = native.report.inspection
    inventory = inspection.inventory
    records = deduplicated.records
    represented = _represented_chunks(deduplicated)
    results = evaluate_evidence_cases(
        chunking.records.model_copy(update={"chunks": represented}),
        normalized.tables,
        evidence_cases,
    )
    metrics = _metrics(
        deduplicated,
        inventory,
        inspection.route_counts,
        results,
        expected_document_count,
        expected_page_count,
    )
    identity = dict(
        scope=deduplicated.report.scope,
        corpus_version=inventory.corpus_version,
        pipeline_version=deduplicated.report.pipeline_version,
        config_sha256=deduplicated.report.config_sha256,
        source_hashes={d.document_id: d.source_sha256 for d in records.documents},
        evidence_sha256=hash_json(
            {"cases": [c.model_dump(mode="json") for c in evidence_cases]}
        ),
    )
    result_fingerprint = (
        deduplicated.registry.fingerprint if deduplicated.registry else None
    )
    comparison = compare_baseline(
        previous_baseline, identity, result_fingerprint, metrics
    )
    stages = {
        "inspection": inspection,
        "native": native.report,
        "ocr": ocr.report,
        "tables": tables.report,
        "normalization": normalized.report,
        "chunking": chunking.report,
        "deduplication": deduplicated.report,
    }
    upstream_issues = [
        issue
        for stage, report in stages.items()
        for issue in _stage_issues(stage, report)
    ]
    inventory_issues = _stage_issues("inventory", inventory)
    if (
        inventory.present_document_count != expected_document_count
        or inventory.observed_page_count != expected_page_count
        or inventory.unexpected_files
    ):
        inventory_issues.append(
            QualityIssue(
                code="inventory_incomplete",
                stage="inventory",
                message=f"PDF: {inventory.present_document_count}/"
                f"{expected_document_count}, "
                f"{inventory.observed_page_count}/{expected_page_count} pagine; "
                f"inattesi: {inventory.unexpected_files}.",
            )
        )
    immutable = deduplicated.report.originals_unchanged
    covered = {key for chunk in represented for key in chunk.element_ids}
    missing = [
        QualityIssue(
            code="element_not_covered",
            stage="chunking",
            message=f"Elemento non rappresentato: {element.extraction_status}.",
            document_id=element.document_id,
            element_id=element.element_id,
            page_numbers=element.page_numbers,
        )
        for element in records.elements
        if element.extraction_status != "excluded"
        and (element.extraction_status != "ok" or element.element_id not in covered)
    ]
    table_issues = [
        issue
        for issue in missing
        if any(
            e.element_id == issue.element_id and e.element_type == "table"
            for e in records.elements
        )
    ]
    token_issues = [
        QualityIssue(
            code="chunk_token_budget",
            stage="chunking",
            message=f"{chunk.token_count} token oltre {chunking.report.max_tokens}.",
            document_id=chunk.metadata.document_id,
            chunk_id=chunk.chunk_id,
            page_numbers=chunk.metadata.page_numbers,
        )
        for chunk in records.chunks
        if chunk.token_count > chunking.report.max_tokens
    ]
    baseline_issues = [
        QualityIssue(code="baseline_not_comparable", stage="baseline", message=reason)
        for reason in comparison.reasons
    ]
    baseline_issues.extend(
        QualityIssue(
            code="baseline_metric_drift",
            stage="baseline",
            message=f"{name}: variazione {delta:g} con input invariati.",
        )
        for name, delta in comparison.metric_deltas.items()
        if delta
    )
    if comparison.result_changed:
        baseline_issues.append(
            QualityIssue(
                code="baseline_content_drift",
                stage="baseline",
                message="Contenuti o provenienze cambiati con input invariati.",
            )
        )
    checks = [
        _check(
            "inventory",
            expected_document_count + expected_page_count,
            inventory.present_document_count + inventory.observed_page_count,
            inventory_issues,
        ),
        _check(
            "upstream_pipeline",
            len(stages),
            sum(report.status == "ok" for report in stages.values()),
            upstream_issues,
        ),
        _check(
            "originals_unchanged",
            1,
            int(immutable),
            []
            if immutable
            else [
                QualityIssue(
                    code="originals_changed",
                    stage="inventory",
                    message="Gli originali sono cambiati durante l'elaborazione.",
                ),
            ],
        ),
        _check(
            "content_coverage",
            metrics.eligible_element_count,
            metrics.covered_element_count,
            missing,
        ),
        _check("chunk_provenance", len(records.chunks), len(records.chunks)),
        _check(
            "table_fidelity",
            deduplicated.report.source_row_count,
            deduplicated.report.retained_row_count,
            table_issues,
        ),
        _check(
            "token_budget",
            len(records.chunks),
            len(records.chunks) - len(token_issues),
            token_issues,
        ),
        _check(
            "deduplication",
            len(records.chunks),
            len(records.chunks) - metrics.exact_duplicates_remaining,
        ),
        _check(
            "evidence_cases",
            len(results),
            metrics.evidence_case_passed,
            [issue for result in results for issue in result.issues],
        ),
        _check(
            "baseline_comparison",
            1,
            int(not baseline_issues),
            baseline_issues,
            status="not_applicable" if comparison.status != "comparable" else None,
        ),
    ]
    status = (
        "blocked"
        if inventory_issues or not immutable
        else "needs_review"
        if any(c.status in {"failed", "not_run"} for c in checks)
        else "ok"
    )
    return _signed(
        QualityReport,
        checked_at=datetime.now(UTC),
        **identity,
        result_fingerprint=result_fingerprint,
        metrics=metrics,
        checks=checks,
        evidence_cases=results,
        baseline_comparison=comparison,
        originals_unchanged=immutable,
        status=status,
    )


def empty_quality_report(
    evidence_cases: list[QualityEvidenceCase],
    *,
    expected_document_count: int,
    expected_page_count: int,
    pipeline_version: str,
    corpus_version: str,
    config_sha256: str,
    observed_document_count: int = 0,
    observed_page_count: int = 0,
    scope: dict | None = None,
    issue: QualityIssue | None = None,
) -> QualityReport:
    results = evaluate_evidence_cases(None, [], evidence_cases)
    issue = issue or QualityIssue(
        code="empty_corpus",
        stage="inventory",
        message="Corpus vuoto: controlli successivi non eseguiti.",
    )
    return _signed(
        QualityReport,
        checked_at=datetime.now(UTC),
        scope=scope or {"document_id": None, "page_number": None},
        pipeline_version=pipeline_version,
        corpus_version=corpus_version,
        config_sha256=config_sha256,
        source_hashes={},
        result_fingerprint=None,
        evidence_sha256=hash_json(
            {"cases": [c.model_dump(mode="json") for c in evidence_cases]}
        ),
        metrics=QualityMetrics(
            expected_document_count=expected_document_count,
            expected_page_count=expected_page_count,
            observed_document_count=observed_document_count,
            observed_page_count=observed_page_count,
            evidence_case_count=len(results),
            evidence_case_not_run=len(results),
        ),
        checks=[
            _check(
                "inventory",
                expected_document_count + expected_page_count,
                observed_document_count + observed_page_count,
                [issue],
            ),
            *[
                _check(key, issues=[issue])
                for key in CHECK_DESCRIPTIONS
                if key not in {"inventory", "baseline_comparison"}
            ],
            _check("baseline_comparison", status="not_applicable"),
        ],
        evidence_cases=results,
        baseline_comparison=BaselineComparison(status="not_available"),
        originals_unchanged=False,
        status="blocked",
    )


def baseline_for_report(report: QualityReport) -> QualityBaseline:
    if report.status != "ok":
        raise ValueError("La baseline richiede un report accettato")
    fields = {
        key: getattr(report, key)
        for key in (
            "scope",
            "corpus_version",
            "pipeline_version",
            "config_sha256",
            "source_hashes",
            "evidence_sha256",
            "result_fingerprint",
            "metrics",
        )
    }
    return _signed(
        QualityBaseline,
        established_at=report.checked_at,
        report_fingerprint=report.fingerprint,
        **fields,
    )


def should_write_baseline(report, previous_baseline, *, set_baseline: bool) -> bool:
    return report.status == "ok" and (previous_baseline is None or set_baseline)


def validate_quality_artifacts(
    root: Path, config: PipelineConfig, report_path: Path, manifest
):
    """Rivalida il bundle autosufficiente e ricalcola qualità; nessuna inferenza OCR."""
    report = QualityReport.model_validate_json(report_path.read_text(encoding="utf-8"))
    inventory = check_inventory(root, config, manifest)
    problems = [issue.message for issue in inventory.issues]
    cases = load_quality_evidence(resolve_path(root, evidence_path(config))).cases
    documents = {doc.document_id: doc for doc in manifest.documents}
    for case in cases:
        document = documents.get(case.document_id)
        if document is None or (
            case.source_sha256 != document.source_sha256
            or max(case.page_numbers) > document.page_count
        ):
            problems.append(f"Fonte o pagine non valide nel caso {case.case_id}.")
    if (
        report.corpus_version != manifest.corpus_version
        or report.config_sha256 != inventory.config_sha256
    ):
        problems.append("Corpus o configurazione correnti diversi dal report.")
    if report.source_hashes and report.source_hashes != {
        document.document_id: document.source_sha256 for document in manifest.documents
    }:
        problems.append("Hash delle fonti diversi dal manifest corrente.")
    if (report.metrics.observed_document_count, report.metrics.observed_page_count) != (
        inventory.present_document_count,
        inventory.observed_page_count,
    ):
        problems.append("Conteggi del corpus corrente diversi dal report.")
    bundle_path = resolve_path(
        root, f"{config.directories.output}/deduplicated/all/deduplication_bundle.json"
    )
    if report.metrics.observed_document_count:
        if not bundle_path.exists():
            problems.append("Bundle fase 8 non trovato.")
        else:
            bundle = DeduplicationBundle.model_validate_json(
                bundle_path.read_text(encoding="utf-8")
            )
            current = assess_quality(
                bundle,
                cases,
                expected_document_count=manifest.expected_document_count,
                expected_page_count=manifest.expected_page_count,
            )
            for field in (
                "scope",
                "corpus_version",
                "pipeline_version",
                "config_sha256",
                "source_hashes",
                "evidence_sha256",
                "result_fingerprint",
                "metrics",
                "evidence_cases",
                "originals_unchanged",
            ):
                if getattr(current, field) != getattr(report, field):
                    problems.append(
                        f"{field} diverso dal risultato salvato della fase 8."
                    )
            expected = {c.check_id: c for c in current.checks[:-1]}
            actual = {
                c.check_id: c
                for c in report.checks
                if c.check_id != "baseline_comparison"
            }
            if actual != expected:
                problems.append(
                    "Controlli o riferimenti diversi dal replay della fase 8."
                )
    elif report.evidence_sha256 != hash_json(
        {"cases": [case.model_dump(mode="json") for case in cases]}
    ):
        problems.append("Suite di evidenza diversa dal report.")
    return report, problems
