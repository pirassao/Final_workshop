"""Contratti della pubblicazione finale; riuso dei record e della qualità esistenti."""

from typing import Literal, Self

from pydantic import AwareDatetime, Field, TypeAdapter, field_validator, model_validator

from final_workshop.ingestion.inventory import InventoryReport
from final_workshop.ingestion.quality_schemas import QualityBaseline, QualityIssue
from final_workshop.ingestion.schemas import (
    ExpectedManifest,
    Identifier,
    Record,
    Sha256,
    check_utc,
    hash_json,
    relative_path,
)


def complete_scope(value: dict) -> dict:
    if set(value) != {"document_id", "page_number"} or value["page_number"] is not None:
        raise ValueError("L'export richiede uno scope di documenti completi")
    if value["document_id"] is not None:
        TypeAdapter(Identifier).validate_python(value["document_id"])
    return value


class ExportManifest(Record):
    schema_version: Literal["1.0"] = "1.0"
    export_version: Literal["export-1.0"] = "export-1.0"
    run_id: Identifier
    created_at: AwareDatetime
    scope: dict
    expected_manifest: ExpectedManifest
    inventory: InventoryReport
    evidence_sha256: Sha256
    comparison_baseline: QualityBaseline | None
    quality_fingerprint: Sha256
    result_fingerprint: Sha256 | None
    baseline_fingerprint: Sha256 | None
    artifacts: dict[str, Sha256]
    status: Literal["ok", "needs_review", "blocked"]
    issues: list[QualityIssue] = Field(default_factory=list)
    fingerprint: Sha256

    _scope = field_validator("scope")(complete_scope)
    _utc = field_validator("created_at")(check_utc)

    @model_validator(mode="after")
    def verify_manifest(self) -> Self:
        selected = [
            doc
            for doc in self.expected_manifest.documents
            if self.scope["document_id"] is None
            or doc.document_id == self.scope["document_id"]
        ]
        inventory = self.inventory
        if not selected or (
            inventory.expected_document_count != len(selected)
            or inventory.expected_page_count != sum(doc.page_count for doc in selected)
            or {doc.document_id for doc in inventory.documents}
            != {doc.document_id for doc in selected}
            or inventory.expected_manifest_sha256
            != hash_json(self.expected_manifest.model_dump(mode="json"))
            or inventory.config_sha256
            != hash_json(inventory.configuration.model_dump(mode="json"))
            or inventory.corpus_version != self.expected_manifest.corpus_version
            or inventory.corpus_version != inventory.configuration.corpus_version
            or inventory.pipeline_version != inventory.configuration.pipeline_version
            or inventory.present_document_count
            != sum(doc.status != "missing" for doc in inventory.documents)
            or inventory.observed_page_count
            != sum(doc.page_count or 0 for doc in inventory.documents)
        ):
            raise ValueError("Scope, manifest delle fonti o configurazione incoerenti")
        if self.comparison_baseline and self.comparison_baseline.scope != self.scope:
            raise ValueError("Baseline di confronto appartenente a uno scope diverso")
        for name in self.artifacts:
            relative_path(name)
            if name in {"manifest.json", "current.json"}:
                raise ValueError(
                    "Il manifest non può includere sé stesso o current.json"
                )
        if self.status == "ok" and (
            inventory.status != "ok"
            or inventory.issues
            or inventory.unexpected_files
            or self.issues
            or self.result_fingerprint is None
            or self.baseline_fingerprint is None
        ):
            raise ValueError("Export accettato senza inventario, risultato o baseline")
        expected = {doc.document_id: doc for doc in selected}
        if self.status == "ok" and any(
            doc.status != "ok"
            or any(
                getattr(doc, field) != getattr(expected[doc.document_id], field)
                for field in (
                    "source_path",
                    "source_sha256",
                    "page_count",
                    "size_bytes",
                )
            )
            for doc in inventory.documents
        ):
            raise ValueError("Fonti osservate diverse dal manifest accettato")
        if self.fingerprint != hash_json(
            self.model_dump(mode="json", exclude={"fingerprint"})
        ):
            raise ValueError("Fingerprint del manifest incoerente")
        return self


class CurrentExport(Record):
    schema_version: Literal["1.0"] = "1.0"
    run_id: Identifier
    scope: dict
    run_path: str
    manifest_sha256: Sha256
    baseline_fingerprint: Sha256

    _scope = field_validator("scope")(complete_scope)
    _path = field_validator("run_path")(relative_path)

    @model_validator(mode="after")
    def verify_run_path(self) -> Self:
        if self.run_path != f"runs/{self.run_id}":
            raise ValueError("Percorso dell'esecuzione diverso dall'identificativo")
        return self
