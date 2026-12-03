"""Configurazione validata; adattamento di L13.6, config.py.

Il budget 400/512/50 deriva dal piano del workshop. Nessun client remoto
viene creato durante i controlli dello step 1.
"""

from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]


def relative_path(value: str) -> str:
    """Accetta solo percorsi portabili relativi alla radice del pacchetto."""
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or "\\" in value
        or ":" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise ValueError("Usare un percorso relativo POSIX senza . o ..")
    return value


def resolve_path(root: Path, value: str) -> Path:
    root = root.resolve()
    path = (root / relative_path(value)).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Il percorso risolto esce dalla radice del pacchetto")
    return path


class SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)


class Directories(SettingsModel):
    corpus: NonEmpty = "tmp/pdfs/dunfermline2"
    output: NonEmpty = "output/documents"
    work: NonEmpty = "work/documents"
    cache: NonEmpty = "work/documents/cache"
    renders: NonEmpty = "work/documents/renders"
    raw_responses: NonEmpty = "work/documents/raw-responses"

    @model_validator(mode="after")
    def protect_originals(self) -> Self:
        paths = {
            key: PurePosixPath(relative_path(value))
            for key, value in self.model_dump().items()
        }
        for left, right in (
            ("corpus", "output"),
            ("corpus", "work"),
            ("output", "work"),
            ("cache", "renders"),
            ("cache", "raw_responses"),
            ("renders", "raw_responses"),
        ):
            if paths[left].is_relative_to(paths[right]) or paths[right].is_relative_to(
                paths[left]
            ):
                raise ValueError(f"Directory sovrapposte: {left}, {right}")
        for name in ("cache", "renders", "raw_responses"):
            if paths[name] == paths["work"] or not paths[name].is_relative_to(
                paths["work"]
            ):
                raise ValueError(f"{name} deve essere dentro work")
        return self


class ImagePolicy(SettingsModel):
    informative_text: Literal["required"] = "required"
    tables: Literal["required"] = "required"
    mixed_pages: Literal["per_block"] = "per_block"
    maps: Literal["exclude_and_record"] = "exclude_and_record"
    photographs: Literal["exclude_and_record"] = "exclude_and_record"
    charts: Literal["exclude_and_record"] = "exclude_and_record"
    illustrations: Literal["exclude_and_record"] = "exclude_and_record"
    logos: Literal["exclude_and_record"] = "exclude_and_record"
    icons: Literal["exclude_and_record"] = "exclude_and_record"
    useful_captions: Literal["preserve"] = "preserve"
    originals: Literal["read_only"] = "read_only"
    original_language: Literal["preserve"] = "preserve"


class ChunkingConfig(SettingsModel):
    target_tokens: PositiveInt = 400
    max_tokens: PositiveInt = 512
    overlap_tokens: Annotated[int, Field(strict=True, ge=0)] = 50
    overlap_scope: Literal["text_same_section", "text_fallback_same_section"] = (
        "text_same_section"
    )
    tokenizer: NonEmpty = "cl100k_base"
    tokenizer_library: Literal["tiktoken"] = "tiktoken"
    # Tokenizer locale condiviso con la chat e versionato nella configurazione.
    tokenizer_version: NonEmpty = "0.14.0"

    @model_validator(mode="after")
    def validate_budget(self) -> Self:
        if self.target_tokens > self.max_tokens:
            raise ValueError("target_tokens deve essere <= max_tokens")
        if self.overlap_tokens >= self.target_tokens:
            raise ValueError("overlap_tokens deve essere < target_tokens")
        return self


class ExtractorConfig(SettingsModel):
    inventory_engine: Literal["pypdf"] = "pypdf"
    inventory_engine_version: Literal["6.16.2"] = "6.16.2"
    native_engine: Literal["pymupdf"] = "pymupdf"
    native_engine_version: Literal["1.27.2.3"] = "1.27.2.3"
    # OCR e struttura finale delle tabelle saranno integrati agli step 3–5.
    image_backend: Literal["not_configured", "rapidocr"] = "not_configured"
    table_backend: Literal["not_configured", "geometry"] = "not_configured"
    render_dpi: Annotated[int, Field(strict=True, ge=72, le=600)] = 300
    ocr_languages: Annotated[list[NonEmpty], Field(min_length=1)] = Field(
        default_factory=lambda: ["eng"]
    )
    timeout_seconds: PositiveInt = 60
    max_retries: Annotated[int, Field(strict=True, ge=0, le=3)] = 1
    cache_enabled: bool = True
    preserve_raw_responses: Literal[True] = True
    missing_confidence: Literal["null"] = "null"


class InspectionConfig(SettingsModel):
    engine: Literal["pymupdf"] = "pymupdf"
    engine_version: Literal["1.27.2.3"] = "1.27.2.3"
    annotations_path: NonEmpty = "data/fife/routing_annotations.json"

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        relative_path(self.annotations_path)
        return self


class OcrConfig(SettingsModel):
    engine_version: Literal["3.9.2"] = "3.9.2"
    model_directory: NonEmpty = "work/documents/models/rapidocr-3.9.2"
    annotations_path: NonEmpty = "data/fife/ocr_annotations.json"
    review_threshold: Annotated[float, Field(ge=0, le=1)] = 0.90

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        relative_path(self.model_directory)
        relative_path(self.annotations_path)
        return self


class TableConfig(SettingsModel):
    annotations_path: NonEmpty = "data/fife/table_annotations.json"

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        relative_path(self.annotations_path)
        return self


class NormalizationConfig(SettingsModel):
    annotations_path: NonEmpty = "data/fife/normalization_annotations.json"

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        relative_path(self.annotations_path)
        return self


class PipelineConfig(SettingsModel):
    schema_version: Literal["1.0"] = "1.0"
    pipeline_version: NonEmpty = "0.2.0"
    corpus_version: NonEmpty = "fife-dunfermline2-v1"
    manifest_path: NonEmpty = "data/fife/manifest.expected.json"
    examples_path: NonEmpty = "data/fife/examples.json"
    directories: Directories = Field(default_factory=Directories)
    image_policy: ImagePolicy = Field(default_factory=ImagePolicy)
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    extractor: ExtractorConfig = Field(default_factory=ExtractorConfig)
    inspection: InspectionConfig = Field(default_factory=InspectionConfig)
    ocr: OcrConfig = Field(default_factory=OcrConfig)
    tables: TableConfig = Field(default_factory=TableConfig)
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    native_annotations_path: NonEmpty = "data/fife/native_annotations.json"

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        relative_path(self.manifest_path)
        relative_path(self.examples_path)
        relative_path(self.native_annotations_path)
        models = PurePosixPath(self.ocr.model_directory)
        if not models.is_relative_to(PurePosixPath(self.directories.work)):
            raise ValueError("I modelli OCR devono essere dentro work")
        for base in (
            self.directories.cache,
            self.directories.renders,
            self.directories.raw_responses,
        ):
            if models.is_relative_to(PurePosixPath(base)) or PurePosixPath(
                base
            ).is_relative_to(models):
                raise ValueError("Directory modelli OCR sovrapposta agli artefatti")
        return self

    def resolve_directories(self, root: Path) -> Directories:
        """Ripete i vincoli anche dopo aver risolto symlink e junction."""
        resolved = {
            key: resolve_path(root, value).relative_to(root.resolve()).as_posix()
            for key, value in self.directories.model_dump().items()
        }
        return Directories.model_validate(resolved)


def load_config(path: Path) -> PipelineConfig:
    return PipelineConfig.model_validate_json(path.read_text(encoding="utf-8"))
