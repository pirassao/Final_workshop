"""Ispezione offline in sola lettura. Hash L12.3, strategie L10.6/L10.7.

get_image_info osserva le occorrenze effettivamente mostrate, incluse le inline;
get_images elencherebbe anche risorse inutilizzate. MD5 identifica i pixel
nelle annotazioni, SHA-256 identifica i byte dell'originale PDF.
"""

from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from final_workshop.ingestion.config import PipelineConfig, resolve_path
from final_workshop.ingestion.extraction.inspection_schemas import (
    AnnotationSet,
    DuplicateGroup,
    ImageObservation,
    InspectionReport,
    PageInspection,
    RoutingRegion,
)
from final_workshop.ingestion.inventory import check_inventory, hash_file
from final_workshop.ingestion.extraction.routing import decide_route
from final_workshop.ingestion.schemas import ExpectedDocument, ExpectedManifest
from final_workshop.reporting.artifacts import artifact_path


def json_geometry(value):
    """Conserva geometria/metadati PyMuPDF senza byte binari nel JSON."""
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {key: json_geometry(item) for key, item in value.items()}
    if isinstance(
        value, (tuple, list, pymupdf.Point, pymupdf.Rect, pymupdf.Quad, pymupdf.Matrix)
    ):
        return [json_geometry(item) for item in value]
    return value


def clipped_bbox(page: pymupdf.Page, bbox) -> pymupdf.Rect | None:
    visible = pymupdf.Rect(bbox) & (page.rect * page.derotation_matrix)
    return None if visible.is_empty or visible.is_infinite else visible


def render_clip(page: pymupdf.Page, bbox, dpi: int, path: Path) -> None:
    # get_pixmap usa coordinate visualizzate; testo/immagini usano le non ruotate.
    clip = clipped_bbox(page, bbox)
    if clip is None:
        raise ValueError("Regione esterna alla pagina")
    page.get_pixmap(dpi=dpi, clip=clip * page.rotation_matrix, alpha=False).save(path)


def inspect_page(
    root: Path,
    config: PipelineConfig,
    expected: ExpectedDocument,
    source_sha256: str,
    page: pymupdf.Page,
    annotations: AnnotationSet,
    *,
    dpi: int,
    render: bool,
) -> PageInspection:
    page_number = page.number + 1
    prefix = f"{expected.document_id}.p{page_number}"
    assets = f"{source_sha256}/pymupdf-{pymupdf.version[0]}/{dpi}dpi"

    def asset(name: str) -> Path:
        return artifact_path(root, config.directories.renders, f"{assets}/{name}")

    def preview(bbox, name: str) -> str | None:
        if not render or clipped_bbox(page, bbox) is None:
            return None
        path = asset(name)
        render_clip(page, bbox, dpi, path)
        return path.relative_to(root).as_posix()

    layout = page.get_text(
        "dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    )
    text = page.get_text("text", sort=False)
    blocks = []
    for index, block in enumerate(layout["blocks"], 1):
        block_text = "\n".join(
            "".join(span["text"] for span in line["spans"])
            for line in block.get("lines", [])
        )
        blocks.append(
            {
                "block_id": f"{prefix}.b{index}",
                "bbox": block["bbox"],
                "text": block_text,
                "raw": json_geometry(block),
            }
        )
    drawings = page.get_drawings()
    warnings = []
    tables = []
    table_rotation = page.rotation
    try:
        # Il resto della pipeline usa punti PDF non ruotati.
        page.set_rotation(0)
        finder = page.find_tables()
        tables = [
            {
                "candidate_id": f"{prefix}.table{index}",
                "method": "pymupdf.find_tables",
                "status": "candidate",
                "bbox": list(table.bbox),
                "row_count": table.row_count,
                "column_count": table.col_count,
                "cell_bboxes": json_geometry(table.cells),
                "header": {
                    "bbox": json_geometry(table.header.bbox),
                    "names": table.header.names,
                    "external": table.header.external,
                },
                "note": "Candidato geometrico: validare struttura/celle nello step 5.",
            }
            for index, table in enumerate(finder.tables, 1)
        ]
    except Exception as exc:
        warnings.append(f"Rilevamento candidati tabella fallito: {exc}")
    finally:
        page.set_rotation(table_rotation)

    observations = []
    for index, info in enumerate(page.get_image_info(hashes=True, xrefs=True), 1):
        image_id = f"{prefix}.image{index}"
        bbox = list(info["bbox"])
        visible = clipped_bbox(page, bbox)
        md5 = info["digest"].hex()
        annotation = next(
            (
                a
                for a in annotations.annotations
                if a.document_id == expected.document_id
                and a.source_sha256 == source_sha256
                and a.page_number == page_number
                and a.image_md5 == md5
                and all(abs(a - b) <= 0.1 for a, b in zip(a.image_bbox, bbox))
            ),
            None,
        )
        regions = []
        if annotation and visible is not None:
            for number, region in enumerate(annotation.regions, 1):
                regions.append(
                    RoutingRegion(
                        **region.model_dump(),
                        region_id=f"{image_id}.r{number}",
                        action=(
                            "ocr"
                            if region.role in {"informative_text", "table"}
                            else "exclude"
                        ),
                        preview_path=preview(
                            region.bbox,
                            f"p{page_number}-image{index}-region{number}.png",
                        ),
                    )
                )
        original = None
        if render and info["xref"] > 0:
            try:
                embedded = page.parent.extract_image(info["xref"])
                extension = embedded["ext"]
                if extension not in {
                    "png",
                    "jpeg",
                    "jpg",
                    "jpx",
                    "tiff",
                    "bmp",
                    "pnm",
                    "jbig2",
                }:
                    extension = "bin"
                path = asset(f"p{page_number}-image{index}-embedded.{extension}")
                path.write_bytes(embedded["image"])
                original = path.relative_to(root).as_posix()
            except Exception as exc:
                warnings.append(f"{image_id}: copia immagine embedded fallita: {exc}")
        observations.append(
            ImageObservation(
                image_id=image_id,
                bbox=bbox,
                visible_bbox=list(visible) if visible is not None else None,
                pixel_width=info["width"],
                pixel_height=info["height"],
                digest_md5=md5,
                xref=info["xref"],
                has_mask=info.get("has-mask", False),
                coverage_fraction=(
                    min(1, visible.get_area() / page.rect.get_area())
                    if visible is not None
                    else 0
                ),
                metadata=json_geometry(info),
                original_path=original,
                preview_path=preview(bbox, f"p{page_number}-image{index}.png"),
                classification=(
                    "outside_page"
                    if visible is None
                    else "reviewed"
                    if annotation
                    else "unknown"
                ),
                reason=(
                    "Immagine completamente fuori dalla pagina visibile."
                    if visible is None
                    else annotation.reason
                    if annotation
                    else "Ruolo sconosciuto: non inferibile da dimensioni/testo."
                ),
                evidence=annotation.evidence if annotation else None,
                regions=regions,
            )
        )
    native_ids = [b["block_id"] for b in blocks if b["text"].strip()]
    has_images = any(i.visible_bbox is not None for i in observations)
    physical = (
        "mixed"
        if native_ids and has_images
        else "native"
        if native_ids
        else "raster"
        if has_images
        else "vector"
        if drawings
        else "empty"
    )
    decision = decide_route(
        expected.document_id, page_number, native_ids, observations, bool(drawings)
    )
    decision.native_table_candidate_ids = [t["candidate_id"] for t in tables]
    if tables:
        decision.reasons.append(
            "Tabelle native candidate: usare estrazione con struttura nello step 5, "
            "dopo aver confermato la geometria rilevata."
        )
    return PageInspection(
        document_id=expected.document_id,
        source_path=expected.source_path,
        source_sha256=source_sha256,
        page_number=page_number,
        physical_type=physical,
        unrotated_bbox=list(page.rect * page.derotation_matrix),
        displayed_bbox=list(page.rect),
        rotation=page.rotation,
        render_dpi=dpi,
        render_path=preview(page.rect * page.derotation_matrix, f"p{page_number}.png"),
        native_text=text,
        native_character_count=len(text.strip()),
        native_blocks=json_geometry(blocks),
        native_layout=json_geometry(layout),
        vector_drawings=json_geometry(drawings),
        table_candidates=tables,
        images=observations,
        warnings=warnings,
        decision=decision,
    )


def inspect_corpus(
    root: Path,
    config: PipelineConfig,
    manifest: ExpectedManifest,
    *,
    document_id: str | None = None,
    page_number: int | None = None,
    dpi: int | None = None,
    render: bool = True,
) -> tuple[InspectionReport, list[PageInspection]]:
    root = root.resolve()
    config.resolve_directories(root)
    if pymupdf.version[0] != config.inspection.engine_version:
        raise ValueError("Versione PyMuPDF diversa dalla configurazione")
    dpi = config.extractor.render_dpi if dpi is None else dpi
    if not 72 <= dpi <= 600:
        raise ValueError("DPI ammessi: 72–600")
    selected = [
        d
        for d in manifest.documents
        if document_id is None or d.document_id == document_id
    ]
    if not selected:
        raise ValueError(f"document_id sconosciuto: {document_id}")
    if page_number is not None and (
        document_id is None or not 1 <= page_number <= selected[0].page_count
    ):
        raise ValueError("--page richiede --document e una pagina valida (da 1)")
    annotation_path = resolve_path(root, config.inspection.annotations_path)
    annotations = AnnotationSet.model_validate_json(
        annotation_path.read_text(encoding="utf-8")
    )
    inventory = check_inventory(root, config, manifest, document_id=document_id)
    issues = []
    before = {}
    groups = defaultdict(list)
    corpus = resolve_path(root, config.directories.corpus)
    # Include alias esatti e PDF inattesi: verifica tutti gli hash prima/dopo.
    candidates = sorted(corpus.rglob("*")) if corpus.is_dir() else []
    scoped_paths = (
        {doc.source_path for doc in selected}
        | {alias.source_path for alias in inventory.file_aliases}
        | set(inventory.unexpected_files)
    )
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix.lower() == ".pdf":
            relative = candidate.relative_to(root).as_posix()
            if document_id is not None and relative not in scoped_paths:
                continue
            try:
                actual = resolve_path(root, relative)
                if not actual.is_relative_to(corpus):
                    raise ValueError("PDF risolto fuori dal corpus")
                digest = hash_file(actual)
                before[relative] = digest
                groups[digest].append(relative)
            except (OSError, ValueError) as exc:
                issues.append(
                    {
                        "source_path": relative,
                        "code": "hash_failed",
                        "message": str(exc),
                    }
                )
    duplicates = [
        DuplicateGroup(source_sha256=digest, source_paths=paths)
        for digest, paths in sorted(groups.items())
        if len(paths) > 1
    ]
    for observed in inventory.documents:
        digest = before.get(observed.source_path)
        if digest is not None and observed.source_sha256 != digest:
            issues.append(
                {
                    "source_path": observed.source_path,
                    "code": "source_changed",
                    "message": "PDF cambiato tra inventario e ispezione.",
                }
            )
    pages = []
    documents = []
    for expected in selected:
        path = resolve_path(root, expected.source_path)
        digest = before.get(expected.source_path)
        if digest is None:
            continue  # Diagnostica dei mancanti/illeggibili già nell'inventario.
        try:
            with pymupdf.open(path) as pdf:
                if pdf.is_encrypted and not pdf.authenticate(""):
                    raise ValueError("PDF protetto da password")
                documents.append(
                    {
                        "document_id": expected.document_id,
                        "source_path": expected.source_path,
                        "source_sha256": digest,
                        "source_url": str(expected.source_url),
                        "title": expected.title,
                        "page_count": len(pdf),
                        "size_bytes": path.stat().st_size,
                        "pdf_metadata": pdf.metadata,
                        "pdf_format": pdf.metadata["format"],
                        "is_repaired": pdf.is_repaired,
                        "is_encrypted": pdf.is_encrypted,
                        "expected_treatment": expected.treatment.model_dump(
                            mode="json"
                        ),
                        "note": "Metadati grezzi: data di pubblicazione non attestata.",
                    }
                )
                for page in pdf:
                    if page_number is not None and page.number + 1 != page_number:
                        continue
                    try:
                        pages.append(
                            inspect_page(
                                root,
                                config,
                                expected,
                                digest,
                                page,
                                annotations,
                                dpi=dpi,
                                render=render,
                            )
                        )
                    except Exception as exc:
                        issues.append(
                            {
                                "document_id": expected.document_id,
                                "page_number": page.number + 1,
                                "code": "page_inspection_failed",
                                "message": str(exc),
                            }
                        )
        except Exception as exc:
            issues.append(
                {
                    "document_id": expected.document_id,
                    "code": "document_inspection_failed",
                    "message": str(exc),
                }
            )
    unchanged = True
    for relative, digest in before.items():
        try:
            same = hash_file(resolve_path(root, relative)) == digest
        except OSError:
            same = False
        if not same:
            unchanged = False
            issues.append(
                {
                    "source_path": relative,
                    "code": "source_changed",
                    "message": "Originale cambiato durante l'ispezione.",
                }
            )
    status = (
        "blocked"
        if inventory.status != "ok" or issues
        else "needs_review"
        if any(p.decision.route == "needs_review" for p in pages)
        else "ok"
    )
    report = InspectionReport(
        checked_at=inventory.checked_at.isoformat(),
        engine="pymupdf",
        engine_version=pymupdf.version[0],
        annotations_sha256=hash_file(annotation_path),
        inventory=inventory,
        scope={
            "document_id": document_id,
            "page_number": page_number,
            "dpi": dpi,
            "render": render,
        },
        documents=documents,
        page_count=len(pages),
        physical_counts=dict(sorted(Counter(p.physical_type for p in pages).items())),
        route_counts=dict(sorted(Counter(p.decision.route for p in pages).items())),
        duplicates=duplicates,
        issues=issues,
        status=status,
        originals_unchanged=unchanged,
        annotations_used=sum(
            i.classification == "reviewed" for p in pages for i in p.images
        ),
        notes=[
            "Testo nativo e layout sono diagnostici grezzi, non elementi normalizzati.",
            "OCR non eseguito: immagini e regioni disponibili per lo step 4.",
            "Le tabelle geometriche e le regioni raster sono candidati per lo step 5.",
            "Le immagini sconosciute richiedono revisione, senza esclusione implicita.",
            "Copie identiche: tutti i percorsi conservati; file inattesi bloccanti.",
        ],
    )
    return report, pages
