"""Comandi offline degli step 1–10; eseguire dalla radice della repository."""

import argparse
import sys
import webbrowser
from pathlib import Path

from final_workshop.ingestion.config import (
    PipelineConfig,
    load_config,
    resolve_path,
)
from final_workshop.ingestion.extraction.extract_native import extract_native_corpus
from final_workshop.ingestion.extraction.inspection import inspect_corpus
from final_workshop.ingestion.extraction.inspection_schemas import (
    AnnotationSet,
    InspectionReport,
    PageInspection,
)
from final_workshop.ingestion.inventory import (
    FileAlias,
    InventoryReport,
    check_inventory,
    load_manifest,
)
from final_workshop.ingestion.extraction.native_schemas import (
    NativeAnnotationSet,
    NativeBundle,
    NativeExtractionReport,
    NativePageResult,
)
from final_workshop.ingestion.schemas import (
    Chunk,
    Document,
    Element,
    ExpectedManifest,
    RecordSet,
)
from final_workshop.reporting.artifacts import output_path, write_json
from final_workshop.reporting.inspection import save_inspection, terminal_report
from final_workshop.reporting.native import (
    save_native,
)
from final_workshop.reporting.native import (
    terminal_report as native_terminal_report,
)


def load_records(path: Path) -> RecordSet:
    return RecordSet.model_validate_json(path.read_text(encoding="utf-8"))


def add_page_options(
    command: argparse.ArgumentParser, *, include_page: bool = True
) -> None:
    command.add_argument("--document", help="document_id del manifest (default: tutti)")
    if include_page:
        command.add_argument(
            "--page", type=int, help="Pagina da 1; richiede --document"
        )
    command.add_argument("--dpi", type=int, help="Rendering 72–600 DPI (default: 300)")
    command.add_argument(
        "--no-render", action="store_true", help="Solo dati, senza PNG"
    )
    command.add_argument(
        "--summary", action="store_true", help="Terminale sintetico; file completi"
    )
    command.add_argument(
        "--open", action="store_true", help="Apri la galleria nel browser"
    )


def present_report(text: str, gallery_path: Path, *, open_browser: bool) -> None:
    print(text, end="")
    print(f"Galleria: {gallery_path}")
    print(f"Output completo: {gallery_path.parent}")
    if open_browser and not webbrowser.open(gallery_path.as_uri()):
        print("Apertura browser non disponibile; aprire index.html manualmente.")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog=f"{Path(sys.argv[0]).name} documents",
        description="Preparazione documentale: step 1–10",
    )
    result.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Radice del pacchetto; default: directory corrente",
    )
    result.add_argument("--config", default="config/latentia-document-preparation.json")
    commands = result.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check", help="Verifica corpus, configurazione ed esempi"
    )
    check.add_argument("--report", help="Percorso relativo dentro output")
    validate = commands.add_parser(
        "validate-records", help="Valida record e riferimenti"
    )
    validate.add_argument(
        "path", nargs="?", help="JSON relativo alla radice del pacchetto"
    )
    export = commands.add_parser("export-schemas", help="Esporta gli schemi JSON")
    export.add_argument("--output", help="Directory relativa dentro output")
    inspect = commands.add_parser(
        "inspect", help="Ispeziona pagine/immagini e mostra tutti i dati estratti"
    )
    add_page_options(inspect)
    native = commands.add_parser(
        "extract-native", help="Estrai ordine, struttura e link nativi"
    )
    add_page_options(native)
    commands.add_parser("prepare-ocr", help="Scarica e verifica i modelli RapidOCR CPU")
    ocr = commands.add_parser(
        "extract-ocr", help="Estrai testo inglese e coordinate dai ritagli OCR"
    )
    add_page_options(ocr)
    ocr.add_argument(
        "--no-cache",
        action="store_true",
        help="Ripeti OCR senza leggere/scrivere la cache",
    )
    validate_ocr = commands.add_parser(
        "validate-ocr", help="Valida bundle OCR, fonti e copertura"
    )
    validate_ocr.add_argument("path", help="JSON bundle relativo alla radice")
    tables = commands.add_parser(
        "extract-tables", help="Ricostruisci celle, continuazioni e Markdown"
    )
    add_page_options(tables)
    tables.add_argument(
        "--no-cache", action="store_true", help="Ripeti OCR senza cache"
    )
    validate_tables = commands.add_parser(
        "validate-tables", help="Valida celle, fonti e continuazioni"
    )
    validate_tables.add_argument("path", help="Bundle tabellare relativo alla radice")
    normalize = commands.add_parser(
        "normalize", help="Pulisci gli elementi e arricchisci i metadati"
    )
    add_page_options(normalize)
    normalize.add_argument(
        "--no-cache", action="store_true", help="Ripeti OCR senza cache"
    )
    validate_normalized = commands.add_parser(
        "validate-normalized", help="Valida fonti, metadati e trasformazioni"
    )
    validate_normalized.add_argument(
        "path", help="Bundle normalizzato relativo alla radice"
    )
    chunk = commands.add_parser(
        "chunk", help="Costruisci chunk con tokenizer e fonti verificabili"
    )
    add_page_options(chunk)
    chunk.add_argument("--no-cache", action="store_true", help="Ripeti OCR senza cache")
    validate_chunks = commands.add_parser(
        "validate-chunks", help="Valida conteggi, metadati e riferimenti dei chunk"
    )
    validate_chunks.add_argument("path", help="Bundle dei chunk relativo alla radice")
    deduplicate = commands.add_parser(
        "deduplicate", help="Deduplica esattamente e registra versioni"
    )
    add_page_options(deduplicate, include_page=False)
    deduplicate.add_argument(
        "--no-cache", action="store_true", help="Ripeti OCR senza cache"
    )
    validate_deduplicated = commands.add_parser(
        "validate-deduplicated", help="Valida deduplicazione e registro"
    )
    validate_deduplicated.add_argument(
        "path", help="Bundle fase 8 relativo alla radice"
    )
    quality = commands.add_parser(
        "quality", help="Riesegue la pipeline completa e misura la qualità del corpus"
    )
    quality.add_argument(
        "--no-cache",
        action="store_true",
        help="Riesegue OCR senza leggere/scrivere la cache",
    )
    quality.add_argument(
        "--set-baseline",
        action="store_true",
        help="Sostituisce la baseline soltanto se il report è accettato",
    )
    validate_quality = commands.add_parser(
        "validate-quality", help="Valida report qualità e riferimenti salvati senza OCR"
    )
    validate_quality.add_argument(
        "path", help="quality_report.json relativo alla radice"
    )
    final_export = commands.add_parser(
        "export", help="Esegue le fasi 1–10 e pubblica soltanto l'export accettato"
    )
    final_export.add_argument(
        "--document", help="document_id del manifest; default: corpus completo"
    )
    final_export.add_argument(
        "--no-cache", action="store_true", help="Ripeti OCR senza cache"
    )
    final_export.add_argument(
        "--set-baseline",
        action="store_true",
        help="Sostituisce la baseline dello scope solo dopo accettazione",
    )
    validate_export = commands.add_parser(
        "validate-export",
        help="Verifica una cartella export o current.json senza OCR/rete",
    )
    validate_export.add_argument(
        "path",
        type=Path,
        help="Cartella dell'esecuzione o current.json, anche assoluti",
    )
    validate_export.add_argument(
        "--check-sources",
        action="store_true",
        help="Verifica anche i PDF e gli alias sotto --root",
    )
    return result


def _deduplicate_current(root, config, manifest, **options):
    from final_workshop.ingestion.chunking import create_chunking_bundle
    from final_workshop.ingestion.deduplicate import (
        create_deduplication_bundle,
        load_previous_registry,
    )
    from final_workshop.ingestion.extraction.normalize import normalize_corpus
    from final_workshop.reporting.chunking import save_chunks
    from final_workshop.reporting.deduplication import save_deduplicated
    from final_workshop.reporting.normalization import save_normalized

    normalized = normalize_corpus(root, config, manifest, **options)
    source = create_chunking_bundle(normalized, config.chunking)
    previous = load_previous_registry(root, config, source.report.scope)
    bundle = create_deduplication_bundle(source, previous)
    save_normalized(root, config, normalized)
    save_chunks(root, config, source)
    return bundle, save_deduplicated(root, config, bundle)


def main(argv: list[str] | None = None) -> int:
    # UTF-8 anche per help/errori e terminali Windows reindirizzati.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "validate-export":
            from final_workshop.ingestion.export import validate_export

            path = (
                args.path
                if args.path.is_absolute()
                else resolve_path(root, args.path.as_posix())
            )
            manifest, problems = validate_export(
                path, source_root=root if args.check_sources else None
            )
            print(
                f"Export {manifest.run_id} ({manifest.status}): "
                f"{len(problems)} problemi"
            )
            for problem in problems:
                print(f"[export-validation] {problem}")
            return 0 if not problems else 1
        config = load_config(resolve_path(root, args.config))
        config.resolve_directories(root)
        if args.command == "prepare-ocr":
            from final_workshop.ingestion.extraction.ocr_backend import prepare_models

            prepared = prepare_models(root, config)
            print(
                f"RapidOCR {prepared['engine_version']}: tre modelli verificati "
                f"in {config.ocr.model_directory}"
            )
            return 0
        if args.command == "validate-ocr":
            from final_workshop.ingestion.extraction.ocr_schemas import OcrBundle

            bundle = OcrBundle.model_validate_json(
                resolve_path(root, args.path).read_text(encoding="utf-8")
            )
            print(
                f"Bundle OCR valido: {len(bundle.regions)} regioni, "
                f"{len(bundle.records.elements)} elementi"
            )
            return 0
        if args.command == "validate-records":
            records = load_records(
                resolve_path(root, args.path or config.examples_path)
            )
            print(
                f"Record validi: {len(records.documents)} documenti, "
                f"{len(records.elements)} elementi, {len(records.chunks)} chunk"
            )
            return 0
        if args.command == "validate-normalized":
            from final_workshop.ingestion.extraction.normalization_schemas import (
                NormalizationBundle,
            )

            bundle = NormalizationBundle.model_validate_json(
                resolve_path(root, args.path).read_text(encoding="utf-8")
            )
            print(
                f"Bundle normalizzato valido: {len(bundle.records.elements)} elementi, "
                f"{len(bundle.tables)} tabelle, "
                f"{len(bundle.transformations)} trasformazioni"
            )
            return 0
        if args.command == "validate-deduplicated":
            from final_workshop.ingestion.deduplication_schemas import (
                DeduplicationBundle,
            )

            bundle = DeduplicationBundle.model_validate_json(
                resolve_path(root, args.path).read_text(encoding="utf-8")
            )
            print(
                "Bundle deduplicato valido: "
                f"{bundle.report.retained_chunk_count} chunk, "
                f"{bundle.report.duplicate_chunk_count} duplicati; "
                f"stato {bundle.report.status}"
            )
            return 0 if bundle.report.status == "ok" else 1
        if args.command == "validate-quality":
            from final_workshop.ingestion.quality import validate_quality_artifacts

            manifest = load_manifest(resolve_path(root, config.manifest_path))
            report, issues = validate_quality_artifacts(
                root, config, resolve_path(root, args.path), manifest
            )
            print(
                f"Report qualità ({report.status}) {report.fingerprint[:12]}: "
                f"{len(issues)} problemi di validazione"
            )
            for issue in issues:
                print(f"[quality-reference] {issue}")
            return 0 if not issues else 1
        if args.command == "validate-chunks":
            from final_workshop.ingestion.chunking.schemas import ChunkingBundle

            bundle = ChunkingBundle.model_validate_json(
                resolve_path(root, args.path).read_text(encoding="utf-8")
            )
            print(
                f"Bundle chunk valido: {len(bundle.records.chunks)} chunk, "
                f"{bundle.report.chunked_element_count} elementi, "
                f"{bundle.report.chunked_row_count}/"
                f"{bundle.report.source_row_count} righe"
            )
            return 0
        if args.command == "validate-tables":
            from final_workshop.ingestion.extraction.table_schemas import TableBundle

            bundle = TableBundle.model_validate_json(
                resolve_path(root, args.path).read_text(encoding="utf-8")
            )
            print(
                f"Bundle tabelle valido: {len(bundle.tables)} tabelle, "
                f"{bundle.report.row_count} righe"
            )
            return 0
        if args.command == "export-schemas":
            target = output_path(
                root, args.output or f"{config.directories.output}/schemas", config
            )
            models = {
                "document": Document,
                "element": Element,
                "chunk": Chunk,
                "record-set": RecordSet,
                "manifest": ExpectedManifest,
                "configuration": PipelineConfig,
                "inventory-report": InventoryReport,
                "page-inspection": PageInspection,
                "inspection-report": InspectionReport,
                "routing-annotations": AnnotationSet,
                "native-annotations": NativeAnnotationSet,
                "native-page-result": NativePageResult,
                "native-extraction-report": NativeExtractionReport,
                "native-bundle": NativeBundle,
            }
            from final_workshop.ingestion.extraction.ocr_schemas import (
                OcrAnnotationSet,
                OcrBundle,
                OcrExtractionReport,
                OcrLine,
                OcrPageResult,
                OcrRegionResult,
            )

            models.update(
                {
                    "ocr-annotations": OcrAnnotationSet,
                    "ocr-bundle": OcrBundle,
                    "ocr-extraction-report": OcrExtractionReport,
                    "ocr-line": OcrLine,
                    "ocr-page-result": OcrPageResult,
                    "ocr-region-result": OcrRegionResult,
                }
            )
            from final_workshop.ingestion.extraction.table_schemas import (
                TableAnnotationSet,
                TableBundle,
                TableCell,
                TableExtractionReport,
                TableFragment,
                TableResult,
            )

            models.update(
                {
                    "table-annotations": TableAnnotationSet,
                    "table-bundle": TableBundle,
                    "table-cell": TableCell,
                    "table-extraction-report": TableExtractionReport,
                    "table-fragment": TableFragment,
                    "table-result": TableResult,
                }
            )
            from final_workshop.ingestion.chunking.schemas import (
                ChunkingBundle,
                ChunkingIssue,
                ChunkingReport,
            )
            from final_workshop.ingestion.extraction.normalization_schemas import (
                MetadataOverride,
                NormalizationAnnotationSet,
                NormalizationBundle,
                NormalizationReport,
                NormalizedTable,
                Transformation,
            )
            from final_workshop.ingestion.schemas import ElementMetadata

            models.update(
                {
                    "element-metadata": ElementMetadata,
                    "metadata-override": MetadataOverride,
                    "normalization-annotations": NormalizationAnnotationSet,
                    "normalization-bundle": NormalizationBundle,
                    "normalization-report": NormalizationReport,
                    "normalized-table": NormalizedTable,
                    "transformation": Transformation,
                    "chunking-bundle": ChunkingBundle,
                    "chunking-issue": ChunkingIssue,
                    "chunking-report": ChunkingReport,
                }
            )
            from final_workshop.ingestion.deduplication_schemas import (
                CorpusRegistry,
                DeduplicationBundle,
                DeduplicationReport,
            )

            models.update(
                {
                    "file-alias": FileAlias,
                    "corpus-registry": CorpusRegistry,
                    "deduplication-bundle": DeduplicationBundle,
                    "deduplication-report": DeduplicationReport,
                }
            )
            from final_workshop.ingestion.export_schemas import (
                CurrentExport,
                ExportManifest,
            )

            models.update(
                {"export-manifest": ExportManifest, "current-export": CurrentExport}
            )
            from final_workshop.ingestion.quality_schemas import (
                QualityBaseline,
                QualityEvidenceSet,
                QualityReport,
            )

            models.update(
                {
                    "quality-baseline": QualityBaseline,
                    "quality-evidence-set": QualityEvidenceSet,
                    "quality-report": QualityReport,
                }
            )
            for name, model in models.items():
                path = output_path(
                    root,
                    (target / f"{name}.schema.json").relative_to(root).as_posix(),
                    config,
                )
                write_json(path, model.model_json_schema())
            print(
                f"Esportati {len(models)} schemi in "
                f"{target.relative_to(root).as_posix()}"
            )
            return 0
        manifest = load_manifest(resolve_path(root, config.manifest_path))
        if args.command == "export":
            from final_workshop.ingestion.export import export_corpus

            directory, exported, problems = export_corpus(
                root,
                config,
                manifest,
                _deduplicate_current,
                document_id=args.document,
                use_cache=not args.no_cache,
                set_baseline=args.set_baseline,
            )
            print(f"Esecuzione: {directory.relative_to(root).as_posix()}")
            for problem in problems:
                print(f"[export-validation] {problem}")
            if exported is not None:
                print(
                    f"Export: {exported.status}; "
                    f"risultato: {exported.result_fingerprint}"
                )
                if exported.status == "ok" and not problems:
                    current = directory.parent.parent / "current.json"
                    print(f"Corrente: {current.relative_to(root).as_posix()}")
            return (
                0
                if exported is not None and exported.status == "ok" and not problems
                else 1
            )
        if args.command == "quality":
            from final_workshop.ingestion.quality import (
                assess_quality,
                empty_quality_report,
                evidence_path,
                load_quality_evidence,
            )
            from final_workshop.ingestion.quality_schemas import QualityBaseline
            from final_workshop.reporting.quality import save_quality
            from final_workshop.reporting.quality import (
                terminal_report as quality_terminal_report,
            )

            inventory = check_inventory(root, config, manifest)
            evidence = load_quality_evidence(resolve_path(root, evidence_path(config)))
            baseline_path = output_path(
                root, f"{config.directories.output}/quality/all/baseline.json", config
            )
            previous_baseline = (
                QualityBaseline.model_validate_json(
                    baseline_path.read_text(encoding="utf-8")
                )
                if baseline_path.exists()
                else None
            )
            if inventory.present_document_count == 0:
                report = empty_quality_report(
                    evidence.cases,
                    expected_document_count=inventory.expected_document_count,
                    expected_page_count=inventory.expected_page_count,
                    pipeline_version=config.pipeline_version,
                    corpus_version=config.corpus_version,
                    config_sha256=inventory.config_sha256,
                    observed_document_count=inventory.present_document_count,
                    observed_page_count=inventory.observed_page_count,
                )
            else:
                deduplicated, _ = _deduplicate_current(
                    root, config, manifest, use_cache=not args.no_cache
                )
                report = assess_quality(
                    deduplicated,
                    evidence.cases,
                    expected_document_count=manifest.expected_document_count,
                    expected_page_count=manifest.expected_page_count,
                    previous_baseline=previous_baseline,
                )
            report_path, text_path, baseline_written = save_quality(
                root,
                config,
                report,
                previous_baseline,
                set_baseline=args.set_baseline,
            )
            print(quality_terminal_report(report))
            print(f"Report JSON: {report_path.relative_to(root).as_posix()}")
            print(f"Riepilogo: {text_path.relative_to(root).as_posix()}")
            if baseline_written:
                print(
                    f"Baseline aggiornata: {baseline_path.relative_to(root).as_posix()}"
                )
            elif previous_baseline is not None and report.status == "ok":
                print("Baseline conservata; per sostituirla usa --set-baseline.")
            elif previous_baseline is None and report.status != "ok":
                print("Baseline non creata: il report non è accettato.")
            elif args.set_baseline and report.status != "ok":
                print("Baseline invariata: il report non è accettato.")
            return 0 if report.status == "ok" else 1
        if args.command in {
            "extract-native",
            "inspect",
            "extract-ocr",
            "extract-tables",
            "normalize",
            "chunk",
            "deduplicate",
        }:
            options = {
                "document_id": args.document,
                "page_number": getattr(args, "page", None),
                "dpi": args.dpi,
                "render": not args.no_render,
            }
            if args.command == "deduplicate":
                from final_workshop.reporting.deduplication import (
                    terminal_report as dedup_report,
                )

                bundle, gallery_path = _deduplicate_current(
                    root, config, manifest, **options, use_cache=not args.no_cache
                )
                text = dedup_report(bundle, summary=args.summary)
                status = bundle.report.status
            elif args.command == "normalize":
                from final_workshop.ingestion.extraction.normalize import normalize_corpus
                from final_workshop.reporting.normalization import (
                    save_normalized,
                )
                from final_workshop.reporting.normalization import (
                    terminal_report as normalization_terminal_report,
                )

                bundle = normalize_corpus(
                    root, config, manifest, **options, use_cache=not args.no_cache
                )
                gallery_path = save_normalized(root, config, bundle)
                text = normalization_terminal_report(bundle, summary=args.summary)
                status = bundle.report.status
            elif args.command == "chunk":
                from final_workshop.ingestion.chunking import (
                    create_chunking_bundle,
                )
                from final_workshop.ingestion.extraction.normalize import normalize_corpus
                from final_workshop.reporting.chunking import (
                    save_chunks,
                )
                from final_workshop.reporting.chunking import (
                    terminal_report as chunk_terminal_report,
                )

                normalized = normalize_corpus(
                    root, config, manifest, **options, use_cache=not args.no_cache
                )
                bundle = create_chunking_bundle(normalized, config.chunking)
                gallery_path = save_chunks(root, config, bundle)
                text = chunk_terminal_report(bundle, summary=args.summary)
                status = bundle.report.status
            elif args.command == "extract-tables":
                from final_workshop.ingestion.extraction.extract_tables import (
                    extract_tables_corpus,
                )
                from final_workshop.reporting.tables import save_tables
                from final_workshop.reporting.tables import (
                    terminal_report as table_terminal_report,
                )

                bundle = extract_tables_corpus(
                    root, config, manifest, **options, use_cache=not args.no_cache
                )
                gallery_path = save_tables(root, config, bundle)
                text = table_terminal_report(bundle, summary=args.summary)
                status = bundle.report.status
            elif args.command == "extract-ocr":
                from final_workshop.ingestion.extraction.extract_ocr import extract_ocr_corpus
                from final_workshop.reporting.ocr import save_ocr
                from final_workshop.reporting.ocr import (
                    terminal_report as ocr_terminal_report,
                )

                bundle = extract_ocr_corpus(
                    root, config, manifest, **options, use_cache=not args.no_cache
                )
                gallery_path = save_ocr(root, config, bundle)
                text = ocr_terminal_report(bundle, summary=args.summary)
                status = bundle.report.status
            elif args.command == "extract-native":
                bundle = extract_native_corpus(root, config, manifest, **options)
                gallery_path = save_native(root, config, bundle)
                text = native_terminal_report(bundle, summary=args.summary)
                status = bundle.report.status
            else:
                report, pages = inspect_corpus(root, config, manifest, **options)
                gallery_path = save_inspection(root, config, report, pages)
                text = terminal_report(report, pages, summary=args.summary)
                status = report.status
            present_report(text, gallery_path, open_browser=args.open)
            return 0 if status == "ok" else 1
        records = load_records(resolve_path(root, config.examples_path))
        report = check_inventory(root, config, manifest)
        path = output_path(
            root,
            args.report or f"{config.directories.output}/inventory_report.json",
            config,
        )
        write_json(path, report.model_dump(mode="json"))
        print(
            f"Corpus: {report.present_document_count}/{report.expected_document_count} "
            f"PDF attesi presenti; {report.observed_page_count}/"
            f"{report.expected_page_count} pagine nei PDF attesi"
        )
        print(
            f"Esempi validi: {len(records.documents)} documenti, "
            f"{len(records.elements)} elementi, {len(records.chunks)} chunk"
        )
        for issue in report.issues:
            print(f"[{issue.code}] {issue.source_path}: {issue.message}")
        print(
            f"Stato inventario: {report.status}; report: "
            f"{path.relative_to(root).as_posix()}"
        )
        return 0 if report.status == "ok" else 1
    except (OSError, ValueError) as exc:
        print(f"Errore di configurazione/validazione: {exc}", file=sys.stderr)
        return 2
