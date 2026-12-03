"""Scrittura degli export immutabili e promozione atomica della versione corrente."""

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from final_workshop.ingestion.export import (
    EXPORT_SCHEMAS,
    TOKENIZER_ARTIFACT,
    tokenizer_snapshot,
    validate_export,
)
from final_workshop.ingestion.export_schemas import CurrentExport, ExportManifest
from final_workshop.ingestion.inventory import hash_file
from final_workshop.ingestion.quality import (
    _signed,
    baseline_for_report,
    should_write_baseline,
)
from final_workshop.ingestion.quality_schemas import QualityIssue
from final_workshop.reporting.artifacts import (
    dump,
    jsonl,
    output_path,
    write_json,
    write_text,
)
from final_workshop.reporting.quality import terminal_report


def export_readme(report, bundle) -> str:
    metrics = report.metrics
    documents = bundle.records.documents if bundle else []
    rows = "\n".join(
        f"- `{doc.document_id}`: {doc.page_count} pagine, "
        f"SHA-256 `{doc.source_sha256}`."
        for doc in documents
    )
    return f"""# Export della preparazione documentale

Scope: `{report.scope["document_id"] or "all"}`. Qualità: **{report.status}**.
PDF/pagine osservati: {metrics.observed_document_count}/{metrics.observed_page_count}.
Elementi informativi coperti:
{metrics.covered_element_count}/{metrics.eligible_element_count}.
Chunk utilizzabili: {metrics.usable_chunk_count};
evidenze: {metrics.evidence_case_passed}/{metrics.evidence_case_count}.

## Contenuti e provenienza

`records.json` e i tre JSONL contengono gli stessi documenti, elementi e chunk.
Gli elementi esclusi e problematici conservano stato e motivo;
i chunk sono utilizzabili.
`deduplication_bundle.json` conserva gli input intermedi, inventario delle pagine,
esclusioni, tabelle, righe, celle, correzioni e provenienze per il replay.
I percorsi work delle immagini/risposte sono tracce dell'elaborazione;
i contenuti necessari al replay sono incorporati nel bundle.
`manifest.json` registra configurazione, fonti attese, hash degli artefatti,
identità del risultato e baseline usata per il confronto.
`quality_evidence.json` contiene i casi utilizzati; `baseline.json` è la baseline
attiva nello scope, che può riferirsi a un'esecuzione precedente non comparabile.
Gli schemi sono in `schemas/`; `tokenizer-cache/` consente i controlli offline.

{rows}

## Verifica

Installare Python 3.12 e le dipendenze bloccate della soluzione con `uv sync --frozen`.
Su OneDrive, se gli hardlink sono rifiutati, usare `uv sync --frozen --link-mode=copy`.
Con l'ambiente preparato, si può spostare questa cartella e verificare senza PDF,
modelli OCR, cache globale del tokenizer o rete:

```powershell
municipal-assistant documents validate-export "<cartella-export>"
```

Per verificare anche i PDF, conservarne i percorsi relativi indicati nei record:

```powershell
municipal-assistant documents --root "<radice-corpus>" `
  validate-export "<cartella-export>" --check-sources
```

Exit: 0 accettato, 1 controlli falliti, 2 configurazione/argomenti/schema invalidi.
Il validatore controlla hash, record, riferimenti, token, tabelle ed evidenze con
gli input salvati; l'OCR non viene rieseguito.
Non è una nuova revisione manuale dei PDF.

## Riproduzione

Nel progetto completo, distribuire separatamente i PDF sotto la directory configurata.
Eseguire `uv sync --frozen`, `uv run --frozen python main.py documents prepare-ocr`
e preparare il tokenizer con
`uv run --frozen python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"`.
Questi prerequisiti possono richiedere rete. Poi eseguire
`uv run --frozen python main.py documents export` oppure aggiungere
`--document <document_id>` per una fonte completa.
La cache OCR è attiva; `--no-cache` forza l'inferenza.
La baseline si sostituisce con `--set-baseline` soltanto dopo l'accettazione.
Ogni tentativo ha una cartella propria; `current.json` indica l'ultimo accettato.

## Riuso

L12.3: hash e manifest; L13.2/L13.7: record, metadati e tabelle;
L13.6: orchestrazione ed export; L13.8: baseline.
Adattamenti: parser PDF reali, OCR locale, tokenizer esplicito, casi sulle fonti,
replay e pubblicazione atomica. La soluzione termina con questi dati validati.
"""


def publish_current(root, config, directory, manifest):
    """Il rename è l'unica modifica alla versione attiva, dopo tutti i controlli."""
    relative = directory.parent.parent.relative_to(root).as_posix()
    target = output_path(root, f"{relative}/current.json", config)
    if target.parent != directory.parent.parent:
        raise ValueError("Il puntatore corrente è rediretto fuori dallo scope")
    pointer = CurrentExport(
        run_id=manifest.run_id,
        scope=manifest.scope,
        run_path=f"runs/{manifest.run_id}",
        manifest_sha256=hash_file(directory / "manifest.json"),
        baseline_fingerprint=manifest.baseline_fingerprint,
    )
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=".current-",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(dump(pointer.model_dump(mode="json")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_export(
    root,
    config,
    directory,
    expected,
    inventory,
    bundle,
    cases,
    report,
    previous,
    *,
    set_baseline=False,
):
    base = directory.relative_to(root).as_posix()

    def target(name):
        path = output_path(root, f"{base}/{name}", config)
        if not path.is_relative_to(directory):
            raise ValueError("Artefatto rediretto fuori dall'esecuzione")
        return path

    baseline = (
        baseline_for_report(report)
        if should_write_baseline(report, previous, set_baseline=set_baseline)
        else previous
    )
    files = {
        "quality_report.json": dump(report.model_dump(mode="json")) + "\n",
        "quality.txt": terminal_report(report),
        "quality_evidence.json": dump(
            {
                "schema_version": "1.0",
                "cases": [case.model_dump(mode="json") for case in cases],
            }
        )
        + "\n",
        "README.md": export_readme(report, bundle),
        **{
            f"schemas/{name}.schema.json": dump(model.model_json_schema()) + "\n"
            for name, model in EXPORT_SCHEMAS.items()
        },
    }
    if baseline is not None:
        files["baseline.json"] = dump(baseline.model_dump(mode="json")) + "\n"
    if bundle is not None:
        files.update(
            {
                "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
                "deduplication_bundle.json": dump(bundle.model_dump(mode="json"))
                + "\n",
                **{
                    f"{name}.jsonl": jsonl(
                        record.model_dump(mode="json")
                        for record in getattr(bundle.records, name)
                    )
                    for name in ("documents", "elements", "chunks")
                },
            }
        )
        path = target(TOKENIZER_ARTIFACT)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(tokenizer_snapshot(config))
    for name, content in files.items():
        write_text(target(name), content)
    manifest = _signed(
        ExportManifest,
        run_id=directory.name,
        created_at=datetime.now(UTC),
        scope=report.scope,
        expected_manifest=expected,
        inventory=inventory,
        evidence_sha256=report.evidence_sha256,
        comparison_baseline=previous,
        quality_fingerprint=report.fingerprint,
        result_fingerprint=report.result_fingerprint,
        baseline_fingerprint=baseline.fingerprint if baseline else None,
        status=report.status,
        artifacts={
            name: hash_file(target(name))
            for name in sorted(set(files) | ({TOKENIZER_ARTIFACT} if bundle else set()))
        },
    )
    write_json(target("manifest.json"), manifest.model_dump(mode="json"))
    _, problems = validate_export(directory, source_root=root)
    if report.status == "ok":
        if problems:
            data = {
                name: getattr(manifest, name)
                for name in type(manifest).model_fields
                if name != "fingerprint"
            }
            data.update(
                status="blocked",
                issues=[
                    QualityIssue(
                        code="export_validation_failed", stage="export", message=problem
                    )
                    for problem in problems
                ],
            )
            manifest = _signed(ExportManifest, **data)
            write_json(target("manifest.json"), manifest.model_dump(mode="json"))
        else:
            publish_current(root, config, directory, manifest)
    return manifest, problems
