"""Step 3 offline. Adatta parse_document (L13.6) e sort_reading_order (L13.7).

L'ordine a colonne è applicato soltanto a bande con un gutter osservabile.
Le linee dello step 2 restano la fonte; nessun riassunto, OCR o tabella finale.
"""

import re
from collections import Counter
from pathlib import Path

import pymupdf

from final_workshop.ingestion.config import PipelineConfig, resolve_path
from final_workshop.ingestion.extraction.inspection import inspect_corpus, json_geometry
from final_workshop.ingestion.inventory import hash_file
from final_workshop.ingestion.extraction.native_schemas import (
    NativeAnnotationSet,
    NativeBundle,
    NativeExtractionReport,
    NativePageResult,
)
from final_workshop.ingestion.schemas import (
    BoundingBox,
    Document,
    Element,
    ExpectedManifest,
    LinkReference,
    RecordSet,
    SourceReference,
    hash_json,
)

EXTRACTION_VERSION = "native-1.0"
MARKER = re.compile(r"^\s*([•●▪◦‣*\-–—]|\d+[.)]|[a-zA-Z][.)])\s+")
NUMBERED_PARAGRAPH = re.compile(r"^\s*\d+\.\d+\b")
NUMBERED_HEADING = re.compile(r"^\s*\d+\.0\b")


def issue(code, message, page=None, **extra):
    result = {"code": code, "message": message, **extra}
    if page is not None:
        result.update(document_id=page.document_id, page_number=page.page_number)
    return result


def bbox_union(boxes):
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def overlaps(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def line_units(page):
    """Linee informative; spazi e righe vuote rimangono nel layout grezzo."""
    units = []
    for block in page.native_blocks:
        for number, line in enumerate(block["raw"].get("lines", []), 1):
            text = "".join(s["text"] for s in line["spans"])
            if not text.strip():
                continue
            sizes = Counter()
            bold = 0
            for span in line["spans"]:
                length = len(span["text"].strip())
                sizes[round(span["size"], 2)] += length
                if span.get("flags", 0) & 16 or "bold" in span["font"].lower():
                    bold += length
            units.append(
                {
                    "line_id": f"{block['block_id']}.l{number}",
                    "ref": {
                        "page_number": page.page_number,
                        "block_id": block["block_id"],
                        "line_start": number,
                        "line_end": number,
                    },
                    "text": text,
                    "bbox": list(line["bbox"]),
                    "size": sizes.most_common(1)[0][0] if sizes else 12.0,
                    "bold": bold / max(1, len(text.strip())),
                    "dir": list(line.get("dir", (1, 0))),
                    "spans": line["spans"],
                }
            )
    return units


def document_style(page_units):
    sizes = Counter()
    heading_sizes = set()
    numbered = False
    for units in page_units:
        for unit in units:
            sizes[unit["size"]] += len(unit["text"].strip())
            numbered |= bool(NUMBERED_HEADING.match(unit["text"]))
    body = sizes.most_common(1)[0][0] if sizes else 12.0
    for units in page_units:
        for unit in units:
            if unit["bold"] >= 0.65 and unit["size"] > body * 1.12:
                heading_sizes.add(unit["size"])
    return {
        "body_size": body,
        "heading_sizes": sorted(heading_sizes, reverse=True),
        "numbered": numbered,
    }


def marginal(unit, page, style):
    # Classificazione di layout, mai un'esclusione: non altera la gerarchia.
    y0, y1 = unit["bbox"][1], unit["bbox"][3]
    height = page.unrotated_bbox[3]
    return (
        unit["size"] < style["body_size"] * 0.9
        and (y1 < height * 0.08 or y0 > height * 0.93)
    ) or (bool(re.fullmatch(r"\s*\d+\s*", unit["text"])) and y1 < height * 0.08)


def annotation_for(page, annotations, issues):
    matching = [
        a
        for a in annotations.annotations
        if (a.document_id, a.page_number) == (page.document_id, page.page_number)
    ]
    if len(matching) > 1:
        issues.append(
            issue("annotation_conflict", "Più revisioni della stessa pagina.", page)
        )
        return None
    if matching and matching[0].source_sha256 != page.source_sha256:
        issues.append(
            issue("annotation_stale", "Revisione legata a un altro SHA-256.", page)
        )
        return None
    return matching[0] if matching else None


def review_tables(page, annotation, units, issues):
    reviews = annotation.tables if annotation else []
    candidate_index = {c["candidate_id"]: c for c in page.table_candidates}
    by_id = {}
    for review in reviews:
        candidate = candidate_index.get(review.candidate_id)
        if (
            candidate is None
            or review.candidate_id in by_id
            or any(abs(a - b) > 0.1 for a, b in zip(review.bbox, candidate["bbox"]))
        ):
            issues.append(
                issue(
                    "table_review_invalid",
                    "Candidato/bbox non corrispondente o duplicato.",
                    page,
                    candidate_id=review.candidate_id,
                )
            )
            continue
        by_id[review.candidate_id] = review
    results, deferred = [], []
    used = set()
    for candidate in page.table_candidates:
        review = by_id.get(candidate["candidate_id"])
        classification = review.classification if review else "needs_review"
        selected = [
            u
            for u in units
            if overlaps(u["bbox"], candidate["bbox"])
            and candidate["bbox"][0] - 0.1
            <= (u["bbox"][0] + u["bbox"][2]) / 2
            <= candidate["bbox"][2] + 0.1
            and candidate["bbox"][1] - 0.1
            <= (u["bbox"][1] + u["bbox"][3]) / 2
            <= candidate["bbox"][3] + 0.1
        ]
        result = {
            "candidate_id": candidate["candidate_id"],
            "bbox": candidate["bbox"],
            "classification": classification,
            "reason": review.reason
            if review
            else "Candidato geometrico non revisionato.",
            "line_ids": [u["line_id"] for u in selected],
            "raw_candidate": candidate,
        }
        results.append(result)
        if classification == "not_table":
            continue
        if not review:
            issues.append(
                issue(
                    "table_needs_review",
                    "Confermare tabella o falso positivo.",
                    page,
                    candidate_id=candidate["candidate_id"],
                )
            )
        if used.intersection(result["line_ids"]):
            issues.append(
                issue(
                    "table_overlap",
                    "Candidati sovrapposti: testo conservato una sola volta.",
                    page,
                )
            )
        selected = [u for u in selected if u["line_id"] not in used]
        used.update(u["line_id"] for u in selected)
        if selected:
            deferred.append(
                {
                    "units": selected,
                    "type": "table" if review else "text",
                    "level": None,
                    "marker": None,
                    "table_id": candidate["candidate_id"],
                    "status": "pending" if review else "needs_review",
                    "forced": True,
                }
            )
    return results, deferred, used


def sort_reading_order(units, page_width):
    """Adattamento L13.7: separa bande, verifica gutter e sovrapposizione verticale."""
    middle = page_width / 2
    ordered, layout, problems = [], [], []
    spanners = sorted(
        [u for u in units if u["bbox"][0] < middle < u["bbox"][2]],
        key=lambda u: (u["bbox"][1], u["bbox"][0], u["line_id"]),
    )
    remaining = list(units)

    def band(items):
        if not items:
            return
        left = [u for u in items if u["bbox"][2] <= middle]
        right = [u for u in items if u["bbox"][0] >= middle]
        two = False
        if len(left) >= 2 and len(right) >= 2:
            gutter = min(u["bbox"][0] for u in right) - max(u["bbox"][2] for u in left)
            vertical = min(
                max(u["bbox"][3] for u in left), max(u["bbox"][3] for u in right)
            )
            vertical -= max(
                min(u["bbox"][1] for u in left), min(u["bbox"][1] for u in right)
            )
            two = gutter > 3 and vertical > min(u["size"] for u in items)

        def keys(u):
            return (u["bbox"][1], u["bbox"][0], u["line_id"])

        ordered.extend(
            sorted(left, key=keys) + sorted(right, key=keys)
            if two
            else sorted(items, key=keys)
        )
        layout.append(
            {
                "kind": "two_columns" if two else "single_column",
                "bbox": bbox_union([u["bbox"] for u in items]),
            }
        )
        if two:
            # Un terzo cluster stabile non è coperto dal resolver a due colonne.
            for side in (left, right):
                starts = sorted({round(u["bbox"][0] / page_width, 1) for u in side})
                if len(starts) > 1 and starts[-1] - starts[0] >= 0.2:
                    problems.append("three_columns_or_sidebar")

    for span in spanners:
        above = [
            u
            for u in remaining
            if u["line_id"] != span["line_id"] and u["bbox"][3] <= span["bbox"][1] + 0.5
        ]
        band(above)
        remove = {u["line_id"] for u in above} | {span["line_id"]}
        remaining = [u for u in remaining if u["line_id"] not in remove]
        ordered.append(span)
    band(remaining)
    # Sovrapposizioni importanti tra linee distinte sono un'ambiguità reale.
    for index, unit in enumerate(units):
        for other in units[index + 1 :]:
            a, b = pymupdf.Rect(unit["bbox"]), pymupdf.Rect(other["bbox"])
            inter = a & b
            if (
                not inter.is_empty
                and inter.get_area() > min(a.get_area(), b.get_area()) * 0.55
            ):
                problems.append("overlapping_text")
    return ordered, layout, sorted(set(problems))


def atoms_from_lines(units):
    """Riunisce numeri/titoli separati in linee PDF sulla stessa baseline."""
    atoms = []
    for unit in units:
        previous = atoms[-1] if atoms else None
        if previous:
            box = previous["bbox"]
            same_row = (
                abs((box[1] + box[3]) / 2 - (unit["bbox"][1] + unit["bbox"][3]) / 2) < 2
            )
            gap = unit["bbox"][0] - box[2]
        else:
            same_row, gap = False, 0
        if same_row and -0.5 <= gap <= unit["size"] * 3:
            previous["units"].append(unit)
            previous["text"] += " " + unit["text"].strip()
            previous["bbox"] = bbox_union([box, unit["bbox"]])
            previous["bold"] = max(previous["bold"], unit["bold"])
        else:
            atoms.append(
                {
                    "units": [unit],
                    "text": unit["text"].strip(),
                    "bbox": unit["bbox"],
                    "size": unit["size"],
                    "bold": unit["bold"],
                }
            )
    return atoms


def vector_marker(atom, page):
    size = atom["size"]
    x0, y0, _, y1 = atom["bbox"]
    for drawing in page.vector_drawings:
        box = drawing.get("rect")
        if not box or drawing.get("fill") is None:
            continue
        width, height = box[2] - box[0], box[3] - box[1]
        if (
            1 <= width <= size * 0.65
            and 1 <= height <= size * 0.65
            and 0.6 <= width / height <= 1.6
            and box[2] < x0
            and x0 - box[2] <= size * 2
            and y0 <= (box[1] + box[3]) / 2 <= y1
        ):
            return "•", box[0]
    return None, x0


def heading_level(atom, style):
    text = atom["text"]
    if re.fullmatch(r"\d+(?:\.\d+)?", text.strip()):
        return None
    if NUMBERED_PARAGRAPH.match(text):
        remainder = NUMBERED_PARAGRAPH.sub("", text, count=1).strip()
        bold_letters = sum(
            len(re.sub(r"\s", "", span["text"]))
            for u in atom["units"]
            for span in u["spans"]
            if span.get("flags", 0) & 16 or "bold" in span["font"].lower()
        )
        if (
            remainder
            and len(remainder) < 120
            and bold_letters >= len(re.sub(r"\s", "", remainder)) * 0.8
        ):
            return 2 if NUMBERED_HEADING.match(text) else 3
        return None
    if len(text) > 180 or atom["bold"] < 0.65:
        return None
    if NUMBERED_HEADING.match(text):
        return 2
    for level, size in enumerate(style["heading_sizes"], 1):
        if abs(atom["size"] - size) < 0.15:
            return min(level, 6)
    if style["numbered"] and atom["bold"] > 0.95 and len(text) < 100:
        return 3
    return None


def overridden_segments(annotation, units, issues, page):
    if annotation is None:
        return [], set()
    index = {u["line_id"]: u for u in units}
    prepared, used = [], set()
    for segment in annotation.segments:
        ids = [
            f"{ref.block_id}.l{number}"
            for ref in segment.source_refs
            for number in range(ref.line_start, ref.line_end + 1)
            if ref.page_number == page.page_number
        ]
        if (
            not ids
            or len(ids) != len(set(ids))
            or used.intersection(ids)
            or any(i not in index for i in ids)
            or any(r.page_number != page.page_number for r in segment.source_refs)
        ):
            issues.append(
                issue(
                    "segment_invalid",
                    "Riferimenti segmento obsoleti o sovrapposti.",
                    page,
                )
            )
            return [], set()
        used.update(ids)
        prepared.append(
            {
                "units": [index[i] for i in ids],
                "type": segment.element_type,
                "level": segment.heading_level,
                "marker": segment.list_marker,
                "list_level": segment.list_level,
                "list_id": segment.list_id,
                "forced": True,
            }
        )
    return prepared, used


def segment_page(page, units, style, annotation, issues):
    tables, deferred, table_ids = review_tables(page, annotation, units, issues)
    # Non trasformare in prosa nemmeno i candidati in attesa di revisione.
    normal = [u for u in units if u["line_id"] not in table_ids]
    overrides, overridden = overridden_segments(annotation, normal, issues, page)
    body = [u for u in normal if not marginal(u, page, style)]
    margins = [u for u in normal if marginal(u, page, style)]

    # Ricomporre frammenti della stessa riga PRIMA di cercare le colonne.
    # Evita di scambiare parole giustificate/numero+titolo per una sidebar.
    def row_key(u):
        baseline = u["spans"][0].get("origin", [0, u["bbox"][3]])[1]
        return (round(baseline / 2), u["bbox"][0], u["line_id"])

    proxies = []
    for atom in atoms_from_lines(sorted(body, key=row_key)):
        proxies.append(
            {**atom["units"][0], "bbox": atom["bbox"], "members": atom["units"]}
        )
    proxy_order, layout, problems = sort_reading_order(proxies, page.unrotated_bbox[2])
    ordered = [member for proxy in proxy_order for member in proxy["members"]]
    ordered = sorted(margins, key=lambda u: (u["bbox"][1], u["bbox"][0])) + ordered
    # I margini mantengono posizione fisica; non cambiano lo stack delle sezioni.
    ordered.sort(
        key=lambda u: (
            -1
            if u in margins and u["bbox"][1] < page.unrotated_bbox[3] / 2
            else 1
            if u in margins
            else 0
        )
    )
    all_ordered = list(ordered)
    for draft in deferred:
        table_units = sorted(draft["units"], key=lambda u: (u["bbox"][1], u["bbox"][0]))
        top = min(u["bbox"][1] for u in table_units)
        position = next(
            (i for i, u in enumerate(all_ordered) if u["bbox"][1] >= top),
            len(all_ordered),
        )
        all_ordered[position:position] = table_units
    if annotation and annotation.line_order is not None:
        ids = annotation.line_order
        by_id = {u["line_id"]: u for u in units}
        if len(ids) != len(set(ids)) or set(ids) != set(by_id):
            issues.append(
                issue(
                    "line_order_invalid",
                    "line_order deve includere tutte le linee una volta.",
                    page,
                )
            )
        else:
            all_ordered = [by_id[i] for i in ids]
            ordered = [u for u in all_ordered if u["line_id"] not in table_ids]
            problems = []
            layout = [{"kind": "reviewed_order", "line_ids": ids}]
    for problem in problems:
        issues.append(issue("reading_order_ambiguous", problem, page))
    if any(abs(u["dir"][1]) > 0.05 or u["dir"][0] < 0.95 for u in units):
        issues.append(
            issue("non_horizontal_text", "Direzione di testo richiede revisione.", page)
        )
    positions = {u["line_id"]: i for i, u in enumerate(all_ordered)}
    nodes = overrides + deferred
    atoms = atoms_from_lines([u for u in ordered if u["line_id"] not in overridden])
    for atom in atoms:
        is_margin = all(marginal(u, page, style) for u in atom["units"])
        level = None if is_margin else heading_level(atom, style)
        marker = MARKER.match(atom["text"]) if not is_margin and level is None else None
        vector, marker_x = (
            vector_marker(atom, page)
            if not is_margin and level is None
            else (None, atom["bbox"][0])
        )
        marker_text = marker.group(1) if marker else vector
        kind = "heading" if level else "list" if marker_text else "text"
        previous = nodes[-1] if nodes and not nodes[-1].get("forced") else None
        can_continue = False
        if (
            previous
            and previous["type"] in {"text", "list"}
            and kind == "text"
            and not is_margin
        ):
            last = previous["units"][-1]
            gap = atom["bbox"][1] - last["bbox"][3]
            same_block = last["ref"]["block_id"] == atom["units"][0]["ref"]["block_id"]
            no_blank = (
                not same_block
                or atom["units"][0]["ref"]["line_start"] == last["ref"]["line_end"] + 1
            )
            can_continue = (
                not previous.get("marginal")
                and no_blank
                and not NUMBERED_PARAGRAPH.match(atom["text"])
                and -atom["size"] * 0.45 <= gap <= atom["size"] * 0.75
                and abs(last["size"] - atom["size"]) < 0.5
                and atom["bbox"][0] >= previous["units"][0]["bbox"][0] - 2
            )
        heading_continuation = (
            previous
            and previous["type"] == kind == "heading"
            and previous["level"] == level
            and previous["units"][-1]["ref"]["block_id"]
            == atom["units"][0]["ref"]["block_id"]
            and previous["units"][-1]["ref"]["line_end"] + 1
            == atom["units"][0]["ref"]["line_start"]
            and not NUMBERED_PARAGRAPH.match(atom["text"])
        )
        if can_continue or heading_continuation:
            previous["units"].extend(atom["units"])
        else:
            nodes.append(
                {
                    "units": atom["units"],
                    "type": kind,
                    "level": level,
                    "marker": marker_text,
                    "marker_x": marker_x,
                    "marginal": is_margin,
                }
            )
    # I gruppi manuali e le tabelle si reinseriscono nella posizione della fonte.
    nodes.sort(key=lambda n: min(positions[u["line_id"]] for u in n["units"]))
    return units, nodes, tables, layout


def read_links(pdf_page, observation):
    raw = json_geometry(pdf_page.get_links())
    words = pdf_page.get_text("words", sort=False)
    links = []
    for number, data in enumerate(raw, 1):
        rect = pymupdf.Rect(data["from"])
        # get_links restituisce coordinate della pagina visualizzata.
        rect = rect * pdf_page.derotation_matrix
        label_words = [
            w
            for w in words
            if rect.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))
        ]
        label_words.sort(key=lambda w: (round(w[1] / 3), w[0]))
        label = " ".join(w[4] for w in label_words)
        kind = (
            "uri"
            if data["kind"] == pymupdf.LINK_URI
            else "internal"
            if data["kind"] == pymupdf.LINK_GOTO
            else "unsupported"
        )
        target_page = data.get("page", -1) + 1 if kind == "internal" else None
        target = data.get("uri") if kind == "uri" else None
        resolved = (
            bool(target)
            if kind == "uri"
            else bool(target_page and target_page <= len(pdf_page.parent))
            if kind == "internal"
            else False
        )
        box = BoundingBox(
            page_number=observation.page_number,
            coordinates=tuple(max(0, v) for v in rect),
            unit="pdf_points",
        )
        links.append(
            LinkReference(
                link_id=f"{observation.document_id}.p{observation.page_number}.link{number}",
                page_number=observation.page_number,
                bbox=box,
                label=label,
                kind=kind,
                target=target,
                target_page=target_page if target_page and target_page > 0 else None,
                xref=data.get("xref"),
                status="resolved"
                if resolved and label
                else "unassociated"
                if resolved
                else "unresolved",
                reason=None
                if resolved and label
                else "Annotazione senza etichetta nativa associabile."
                if resolved
                else "Destinazione non recuperabile dalle annotazioni PDF.",
            )
        )
    return raw, links


def element_from_node(node, doc, section, order, list_id=None, list_level=None):
    refs = [SourceReference.model_validate(u["ref"]) for u in node["units"]]
    raw = "\n".join(u["text"] for u in node["units"])
    text = " ".join(u["text"].strip() for u in node["units"])
    marker = node.get("marker")
    if marker and text.lstrip().startswith(marker):
        text = text.lstrip()[len(marker) :].lstrip()
    element_id = (
        "native."
        + hash_json(
            {
                "document_id": doc.document_id,
                "version": doc.document_version,
                "refs": [r.model_dump() for r in refs],
                "extractor": EXTRACTION_VERSION,
            }
        )[:24]
    )
    boxes = []
    for page_number in sorted({r.page_number for r in refs}):
        coordinates = bbox_union(
            [u["bbox"] for u in node["units"] if u["ref"]["page_number"] == page_number]
        )
        coordinates = [max(0, v) for v in coordinates]
        if coordinates[0] < coordinates[2] and coordinates[1] < coordinates[3]:
            boxes.append(
                BoundingBox(
                    page_number=page_number,
                    coordinates=tuple(coordinates),
                    unit="pdf_points",
                )
            )
    status = node.get("status", "ok")
    return Element(
        element_id=element_id,
        document_id=doc.document_id,
        page_numbers=sorted({r.page_number for r in refs}),
        bbox=boxes,
        section_id=section[0],
        section_path=section[1],
        element_type=node["type"],
        text=text,
        raw_text=raw,
        extraction_method="native",
        extraction_status=status,
        reading_order=order,
        source_refs=refs,
        heading_level=node["level"],
        list_id=list_id,
        list_marker=marker if node["type"] == "list" else None,
        list_level=list_level,
        review_notes=["Tabella candidata da revisionare."]
        if status == "needs_review"
        else ["Estrazione strutturale fallita."]
        if status == "extraction_failed"
        else [],
    )


def extract_native_corpus(
    root: Path,
    config: PipelineConfig,
    manifest: ExpectedManifest,
    *,
    document_id=None,
    page_number=None,
    dpi=None,
    render=True,
) -> NativeBundle:
    root = root.resolve()
    if config.extractor.native_engine_version != pymupdf.version[0]:
        raise ValueError("Versione PyMuPDF nativa diversa dalla configurazione")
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
    annotations_path = resolve_path(root, config.native_annotations_path)
    annotations = NativeAnnotationSet.model_validate_json(
        annotations_path.read_text(encoding="utf-8")
    )
    annotations_hash = hash_file(annotations_path)
    inspection, observed = inspect_corpus(
        root, config, manifest, document_id=document_id, dpi=dpi, render=render
    )
    issues = list(inspection.issues)
    records, results, documents = [], [], []
    before = {}
    known_ids = {d.document_id for d in manifest.documents}
    if document_id is None:
        for annotation in annotations.annotations:
            if annotation.document_id not in known_ids:
                issues.append(
                    issue(
                        "annotation_document_missing",
                        "Documento annotato non nel manifest.",
                        document_id=annotation.document_id,
                    )
                )
    for doc in selected:
        pages = sorted(
            [p for p in observed if p.document_id == doc.document_id],
            key=lambda p: p.page_number,
        )
        document = Document.model_validate(
            doc.model_dump(exclude={"size_bytes", "source_url_origin", "treatment"})
        )
        documents.append(document)
        # Le linee sono preparate una volta e riusate anche in caso di errore.
        units_by_page = {p.page_number: line_units(p) for p in pages}
        style = document_style(units_by_page.values())
        page_index = {p.page_number: p for p in pages}
        root_section = (f"{doc.document_id}.root", [doc.title])
        stack = []
        list_state = None
        body_last = None
        body_last_node = None
        order = 0
        path = resolve_path(root, doc.source_path)
        if not pages:
            document.status = "extraction_failed"
            continue
        try:
            before[doc.source_path] = hash_file(path)
            pdf = pymupdf.open(path)
        except Exception as exc:
            document.status = "extraction_failed"
            issues.append(
                issue("native_document_failed", str(exc), document_id=doc.document_id)
            )
            continue
        if before[doc.source_path] != pages[0].source_sha256:
            issues.append(
                issue("source_changed", "PDF cambiato dopo l'ispezione.", pages[0])
            )
        orphan = [
            a
            for a in annotations.annotations
            if a.document_id == doc.document_id
            and a.page_number not in {p.page_number for p in pages}
        ]
        for a in orphan:
            issues.append(
                issue(
                    "annotation_page_missing",
                    "Pagina annotata non osservata.",
                    document_id=doc.document_id,
                    page_number=a.page_number,
                )
            )
        with pdf:
            for page in pages:
                page_issues = []
                annotation = annotation_for(page, annotations, page_issues)
                units = units_by_page[page.page_number]
                try:
                    units, nodes, tables, layout = segment_page(
                        page, units, style, annotation, page_issues
                    )
                    raw_links, links = read_links(pdf[page.page_number - 1], page)
                except Exception as exc:
                    page_issues.append(issue("native_page_failed", str(exc), page))
                    nodes = (
                        [
                            {
                                "units": units,
                                "type": "text",
                                "level": None,
                                "marker": None,
                                "status": "extraction_failed",
                            }
                        ]
                        if units
                        else []
                    )
                    tables, layout, raw_links, links = [], [], [], []
                page_elements = []
                for node in nodes:
                    continuation_of = None
                    if node["type"] == "heading" and not node.get("marginal"):
                        title = " ".join(u["text"].strip() for u in node["units"])
                        while stack and stack[-1][0] >= node["level"]:
                            stack.pop()
                        sid = (
                            f"{doc.document_id}.section."
                            + hash_json(
                                {
                                    "version": doc.document_version,
                                    "refs": [u["ref"] for u in node["units"]],
                                }
                            )[:16]
                        )
                        labels = [s[2] for s in stack]
                        if title.casefold() == doc.title.casefold() and not labels:
                            labels = []
                        elif not labels or labels[0].casefold() != doc.title.casefold():
                            labels = [doc.title] + labels
                        stack.append((node["level"], sid, title))
                        section = (sid, labels + [title])
                        list_state = None
                    elif node.get("marginal"):
                        section = root_section
                    else:
                        section = (
                            (stack[-1][1], [s[2] for s in stack])
                            if stack
                            else root_section
                        )
                        if section[1][0].casefold() != doc.title.casefold():
                            section = (section[0], [doc.title] + section[1])
                    group, level = None, None
                    if node["type"] == "list":
                        if list_state is None or list_state[1] != section[0]:
                            group = (
                                f"{doc.document_id}.list."
                                + hash_json(node["units"][0]["ref"])[:16]
                            )
                            list_state = (
                                group,
                                section[0],
                                node.get("marker_x", node["units"][0]["bbox"][0]),
                            )
                        group = node.get("list_id") or list_state[0]
                        level = node.get("list_level") or max(
                            1,
                            1
                            + round(
                                (node.get("marker_x", list_state[2]) - list_state[2])
                                / max(12, style["body_size"] * 2)
                            ),
                        )
                    elif not node.get("marginal"):
                        # Una voce spezzata conserva identità e fonti di entrambe
                        # le pagine, oltre al gruppo dell'elenco.
                        first = node["units"][0]
                        if (
                            node["type"] == "text"
                            and body_last is not None
                            and body_last.element_type == "list"
                            and body_last.section_id == section[0]
                            and body_last.page_numbers[-1] == page.page_number - 1
                            and first["bbox"][1] < page.unrotated_bbox[3] * 0.12
                            and not NUMBERED_PARAGRAPH.match(first["text"])
                            and body_last.bbox[-1].coordinates[3]
                            > page_index[body_last.page_numbers[-1]].unrotated_bbox[3]
                            * 0.87
                            and abs(first["size"] - body_last_node["units"][-1]["size"])
                            < 0.5
                            and abs(
                                first["bbox"][0]
                                - body_last_node["units"][-1]["bbox"][0]
                            )
                            < 3
                            and not re.search(r"[.!?:]\s*$", body_last.text)
                        ):
                            node["type"] = "list"
                            group, level = body_last.list_id, body_last.list_level
                            continuation_of = body_last
                        else:
                            list_state = None
                    effective_node = node
                    element_order = order + 1
                    if continuation_of:
                        effective_node = {
                            **node,
                            "units": body_last_node["units"] + node["units"],
                            "marker": continuation_of.list_marker,
                        }
                        element_order = continuation_of.reading_order
                    else:
                        order += 1
                    element = element_from_node(
                        effective_node, document, section, element_order, group, level
                    )
                    if continuation_of:
                        element.links = list(continuation_of.links)
                        element.extraction_status = continuation_of.extraction_status
                        element.review_notes = list(continuation_of.review_notes)
                        records.remove(continuation_of)
                        for previous_page in results:
                            if continuation_of.element_id in previous_page.element_ids:
                                previous_page.element_ids = [
                                    element.element_id
                                    if eid == continuation_of.element_id
                                    else eid
                                    for eid in previous_page.element_ids
                                ]
                    if element.extraction_status == "extraction_failed":
                        element.review_notes = [
                            "Estrazione strutturale fallita: vedere report di pagina."
                        ]
                    for link in links:
                        if link.label and any(
                            overlaps(u["bbox"], list(link.bbox.coordinates))
                            for u in node["units"]
                        ):
                            element.links.append(link)
                    if page_issues and element.extraction_status == "ok":
                        element.extraction_status = "needs_review"
                        element.review_notes = [p["message"] for p in page_issues]
                    records.append(element)
                    page_elements.append(element.element_id)
                    if not node.get("marginal"):
                        body_last = element
                        body_last_node = effective_node
                deferred_regions = [
                    r.model_dump(mode="json")
                    for image in page.images
                    for r in image.regions
                    if r.action == "ocr"
                ]
                status = (
                    "extraction_failed"
                    if any(p["code"] == "native_page_failed" for p in page_issues)
                    else "needs_review"
                    if page_issues or page.decision.route == "needs_review"
                    else "excluded"
                    if page.decision.route == "excluded"
                    else "deferred"
                    if not units and deferred_regions
                    else "ok"
                )
                result = NativePageResult(
                    document_id=doc.document_id,
                    page_number=page.page_number,
                    inspection=page,
                    lines=units,
                    element_ids=page_elements,
                    links=links,
                    raw_links=raw_links,
                    table_reviews=tables,
                    deferred_regions=deferred_regions,
                    issues=page_issues,
                    native_status=status,
                    layout=layout,
                    coverage={
                        "informative_lines": len(units),
                        "assigned_lines": sum(len(n["units"]) for n in nodes),
                    },
                )
                results.append(result)
                issues.extend(page_issues)
        own = [e for e in records if e.document_id == doc.document_id]
        own_pages = [p for p in results if p.document_id == doc.document_id]
        document.status = (
            "needs_review"
            if any(i.get("document_id") == doc.document_id for i in issues)
            or any(
                e.extraction_status in {"needs_review", "extraction_failed"}
                for e in own
            )
            or any(p.native_status == "needs_review" for p in own_pages)
            else "partial"
            if any(e.extraction_status == "pending" for e in own)
            or any(p.deferred_regions for p in own_pages)
            or len(pages) != doc.page_count
            else "excluded"
            if own_pages and all(p.native_status == "excluded" for p in own_pages)
            else "ok"
        )
    unchanged = inspection.originals_unchanged and not any(
        i["code"] == "source_changed" for i in issues
    )
    for relative, digest in before.items():
        try:
            same = digest == hash_file(resolve_path(root, relative))
        except OSError:
            same = False
        if not same:
            unchanged = False
            issues.append(
                issue(
                    "source_changed",
                    "Originale cambiato durante lo step 3.",
                    source_path=relative,
                )
            )
    try:
        annotations_unchanged = hash_file(annotations_path) == annotations_hash
    except OSError:
        annotations_unchanged = False
    if not annotations_unchanged:
        issues.append(
            issue("annotations_changed", "Annotazioni cambiate durante lo step 3.")
        )
    blocked = (
        inspection.status == "blocked"
        or not unchanged
        or any(i["code"] in {"source_changed", "annotations_changed"} for i in issues)
    )
    if blocked:
        for document in documents:
            document.status = "needs_review"
        for element in records:
            if element.extraction_status == "ok":
                element.extraction_status = "needs_review"
                element.review_notes = [
                    "Inventario o integrità bloccanti: consultare il report."
                ]
    # Filtrare dopo l'intero documento mantiene sezioni, gruppi e identità.
    visible_keys = {
        (p.document_id, p.page_number)
        for p in results
        if page_number is None or p.page_number == page_number
    }
    # Un elemento multipagina rimane integro: includere il contesto sorgente
    # necessario, senza amputare la voce o creare riferimenti non risolvibili.
    while True:
        expanded = visible_keys | {
            (e.document_id, number)
            for e in records
            if any((e.document_id, n) in visible_keys for n in e.page_numbers)
            for number in e.page_numbers
        }
        if expanded == visible_keys:
            break
        visible_keys = expanded
    visible_results = [
        p for p in results if (p.document_id, p.page_number) in visible_keys
    ]
    visible_ids = {eid for p in visible_results for eid in p.element_ids}
    visible_records = [e for e in records if e.element_id in visible_ids]
    doc_order = {d.document_id: index for index, d in enumerate(selected)}
    visible_records.sort(key=lambda e: (doc_order[e.document_id], e.reading_order))
    if page_number is not None:
        for document in documents:
            if document.status == "ok":
                document.status = "partial"
    report = NativeExtractionReport(
        extraction_version=EXTRACTION_VERSION,
        checked_at=inspection.checked_at,
        engine="pymupdf",
        engine_version=pymupdf.version[0],
        annotations_sha256=annotations_hash,
        inspection=inspection,
        scope={"document_id": document_id, "page_number": page_number},
        page_count=len(visible_results),
        element_counts=dict(Counter(e.element_type for e in visible_records)),
        deferred_counts={
            "tables": sum(
                e.element_type == "table" and e.extraction_status == "pending"
                for e in visible_records
            ),
            "ocr_regions": sum(len(p.deferred_regions) for p in visible_results),
        },
        document_statuses={d.document_id: d.status for d in documents},
        issues=issues,
        originals_unchanged=unchanged,
        status="blocked"
        if blocked
        else "needs_review"
        if issues or inspection.status == "needs_review"
        else "ok",
        notes=[
            "Step 3: struttura nativa. OCR, tabelle finali, pulizia "
            "e chunking non eseguiti.",
            "Margini, navigazione e testo grezzo conservati per lo step 6.",
            "confidence=null: le euristiche non producono confidence calibrate.",
            "Il filtro pagina include le pagine sorgente aggiuntive necessarie "
            "a conservare interi gli elementi multipagina.",
        ],
    )
    return NativeBundle(
        report=report,
        records=RecordSet(documents=documents, elements=visible_records, chunks=[]),
        pages=visible_results,
    )
