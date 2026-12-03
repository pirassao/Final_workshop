"""Contratti OCR separati dalle osservazioni e dai riferimenti nativi."""

from typing import Annotated, Literal, Self

from pydantic import Field, FiniteFloat, model_validator

from final_workshop.ingestion.extraction.native_schemas import NativeBundle
from final_workshop.ingestion.schemas import (
    BoundingBox,
    Identifier,
    NonEmpty,
    OcrSourceReference,
    PositiveInt,
    Record,
    RecordSet,
    Sha256,
)

Box = tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]
Quad = tuple[
    tuple[FiniteFloat, FiniteFloat],
    tuple[FiniteFloat, FiniteFloat],
    tuple[FiniteFloat, FiniteFloat],
    tuple[FiniteFloat, FiniteFloat],
]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class OcrResponse(Record):
    boxes: list[Quad]
    txts: list[str]
    scores: list[Score]
    elapse_list: list[FiniteFloat] = Field(default_factory=list)

    @model_validator(mode="after")
    def matching_lengths(self) -> Self:
        if not len(self.boxes) == len(self.txts) == len(self.scores):
            raise ValueError("Risposta OCR con lunghezze incoerenti")
        for quad in self.boxes:
            if min(x for x, y in quad) >= max(x for x, y in quad) or min(
                y for x, y in quad
            ) >= max(y for x, y in quad):
                raise ValueError("Quadrilatero OCR degenere")
        return self


class OcrCropSelection(Record):
    crop_id: Identifier
    bbox: Box
    purpose: NonEmpty


class OcrLineReview(Record):
    line_id: Identifier
    raw_text: str
    replacement_text: str | None = None
    reason: NonEmpty
    evidence: NonEmpty
    reviewer: NonEmpty


class OcrAnnotation(Record):
    document_id: Identifier
    source_sha256: Sha256
    page_number: PositiveInt
    region_id: Identifier
    region_bbox: Box
    crops: Annotated[list[OcrCropSelection], Field(min_length=1)]
    omitted_content_reason: NonEmpty
    evidence: NonEmpty
    # Revisioni legate al fingerprint effettivo di fonte/ritagli/motore.
    reviewed_cache_key: Sha256 | None = None
    reviews: list[OcrLineReview] = Field(default_factory=list)

    @model_validator(mode="after")
    def contained_crops(self) -> Self:
        x0, y0, x1, y1 = self.region_bbox
        ids = [c.crop_id for c in self.crops]
        if len(ids) != len(set(ids)):
            raise ValueError("Crop OCR duplicato")
        for crop in self.crops:
            a, b, c, d = crop.bbox
            if not x0 <= a < c <= x1 or not y0 <= b < d <= y1:
                raise ValueError("Crop non contenuto nella regione OCR")
        for index, left in enumerate(self.crops):
            for right in self.crops[index + 1 :]:
                if max(left.bbox[0], right.bbox[0]) < min(
                    left.bbox[2], right.bbox[2]
                ) and max(left.bbox[1], right.bbox[1]) < min(
                    left.bbox[3], right.bbox[3]
                ):
                    raise ValueError("Crop OCR sovrapposti")
        if self.reviews and self.reviewed_cache_key is None:
            raise ValueError("Revisioni OCR richiedono il fingerprint")
        if len({r.line_id for r in self.reviews}) != len(self.reviews):
            raise ValueError("Revisione linea OCR duplicata")
        return self


class OcrAnnotationSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    annotations: list[OcrAnnotation] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_regions(self) -> Self:
        keys = [(a.document_id, a.page_number, a.region_id) for a in self.annotations]
        if len(keys) != len(set(keys)):
            raise ValueError("Annotazione regione OCR duplicata")
        return self


class OcrCropResult(Record):
    crop_id: Identifier
    purpose: NonEmpty
    bbox: Box
    dpi: PositiveInt
    pixel_width: PositiveInt
    pixel_height: PositiveInt
    pixel_to_pdf: tuple[
        FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat
    ]
    png_sha256: Sha256
    preview_path: str | None = None
    response: OcrResponse
    attempts: PositiveInt
    attempt_errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def contained_response(self) -> Self:
        for quad in self.response.boxes:
            if any(
                not -1 <= x <= self.pixel_width + 1
                or not -1 <= y <= self.pixel_height + 1
                for x, y in quad
            ):
                raise ValueError("Risposta OCR esterna al ritaglio")
        return self


class OcrLine(Record):
    line_id: Identifier
    document_id: Identifier
    page_number: PositiveInt
    region_id: Identifier
    crop_id: Identifier
    response_index: Annotated[int, Field(ge=0)]
    raw_text: str
    text: str
    quad_pixels: Quad
    bbox: BoundingBox
    score: Score
    status: Literal["ok", "needs_review"]
    review: OcrLineReview | None = None


class OcrRegionResult(Record):
    document_id: Identifier
    source_sha256: Sha256
    page_number: PositiveInt
    region_id: Identifier
    role: Literal["informative_text", "table"]
    bbox: Box
    cache_key: Sha256
    cache_hit: bool
    raw_response_path: str
    crops: list[OcrCropResult]
    lines: list[OcrLine]
    status: Literal["ok", "needs_review", "extraction_failed"]
    issues: list[dict]
    omitted_content_reason: str | None = None

    @model_validator(mode="after")
    def resolve_response(self) -> Self:
        crops = {c.crop_id: c for c in self.crops}
        if len(crops) != len(self.crops):
            raise ValueError("Crop risultato duplicato")
        ids = set()
        for line in self.lines:
            crop = crops.get(line.crop_id)
            if crop is None or line.response_index >= len(crop.response.txts):
                raise ValueError("Linea OCR senza risposta sorgente")
            if (line.document_id, line.page_number, line.region_id) != (
                self.document_id,
                self.page_number,
                self.region_id,
            ):
                raise ValueError("Linea OCR estranea alla regione")
            index = line.response_index
            if (
                line.raw_text != crop.response.txts[index]
                or line.quad_pixels != crop.response.boxes[index]
                or line.score != crop.response.scores[index]
            ):
                raise ValueError("Linea OCR non corrisponde alla risposta originale")
            a, b, c, d, e, f = crop.pixel_to_pdf
            points = [
                (x * a + y * c + e, x * b + y * d + f) for x, y in line.quad_pixels
            ]
            expected_box = (
                max(0, min(x for x, y in points)),
                max(0, min(y for x, y in points)),
                max(x for x, y in points),
                max(y for x, y in points),
            )
            if (
                line.bbox.page_number != self.page_number
                or line.bbox.unit != "pdf_points"
                or any(
                    abs(x - y) > 0.001
                    for x, y in zip(expected_box, line.bbox.coordinates)
                )
            ):
                raise ValueError("Geometria linea OCR diversa dalla fonte")
            if line.review and (
                line.review.line_id != line.line_id
                or line.review.raw_text != line.raw_text
            ):
                raise ValueError("Revisione estranea alla linea OCR")
            expected_text = (
                line.review.replacement_text
                if line.review and line.review.replacement_text is not None
                else line.raw_text
            )
            if line.text != expected_text:
                raise ValueError("Testo OCR diverso dalla revisione")
            if line.line_id in ids:
                raise ValueError("ID linea OCR duplicato")
            ids.add(line.line_id)
            if line.text != line.raw_text and line.review is None:
                raise ValueError("Correzione OCR priva di revisione")
        expected = {
            (c.crop_id, i) for c in self.crops for i in range(len(c.response.txts))
        }
        actual = {(line.crop_id, line.response_index) for line in self.lines}
        if actual != expected or len(actual) != len(self.lines):
            raise ValueError("Linea OCR persa o duplicata")
        if self.status == "ok" and (
            not self.lines
            or self.issues
            or any(line.status != "ok" for line in self.lines)
        ):
            raise ValueError("Regione OCR ok con anomalie")
        return self


class OcrPageResult(Record):
    document_id: Identifier
    page_number: PositiveInt
    element_ids: list[Identifier]
    region_ids: list[Identifier]
    excluded_region_ids: list[Identifier]
    status: Literal["ok", "excluded", "needs_review", "extraction_failed"]


class OcrExtractionReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    extraction_version: Literal["ocr-1.0"] = "ocr-1.0"
    checked_at: NonEmpty
    engine: Literal["rapidocr"] = "rapidocr"
    engine_version: NonEmpty
    runtime_version: NonEmpty
    models: dict
    parameters: dict
    annotations_sha256: Sha256
    scope: dict
    page_count: int
    region_counts: dict[str, int]
    element_counts: dict[str, int]
    deferred_counts: dict[str, int]
    document_statuses: dict[str, str]
    issues: list[dict]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    notes: list[str]


class OcrContinuityCell(Record):
    previous_bbox: BoundingBox
    next_bbox: BoundingBox
    source_refs: list[OcrSourceReference] = Field(default_factory=list)
    text: str


class OcrTableContinuity(Record):
    continuity_id: Identifier
    document_id: Identifier
    previous_region_id: Identifier
    next_region_id: Identifier
    previous_cache_key: Sha256
    next_cache_key: Sha256
    cells: Annotated[list[OcrContinuityCell], Field(min_length=2)]
    method: Literal["raster_open_edges_v1"] = "raster_open_edges_v1"
    status: Literal["ok", "needs_review"]
    issues: list[str] = Field(default_factory=list)


class OcrBundle(Record):
    native: NativeBundle
    report: OcrExtractionReport
    records: RecordSet
    pages: list[OcrPageResult]
    regions: list[OcrRegionResult]
    table_continuities: list[OcrTableContinuity] = Field(default_factory=list)

    @model_validator(mode="after")
    def resolve_ocr_and_preserve_native(self) -> Self:
        originals = {e.element_id: e for e in self.native.records.elements}
        region_index = {r.region_id: r for r in self.regions}
        if len(region_index) != len(self.regions):
            raise ValueError("Regione OCR duplicata")
        lines = {}
        for region in self.regions:
            for line in region.lines:
                if line.line_id in lines:
                    raise ValueError("Linea OCR duplicata nel bundle")
                lines[line.line_id] = line
        for region in self.regions:
            source_page = next(
                (
                    p
                    for p in self.native.pages
                    if p.document_id == region.document_id
                    and p.page_number == region.page_number
                ),
                None,
            )
            observed = (
                next(
                    (
                        r
                        for image in source_page.inspection.images
                        for r in image.regions
                        if r.region_id == region.region_id
                    ),
                    None,
                )
                if source_page
                else None
            )
            if (
                observed is None
                or observed.action != "ocr"
                or observed.role != region.role
                or tuple(observed.bbox) != region.bbox
                or source_page.inspection.source_sha256 != region.source_sha256
            ):
                raise ValueError("Regione OCR non corrispondente al routing sorgente")
            for line in region.lines:
                if (
                    line.status == "ok"
                    and line.score < self.report.parameters["review_threshold"]
                    and line.review is None
                ):
                    raise ValueError("Score basso accettato senza revisione")
        native_documents = {d.document_id: d for d in self.native.records.documents}
        for doc in self.records.documents:
            original = native_documents.get(doc.document_id)
            if original is None or doc.model_dump(
                exclude={"status"}
            ) != original.model_dump(exclude={"status"}):
                raise ValueError("Metadati documento OCR diversi dalla fonte")
        target_page = self.report.scope["page_number"]
        required_native = {
            eid
            for p in self.native.pages
            if target_page is None or p.page_number == target_page
            for eid in p.element_ids
        }
        actual_native = {
            e.element_id for e in self.records.elements if e.element_id in originals
        }
        if required_native != actual_native:
            raise ValueError("Elemento nativo perso o estraneo allo scope OCR")
        owners = set()
        elements = {e.element_id: e for e in self.records.elements}
        for element in self.records.elements:
            if element.element_id in originals:
                left = element.model_dump(exclude={"reading_order"})
                right = originals[element.element_id].model_dump(
                    exclude={"reading_order"}
                )
                if left != right:
                    raise ValueError("Contenuto nativo modificato dalla fase OCR")
            texts, output_texts = [], []
            for ref in element.ocr_source_refs:
                region = region_index.get(ref.region_id)
                if region is None or (region.document_id, region.page_number) != (
                    element.document_id,
                    ref.page_number,
                ):
                    raise ValueError("Riferimento OCR non risolvibile")
                for line_id in ref.line_ids:
                    line = lines.get(line_id)
                    if line is None or line.region_id != ref.region_id:
                        raise ValueError("Linea sorgente OCR non risolvibile")
                    if line_id in owners:
                        raise ValueError("Linea OCR assegnata più volte")
                    owners.add(line_id)
                    texts.append(line.raw_text)
                    output_texts.append(line.text)
            if texts and element.raw_text != "\n".join(texts):
                raise ValueError("Testo grezzo elemento diverso dalle fonti OCR")
            if output_texts and element.text != "\n".join(output_texts):
                raise ValueError("Testo elemento diverso dalle linee OCR")
        if owners != set(lines):
            raise ValueError("Linee OCR non assegnate agli elementi")
        for page in self.pages:
            for eid in page.element_ids:
                if eid not in elements or elements[eid].document_id != page.document_id:
                    raise ValueError("Elemento pagina OCR non risolvibile")
            for rid in page.region_ids:
                if rid not in region_index or (
                    region_index[rid].document_id,
                    region_index[rid].page_number,
                ) != (page.document_id, page.page_number):
                    raise ValueError("Regione pagina OCR non risolvibile")
            expected_elements = {
                e.element_id
                for e in self.records.elements
                if e.document_id == page.document_id
                and page.page_number in e.page_numbers
            }
            if set(page.element_ids) != expected_elements or len(
                page.element_ids
            ) != len(set(page.element_ids)):
                raise ValueError("Copertura elementi della pagina OCR incoerente")
            source = next(
                (
                    p
                    for p in self.native.pages
                    if p.document_id == page.document_id
                    and p.page_number == page.page_number
                ),
                None,
            )
            if (
                source is None
                or set(page.region_ids)
                != set(source.inspection.decision.ocr_region_ids)
                or page.excluded_region_ids
                != source.inspection.decision.excluded_region_ids
            ):
                raise ValueError("Copertura regioni OCR diversa dal piano sorgente")
        self.resolve_table_continuities(region_index)
        return self

    def resolve_table_continuities(self, regions) -> None:
        """Le continuità leggono le fonti esistenti senza riassegnare linee."""
        ids, outgoing, incoming = set(), set(), set()
        for continuity in self.table_continuities:
            previous = regions.get(continuity.previous_region_id)
            following = regions.get(continuity.next_region_id)
            if (
                previous is None
                or following is None
                or previous.role != "table"
                or following.role != "table"
                or previous.document_id != continuity.document_id
                or following.document_id != continuity.document_id
                or previous.source_sha256 != following.source_sha256
                or following.page_number != previous.page_number + 1
                or previous.cache_key != continuity.previous_cache_key
                or following.cache_key != continuity.next_cache_key
            ):
                raise ValueError("Continuità OCR priva di regioni sorgenti compatibili")
            if (
                continuity.continuity_id in ids
                or previous.region_id in outgoing
                or following.region_id in incoming
            ):
                raise ValueError("Continuità OCR duplicata o ramificata")
            ids.add(continuity.continuity_id)
            outgoing.add(previous.region_id)
            incoming.add(following.region_id)
            seen_lines = set()
            has_anomalies = bool(continuity.issues) or any(
                region.status != "ok" for region in (previous, following)
            )
            last_boxes = None
            row_edges = None
            for index, cell in enumerate(continuity.cells):
                boxes = (cell.previous_bbox, cell.next_bbox)
                for box, region in zip(boxes, (previous, following)):
                    x0, y0, x1, y1 = box.coordinates
                    rx0, ry0, rx1, ry1 = region.bbox
                    if (
                        box.page_number != region.page_number
                        or box.unit != "pdf_points"
                        or x0 < rx0 - 1
                        or y0 < ry0 - 1
                        or x1 > rx1 + 1
                        or y1 > ry1 + 1
                        or x1 <= x0
                        or y1 <= y0
                    ):
                        raise ValueError("Cella di continuità OCR esterna alla regione")
                before, after = (box.coordinates for box in boxes)
                if (
                    abs(before[0] - after[0]) > 2
                    or abs(before[2] - after[2]) > 2
                    or abs(before[3] - previous.bbox[3]) > 1
                    or abs(after[1] - following.bbox[1]) > 1
                ):
                    raise ValueError("Bordi della continuità OCR non allineati")
                edges = (before[1], before[3], after[1], after[3])
                if row_edges is None:
                    row_edges = edges
                elif any(abs(a - b) > 1 for a, b in zip(edges, row_edges)):
                    raise ValueError("Celle di continuità OCR su righe diverse")
                if last_boxes is not None and any(
                    abs(left[2] - right[0]) > 2 or right[0] <= left[0]
                    for left, right in zip(last_boxes, (before, after))
                ):
                    raise ValueError("Colonne della continuità OCR fuori ordine")
                last_boxes = (before, after)
                expected_refs, texts = [], []
                for box, region in zip(boxes, (previous, following)):
                    x0, y0, x1, y1 = box.coordinates
                    selected = []
                    for line in region.lines:
                        lx0, ly0, lx1, ly1 = line.bbox.coordinates
                        cx, cy = (lx0 + lx1) / 2, (ly0 + ly1) / 2
                        right_edge = (
                            cx <= x1 if index == len(continuity.cells) - 1 else cx < x1
                        )
                        if x0 <= cx and right_edge and y0 <= cy <= y1:
                            selected.append(line)
                    selected.sort(
                        key=lambda line: (
                            line.bbox.coordinates[1],
                            line.bbox.coordinates[0],
                            line.line_id,
                        )
                    )
                    if selected:
                        expected_refs.append(
                            OcrSourceReference(
                                page_number=region.page_number,
                                region_id=region.region_id,
                                line_ids=[line.line_id for line in selected],
                            )
                        )
                    for line in selected:
                        if line.line_id in seen_lines:
                            raise ValueError(
                                "Linea duplicata nelle celle di continuità OCR"
                            )
                        seen_lines.add(line.line_id)
                        texts.append(line.text)
                        has_anomalies |= line.status != "ok"
                        lx0, _, lx1, _ = line.bbox.coordinates
                        has_anomalies |= min(lx1, x1) - max(lx0, x0) < (lx1 - lx0) * 0.8
                if cell.source_refs != expected_refs or cell.text != "\n".join(texts):
                    raise ValueError(
                        "Cella di continuità OCR diversa dalle linee sorgenti"
                    )
            if continuity.status == "ok" and has_anomalies:
                raise ValueError("Continuità OCR ok con anomalie sorgenti")
            if continuity.status == "needs_review" and not continuity.issues:
                raise ValueError("Continuità OCR da verificare priva di motivazione")
            if not seen_lines:
                raise ValueError("Continuità OCR priva di testo sorgente")
