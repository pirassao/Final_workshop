"""Osservazioni fisiche e routing, separati dagli elementi estratti."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from final_workshop.ingestion.config import NonEmpty, PositiveInt, relative_path
from final_workshop.ingestion.inventory import InventoryReport
from final_workshop.ingestion.schemas import Identifier, Record, Sha256

Box = Annotated[list[float], Field(min_length=4, max_length=4)]
Role = Literal[
    "informative_text", "table", "interface_icon", "logo", "decorative", "footer"
]
Route = Literal["native", "ocr", "mixed", "excluded", "needs_review"]


class RegionAnnotation(Record):
    bbox: Box
    role: Role
    reason: NonEmpty

    @model_validator(mode="after")
    def valid_box(self) -> Self:
        x0, y0, x1, y1 = self.bbox
        if not all(math.isfinite(v) for v in self.bbox) or x0 >= x1 or y0 >= y1:
            raise ValueError("BBox non valida")
        return self


class ImageAnnotation(Record):
    document_id: Identifier
    source_sha256: Sha256
    page_number: PositiveInt
    image_md5: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    image_bbox: Box
    reason: NonEmpty
    evidence: NonEmpty
    regions: Annotated[list[RegionAnnotation], Field(min_length=1)]

    @model_validator(mode="after")
    def regions_inside_image(self) -> Self:
        outer = RegionAnnotation(
            bbox=self.image_bbox, role="decorative", reason="coordinate"
        )
        for region in self.regions:
            a, b, c, d = region.bbox
            x0, y0, x1, y1 = outer.bbox
            if a < x0 - 0.1 or b < y0 - 0.1 or c > x1 + 0.1 or d > y1 + 0.1:
                raise ValueError("La regione deve appartenere all'immagine")
        # Ogni porzione deve avere un ruolo; una regione non annotata non è esclusa.
        xs = sorted(
            {outer.bbox[0], outer.bbox[2]}
            | {x for r in self.regions for x in (r.bbox[0], r.bbox[2])}
        )
        ys = sorted(
            {outer.bbox[1], outer.bbox[3]}
            | {y for r in self.regions for y in (r.bbox[1], r.bbox[3])}
        )
        for x0, x1 in zip(xs, xs[1:]):
            for y0, y1 in zip(ys, ys[1:]):
                if x1 - x0 <= 0.1 or y1 - y0 <= 0.1:
                    continue
                x, y = (x0 + x1) / 2, (y0 + y1) / 2
                covering = [
                    r
                    for r in self.regions
                    if r.bbox[0] <= x <= r.bbox[2] and r.bbox[1] <= y <= r.bbox[3]
                ]
                if len(covering) != 1:
                    raise ValueError(
                        "Le regioni devono coprire l'immagine senza overlap"
                    )
        return self


class AnnotationSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    annotations: list[ImageAnnotation] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_annotations(self) -> Self:
        keys = [
            (
                a.document_id,
                a.source_sha256,
                a.page_number,
                a.image_md5,
                tuple(a.image_bbox),
            )
            for a in self.annotations
        ]
        if len(keys) != len(set(keys)):
            raise ValueError("Annotazioni immagine duplicate")
        return self


class RoutingRegion(RegionAnnotation):
    region_id: Identifier
    action: Literal["ocr", "exclude"]
    preview_path: str | None = None


class ImageObservation(Record):
    image_id: Identifier
    bbox: Box
    visible_bbox: Box | None
    pixel_width: PositiveInt
    pixel_height: PositiveInt
    digest_md5: str
    xref: Annotated[int, Field(ge=0)]
    has_mask: bool
    coverage_fraction: Annotated[float, Field(ge=0, le=1)]
    metadata: dict
    original_path: str | None = None
    preview_path: str | None = None
    classification: Literal["reviewed", "unknown", "outside_page"]
    reason: NonEmpty
    evidence: str | None = None
    regions: list[RoutingRegion] = Field(default_factory=list)


class ExtractionDecision(Record):
    document_id: Identifier
    page_number: PositiveInt
    route: Route
    reasons: Annotated[list[NonEmpty], Field(min_length=1)]
    native_block_ids: list[Identifier] = Field(default_factory=list)
    native_table_candidate_ids: list[Identifier] = Field(default_factory=list)
    ocr_region_ids: list[Identifier] = Field(default_factory=list)
    excluded_region_ids: list[Identifier] = Field(default_factory=list)
    review_image_ids: list[Identifier] = Field(default_factory=list)
    status: Literal["planned", "excluded", "needs_review"]
    ocr_executed: Literal[False] = False


class PageInspection(Record):
    document_id: Identifier
    source_path: NonEmpty
    source_sha256: Sha256
    page_number: PositiveInt
    physical_type: Literal["native", "raster", "mixed", "vector", "empty"]
    coordinate_system: Literal["unrotated_page_top_left_pdf_points"] = (
        "unrotated_page_top_left_pdf_points"
    )
    unrotated_bbox: Box
    displayed_bbox: Box
    rotation: int
    render_dpi: PositiveInt
    render_path: str | None = None
    native_text: str
    native_character_count: Annotated[int, Field(ge=0)]
    native_blocks: list[dict]
    native_layout: dict
    vector_drawings: list[dict]
    table_candidates: list[dict]
    images: list[ImageObservation]
    warnings: list[str] = Field(default_factory=list)
    decision: ExtractionDecision

    @model_validator(mode="after")
    def consistent_decision(self) -> Self:
        relative_path(self.source_path)
        if (self.document_id, self.page_number) != (
            self.decision.document_id,
            self.decision.page_number,
        ):
            raise ValueError("Decisione riferita a una pagina diversa")
        if self.native_character_count != len(self.native_text.strip()):
            raise ValueError("Conteggio del testo nativo incoerente")
        block_ids = {b["block_id"] for b in self.native_blocks}
        table_ids = {t["candidate_id"] for t in self.table_candidates}
        region_ids = {r.region_id for i in self.images for r in i.regions}
        image_ids = {i.image_id for i in self.images}
        if not (
            set(self.decision.native_block_ids) <= block_ids
            and set(self.decision.native_table_candidate_ids) <= table_ids
            and set(self.decision.ocr_region_ids) <= region_ids
            and set(self.decision.excluded_region_ids) <= region_ids
            and set(self.decision.review_image_ids) <= image_ids
        ):
            raise ValueError("Riferimento di routing non risolvibile nella pagina")
        assets = [self.render_path]
        for image in self.images:
            assets.extend([image.preview_path, image.original_path])
            assets.extend(r.preview_path for r in image.regions)
        for asset in assets:
            if asset:
                relative_path(asset)
        return self


class DuplicateGroup(Record):
    source_sha256: Sha256
    source_paths: Annotated[list[NonEmpty], Field(min_length=2)]


class InspectionReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    checked_at: NonEmpty
    engine: NonEmpty
    engine_version: NonEmpty
    annotations_sha256: Sha256
    inventory: InventoryReport
    scope: dict
    documents: list[dict]
    page_count: Annotated[int, Field(ge=0)]
    physical_counts: dict[str, int]
    route_counts: dict[str, int]
    duplicates: list[DuplicateGroup]
    issues: list[dict]
    status: Literal["ok", "needs_review", "blocked"]
    originals_unchanged: bool
    annotations_used: Annotated[int, Field(ge=0)]
    notes: list[str]
