"""Percorsi protetti e helper condivisi per gli artefatti offline."""

import html
import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from final_workshop.ingestion.config import PipelineConfig, resolve_path


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def jsonl(values: Iterable[Any]) -> str:
    return "".join(json.dumps(value, ensure_ascii=False) + "\n" for value in values)


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def relative_asset_url(root: Path, path: str, directory: Path) -> str:
    """URL relativo portabile, utilizzabile anche da una galleria file://."""
    relative = Path(os.path.relpath(root / path, directory)).as_posix()
    return quote(relative, safe="/")


def report_scope_name(scope: Mapping[str, Any]) -> str:
    name = scope["document_id"] or "all"
    if scope["page_number"] is not None:
        name += f"-p{scope['page_number']}"
    return name


def artifact_path(root: Path, base: str, suffix: str) -> Path:
    """Controlla anche symlink/junction del singolo artefatto prima di scrivere."""
    directory = resolve_path(root, base)
    target = resolve_path(root, f"{base}/{suffix}")
    if not target.is_relative_to(directory):
        raise ValueError("L'artefatto esce dalla directory assegnata")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def output_path(root: Path, value: str, config: PipelineConfig) -> Path:
    path = resolve_path(root, value)
    output = resolve_path(root, config.directories.output)
    corpus = resolve_path(root, config.directories.corpus)
    if not path.is_relative_to(output) or path.is_relative_to(corpus):
        raise ValueError(
            "Gli artefatti devono essere nella directory output, fuori dal corpus"
        )
    return path


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_json(path: Path, value: Any) -> None:
    write_text(path, dump(value) + "\n")


def write_artifacts(root: Path, base: str, files: Mapping[str, str]) -> None:
    for name, content in files.items():
        write_text(artifact_path(root, base, name), content)
