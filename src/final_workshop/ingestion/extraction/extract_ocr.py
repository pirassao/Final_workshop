"""Step 4: OCR dei ritagli revisionati, senza ricostruire celle o chunk.

Strategia per blocchi da L10.7; Element/provenienza da L13.7.
Adattamento: geometria PDF, worker locale, risposta originale e cache verificata.
"""

import hashlib
import json
import math
from collections import Counter
from datetime import UTC, datetime

import pymupdf

from final_workshop.ingestion.config import resolve_path
from final_workshop.ingestion.extraction.extract_native import extract_native_corpus
from final_workshop.ingestion.extraction.inspection import clipped_bbox
from final_workshop.ingestion.inventory import hash_file
from final_workshop.ingestion.extraction.ocr_backend import (
    OcrExecutionError,
    RapidOcrBackend,
    content_key,
    engine_parameters,
    model_manifest,
)
from final_workshop.ingestion.extraction.ocr_continuity import (
    link_table_continuities,
    raster_table_edges,
)
from final_workshop.ingestion.extraction.ocr_schemas import (
    OcrAnnotationSet,
    OcrBundle,
    OcrCropResult,
    OcrCropSelection,
    OcrExtractionReport,
    OcrLine,
    OcrPageResult,
    OcrRegionResult,
    OcrResponse,
)
from final_workshop.ingestion.schemas import (
    BoundingBox,
    Element,
    OcrSourceReference,
    RecordSet,
)
from final_workshop.reporting.artifacts import artifact_path, write_json


def preserve_json(value):
    """Valori numerici invalidi rimangono espliciti in diagnostica JSON valida."""
    if isinstance(value, float) and not math.isfinite(value):
        return {"invalid_numeric_value": repr(value)}
    if isinstance(value, dict):
        return {key: preserve_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [preserve_json(item) for item in value]
    return value


def seal_response(value):
    value.pop("payload_sha256", None)
    value["payload_sha256"] = content_key(value)
    return value


def render_ocr_crop(page, bbox, dpi):
    """PNG e matrice da pixel locali a punti PDF non ruotati.

    L'origine intera del pixmap evita errori di rounding ai bordi del ritaglio.
    """
    clip = clipped_bbox(page, bbox)
    if clip is None:
        raise ValueError("Crop OCR esterno alla pagina")
    pix = page.get_pixmap(dpi=dpi, clip=clip * page.rotation_matrix, alpha=False)
    scale = dpi / 72
    transform = (
        pymupdf.Matrix(1 / scale, 0, 0, 1 / scale, pix.x / scale, pix.y / scale)
        * page.derotation_matrix
    )
    png = pix.tobytes("png")
    return png, pix.width, pix.height, list(transform)


def line_bbox(quad, transform, page_number):
    points = [pymupdf.Point(point) * pymupdf.Matrix(transform) for point in quad]
    return BoundingBox(
        page_number=page_number,
        unit="pdf_points",
        coordinates=(
            max(0, min(p.x for p in points)),
            max(0, min(p.y for p in points)),
            max(p.x for p in points),
            max(p.y for p in points),
        ),
    )


def selection_for(annotation, region):
    if annotation is None:
        return [
            OcrCropSelection(crop_id="full", bbox=region.bbox, purpose=region.reason)
        ]
    if any(abs(a - b) > 0.1 for a, b in zip(annotation.region_bbox, region.bbox)):
        raise ValueError("Annotazione OCR con bbox obsoleto")
    return annotation.crops


def run_with_retry(backend, png, retries):
    errors = []
    for attempt in range(retries + 1):
        try:
            return backend.recognize(png), attempt + 1, errors
        except OcrExecutionError as exc:
            errors.append(str(exc))
            backend.close()
            if attempt == retries:
                raise OcrExecutionError("; ".join(errors)) from exc
    raise AssertionError("Retry non raggiungibile")


def extract_region(
    root,
    config,
    page,
    source,
    region,
    annotation,
    backend,
    models,
    *,
    dpi,
    render,
    use_cache,
):
    issues, crops, lines, inputs = [], [], [], []
    warnings = []
    raw = {"region_id": region.region_id, "requests": []}
    key = content_key({"source": source.source_sha256, "region": region.region_id})
    cache_hit = False
    raw_path = None
    try:
        if annotation and (
            annotation.source_sha256 != source.source_sha256
            or annotation.page_number != source.page_number
        ):
            raise ValueError("Annotazione OCR non corrispondente alla fonte")
        selections = selection_for(annotation, region)
        for selection in selections:
            png, width, height, transform = render_ocr_crop(page, selection.bbox, dpi)
            inputs.append((selection, png, width, height, transform))
        parameters = engine_parameters(root, config, models)
        # I percorsi assoluti non entrano nell'identità portabile della cache.
        parameters = {
            k: v
            for k, v in parameters.items()
            if not k.endswith("model_path") and k != "Global.model_root_dir"
        }
        identity = {
            "source_sha256": source.source_sha256,
            "region_id": region.region_id,
            "region_bbox": list(region.bbox),
            "role": region.role,
            "extraction_version": "ocr-1.0",
            "engine_version": config.ocr.engine_version,
            "runtime_version": backend.runtime_version,
            "models": models["models"],
            "parameters": parameters,
            "dpi": dpi,
            "pymupdf_version": pymupdf.version[0],
            "crops": [
                {
                    "selection": s.model_dump(mode="json"),
                    "png_sha256": hashlib.sha256(png).hexdigest(),
                    "pixel_width": w,
                    "pixel_height": h,
                    "pixel_to_pdf": t,
                }
                for s, png, w, h, t in inputs
            ],
        }
        key = content_key(identity)
        raw.update(cache_key=key, identity=identity)
        raw_path = artifact_path(
            root, config.directories.raw_responses, f"ocr/{key}.json"
        )
        cache_path = artifact_path(root, config.directories.cache, f"ocr/{key}.json")
        if use_cache and cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                checksum = cached.pop("payload_sha256", None)
                if checksum != content_key(cached):
                    raise ValueError("Checksum della risposta cache non valido")
                cached["payload_sha256"] = checksum
                if cached["cache_key"] != key or cached["identity"] != identity:
                    raise ValueError("Fingerprint cache non corrispondente")
                cached_crops = [
                    OcrCropResult.model_validate(c) for c in cached["crops"]
                ]
                if len(cached_crops) != len(inputs):
                    raise ValueError("Numero crop cache incoerente")
                for c, (selection, png, width, height, transform) in zip(
                    cached_crops, inputs
                ):
                    if (
                        c.crop_id != selection.crop_id
                        or c.bbox != tuple(selection.bbox)
                        or c.png_sha256 != hashlib.sha256(png).hexdigest()
                        or c.pixel_width != width
                        or c.pixel_height != height
                        or c.pixel_to_pdf != tuple(transform)
                    ):
                        raise ValueError("Geometria cache non corrispondente")
                crops = cached_crops
                raw = cached
                cache_hit = True
            except (OSError, ValueError, KeyError, TypeError) as exc:
                warnings.append(f"Cache invalida rigenerata: {exc}")
        for index, (selection, png, width, height, transform) in enumerate(inputs):
            preview = None
            if render:
                path = artifact_path(
                    root,
                    config.directories.renders,
                    f"ocr/{key}/{selection.crop_id}.png",
                )
                path.write_bytes(png)
                preview = path.relative_to(root).as_posix()
            if cache_hit:
                crops[index].preview_path = preview
                continue
            response, attempts, errors = run_with_retry(
                backend, png, config.extractor.max_retries
            )
            raw["requests"].append(
                {
                    "crop_id": selection.crop_id,
                    "response": response,
                    "attempts": attempts,
                    "errors": errors,
                }
            )
            raw["effective_parameters"] = getattr(backend, "effective_parameters", {})
            parsed = OcrResponse.model_validate(response)
            crops.append(
                OcrCropResult(
                    crop_id=selection.crop_id,
                    purpose=selection.purpose,
                    bbox=selection.bbox,
                    dpi=dpi,
                    pixel_width=width,
                    pixel_height=height,
                    pixel_to_pdf=transform,
                    png_sha256=hashlib.sha256(png).hexdigest(),
                    preview_path=preview,
                    response=parsed,
                    attempts=attempts,
                    attempt_errors=errors,
                )
            )
        if annotation and annotation.reviews and annotation.reviewed_cache_key != key:
            issues.append(
                {"code": "ocr_review_stale", "message": "Revisioni OCR obsolete"}
            )
        reviews = (
            {r.line_id: r for r in annotation.reviews}
            if (annotation and annotation.reviewed_cache_key == key)
            else {}
        )
        for crop in crops:
            if not crop.response.txts:
                issues.append(
                    {
                        "code": "ocr_crop_empty",
                        "crop_id": crop.crop_id,
                        "message": "Crop informativo senza testo OCR",
                    }
                )
            for index, (text, quad, score) in enumerate(
                zip(crop.response.txts, crop.response.boxes, crop.response.scores)
            ):
                line_id = f"{region.region_id}.{key[:12]}.{crop.crop_id}.l{index + 1}"
                review = reviews.get(line_id)
                if review and review.raw_text != text:
                    issues.append(
                        {
                            "code": "ocr_review_text_mismatch",
                            "line_id": line_id,
                            "message": "Revisione con testo sorgente diverso",
                        }
                    )
                    review = None
                accepted = review is not None or score >= config.ocr.review_threshold
                status = "ok" if accepted and text.strip() else "needs_review"
                output_text = (
                    review.replacement_text
                    if review and review.replacement_text is not None
                    else text
                )
                line = OcrLine(
                    line_id=line_id,
                    document_id=source.document_id,
                    page_number=source.page_number,
                    region_id=region.region_id,
                    crop_id=crop.crop_id,
                    response_index=index,
                    raw_text=text,
                    text=output_text,
                    quad_pixels=quad,
                    bbox=line_bbox(quad, crop.pixel_to_pdf, source.page_number),
                    score=score,
                    status=status,
                    review=review,
                )
                lines.append(line)
                if status == "needs_review":
                    issues.append(
                        {
                            "code": "ocr_low_score",
                            "line_id": line_id,
                            "message": f"Score {score:.4f}: {text}",
                        }
                    )
        missing_reviews = set(reviews) - {line.line_id for line in lines}
        if missing_reviews:
            issues.append(
                {
                    "code": "ocr_review_line_missing",
                    "message": str(sorted(missing_reviews)),
                }
            )
        raw["crops"] = [c.model_dump(mode="json") for c in crops]
        # Solo risposte strutturalmente valide entrano nella cache; lo score
        # viene sempre valutato di nuovo con le revisioni correnti.
        if use_cache and not cache_hit:
            write_json(cache_path, seal_response(raw))
        status = "needs_review" if issues else "ok"
    except (OSError, ValueError, OcrExecutionError) as exc:
        status = "extraction_failed"
        issues.append({"code": "ocr_extraction_failed", "message": str(exc)})
        raw["error"] = str(exc)
        # I crop già riconosciuti restano disponibili anche se un successivo
        # crop fallisce. Si ricostruiscono le linee dalla loro risposta grezza.
        lines = []
        for crop in crops:
            for index, (text, quad, score) in enumerate(
                zip(crop.response.txts, crop.response.boxes, crop.response.scores)
            ):
                lines.append(
                    OcrLine(
                        line_id=(
                            f"{region.region_id}.{key[:12]}.{crop.crop_id}.l{index + 1}"
                        ),
                        document_id=source.document_id,
                        page_number=source.page_number,
                        region_id=region.region_id,
                        crop_id=crop.crop_id,
                        response_index=index,
                        raw_text=text,
                        text=text,
                        quad_pixels=quad,
                        bbox=line_bbox(quad, crop.pixel_to_pdf, source.page_number),
                        score=score,
                        status="needs_review",
                    )
                )
    if raw_path is None:
        raw_path = artifact_path(
            root, config.directories.raw_responses, f"ocr/{key}.json"
        )
    # La risposta originale viene conservata anche per errori di parsing.
    write_json(raw_path, seal_response(preserve_json(raw)))
    return OcrRegionResult(
        document_id=source.document_id,
        source_sha256=source.source_sha256,
        page_number=source.page_number,
        region_id=region.region_id,
        role=region.role,
        bbox=region.bbox,
        cache_key=key,
        cache_hit=cache_hit,
        raw_response_path=raw_path.relative_to(root).as_posix(),
        crops=crops,
        lines=lines,
        status=status,
        issues=issues,
        omitted_content_reason=annotation.omitted_content_reason
        if annotation
        else None,
    ), warnings


def elements_for_region(region, document):
    # Tabelle: un frammento per regione, senza duplicare le linee nella prosa.
    groups = (
        [region.lines]
        if region.role == "table"
        else [
            [line for line in region.lines if line.crop_id == crop.crop_id]
            for crop in region.crops
        ]
    )
    if not groups or not any(groups):
        groups = [[]]
    elements = []
    for index, group in enumerate(groups, 1):
        group = sorted(
            group,
            key=lambda line: (
                line.bbox.coordinates[1],
                line.bbox.coordinates[0],
                line.line_id,
            ),
        )
        status = "pending" if region.role == "table" else "ok"
        if region.status != "ok":
            status = (
                "extraction_failed"
                if region.status == "extraction_failed"
                else "needs_review"
            )
        element_id = (
            "ocr-"
            + content_key(
                {
                    "region": region.region_id,
                    "cache_key": region.cache_key,
                    "group": index,
                }
            )[:24]
        )
        elements.append(
            Element(
                element_id=element_id,
                document_id=region.document_id,
                page_numbers=[region.page_number],
                bbox=[line.bbox for line in group]
                or [
                    BoundingBox(
                        page_number=region.page_number,
                        unit="pdf_points",
                        coordinates=region.bbox,
                    )
                ],
                section_id=f"{region.document_id}.ocr.{content_key(region.region_id)[:12]}",
                section_path=[document.title],
                element_type="table" if region.role == "table" else "text",
                text="\n".join(line.text for line in group),
                raw_text="\n".join(line.raw_text for line in group),
                extraction_method="ocr",
                extraction_status=status,
                confidence=min((line.score for line in group), default=None),
                review_notes=[issue["message"] for issue in region.issues],
                ocr_source_refs=[
                    OcrSourceReference(
                        page_number=region.page_number,
                        region_id=region.region_id,
                        line_ids=[line.line_id for line in group],
                    )
                ]
                if group
                else [],
            )
        )
    return elements


def extract_ocr_corpus(
    root,
    config,
    manifest,
    *,
    document_id=None,
    page_number=None,
    dpi=None,
    render=True,
    use_cache=True,
    backend=None,
    verified_models=None,
):
    root = root.resolve()
    config.resolve_directories(root)
    if (
        config.extractor.image_backend != "rapidocr"
        or config.extractor.ocr_languages != ["eng"]
    ):
        raise ValueError("La fase 4 richiede backend rapidocr e ocr_languages=[eng]")
    selected = [
        d
        for d in manifest.documents
        if document_id is None or d.document_id == document_id
    ]
    if not selected or (
        page_number is not None
        and (document_id is None or not 1 <= page_number <= selected[0].page_count)
    ):
        raise ValueError(
            "Filtro documento/pagina non valido; --page richiede --document"
        )
    dpi = config.extractor.render_dpi if dpi is None else dpi
    if not 72 <= dpi <= 600:
        raise ValueError("DPI OCR deve essere tra 72 e 600")
    annotations_path = resolve_path(root, config.ocr.annotations_path)
    annotations_hash = hash_file(annotations_path)
    annotations = OcrAnnotationSet.model_validate_json(
        annotations_path.read_text(encoding="utf-8")
    )
    models = (
        verified_models if verified_models is not None else model_manifest(root, config)
    )
    native = extract_native_corpus(
        root, config, manifest, document_id=document_id, dpi=dpi, render=render
    )
    own_backend = backend is None
    backend = backend or RapidOcrBackend(root, config, models)
    elements = [e.model_copy(deep=True) for e in native.records.elements]
    documents = [d.model_copy(deep=True) for d in native.records.documents]
    doc_index = {d.document_id: d for d in documents}
    regions, pages, notes = [], [], []
    table_geometries = {}
    issues = list(native.report.issues)
    scope_annotations = [
        a for a in annotations.annotations if a.document_id in doc_index
    ]
    planned = {
        r.region_id
        for p in native.pages
        for image in p.inspection.images
        for r in image.regions
        if r.action == "ocr"
    }
    for annotation in scope_annotations:
        if annotation.region_id not in planned:
            issues.append(
                {
                    "code": "ocr_annotation_unmatched",
                    "document_id": annotation.document_id,
                    "message": (
                        f"Regione OCR annotata non presente: {annotation.region_id}"
                    ),
                }
            )
    try:
        for doc in documents:
            own_pages = [p for p in native.pages if p.document_id == doc.document_id]
            if not own_pages:
                continue  # Inventario bloccato: nessuna pagina da riaprire.
            with pymupdf.open(resolve_path(root, doc.source_path)) as pdf:
                for native_page in own_pages:
                    observation = native_page.inspection
                    page_regions = []
                    for image in observation.images:
                        for region in image.regions:
                            if region.action != "ocr":
                                continue
                            annotation = next(
                                (
                                    a
                                    for a in scope_annotations
                                    if a.region_id == region.region_id
                                ),
                                None,
                            )
                            result, warnings = extract_region(
                                root,
                                config,
                                pdf[observation.page_number - 1],
                                observation,
                                region,
                                annotation,
                                backend,
                                models,
                                dpi=dpi,
                                render=render,
                                use_cache=use_cache and config.extractor.cache_enabled,
                            )
                            regions.append(result)
                            page_regions.append(result)
                            notes.extend(warnings)
                            if (
                                result.role == "table"
                                and result.status != "extraction_failed"
                            ):
                                source_page = pdf[observation.page_number - 1]
                                rotation = source_page.rotation
                                try:
                                    source_page.set_rotation(0)
                                    png, _, _, transform = render_ocr_crop(
                                        source_page, result.bbox, dpi
                                    )
                                    geometry = raster_table_edges(
                                        png, transform, result.bbox
                                    )
                                    if geometry:
                                        table_geometries[result.region_id] = geometry
                                finally:
                                    source_page.set_rotation(rotation)
                            elements.extend(elements_for_region(result, doc))
                            issues.extend(
                                {
                                    **i,
                                    "document_id": doc.document_id,
                                    "page_number": observation.page_number,
                                    "region_id": region.region_id,
                                }
                                for i in result.issues
                            )
                    page_elements = [
                        e.element_id
                        for e in elements
                        if e.document_id == doc.document_id
                        and observation.page_number in e.page_numbers
                    ]
                    status = (
                        "extraction_failed"
                        if any(r.status == "extraction_failed" for r in page_regions)
                        else "needs_review"
                        if native_page.native_status
                        in {"needs_review", "extraction_failed"}
                        or any(r.status == "needs_review" for r in page_regions)
                        else "excluded"
                        if native_page.native_status == "excluded"
                        else "ok"
                    )
                    pages.append(
                        OcrPageResult(
                            document_id=doc.document_id,
                            page_number=observation.page_number,
                            element_ids=page_elements,
                            region_ids=[r.region_id for r in page_regions],
                            excluded_region_ids=observation.decision.excluded_region_ids,
                            status=status,
                        )
                    )
    finally:
        if own_backend:
            backend.close()
    table_continuities = link_table_continuities(
        regions, table_geometries, native.pages, native.records.elements
    )
    for continuity in table_continuities:
        if continuity.status != "ok":
            issues.append(
                {
                    "code": "ocr_table_continuity_review",
                    "document_id": continuity.document_id,
                    "continuity_id": continuity.continuity_id,
                    "message": "; ".join(continuity.issues),
                }
            )
            region_ids = {continuity.previous_region_id, continuity.next_region_id}
            for page in pages:
                if region_ids.intersection(page.region_ids):
                    page.status = "needs_review"
    # Sequenza unica nell'export combinato; ID e contenuti nativi restano esatti.
    for doc in documents:
        own = [e for e in elements if e.document_id == doc.document_id]

        def position(element):
            boxes = [
                box
                for box in element.bbox
                if box.page_number == min(element.page_numbers)
            ]
            if not element.ocr_source_refs:
                # Ordine nativo già revisionato: l'inserimento OCR usa la prima bbox.
                return (
                    min(element.page_numbers),
                    min((b.coordinates[1] for b in boxes), default=0),
                    min((b.coordinates[0] for b in boxes), default=0),
                    element.reading_order or 0,
                )
            return (
                min(element.page_numbers),
                min(b.coordinates[1] for b in boxes),
                min(b.coordinates[0] for b in boxes),
                0,
            )

        # Inserire OCR tra gli elementi nativi senza riordinare fra loro i nativi.
        ordered = sorted(
            [e for e in own if not e.ocr_source_refs],
            key=lambda e: e.reading_order or 0,
        )
        ocr_elements = [e for e in own if e.extraction_method == "ocr"]
        ordered = [e for e in ordered if e.extraction_method != "ocr"]
        for element in sorted(ocr_elements, key=position):
            insert_at = next(
                (
                    i
                    for i, existing in enumerate(ordered)
                    if position(existing) > position(element)
                ),
                len(ordered),
            )
            ordered.insert(insert_at, element)
        for order, element in enumerate(ordered, 1):
            element.reading_order = order
        own_pages = [p for p in pages if p.document_id == doc.document_id]
        doc.status = (
            "needs_review"
            if any(p.status in {"needs_review", "extraction_failed"} for p in own_pages)
            or any(i.get("document_id") == doc.document_id for i in issues)
            else "partial"
            if any(e.extraction_status == "pending" for e in own)
            else "excluded"
            if own_pages and all(p.status == "excluded" for p in own_pages)
            else "ok"
        )
    unchanged = native.report.originals_unchanged
    for doc in documents:
        try:
            current_hash = hash_file(resolve_path(root, doc.source_path))
        except OSError:
            current_hash = None
        if current_hash != doc.source_sha256:
            unchanged = False
            doc.status = "needs_review"
            issues.append(
                {
                    "code": "source_changed",
                    "document_id": doc.document_id,
                    "message": "PDF originale modificato durante OCR",
                }
            )
    blocked = native.report.status == "blocked" or not unchanged
    if hash_file(annotations_path) != annotations_hash:
        blocked = True
        issues.append(
            {
                "code": "ocr_annotations_changed",
                "message": "Annotazioni cambiate durante OCR",
            }
        )
    if verified_models is None:
        try:
            model_manifest(root, config)
        except ValueError as exc:
            blocked = True
            issues.append({"code": "ocr_models_changed", "message": str(exc)})
    visible_pages = [
        p for p in pages if page_number is None or p.page_number == page_number
    ]
    included = {eid for p in visible_pages for eid in p.element_ids}
    # Il filtro pagina include anche l'evidenza OCR del raccordo, conservando
    # il contratto dei nativi della sola pagina richiesta. Si espande fino alla
    # chiusura per le tabelle che continuano su più di due pagine.
    if page_number is not None:
        region_pages = {r.region_id: (r.document_id, r.page_number) for r in regions}
        visible_keys = {(p.document_id, p.page_number) for p in visible_pages}
        while True:
            expanded = set(visible_keys)
            for continuity in table_continuities:
                pair = {
                    region_pages[continuity.previous_region_id],
                    region_pages[continuity.next_region_id],
                }
                if pair.intersection(visible_keys):
                    expanded.update(pair)
            if expanded == visible_keys:
                break
            visible_keys = expanded
        visible_pages = [
            p for p in pages if (p.document_id, p.page_number) in visible_keys
        ]
        included.update(
            e.element_id
            for e in elements
            if e.extraction_method == "ocr"
            and any((e.document_id, n) in visible_keys for n in e.page_numbers)
        )
    visible_elements = [e for e in elements if e.element_id in included]
    # Gli elementi multipagina necessitano delle pagine sorgente aggiuntive.
    needed_pages = {
        (e.document_id, number) for e in visible_elements for number in e.page_numbers
    }
    visible_pages = [
        p
        for p in pages
        if (p.document_id, p.page_number) in needed_pages or p in visible_pages
    ]
    for p in visible_pages:
        p.element_ids = [eid for eid in p.element_ids if eid in included]
    visible_regions = [
        r
        for r in regions
        if any(
            p.document_id == r.document_id and p.page_number == r.page_number
            for p in visible_pages
        )
    ]
    visible_region_ids = {r.region_id for r in visible_regions}
    visible_continuities = [
        c
        for c in table_continuities
        if {c.previous_region_id, c.next_region_id} <= visible_region_ids
    ]
    status = (
        "blocked"
        if blocked
        else "needs_review"
        if issues
        or any(p.status in {"needs_review", "extraction_failed"} for p in pages)
        else "ok"
    )
    report = OcrExtractionReport(
        checked_at=datetime.now(UTC).isoformat(),
        engine_version=config.ocr.engine_version,
        runtime_version=backend.runtime_version,
        models=models["models"],
        parameters={
            "dpi": dpi,
            "review_threshold": config.ocr.review_threshold,
            "timeout_seconds": config.extractor.timeout_seconds,
            "max_retries": config.extractor.max_retries,
            "text_score": 0.0,
            "ocr_languages": ["eng"],
            "cpu": True,
            "table_continuity_method": "raster_open_edges_v1",
        },
        annotations_sha256=annotations_hash,
        scope={"document_id": document_id, "page_number": page_number},
        page_count=len(visible_pages),
        region_counts=dict(Counter(r.status for r in visible_regions)),
        element_counts=dict(Counter(e.element_type for e in visible_elements)),
        deferred_counts={
            "tables": sum(
                e.extraction_status == "pending" and e.element_type == "table"
                for e in visible_elements
            ),
            "ocr_regions": sum(r.status != "ok" for r in visible_regions),
        },
        document_statuses={d.document_id: d.status for d in documents},
        issues=issues,
        originals_unchanged=unchanged,
        status=status,
        notes=[
            "Step 4: testo inglese e recapiti; score non calibrato. "
            "Confronto con la fonte richiesto.",
            "Tabelle raster: testo/coordinate e raccordi delle righe aperte "
            "tra pagine consecutive; struttura finale delle celle allo step 5.",
            f"Continuità OCR tra pagine: {len(visible_continuities)}; "
            "solo bordi aperti e colonne allineate, senza unire le immagini.",
            "Chunk vuoti; esclusioni conservate; nessuna traduzione o completamento.",
            *notes,
        ],
    )
    return OcrBundle(
        native=native,
        report=report,
        records=RecordSet(documents=documents, elements=visible_elements, chunks=[]),
        pages=visible_pages,
        regions=visible_regions,
        table_continuities=visible_continuities,
    )
