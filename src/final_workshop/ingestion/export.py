"""Valutazione e replay dell'export finale; orchestrazione adattata da L13.6/L13.8."""

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from final_workshop.ingestion.config import resolve_path
from final_workshop.ingestion.deduplication_schemas import DeduplicationBundle
from final_workshop.ingestion.export_schemas import CurrentExport, ExportManifest
from final_workshop.ingestion.inventory import check_inventory, hash_file
from final_workshop.ingestion.quality import (
    EVIDENCE_CASES_PATH,
    _signed,
    assess_quality,
    baseline_for_report,
    empty_quality_report,
    evidence_path,
    load_quality_evidence,
)
from final_workshop.ingestion.quality_schemas import (
    QualityBaseline,
    QualityEvidenceCase,
    QualityIssue,
    QualityReport,
)
from final_workshop.ingestion.schemas import RecordSet, hash_json
from final_workshop.reporting.artifacts import output_path, write_json

DOCUMENT_EVIDENCE_PATH = "data/fife/quality_document_evidence.json"
TOKENIZER_URL = (
    "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
)
TOKENIZER_SHA256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
TOKENIZER_KEY = hashlib.sha1(TOKENIZER_URL.encode()).hexdigest()
TOKENIZER_ARTIFACT = f"tokenizer-cache/{TOKENIZER_KEY}"
EXPORT_SCHEMAS = {
    "record-set": RecordSet,
    "deduplication-bundle": DeduplicationBundle,
    "quality-report": QualityReport,
    "quality-baseline": QualityBaseline,
    "export-manifest": ExportManifest,
    "current-export": CurrentExport,
}


def scoped_evidence(root, document_id=None, *, config=None):
    path = evidence_path(config) if config is not None else EVIDENCE_CASES_PATH
    cases = load_quality_evidence(resolve_path(root, path)).cases
    if document_id is not None:
        extra = TypeAdapter(list[QualityEvidenceCase]).validate_json(
            resolve_path(
                root, Path(path).with_name("quality_document_evidence.json").as_posix()
            ).read_text(encoding="utf-8")
        )
        cases = [case for case in cases + extra if case.document_id == document_id]
    if not cases or len({case.case_id for case in cases}) != len(cases):
        raise ValueError("Evidenze assenti o case_id duplicati nello scope selezionato")
    return cases


def tokenizer_snapshot(config) -> bytes:
    if config.chunking.tokenizer != "cl100k_base":
        raise ValueError("Export offline supportato per cl100k_base")
    cache = os.environ.get(
        "TIKTOKEN_CACHE_DIR",
        os.environ.get(
            "DATA_GYM_CACHE_DIR", str(Path(tempfile.gettempdir()) / "data-gym-cache")
        ),
    )
    if not cache:
        raise ValueError("La cache tiktoken deve essere attiva per l'export offline")
    data = (Path(cache) / TOKENIZER_KEY).read_bytes()
    if hashlib.sha256(data).hexdigest() != TOKENIZER_SHA256:
        raise ValueError(
            "Cache del tokenizer assente o corrotta; preparare cl100k_base"
        )
    return data


@contextmanager
def local_tokenizer(directory):
    data = resolve_path(directory, TOKENIZER_ARTIFACT).read_bytes()
    if hashlib.sha256(data).hexdigest() != TOKENIZER_SHA256:
        raise ValueError("Cache del tokenizer dell'export corrotta")
    previous = os.environ.get("TIKTOKEN_CACHE_DIR")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(directory / "tokenizer-cache")
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TIKTOKEN_CACHE_DIR", None)
        else:
            os.environ["TIKTOKEN_CACHE_DIR"] = previous


def read_export(path: Path):
    """Risolve un puntatore senza consentire riferimenti fuori dalla sua directory."""
    path = path.resolve()
    pointer = None
    if path.is_file():
        pointer = CurrentExport.model_validate_json(path.read_text(encoding="utf-8"))
        directory = resolve_path(path.parent, pointer.run_path)
    else:
        directory = path
    manifest_path = resolve_path(directory, "manifest.json")
    manifest = ExportManifest.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    if pointer and (
        manifest.status != "ok"
        or manifest.run_id != pointer.run_id
        or manifest.scope != pointer.scope
        or hash_file(manifest_path) != pointer.manifest_sha256
        or manifest.baseline_fingerprint != pointer.baseline_fingerprint
    ):
        raise ValueError("Puntatore corrente diverso dal manifest accettato")
    return directory, manifest


def validate_export(path: Path, *, source_root: Path | None = None):
    """Controlla esclusivamente gli input della singola esecuzione salvata."""
    directory, manifest = read_export(path)
    problems = []
    for name, digest in manifest.artifacts.items():
        try:
            if hash_file(resolve_path(directory, name)) != digest:
                problems.append(f"Hash diverso: {name}")
        except (OSError, ValueError) as exc:
            problems.append(f"Artefatto non disponibile: {name}: {exc}")
    required = {
        "quality_report.json",
        "quality.txt",
        "quality_evidence.json",
        "README.md",
    }
    required |= {f"schemas/{name}.schema.json" for name in EXPORT_SCHEMAS}
    if manifest.status == "ok":
        required |= {
            "records.json",
            "documents.jsonl",
            "elements.jsonl",
            "chunks.jsonl",
            "deduplication_bundle.json",
            "baseline.json",
            TOKENIZER_ARTIFACT,
        }
    for name in sorted(required - manifest.artifacts.keys()):
        problems.append(f"Artefatto obbligatorio non registrato: {name}")
    if problems:
        return manifest, problems
    for name, model in EXPORT_SCHEMAS.items():
        schema = json.loads(
            resolve_path(directory, f"schemas/{name}.schema.json").read_text(
                encoding="utf-8"
            )
        )
        if schema != model.model_json_schema():
            problems.append(f"Schema esportato non valido: {name}")
    report = QualityReport.model_validate_json(
        resolve_path(directory, "quality_report.json").read_text(encoding="utf-8")
    )
    evidence_data = json.loads(
        resolve_path(directory, "quality_evidence.json").read_text(encoding="utf-8")
    )
    if (
        not isinstance(evidence_data, dict)
        or set(evidence_data) != {"schema_version", "cases"}
        or evidence_data["schema_version"] != "1.0"
    ):
        raise ValueError("Formato della suite esportata non valido")
    cases = TypeAdapter(list[QualityEvidenceCase]).validate_python(
        evidence_data["cases"]
    )
    if (
        not cases
        or len({case.case_id for case in cases}) != len(cases)
        or hash_json({"cases": [case.model_dump(mode="json") for case in cases]})
        != manifest.evidence_sha256
        or report.evidence_sha256 != manifest.evidence_sha256
        or report.fingerprint != manifest.quality_fingerprint
        or report.scope != manifest.scope
        or report.status != manifest.status
    ):
        problems.append("Report, suite di evidenza o scope diversi dal manifest")
    expected = {
        doc.document_id: doc
        for doc in manifest.expected_manifest.documents
        if manifest.scope["document_id"] is None
        or doc.document_id == manifest.scope["document_id"]
    }
    if any(
        case.document_id not in expected
        or case.source_sha256 != expected[case.document_id].source_sha256
        or max(case.page_numbers) > expected[case.document_id].page_count
        for case in cases
    ):
        problems.append("Fonte o pagine delle evidenze diverse dal manifest")
    if "baseline.json" in manifest.artifacts:
        baseline = QualityBaseline.model_validate_json(
            resolve_path(directory, "baseline.json").read_text(encoding="utf-8")
        )
        if (
            baseline.scope != manifest.scope
            or baseline.fingerprint != manifest.baseline_fingerprint
        ):
            problems.append("Baseline attiva diversa dal manifest")
        if baseline != manifest.comparison_baseline and (
            report.status != "ok" or baseline != baseline_for_report(report)
        ):
            problems.append("Nuova baseline non derivata dal report dell'esecuzione")
    if "deduplication_bundle.json" in manifest.artifacts:
        with local_tokenizer(directory):
            bundle = DeduplicationBundle.model_validate_json(
                resolve_path(directory, "deduplication_bundle.json").read_text(
                    encoding="utf-8"
                )
            )
        records = RecordSet.model_validate_json(
            resolve_path(directory, "records.json").read_text(encoding="utf-8")
        )
        jsonl_records = RecordSet.model_validate(
            {
                name: [
                    json.loads(line)
                    for line in resolve_path(directory, f"{name}.jsonl")
                    .read_text(encoding="utf-8")
                    .splitlines()
                ]
                for name in ("documents", "elements", "chunks")
            }
        )
        if records != jsonl_records or records != bundle.records:
            problems.append("Record JSON, JSONL e bundle non coerenti")
        inventory = (
            bundle.source.source.source.source.native.report.inspection.inventory
        )
        if inventory != manifest.inventory or bundle.report.scope != manifest.scope:
            problems.append("Inventario o scope del bundle diversi dal manifest")
        current = assess_quality(
            bundle,
            cases,
            expected_document_count=manifest.inventory.expected_document_count,
            expected_page_count=manifest.inventory.expected_page_count,
            previous_baseline=manifest.comparison_baseline,
        )
        if (
            current.fingerprint != report.fingerprint
            or current.result_fingerprint != manifest.result_fingerprint
        ):
            problems.append("Qualità o contenuti diversi dal replay salvato")
        if {doc.document_id for doc in records.documents} != set(expected):
            problems.append("Documenti esportati diversi dallo scope previsto")
        for doc in records.documents:
            wanted = expected.get(doc.document_id)
            if wanted and any(
                getattr(doc, field) != getattr(wanted, field)
                for field in type(doc).model_fields
                if field != "status"
            ):
                problems.append(
                    f"Fonte del record diversa dal manifest: {doc.document_id}"
                )
    if source_root is not None:
        inventory = check_inventory(
            source_root,
            manifest.inventory.configuration,
            manifest.expected_manifest,
            document_id=manifest.scope["document_id"],
        )
        if inventory.status != "ok":
            problems.extend(
                f"{issue.code}: {issue.document_id or ''} "
                f"{issue.source_path}: {issue.message}"
                for issue in inventory.issues
            )
        elif inventory.model_dump(
            exclude={"checked_at"}
        ) != manifest.inventory.model_dump(exclude={"checked_at"}):
            problems.append(
                "PDF, alias o configurazione diversi dall'inventario salvato"
            )
    if manifest.status != "ok":
        problems.append(f"Export non accettato: {manifest.status}")
    return manifest, problems


def previous_export_baseline(root, config, scope):
    name = scope["document_id"] or "all"
    path = output_path(
        root, f"{config.directories.output}/exports/{name}/current.json", config
    )
    if path.exists():
        manifest, problems = validate_export(path)
        if problems or manifest.scope != scope:
            raise ValueError(f"Export corrente non valido: {problems}")
        directory, _ = read_export(path)
        return QualityBaseline.model_validate_json(
            (directory / "baseline.json").read_text(encoding="utf-8")
        )
    if scope["document_id"] is None:
        seed = output_path(
            root, f"{config.directories.output}/quality/all/baseline.json", config
        )
        if seed.exists():
            baseline = QualityBaseline.model_validate_json(
                seed.read_text(encoding="utf-8")
            )
            if baseline.scope != scope:
                raise ValueError(
                    "Baseline della fase 9 appartenente a uno scope diverso"
                )
            return baseline
    return None


def export_corpus(
    root,
    config,
    manifest,
    producer,
    *,
    document_id=None,
    use_cache=True,
    set_baseline=False,
):
    """Mantiene la pipeline condivisa e conserva ogni tentativo prima di elaborare."""
    from final_workshop.reporting.export import save_export

    scope = {"document_id": document_id, "page_number": None}
    inventory = check_inventory(root, config, manifest, document_id=document_id)
    cases = scoped_evidence(root, document_id, config=config)
    run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:12]
    name = document_id or "all"
    directory = output_path(
        root, f"{config.directories.output}/exports/{name}/runs/{run_id}", config
    )
    directory.mkdir(parents=True, exist_ok=False)
    try:
        previous = previous_export_baseline(root, config, scope)
        bundle = None
        if inventory.status == "ok":
            bundle, _ = producer(
                root,
                config,
                manifest,
                document_id=document_id,
                use_cache=use_cache,
                render=False,
            )
            inventory = (
                bundle.source.source.source.source.native.report.inspection.inventory
            )
            report = assess_quality(
                bundle,
                cases,
                expected_document_count=inventory.expected_document_count,
                expected_page_count=inventory.expected_page_count,
                previous_baseline=previous,
            )
        else:
            report = empty_quality_report(
                cases,
                expected_document_count=inventory.expected_document_count,
                expected_page_count=inventory.expected_page_count,
                pipeline_version=config.pipeline_version,
                corpus_version=config.corpus_version,
                config_sha256=inventory.config_sha256,
                observed_document_count=inventory.present_document_count,
                observed_page_count=inventory.observed_page_count,
                scope=scope,
                issue=QualityIssue(
                    code="inventory_blocked",
                    stage="inventory",
                    message="; ".join(issue.message for issue in inventory.issues),
                ),
            )
        result, problems = save_export(
            root,
            config,
            directory,
            manifest,
            inventory,
            bundle,
            cases,
            report,
            previous,
            set_baseline=set_baseline,
        )
        return directory, result, problems
    except (OSError, ValueError, KeyboardInterrupt) as exc:
        failure = {
            "run_id": run_id,
            "scope": scope,
            "status": "blocked",
            "stage": "export",
            "message": (str(exc) or "Esecuzione interrotta").replace(
                str(root), "<root>"
            ),
        }
        try:
            write_json(
                output_path(
                    root,
                    f"{directory.relative_to(root).as_posix()}/failure.json",
                    config,
                ),
                failure,
            )
            manifest_path = directory / "manifest.json"
            if manifest_path.exists():
                saved = ExportManifest.model_validate_json(
                    manifest_path.read_text(encoding="utf-8")
                )
                data = {
                    name: getattr(saved, name)
                    for name in type(saved).model_fields
                    if name != "fingerprint"
                }
                data.update(
                    status="blocked",
                    issues=[
                        QualityIssue(
                            code="export_failed",
                            stage="export",
                            message=failure["message"],
                        )
                    ],
                )
                data["artifacts"]["failure.json"] = hash_file(
                    directory / "failure.json"
                )
                write_json(
                    manifest_path,
                    _signed(ExportManifest, **data).model_dump(mode="json"),
                )
        except OSError:
            pass
        if isinstance(exc, (OSError, KeyboardInterrupt)):
            return directory, None, [failure["message"]]
        raise
