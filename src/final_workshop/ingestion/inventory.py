"""Inventario verificabile, adattato da L12.3, hash_file/generate_manifest.

Il manifest atteso è separato dai file osservati: una riesecuzione non può
accettare implicitamente originali modificati o un corpus incompleto.
"""

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from final_workshop.ingestion.config import (
    PipelineConfig,
    relative_path,
    resolve_path,
)
from final_workshop.ingestion.schemas import (
    ExpectedManifest,
    Identifier,
    Record,
    Sha256,
    hash_json,
)


def hash_file(path: Path) -> str:
    """L12.3 hash_file: hashing a blocchi, senza modificare il file."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8192), b""):
            digest.update(block)
    return digest.hexdigest()


def count_pdf_pages(path: Path) -> int:
    with path.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("PDF cifrato: impossibile verificare le pagine")
        count = len(reader.pages)
    if count <= 0:
        raise ValueError("PDF senza pagine")
    return count


class InventoryIssue(Record):
    phase: Literal["inventory"] = "inventory"
    code: str
    source_path: str
    document_id: str | None = None
    message: str


class ObservedDocument(Record):
    document_id: str
    source_path: str
    status: Literal["ok", "missing", "mismatch", "unreadable"]
    source_sha256: str | None = None
    page_count: int | None = None
    size_bytes: int | None = None


class FileAlias(Record):
    source_path: str
    canonical_source_path: str
    source_sha256: Sha256
    document_ids: list[Identifier] = Field(min_length=1)

    _relative_paths = field_validator("source_path", "canonical_source_path")(
        relative_path
    )


class InventoryReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    corpus_version: str
    pipeline_version: str
    checked_at: datetime
    config_sha256: str
    expected_manifest_sha256: str
    configuration: PipelineConfig
    expected_document_count: int
    expected_page_count: int
    present_document_count: int
    observed_page_count: int
    unexpected_files: list[str]
    file_aliases: list[FileAlias] = Field(default_factory=list)
    documents: list[ObservedDocument]
    issues: list[InventoryIssue]
    status: Literal["ok", "blocked"]

    @model_validator(mode="after")
    def resolve_aliases(self) -> Self:
        documents = {d.document_id: d for d in self.documents}
        paths = set()
        for alias in self.file_aliases:
            if alias.source_path in paths or alias.source_path in self.unexpected_files:
                raise ValueError("Alias duplicato o anche inatteso")
            paths.add(alias.source_path)
            if len(set(alias.document_ids)) != len(alias.document_ids):
                raise ValueError("Documenti alias duplicati")
            matched = [documents.get(key) for key in alias.document_ids]
            if any(
                d is None or d.status != "ok" or d.source_sha256 != alias.source_sha256
                for d in matched
            ):
                raise ValueError("Alias senza fonte attesa verificata")
            if alias.canonical_source_path not in {d.source_path for d in matched}:
                raise ValueError("Percorso canonico alias non risolvibile")
            if alias.source_path in {d.source_path for d in self.documents}:
                raise ValueError("Un percorso atteso non è un alias aggiuntivo")
        return self


def load_manifest(path: Path) -> ExpectedManifest:
    return ExpectedManifest.model_validate_json(path.read_text(encoding="utf-8"))


def check_inventory(
    root: Path,
    config: PipelineConfig,
    manifest: ExpectedManifest,
    *,
    document_id: str | None = None,
) -> InventoryReport:
    """Confronta file reali, SHA-256, dimensioni e pagine con la baseline attesa."""
    root = root.resolve()
    corpus = resolve_path(root, config.directories.corpus)
    if manifest.corpus_version != config.corpus_version:
        raise ValueError(
            "La versione del corpus nel manifest differisce dalla configurazione"
        )
    selected = [
        doc
        for doc in manifest.documents
        if document_id is None or doc.document_id == document_id
    ]
    if not selected:
        raise ValueError(f"document_id sconosciuto: {document_id}")
    # Risoluzione anche delle directory di scrittura: intercetta link fuori dal root.
    config.resolve_directories(root)
    sources = {
        doc.source_path: resolve_path(root, doc.source_path)
        for doc in manifest.documents
    }
    if any(not path.is_relative_to(corpus) for path in sources.values()):
        raise ValueError(
            "Il manifest contiene una fonte esterna alla directory del corpus"
        )
    found = (
        {
            path.relative_to(root).as_posix()
            for path in corpus.rglob("*")
            if path.is_file()
        }
        if corpus.is_dir()
        else set()
    )
    unexpected = sorted(found - set(sources))
    issues = []
    observed = []
    for doc in selected:
        path = sources[doc.source_path]
        item = ObservedDocument(
            document_id=doc.document_id, source_path=doc.source_path, status="ok"
        )
        if doc.source_path not in found:
            item.status = "missing"
            issues.append(
                InventoryIssue(
                    code="missing_file",
                    document_id=doc.document_id,
                    source_path=doc.source_path,
                    message="PDF atteso non presente",
                )
            )
        else:
            try:
                item.source_sha256 = hash_file(path)
                item.size_bytes = path.stat().st_size
                item.page_count = count_pdf_pages(path)
            except (
                OSError,
                PdfReadError,
                ValueError,
                TypeError,
                RecursionError,
            ) as exc:
                item.status = "unreadable"
                issues.append(
                    InventoryIssue(
                        code="unreadable_pdf",
                        document_id=doc.document_id,
                        source_path=doc.source_path,
                        message=str(exc),
                    )
                )
            for field, code in (
                ("source_sha256", "hash_mismatch"),
                ("page_count", "page_count_mismatch"),
                ("size_bytes", "size_mismatch"),
            ):
                actual = getattr(item, field)
                expected = getattr(doc, field)
                if actual is not None and actual != expected:
                    if item.status == "ok":
                        item.status = "mismatch"
                    issues.append(
                        InventoryIssue(
                            code=code,
                            document_id=doc.document_id,
                            source_path=doc.source_path,
                            message=f"{field}: atteso {expected}, osservato {actual}",
                        )
                    )
        observed.append(item)
    aliases = []
    rejected = []
    for relative in unexpected:
        matched = []
        message = "File inatteso: assente dal manifest atteso"
        try:
            path = resolve_path(root, relative)
            if not path.is_relative_to(corpus):
                raise ValueError("File risolto fuori dal corpus")
            if path.suffix.lower() == ".pdf":
                digest = hash_file(path)
                matched = [
                    d
                    for d in observed
                    if d.status == "ok" and d.source_sha256 == digest
                ]
        except (OSError, ValueError) as exc:
            message += f"; {exc}"
        if matched:
            aliases.append(
                FileAlias(
                    source_path=relative,
                    canonical_source_path=min(d.source_path for d in matched),
                    source_sha256=digest,
                    document_ids=sorted(d.document_id for d in matched),
                )
            )
        else:
            rejected.append(relative)
            issues.append(
                InventoryIssue(
                    code="unexpected_file",
                    source_path=relative,
                    message=message,
                )
            )
    return InventoryReport(
        corpus_version=manifest.corpus_version,
        pipeline_version=config.pipeline_version,
        checked_at=datetime.now(timezone.utc),
        config_sha256=hash_json(config.model_dump(mode="json")),
        expected_manifest_sha256=hash_json(manifest.model_dump(mode="json")),
        configuration=config,
        expected_document_count=len(selected),
        expected_page_count=sum(doc.page_count for doc in selected),
        present_document_count=sum(item.status != "missing" for item in observed),
        observed_page_count=sum(item.page_count or 0 for item in observed),
        unexpected_files=rejected,
        file_aliases=aliases,
        documents=observed,
        issues=issues,
        status="blocked" if issues else "ok",
    )
