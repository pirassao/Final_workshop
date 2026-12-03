"""Artefatti e riepilogo della qualità, con la politica esplicita della baseline."""

from final_workshop.ingestion.quality import (
    baseline_for_report,
    should_write_baseline,
)
from final_workshop.reporting.artifacts import (
    output_path,
    write_json,
    write_text,
)


def save_quality(root, config, report, previous_baseline, *, set_baseline=False):
    base = f"{config.directories.output}/quality/all"
    report_path = output_path(root, f"{base}/quality_report.json", config)
    text_path = output_path(root, f"{base}/quality.txt", config)
    write_json(report_path, report.model_dump(mode="json"))
    write_text(text_path, terminal_report(report))
    updated = should_write_baseline(
        report, previous_baseline, set_baseline=set_baseline
    )
    if updated:
        write_json(
            output_path(root, f"{base}/baseline.json", config),
            baseline_for_report(report).model_dump(mode="json"),
        )
    return report_path, text_path, updated


def terminal_report(report) -> str:
    metrics = report.metrics
    lines = [
        "STEP 9 — Qualità e baseline",
        f"Stato: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Documenti: {metrics.observed_document_count}/"
        f"{metrics.expected_document_count}; "
        f"pagine: {metrics.observed_page_count}/{metrics.expected_page_count}",
        f"Elementi coperti: {metrics.covered_element_count}/"
        f"{metrics.eligible_element_count}; "
        f"chunk: {metrics.usable_chunk_count}; metadati: "
        f"{metrics.metadata_complete_chunk_count}/{metrics.usable_chunk_count}",
        f"Token min/media/max: {metrics.token_min}/"
        f"{metrics.token_mean}/{metrics.token_max}",
        f"Evidenze: {metrics.evidence_case_passed}/{metrics.evidence_case_count}; "
        f"fallite: {metrics.evidence_case_failed}; "
        f"non eseguite: {metrics.evidence_case_not_run}",
        f"Duplicati residui: {metrics.exact_duplicates_remaining}; "
        f"baseline: {report.baseline_comparison.status}",
    ]
    for check in report.checks:
        lines.append(f"[{check.status}] {check.check_id}: {check.description}")
        for issue in check.issues:
            location = " ".join(
                str(value)
                for value in (
                    issue.document_id,
                    issue.source_path,
                    issue.page_numbers or None,
                    issue.element_id,
                    issue.chunk_id,
                )
                if value is not None
            )
            lines.append(f"  {issue.stage}/{issue.code} {location}: {issue.message}")
    return "\n".join(lines) + "\n"
