"""Continuità OCR delle righe aperte, senza unire immagini o riscrivere fonti.

Le linee di griglia usano la stessa morfologia della fase tabelle. Il raccordo
è conservativo: bordi aperti, colonne allineate e pagine consecutive della
stessa fonte. La struttura finale delle tabelle rimane nella fase 5.
"""

from final_workshop.ingestion.extraction.ocr_backend import content_key
from final_workshop.ingestion.extraction.ocr_schemas import (
    OcrContinuityCell,
    OcrTableContinuity,
)
from final_workshop.ingestion.schemas import BoundingBox, OcrSourceReference


def _clustered(values):
    groups = []
    for value in values:
        if not groups or value - groups[-1][-1] > 2:
            groups.append([])
        groups[-1].append(value)
    return [sum(group) / len(group) for group in groups]


def raster_table_edges(png, pixel_to_pdf, bbox):
    """Rileva i bordi su un singolo ritaglio non ruotato, anche senza PNG salvato."""
    import cv2
    import numpy as np

    a, b, c, d, e, f = pixel_to_pdf
    if abs(b) > 0.0001 or abs(c) > 0.0001 or a <= 0 or d <= 0:
        return None
    gray = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or min(gray.shape) < 31:
        return None
    height, width = gray.shape
    binary = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 5
    )
    horizontal = cv2.morphologyEx(
        binary,
        cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(1, width // 3), 1)),
    )
    vertical = cv2.morphologyEx(
        binary,
        cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(1, height // 5))),
    )
    xs = _clustered(
        np.flatnonzero(np.count_nonzero(vertical, axis=0) > height * 0.6).tolist()
    )
    ys = _clustered(
        np.flatnonzero(np.count_nonzero(horizontal, axis=1) > width * 0.5).tolist()
    )
    if len(xs) < 3 or not ys:
        return None
    # Uno spazio bianco dopo la tabella non è una riga troncata: tutti i
    # separatori verticali devono raggiungere il bordo del ritaglio.
    top_open = ys[0] > 3 and all(
        np.any(vertical[:3, max(0, int(x) - 1) : int(x) + 2]) for x in xs
    )
    bottom_open = height - 1 - ys[-1] > 3 and all(
        np.any(vertical[-3:, max(0, int(x) - 1) : int(x) + 2]) for x in xs
    )
    columns = [min(bbox[2], max(bbox[0], x * a + e)) for x in xs]
    return {
        "columns": columns,
        "open_start": bool(top_open),
        "open_end": bool(bottom_open),
        "first_row_bottom": min(bbox[3], ys[0] * d + f),
        "last_row_top": max(bbox[1], ys[-1] * d + f),
    }


def _intervening_content(left, right, regions, native_elements):
    for region in regions:
        if region.region_id in {left.region_id, right.region_id}:
            continue
        if region.document_id != left.document_id:
            continue
        if (
            region.page_number == left.page_number and region.bbox[3] > left.bbox[3] + 1
        ) or (
            region.page_number == right.page_number
            and region.bbox[1] < right.bbox[1] - 1
        ):
            return True
    for element in native_elements:
        if (
            element.document_id != left.document_id
            or element.extraction_status == "excluded"
        ):
            continue
        for box in element.bbox:
            if (
                box.page_number == left.page_number
                and box.coordinates[3] > left.bbox[3] + 1
            ) or (
                box.page_number == right.page_number
                and box.coordinates[1] < right.bbox[1] - 1
            ):
                return True
    return False


def _cells(left, right, before, after):
    cells, issues = [], []
    count = len(before["columns"]) - 1
    for column in range(count):
        refs, texts, boxes = [], [], []
        for region, geometry, y0, y1 in (
            (left, before, before["last_row_top"], left.bbox[3]),
            (right, after, right.bbox[1], after["first_row_bottom"]),
        ):
            x0, x1 = geometry["columns"][column : column + 2]
            boxes.append(
                BoundingBox(
                    page_number=region.page_number,
                    unit="pdf_points",
                    coordinates=(x0, y0, x1, y1),
                )
            )
            lines = sorted(
                (
                    line
                    for line in region.lines
                    if y0
                    <= (line.bbox.coordinates[1] + line.bbox.coordinates[3]) / 2
                    <= y1
                    and x0 <= (line.bbox.coordinates[0] + line.bbox.coordinates[2]) / 2
                    and (
                        (line.bbox.coordinates[0] + line.bbox.coordinates[2]) / 2 < x1
                        or column == count - 1
                        and (line.bbox.coordinates[0] + line.bbox.coordinates[2]) / 2
                        == x1
                    )
                ),
                key=lambda line: (
                    line.bbox.coordinates[1],
                    line.bbox.coordinates[0],
                    line.line_id,
                ),
            )
            for line in lines:
                lx0, _, lx1, _ = line.bbox.coordinates
                if min(lx1, x1) - max(lx0, x0) < (lx1 - lx0) * 0.8:
                    issues.append(
                        "Linea al confine tra colonne: verificare la continuità"
                    )
                if line.status != "ok":
                    issues.append("Linea OCR della riga continuata da verificare")
            if lines:
                refs.append(
                    OcrSourceReference(
                        page_number=region.page_number,
                        region_id=region.region_id,
                        line_ids=[line.line_id for line in lines],
                    )
                )
                texts.extend(line.text for line in lines)
        cells.append(
            OcrContinuityCell(
                previous_bbox=boxes[0],
                next_bbox=boxes[1],
                source_refs=refs,
                text="\n".join(texts),
            )
        )
    if left.status != "ok" or right.status != "ok":
        issues.append("Una regione OCR del raccordo richiede revisione")
    return cells, list(dict.fromkeys(issues))


def link_table_continuities(regions, geometries, native_pages, native_elements=()):
    """Raccorda solo abbinamenti univoci; non deduce intestazioni o testo mancante."""
    pages = {
        (page.document_id, page.page_number): page.inspection for page in native_pages
    }
    candidates = []
    tables = [region for region in regions if region.region_id in geometries]
    for left in tables:
        before = geometries[left.region_id]
        if not before["open_end"] or left.status == "extraction_failed":
            continue
        for right in tables:
            after = geometries[right.region_id]
            if (
                right.document_id != left.document_id
                or right.source_sha256 != left.source_sha256
                or right.page_number != left.page_number + 1
                or not after["open_start"]
                or right.status == "extraction_failed"
                or len(before["columns"]) != len(after["columns"])
                or any(
                    abs(x - y) > 2
                    for x, y in zip(
                        before["columns"],
                        after["columns"],
                    )
                )
            ):
                continue
            first = pages[left.document_id, left.page_number]
            second = pages[right.document_id, right.page_number]
            page_top, page_bottom = first.unrotated_bbox[1::2]
            edge_margin = min(72, max(36, (page_bottom - page_top) * 0.1))
            if (
                any(
                    abs(x - y) > 2
                    for x, y in zip(
                        first.unrotated_bbox,
                        second.unrotated_bbox,
                    )
                )
                or (
                    page_bottom - left.bbox[3] > edge_margin
                    or right.bbox[1] - page_top > edge_margin
                )
                or _intervening_content(left, right, regions, native_elements)
            ):
                continue
            candidates.append((left, right))
    result = []
    for left, right in candidates:
        if (
            sum(a.region_id == left.region_id for a, _ in candidates) != 1
            or sum(b.region_id == right.region_id for _, b in candidates) != 1
        ):
            continue
        cells, issues = _cells(
            left,
            right,
            geometries[left.region_id],
            geometries[right.region_id],
        )
        if not any(cell.source_refs for cell in cells):
            continue
        result.append(
            OcrTableContinuity(
                continuity_id="ocr-continuity-"
                + content_key(
                    {
                        "previous": left.cache_key,
                        "next": right.cache_key,
                        "cells": [cell.model_dump(mode="json") for cell in cells],
                        "method": "raster_open_edges_v1",
                    }
                )[:24],
                document_id=left.document_id,
                previous_region_id=left.region_id,
                next_region_id=right.region_id,
                previous_cache_key=left.cache_key,
                next_cache_key=right.cache_key,
                cells=cells,
                issues=issues,
                status="needs_review" if issues else "ok",
            )
        )
    return sorted(
        result,
        key=lambda item: (
            item.document_id,
            next(
                r.page_number for r in regions if r.region_id == item.previous_region_id
            ),
            item.previous_region_id,
        ),
    )
