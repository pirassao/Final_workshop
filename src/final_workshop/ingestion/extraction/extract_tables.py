"""Fase 5: geometria tabellare locale e serializzazione con fonti risolvibili.

Riuso concettuale: serialise_table_to_markdown L13.7; nessun chunking qui.
Linee raster: morfologia OpenCV, tutorial ufficiale morph_lines_detection.
"""

import hashlib
import html
from collections import Counter, defaultdict
from datetime import UTC, datetime
from importlib.metadata import version

import pymupdf

from final_workshop.ingestion.config import resolve_path
from final_workshop.ingestion.extraction.extract_ocr import (
    extract_ocr_corpus,
    render_ocr_crop,
)
from final_workshop.ingestion.inventory import hash_file
from final_workshop.ingestion.extraction.ocr_backend import content_key
from final_workshop.ingestion.schemas import BoundingBox, Element, RecordSet
from final_workshop.ingestion.extraction.table_schemas import (
    TableAnnotationSet,
    TableBundle,
    TableCell,
    TableExtractionReport,
    TableFragment,
    TableLogicalCell,
    TableNote,
    TablePageResult,
    TableResult,
    TableRow,
    TableTextReference,
)
from final_workshop.reporting.artifacts import artifact_path


def source_atoms(bundle, element):
    """Linee originali richieste dall'elemento, nello stesso ordine delle fonti."""
    result = []
    for ref in element.source_refs:
        page = next(
            p
            for p in bundle.native.pages
            if (p.document_id, p.page_number) == (element.document_id, ref.page_number)
        )
        lines = {line["line_id"]: line for line in page.lines}
        for index in range(ref.line_start, ref.line_end + 1):
            line = lines[f"{ref.block_id}.l{index}"]
            result.append(
                {
                    "kind": "native",
                    "line_id": line["line_id"],
                    "page": ref.page_number,
                    "raw": line["text"],
                    "text": line["text"],
                    "bbox": line["bbox"],
                    "status": "ok",
                }
            )
    for ref in element.ocr_source_refs:
        region = next(r for r in bundle.regions if r.region_id == ref.region_id)
        lines = {line.line_id: line for line in region.lines}
        for lid in ref.line_ids:
            line = lines[lid]
            result.append(
                {
                    "kind": "ocr",
                    "line_id": lid,
                    "page": ref.page_number,
                    "raw": line.raw_text,
                    "text": line.text,
                    "bbox": line.bbox.coordinates,
                    "status": line.status,
                }
            )
    return result


def reference(atom, start=0, end=None):
    return TableTextReference(
        kind=atom["kind"],
        line_id=atom["line_id"],
        page_number=atom["page"],
        start=start,
        end=len(atom["raw"]) if end is None else end,
    )


def reference_text(atom, ref):
    if ref.start == 0 and ref.end == len(atom["raw"]):
        return atom["text"]
    if len(atom["text"]) != len(atom["raw"]):
        raise ValueError("Divisione ambigua di una linea OCR revisionata")
    return atom["text"][ref.start : ref.end]


def markdown_cell(value):
    if value is None:
        return "[illeggibile]"
    return (
        html.escape(value, quote=False)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "<br>")
    )


def serialise_table_to_markdown(table):
    """Escape strutturale, senza correggere valori o normalizzare il corpus."""
    lines = ["### " + markdown_cell(table.title)]
    if table.title_origin == "technical":
        lines.append("Titolo tecnico della rappresentazione; non stampato nella fonte.")
    if table.header_origin == "generated":
        lines.append(
            "Intestazioni tecniche: la fonte non presenta una riga di intestazione."
        )
    if table.headers:
        lines.extend(
            [
                "| " + " | ".join(markdown_cell(h) for h in table.headers) + " |",
                "| " + " | ".join("---" for _ in table.headers) + " |",
            ]
        )
        lines.extend(
            "| " + " | ".join(markdown_cell(c.value) for c in row.cells) + " |"
            for row in table.rows
        )
    for note in table.notes:
        lines.extend(["", "Nota: " + markdown_cell(note.text)])
    return "\n".join(lines)


def clustered(values, tolerance=1.0):
    groups = []
    for value in sorted(values):
        if not groups or value - groups[-1][-1] > tolerance:
            groups.append([])
        groups[-1].append(value)
    return [sum(g) / len(g) for g in groups]


def native_grid(candidate, annotation=None):
    boxes = [box for box in candidate["cell_bboxes"] if box is not None]
    discarded = []
    if annotation and annotation.native_trailing_border_artifact:
        last_y = max(b[1] for b in boxes)
        discarded = [b for b in boxes if b[1] == last_y]
        bounds = candidate["bbox"]
        if len(discarded) != 1 or any(
            abs(discarded[0][i] - bounds[i]) > 1 for i in [0, 2, 3]
        ):
            raise ValueError("Il bordo vuoto annotato non corrisponde alla geometria")
        boxes = [b for b in boxes if b not in discarded]
    ys = clustered({b[1] for b in boxes})
    xs = clustered({b[0] for b in boxes})
    if (
        len(ys) != candidate["row_count"] - len(discarded)
        or len(xs) != candidate["column_count"]
    ):
        raise ValueError("Griglia nativa con celle unite o confini ambigui")
    grid = [[None for _ in xs] for _ in ys]
    for box in boxes:
        row = min(range(len(ys)), key=lambda r: abs(ys[r] - box[1]))
        col = min(range(len(xs)), key=lambda c: abs(xs[c] - box[0]))
        if grid[row][col] is not None:
            raise ValueError("Geometria nativa sovrapposta")
        grid[row][col] = list(box)
    if any(box is None for row in grid for box in row):
        raise ValueError("Celle native mancanti: non equivalgono a celle vuote")
    return grid, {
        "candidate_id": candidate["candidate_id"],
        "cell_bboxes": grid,
        "detected_header": candidate["header"],
        "discarded_border_artifacts": discarded,
    }


def raster_grid(page, bbox, dpi, annotation):
    import cv2
    import numpy as np

    rotation = page.rotation
    try:
        page.set_rotation(0)
        png, width, height, transform = render_ocr_crop(page, bbox, dpi)
    finally:
        page.set_rotation(rotation)
    gray = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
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
    ys = clustered(
        np.flatnonzero(np.count_nonzero(horizontal, axis=1) > width * 0.5).tolist(), 2
    )
    xs = clustered(
        np.flatnonzero(np.count_nonzero(vertical, axis=0) > height * 0.6).tolist(), 2
    )
    if annotation.open_start:
        if ys and ys[0] < 3:
            raise ValueError("Il bordo iniziale annotato aperto è invece chiuso")
        ys.insert(0, 0.0)
    if annotation.open_end:
        if ys and height - ys[-1] < 3:
            raise ValueError("Il bordo finale annotato aperto è invece chiuso")
        ys.append(float(height))
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError("Linee di griglia raster insufficienti")
    matrix = pymupdf.Matrix(transform)
    grid = []
    for y0, y1 in zip(ys, ys[1:]):
        row = []
        for x0, x1 in zip(xs, xs[1:]):
            rect = pymupdf.Rect(x0, y0, x1, y1) * matrix
            row.append(list(rect))
        grid.append(row)
    return (
        grid,
        png,
        {
            "threshold": "adaptive_mean_inverse",
            "block_size": 31,
            "constant": 5,
            "horizontal_kernel": [width // 3, 1],
            "vertical_kernel": [1, height // 5],
            "coverage": [0.5, 0.6],
            "x_pixels": xs,
            "y_pixels": ys,
            "pixel_width": width,
            "pixel_height": height,
            "pixel_to_pdf": transform,
            "png_sha256": hashlib.sha256(png).hexdigest(),
            "cell_bboxes": grid,
        },
    )


def overlap(box, cell):
    area = max(0, min(box[2], cell[2]) - max(box[0], cell[0])) * max(
        0, min(box[3], cell[3]) - max(box[1], cell[1])
    )
    return area / max(0.000001, (box[2] - box[0]) * (box[3] - box[1]))


def assign_atoms(atoms, grid, splits):
    assigned = defaultdict(list)
    for atom in atoms:
        rule = next((s for s in splits if s.raw_text == atom["raw"]), None)
        if rule:
            row = max(
                range(len(grid)),
                key=lambda r: max(overlap(atom["bbox"], c) for c in grid[r]),
            )
            if max(overlap(atom["bbox"], c) for c in grid[row]) < 0.25:
                raise ValueError("Linea divisa fuori dalla griglia")
            for part in rule.parts:
                assigned[row, part.column].append(
                    (atom, reference(atom, part.start, part.end))
                )
            continue
        scores = sorted(
            (overlap(atom["bbox"], box), r, c)
            for r, row in enumerate(grid)
            for c, box in enumerate(row)
        )
        best = scores[-1]
        if best[0] < 0.5 or (len(scores) > 1 and scores[-2][0] > 0.3):
            raise ValueError(
                f"Linea con associazione ambigua alle celle: {atom['raw']}"
            )
        assigned[best[1], best[2]].append((atom, reference(atom)))
    for values in assigned.values():
        values.sort(
            key=lambda pair: (
                pair[0]["bbox"][1],
                pair[0]["bbox"][0],
                pair[1].start,
                pair[0]["line_id"],
            )
        )
    return assigned


def source_key(bundle, element):
    if element.ocr_source_refs:
        return element.ocr_source_refs[0].region_id, None
    page = next(
        p
        for p in bundle.native.pages
        if (p.document_id, p.page_number)
        == (element.document_id, element.page_numbers[0])
    )
    candidates = [
        c
        for c in page.inspection.table_candidates
        if any(overlap(box.coordinates, c["bbox"]) > 0.8 for box in element.bbox)
    ]
    if len(candidates) != 1:
        raise ValueError("Candidato tabellare nativo non univoco")
    return candidates[0]["candidate_id"], candidates[0]


def extract_fragment(root, config, source, element, annotation, *, dpi, render):
    atoms = source_atoms(source, element)
    unresolved = [reference(a) for a in atoms]
    key = element.element_id
    candidate = None
    try:
        key, candidate = source_key(source, element)
        if annotation is None:
            raise ValueError("Intestazioni/continuazioni tabellari non revisionate")
        document = next(
            d for d in source.records.documents if d.document_id == element.document_id
        )
        if (
            annotation.document_id,
            annotation.source_sha256,
            annotation.page_number,
            annotation.source_key,
        ) != (
            element.document_id,
            document.source_sha256,
            element.page_numbers[0],
            key,
        ):
            raise ValueError("Annotazione tabellare obsoleta o estranea alla fonte")
        if candidate:
            grid, parameters = native_grid(candidate, annotation)
            if any(
                overlap(a["bbox"], b) > 0.1
                for a in atoms
                for b in parameters["discarded_border_artifacts"]
            ):
                raise ValueError("Il bordo escluso contiene testo richiesto")
            bbox = candidate["bbox"]
            method = "native_cells"
            preview = None
        else:
            region = next(r for r in source.regions if r.region_id == key)
            bbox = region.bbox
            with pymupdf.open(resolve_path(root, document.source_path)) as pdf:
                grid, png, parameters = raster_grid(
                    pdf[annotation.page_number - 1], bbox, dpi, annotation
                )
            method = "raster_lines"
            preview = None
            if render:
                path = artifact_path(
                    root,
                    config.directories.renders,
                    f"tables/{parameters['png_sha256']}.png",
                )
                path.write_bytes(png)
                preview = path.relative_to(root).as_posix()
        if (len(grid), len(grid[0])) != (
            annotation.expected_rows,
            annotation.expected_columns,
        ):
            raise ValueError(
                f"Griglia {len(grid)}x{len(grid[0])} diversa dall'attesa "
                f"{annotation.expected_rows}x{annotation.expected_columns}"
            )
        assigned = assign_atoms(atoms, grid, annotation.line_splits)
        cells, issues = [], []
        unreadable = {(c.row, c.column): c.reason for c in annotation.unreadable_cells}
        for r, row in enumerate(grid):
            for c, box in enumerate(row):
                pairs = assigned[r, c]
                raw_text = "\n".join(a["raw"][ref.start : ref.end] for a, ref in pairs)
                value = "\n".join(reference_text(a, ref).strip() for a, ref in pairs)
                status = "ok" if pairs else "empty"
                reason = None
                if (r, c) in unreadable:
                    value, status, reason = None, "needs_review", unreadable[r, c]
                elif any(a["status"] != "ok" for a, _ in pairs):
                    status, reason = "needs_review", "Linea OCR richiede revisione"
                elif annotation.open_end and r == len(grid) - 1 and not pairs:
                    status, reason = (
                        "continued",
                        "Cella tagliata al bordo: richiede continuazione verificata",
                    )
                if status == "needs_review":
                    issues.append(
                        {
                            "code": "table_cell_needs_review",
                            "row": r,
                            "column": c,
                            "message": reason,
                        }
                    )
                cells.append(
                    TableCell(
                        cell_id=f"{element.element_id}.r{r}.c{c}",
                        row=r,
                        column=c,
                        role="header"
                        if annotation.header_policy == "first_row" and r == 0
                        else "body",
                        bbox=BoundingBox(
                            page_number=annotation.page_number,
                            coordinates=box,
                            unit="pdf_points",
                        ),
                        source_refs=[ref for _, ref in pairs],
                        raw_text=raw_text,
                        value=value,
                        status=status,
                        reason=reason,
                    )
                )
        if element.extraction_status not in {"pending", "ok"}:
            issues.append(
                {
                    "code": "table_source_not_ok",
                    "message": "Frammento sorgente richiede revisione o ha fallito",
                }
            )
        return TableFragment(
            fragment_id=element.element_id,
            source_element_id=element.element_id,
            source_key=key,
            page_number=annotation.page_number,
            bbox=BoundingBox(
                page_number=annotation.page_number, coordinates=bbox, unit="pdf_points"
            ),
            geometry_method=method,
            grid_parameters=parameters,
            row_count=len(grid),
            column_count=len(grid[0]),
            header_policy=annotation.header_policy,
            preview_path=preview,
            cells=cells,
            join_first_row=annotation.join_first_row,
            status="needs_review" if issues else "ok",
            issues=issues,
            annotation=annotation,
        )
    except (OSError, ValueError) as exc:
        return TableFragment(
            fragment_id=element.element_id,
            source_element_id=element.element_id,
            source_key=key,
            page_number=element.page_numbers[0],
            bbox=element.bbox[0],
            geometry_method="unresolved",
            header_policy="unresolved",
            unassigned_sources=unresolved,
            status="needs_review",
            issues=[{"code": "table_structure_unresolved", "message": str(exc)}],
            annotation=annotation,
        )


def assemble_table(source, fragments, elements):
    first = fragments[0]
    annotation = first.annotation
    table_id = (
        first.source_element_id
        if len(fragments) == 1
        else "table."
        + content_key(
            {
                "sources": [f.source_element_id for f in fragments],
                "version": "table-1.0",
            }
        )[:24]
    )
    title = (
        annotation.title
        if annotation
        else elements[first.source_element_id].section_path[-1]
    )
    title_origin = annotation.title_origin if annotation else "technical"
    headers, header_ids, rows, notes = [], [], [], []
    issues = [i for f in fragments for i in f.issues]
    joined = 0
    try:
        if any(not f.cells for f in fragments):
            raise ValueError("Frammento privo di struttura accettabile")
        for index, fragment in enumerate(fragments):
            if index and fragment.page_number != fragments[index - 1].page_number + 1:
                raise ValueError("Continuazione su pagine non consecutive")
            if index and (
                fragment.column_count != first.column_count
                or fragment.annotation.group_id != annotation.group_id
            ):
                raise ValueError("Strutture di continuazione incompatibili")
            physical = [
                fragment.cells[
                    r * fragment.column_count : (r + 1) * fragment.column_count
                ]
                for r in range(fragment.row_count)
            ]
            if fragment.header_policy == "first_row":
                labels = [c.value for c in physical[0]]
                if any(h is None or not h.strip() for h in labels):
                    raise ValueError("Intestazione sorgente vuota/illeggibile")
                if headers and headers != labels:
                    raise ValueError("Intestazioni della continuazione diverse")
                if not headers:
                    headers = labels
                    header_ids = [[] for _ in headers]
                for c, cell in enumerate(physical.pop(0)):
                    header_ids[c].append(cell.cell_id)
            elif fragment.header_policy == "generated":
                if index:
                    raise ValueError("Intestazioni tecniche in una continuazione")
                headers = list(fragment.annotation.column_labels)
                header_ids = [[] for _ in headers]
            elif not headers:
                raise ValueError("Continuazione senza intestazione precedente")
            for r, cells in enumerate(physical):
                logical = [
                    TableLogicalCell(value=c.value, source_cell_ids=[c.cell_id])
                    for c in cells
                ]
                if r == 0 and fragment.join_first_row:
                    if not rows:
                        raise ValueError("Riga continuata senza riga precedente")
                    previous = rows[-1]
                    for left, right in zip(previous.cells, logical):
                        left.source_cell_ids.extend(right.source_cell_ids)
                        left.value = (
                            None
                            if left.value is None or right.value is None
                            else "\n".join(v for v in [left.value, right.value] if v)
                        )
                    joined += 1
                else:
                    rows.append(
                        TableRow(row_id=f"{table_id}.row{len(rows) + 1}", cells=logical)
                    )
        physical_cells = {c.cell_id: c for f in fragments for c in f.cells}
        for row in rows:
            for cell in row.cells:
                if (
                    len(cell.source_cell_ids) == 1
                    and physical_cells[cell.source_cell_ids[0]].status == "continued"
                ):
                    issues.append(
                        {
                            "code": "table_continuation_missing",
                            "message": "Cella tagliata senza continuazione verificata",
                        }
                    )
        note_ids = [eid for f in fragments for eid in f.annotation.note_element_ids]
        if len(note_ids) != len(set(note_ids)):
            raise ValueError("Nota tabellare assegnata più volte")
        for eid in note_ids:
            original = elements.get(eid)
            if (
                original is None
                or original.document_id != elements[first.source_element_id].document_id
                or original.element_type == "table"
            ):
                raise ValueError("Nota tabellare non risolvibile")
            notes.append(
                TableNote(
                    source_element_id=eid,
                    text=original.text,
                    raw_text=original.raw_text or "",
                )
            )
        header_origin = "generated" if first.header_policy == "generated" else "source"
    except ValueError as exc:
        issues.append({"code": "table_continuation_unresolved", "message": str(exc)})
        for fragment in fragments:
            fragment.unassigned_sources = [
                reference(a)
                for a in source_atoms(source, elements[fragment.source_element_id])
            ]
            fragment.cells = []
            fragment.header_policy = "unresolved"
            fragment.status = "needs_review"
        headers, header_ids, rows, notes = [], [], [], []
        header_origin = "unresolved"
    result = TableResult(
        table_id=table_id,
        document_id=elements[first.source_element_id].document_id,
        title=title,
        title_origin=title_origin,
        headers=headers,
        header_origin=header_origin,
        header_cell_ids=header_ids,
        fragments=fragments,
        rows=rows,
        notes=notes,
        markdown="",
        status="needs_review" if issues else "ok",
        issues=issues,
    )
    result.markdown = serialise_table_to_markdown(result)
    return result, joined


def table_element(table, originals):
    inputs = [originals[f.source_element_id] for f in table.fragments]
    inputs.extend(originals[n.source_element_id] for n in table.notes)
    first = inputs[0]
    data = first.model_dump()
    data.update(
        element_id=table.table_id,
        page_numbers=sorted({p for e in inputs for p in e.page_numbers}),
        bbox=[b for e in inputs for b in e.bbox],
        raw_text="\n".join(e.raw_text or "" for e in inputs),
        text=table.markdown if table.headers else "\n".join(e.text for e in inputs),
        headers=table.headers or None,
        rows=[[c.value for c in r.cells] for r in table.rows] or None,
        source_refs=[ref for e in inputs for ref in e.source_refs],
        ocr_source_refs=[ref for e in inputs for ref in e.ocr_source_refs],
        links=[link for e in inputs for link in e.links],
        extraction_status=table.status,
        review_notes=[i["message"] for i in table.issues],
    )
    return Element.model_validate(data)


def extract_tables_corpus(
    root,
    config,
    manifest,
    *,
    document_id=None,
    page_number=None,
    dpi=None,
    render=True,
    use_cache=True,
    source=None,
):
    root = root.resolve()
    config.resolve_directories(root)
    if config.extractor.table_backend != "geometry":
        raise ValueError("La fase 5 richiede table_backend=geometry")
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
    dpi = dpi or config.extractor.render_dpi
    if not 72 <= dpi <= 600:
        raise ValueError("DPI fuori intervallo 72–600")
    annotations_path = resolve_path(root, config.tables.annotations_path)
    annotations_hash = hash_file(annotations_path)
    annotations = TableAnnotationSet.model_validate_json(
        annotations_path.read_text(encoding="utf-8")
    )
    source = source or extract_ocr_corpus(
        root,
        config,
        manifest,
        document_id=document_id,
        dpi=dpi,
        render=render,
        use_cache=use_cache,
    )
    originals = {e.element_id: e for e in source.records.elements}
    groups = defaultdict(list)
    issues = list(source.report.issues)
    matched = set()
    for element in source.records.elements:
        if element.element_type != "table":
            continue
        try:
            key, _ = source_key(source, element)
        except ValueError:
            key = element.element_id
        annotation = next(
            (
                a
                for a in annotations.annotations
                if a.document_id == element.document_id and a.source_key == key
            ),
            None,
        )
        if annotation:
            matched.add((annotation.document_id, annotation.source_key))
        fragment = extract_fragment(
            root, config, source, element, annotation, dpi=dpi, render=render
        )
        groups[
            element.document_id,
            annotation.group_id if annotation else element.element_id,
        ].append(fragment)
    source_docs = {d.document_id for d in source.records.documents}
    for a in annotations.annotations:
        if (
            a.document_id in source_docs
            and (a.document_id, a.source_key) not in matched
        ):
            issues.append(
                {
                    "code": "table_annotation_unmatched",
                    "document_id": a.document_id,
                    "page_number": a.page_number,
                    "message": f"Annotazione senza frammento: {a.source_key}",
                }
            )
    tables, joined = [], 0
    for fragments in groups.values():
        fragments.sort(
            key=lambda f: (
                f.page_number,
                originals[f.source_element_id].reading_order or 0,
            )
        )
        result, count = assemble_table(source, fragments, originals)
        tables.append(result)
        joined += count
        issues.extend(
            {**i, "document_id": result.document_id, "table_id": result.table_id}
            for i in result.issues
        )
    consumed = {f.source_element_id for t in tables for f in t.fragments}
    note_ids = [n.source_element_id for t in tables for n in t.notes]
    if len(note_ids) != len(set(note_ids)):
        raise ValueError("Una nota è condivisa da più tabelle: revisione necessaria")
    consumed.update(note_ids)
    elements = [
        e.model_copy(deep=True)
        for e in source.records.elements
        if e.element_id not in consumed
    ]
    elements.extend(table_element(t, originals) for t in tables)
    documents = [d.model_copy(deep=True) for d in source.records.documents]
    for document in documents:
        own = [e for e in elements if e.document_id == document.document_id]
        own.sort(key=lambda e: (min(e.page_numbers), e.reading_order or 0))
        for order, element in enumerate(own, 1):
            element.reading_order = order
        document.status = (
            "needs_review"
            if any(
                e.extraction_status in {"needs_review", "extraction_failed", "pending"}
                for e in own
            )
            or any(i.get("document_id") == document.document_id for i in issues)
            else "excluded"
            if document.status == "excluded"
            else "ok"
        )
    unchanged = source.report.originals_unchanged
    for document in documents:
        try:
            current_hash = hash_file(resolve_path(root, document.source_path))
        except OSError:
            current_hash = None
        if current_hash != document.source_sha256:
            unchanged = False
            document.status = "needs_review"
            issues.append(
                {
                    "code": "source_changed",
                    "document_id": document.document_id,
                    "message": "PDF modificato durante ricostruzione tabellare",
                }
            )
    annotations_changed = hash_file(annotations_path) != annotations_hash
    if annotations_changed:
        issues.append(
            {
                "code": "table_annotations_changed",
                "message": "Annotazioni modificate durante l'estrazione",
            }
        )
    status = (
        "blocked"
        if not unchanged or annotations_changed or source.report.status == "blocked"
        else "needs_review"
        if issues
        or source.report.status != "ok"
        or any(t.status != "ok" for t in tables)
        else "ok"
    )
    visible_elements = [
        e for e in elements if page_number is None or page_number in e.page_numbers
    ]
    visible_tables = [
        t for t in tables if any(e.element_id == t.table_id for e in visible_elements)
    ]
    needed = {(e.document_id, p) for e in visible_elements for p in e.page_numbers}
    pages = []
    for p in source.pages:
        if (
            page_number is not None
            and p.page_number != page_number
            and (p.document_id, p.page_number) not in needed
        ):
            continue
        own = [
            e
            for e in visible_elements
            if e.document_id == p.document_id and p.page_number in e.page_numbers
        ]
        table_ids = [
            t.table_id
            for t in visible_tables
            if t.document_id == p.document_id
            and any(f.page_number == p.page_number for f in t.fragments)
        ]
        pages.append(
            TablePageResult(
                document_id=p.document_id,
                page_number=p.page_number,
                element_ids=[e.element_id for e in own],
                table_ids=table_ids,
                status="needs_review"
                if p.status in {"needs_review", "extraction_failed"}
                or any(e.extraction_status != "ok" for e in own)
                else "excluded"
                if p.status == "excluded"
                else "ok",
            )
        )
    report = TableExtractionReport(
        checked_at=datetime.now(UTC).isoformat(),
        annotations_sha256=annotations_hash,
        parameters={
            "dpi": dpi,
            "backend": "geometry",
            "header_policy": "reviewed",
            "ocr_cache": use_cache,
        },
        versions={
            "pymupdf": pymupdf.version[0],
            "opencv-python": version("opencv-python"),
            "numpy": version("numpy"),
        },
        scope={"document_id": document_id, "page_number": page_number},
        page_count=len(pages),
        fragment_count=sum(len(t.fragments) for t in visible_tables),
        table_counts=dict(Counter(t.status for t in visible_tables)),
        row_count=sum(len(t.rows) for t in visible_tables),
        cell_count=sum(len(f.cells) for t in visible_tables for f in t.fragments),
        joined_rows=sum(
            len(row.cells[0].source_cell_ids) - 1
            for t in visible_tables
            for row in t.rows
        ),
        attached_notes=sum(len(t.notes) for t in visible_tables),
        non_table_preserved=sum(e.element_type != "table" for e in visible_elements),
        document_statuses={d.document_id: d.status for d in documents},
        issues=issues,
        originals_unchanged=unchanged,
        status=status,
        notes=[
            "Fase 5: celle, intestazioni, note e continuazioni; chunk vuoti.",
            "Valori e numeri restano stringhe. Cella vuota = stringa vuota; "
            "illeggibile = null con revisione.",
            "Intestazioni/continuazioni revisionate con SHA-256 e evidenza. "
            "Etichette tecniche dichiarate quando mancano intestazioni stampate.",
            "Frammenti e risposte OCR rimangono nel bundle sorgente; "
            "nessuna correzione semantica.",
        ],
    )
    return TableBundle(
        source=source,
        report=report,
        records=RecordSet(documents=documents, elements=visible_elements, chunks=[]),
        tables=visible_tables,
        pages=pages,
    )
