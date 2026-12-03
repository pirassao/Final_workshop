"""Geometria, celle, continuazioni e provenienza verificabile: fase 5."""

from collections import Counter
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from final_workshop.ingestion.extraction.ocr_schemas import OcrBundle
from final_workshop.ingestion.schemas import (
    BoundingBox,
    Identifier,
    NonEmpty,
    PositiveInt,
    Record,
    RecordSet,
    Sha256,
)

Index = Annotated[int, Field(ge=0)]


class TableSplitPart(Record):
    column: Index
    start: Index
    end: PositiveInt


class TableLineSplit(Record):
    raw_text: NonEmpty
    parts: Annotated[list[TableSplitPart], Field(min_length=2)]

    @model_validator(mode="after")
    def partition(self) -> Self:
        cursor = 0
        for part in self.parts:
            if part.start != cursor or part.end <= part.start:
                raise ValueError(
                    "La divisione deve coprire il testo senza sovrapposizioni"
                )
            cursor = part.end
        if cursor != len(self.raw_text):
            raise ValueError("Divisione incompleta della linea")
        return self


class UnreadableCell(Record):
    row: Index
    column: Index
    reason: NonEmpty


class TableAnnotation(Record):
    document_id: Identifier
    source_sha256: Sha256
    page_number: PositiveInt
    source_key: Identifier
    group_id: Identifier
    title: NonEmpty
    title_origin: Literal["source", "technical"] = "source"
    header_policy: Literal["first_row", "generated", "inherit"]
    column_labels: list[NonEmpty] = Field(default_factory=list)
    expected_rows: PositiveInt
    expected_columns: PositiveInt
    join_first_row: bool = False
    open_start: bool = False
    open_end: bool = False
    native_trailing_border_artifact: bool = False
    line_splits: list[TableLineSplit] = Field(default_factory=list)
    unreadable_cells: list[UnreadableCell] = Field(default_factory=list)
    note_element_ids: list[Identifier] = Field(default_factory=list)
    reason: NonEmpty
    evidence: NonEmpty

    @model_validator(mode="after")
    def coherent_policy(self) -> Self:
        if (
            self.header_policy == "generated"
            and len(self.column_labels) != self.expected_columns
        ):
            raise ValueError("Le intestazioni tecniche devono coprire tutte le colonne")
        if self.join_first_row and self.header_policy == "generated":
            raise ValueError(
                "Una continuazione deve ereditare o ripetere l'intestazione"
            )
        if any(
            p.column >= self.expected_columns for s in self.line_splits for p in s.parts
        ):
            raise ValueError("Divisione fuori dalle colonne")
        if any(
            c.row >= self.expected_rows or c.column >= self.expected_columns
            for c in self.unreadable_cells
        ):
            raise ValueError("Cella illeggibile fuori griglia")
        return self


class TableAnnotationSet(Record):
    schema_version: Literal["1.0"] = "1.0"
    annotations: list[TableAnnotation] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        keys = [(a.document_id, a.source_key) for a in self.annotations]
        if len(keys) != len(set(keys)):
            raise ValueError("Annotazioni tabellari duplicate")
        return self


class TableTextReference(Record):
    kind: Literal["native", "ocr"]
    line_id: Identifier
    page_number: PositiveInt
    start: Index = 0
    end: Index

    @model_validator(mode="after")
    def positive_slice(self) -> Self:
        if self.end < self.start or (self.end == self.start and self.start != 0):
            raise ValueError("Intervallo testuale vuoto")
        return self


class TableCell(Record):
    cell_id: Identifier
    row: Index
    column: Index
    role: Literal["header", "body"]
    bbox: BoundingBox
    source_refs: list[TableTextReference] = Field(default_factory=list)
    raw_text: str
    value: str | None
    status: Literal["ok", "empty", "needs_review", "continued"]
    reason: str | None = None

    @model_validator(mode="after")
    def cell_state(self) -> Self:
        if self.status == "empty" and (self.raw_text or self.value != ""):
            raise ValueError("Cella vuota con contenuto")
        if self.value is None and self.status != "needs_review":
            raise ValueError("Cella illeggibile richiede revisione")
        if self.status in {"needs_review", "continued"} and not self.reason:
            raise ValueError("Stato della cella senza motivazione")
        return self


class TableFragment(Record):
    fragment_id: Identifier
    source_element_id: Identifier
    source_key: Identifier
    page_number: PositiveInt
    bbox: BoundingBox
    geometry_method: Literal["native_cells", "raster_lines", "unresolved"]
    grid_parameters: dict = Field(default_factory=dict)
    row_count: Index = 0
    column_count: Index = 0
    header_policy: Literal["first_row", "generated", "inherit", "unresolved"]
    preview_path: str | None = None
    cells: list[TableCell] = Field(default_factory=list)
    unassigned_sources: list[TableTextReference] = Field(default_factory=list)
    join_first_row: bool = False
    status: Literal["ok", "needs_review", "extraction_failed"]
    issues: list[dict] = Field(default_factory=list)
    annotation: TableAnnotation | None = None

    @model_validator(mode="after")
    def complete_grid(self) -> Self:
        positions = [(c.row, c.column) for c in self.cells]
        if len(positions) != len(set(positions)):
            raise ValueError("Cella duplicata nella griglia")
        if self.cells and set(positions) != {
            (r, c) for r in range(self.row_count) for c in range(self.column_count)
        }:
            raise ValueError("Griglia tabellare incompleta")
        if any(c.bbox.page_number != self.page_number for c in self.cells):
            raise ValueError("Cella di una pagina diversa")
        if self.cells:
            if (
                self.bbox.unit != "pdf_points"
                or self.bbox.page_number != self.page_number
            ):
                raise ValueError("Geometria del frammento non in punti PDF")
            grid = self.grid_parameters.get("cell_bboxes")
            if (
                not isinstance(grid, list)
                or len(grid) != self.row_count
                or any(
                    not isinstance(row, list) or len(row) != self.column_count
                    for row in grid
                )
            ):
                raise ValueError("Geometria della griglia mancante")
            for index, cell in enumerate(self.cells):
                row, column = divmod(index, self.column_count)
                if (cell.row, cell.column) != (row, column):
                    raise ValueError("Celle fuori ordine geometrico")
                if cell.bbox.coordinates != tuple(grid[row][column]):
                    raise ValueError("Coordinate cella diverse dalla griglia")
                expected_role = (
                    "header"
                    if self.header_policy == "first_row" and row == 0
                    else "body"
                )
                if cell.role != expected_role:
                    raise ValueError("Ruolo cella incoerente con l'intestazione")
        if self.status == "ok" and (
            not self.cells
            or self.unassigned_sources
            or self.issues
            or any(c.status == "needs_review" for c in self.cells)
        ):
            raise ValueError("Frammento riuscito incompleto")
        return self


class TableLogicalCell(Record):
    value: str | None
    source_cell_ids: Annotated[list[Identifier], Field(min_length=1)]


class TableRow(Record):
    row_id: Identifier
    cells: Annotated[list[TableLogicalCell], Field(min_length=1)]


class TableNote(Record):
    source_element_id: Identifier
    text: str
    raw_text: str


class TableResult(Record):
    table_id: Identifier
    document_id: Identifier
    title: NonEmpty
    title_origin: Literal["source", "technical"]
    headers: list[str] = Field(default_factory=list)
    header_origin: Literal["source", "generated", "unresolved"]
    header_cell_ids: list[list[Identifier]] = Field(default_factory=list)
    fragments: Annotated[list[TableFragment], Field(min_length=1)]
    rows: list[TableRow] = Field(default_factory=list)
    notes: list[TableNote] = Field(default_factory=list)
    markdown: str
    status: Literal["ok", "needs_review", "extraction_failed"]
    issues: list[dict] = Field(default_factory=list)

    @model_validator(mode="after")
    def resolve_cells(self) -> Self:
        cells = {c.cell_id: c for f in self.fragments for c in f.cells}
        if len(cells) != sum(len(f.cells) for f in self.fragments):
            raise ValueError("Identificativo cella duplicato")
        if len(self.headers) != len(self.header_cell_ids):
            raise ValueError("Riferimenti intestazione incompleti")
        if len({r.row_id for r in self.rows}) != len(self.rows):
            raise ValueError("Identificativo riga duplicato")
        used = []
        for column, sources in enumerate(self.header_cell_ids):
            for cid in sources:
                if (
                    cid not in cells
                    or cells[cid].role != "header"
                    or cells[cid].column != column
                ):
                    raise ValueError("Intestazione sorgente non risolvibile")
                used.append(cid)
                if self.headers[column] != cells[cid].value:
                    raise ValueError("Intestazioni ripetute incoerenti")
        for row in self.rows:
            if len(row.cells) != len(self.headers):
                raise ValueError("Larghezza della riga logica incoerente")
            for column, logical in enumerate(row.cells):
                source = []
                for cid in logical.source_cell_ids:
                    if (
                        cid not in cells
                        or cells[cid].role != "body"
                        or cells[cid].column != column
                    ):
                        raise ValueError("Cella sorgente non risolvibile")
                    used.append(cid)
                    source.append(cells[cid])
                expected = (
                    None
                    if any(c.value is None for c in source)
                    else "\n".join(c.value for c in source if c.value)
                )
                if logical.value != expected:
                    raise ValueError("Valore logico diverso dalle celle sorgente")
        if Counter(used) != Counter(cells.keys()):
            raise ValueError("Celle perse o assegnate piÃ¹ volte")
        if self.status == "ok" and (
            not self.headers
            or not self.rows
            or self.issues
            or any(c.value is None for r in self.rows for c in r.cells)
            or any(f.status != "ok" for f in self.fragments)
        ):
            raise ValueError("Tabella riuscita con problemi irrisolti")
        return self


class TablePageResult(Record):
    document_id: Identifier
    page_number: PositiveInt
    element_ids: list[Identifier]
    table_ids: list[Identifier]
    status: Literal["ok", "needs_review", "excluded"]


class TableExtractionReport(Record):
    schema_version: Literal["1.0"] = "1.0"
    extraction_version: NonEmpty = "table-1.0"
    checked_at: NonEmpty
    annotations_sha256: Sha256
    parameters: dict
    versions: dict
    scope: dict
    page_count: Index
    fragment_count: Index
    table_counts: dict[str, int]
    row_count: Index
    cell_count: Index
    joined_rows: Index
    attached_notes: Index
    non_table_preserved: Index
    document_statuses: dict[str, str]
    issues: list[dict]
    originals_unchanged: bool
    status: Literal["ok", "needs_review", "blocked"]
    notes: list[str]


class TableBundle(Record):
    source: OcrBundle
    report: TableExtractionReport
    records: RecordSet
    tables: list[TableResult]
    pages: list[TablePageResult]

    @model_validator(mode="after")
    def preserve_and_resolve(self) -> Self:
        from final_workshop.ingestion.extraction.extract_tables import (
            reference_text,
            serialise_table_to_markdown,
            source_atoms,
            table_element,
        )

        original = {e.element_id: e for e in self.source.records.elements}
        output = {e.element_id: e for e in self.records.elements}
        consumed = set()
        for table in self.tables:
            element = output.get(table.table_id)
            if (
                element is None
                or element.element_type != "table"
                or element.document_id != table.document_id
            ):
                raise ValueError("Tabella senza elemento corrispondente")
            if table.markdown != serialise_table_to_markdown(table):
                raise ValueError("Serializzazione incoerente con le celle")
            if element.headers != (table.headers or None) or element.rows != (
                [[c.value for c in r.cells] for r in table.rows] or None
            ):
                raise ValueError(
                    "Righe o intestazioni elemento diverse dalla struttura"
                )
            if table.status == "ok" and element.text != table.markdown:
                raise ValueError("Testo tabellare diverso dalla serializzazione")
            raw, native_refs, ocr_refs = [], [], []
            for fragment in table.fragments:
                source = original.get(fragment.source_element_id)
                if (
                    source is None
                    or source.element_type != "table"
                    or source.document_id != table.document_id
                ):
                    raise ValueError("Frammento tabellare senza fonte")
                if source.element_id in consumed:
                    raise ValueError("Frammento utilizzato due volte")
                consumed.add(source.element_id)
                raw.append(source.raw_text or "")
                native_refs.extend(source.source_refs)
                ocr_refs.extend(source.ocr_source_refs)
                atoms = {a["line_id"]: a for a in source_atoms(self.source, source)}
                intervals = {lid: [] for lid in atoms}
                for refs, value in [
                    (c.source_refs, c.raw_text) for c in fragment.cells
                ] + [(fragment.unassigned_sources, None)]:
                    parts = []
                    for ref in refs:
                        atom = atoms.get(ref.line_id)
                        if (
                            atom is None
                            or ref.kind != atom["kind"]
                            or ref.page_number != atom["page"]
                            or ref.end > len(atom["raw"])
                        ):
                            raise ValueError(
                                "Riferimento testuale cella non risolvibile"
                            )
                        intervals[ref.line_id].append((ref.start, ref.end))
                        parts.append(atom["raw"][ref.start : ref.end])
                    if value is not None and value != "\n".join(parts):
                        raise ValueError("Testo grezzo cella diverso dalla fonte")
                for lid, spans in intervals.items():
                    if atoms[lid]["raw"] == "" and spans != [(0, 0)]:
                        raise ValueError("Linea vuota persa o duplicata")
                    cursor = 0
                    for start, end in sorted(spans):
                        if start != cursor:
                            raise ValueError(
                                "Testo sorgente perso o assegnato due volte"
                            )
                        cursor = end
                    if cursor != len(atoms[lid]["raw"]):
                        raise ValueError("Copertura delle linee tabellari incompleta")
                for cell in fragment.cells:
                    if cell.status not in {"needs_review"} and cell.value != "\n".join(
                        reference_text(atoms[r.line_id], r).strip()
                        for r in cell.source_refs
                    ):
                        raise ValueError("Valore cella alterato rispetto alla fonte")
            for note in table.notes:
                source = original.get(note.source_element_id)
                if (
                    source is None
                    or source.document_id != table.document_id
                    or source.element_type == "table"
                    or source.element_id in consumed
                ):
                    raise ValueError("Nota tabellare senza fonte o duplicata")
                if (note.text, note.raw_text) != (source.text, source.raw_text):
                    raise ValueError("Contenuto della nota alterato")
                consumed.add(source.element_id)
                raw.append(source.raw_text or "")
                native_refs.extend(source.source_refs)
                ocr_refs.extend(source.ocr_source_refs)
            if (
                element.raw_text != "\n".join(raw)
                or element.source_refs != native_refs
                or element.ocr_source_refs != ocr_refs
            ):
                raise ValueError("Provenienza del risultato tabellare incoerente")
            expected_element = table_element(table, original)
            if element.model_dump(
                exclude={"reading_order"}
            ) != expected_element.model_dump(exclude={"reading_order"}):
                raise ValueError("Elemento tabellare diverso da struttura e fonti")
        scope_page = self.report.scope["page_number"]
        expected = {
            eid
            for eid, e in original.items()
            if eid not in consumed
            and (scope_page is None or scope_page in e.page_numbers)
        }
        actual = set(output) - {t.table_id for t in self.tables}
        if actual != expected:
            raise ValueError("Elementi non tabellari persi o estranei allo scope")
        for eid in expected:
            if output[eid].model_dump(exclude={"reading_order"}) != original[
                eid
            ].model_dump(exclude={"reading_order"}):
                raise ValueError("Elemento non tabellare modificato")
        if self.report.scope["page_number"] is None and consumed != {
            eid for eid, e in original.items() if e.element_type == "table"
        } | {n.source_element_id for t in self.tables for n in t.notes}:
            raise ValueError("Frammento tabellare mancante")
        keys = [(p.document_id, p.page_number) for p in self.pages]
        if len(keys) != len(set(keys)):
            raise ValueError("Pagina tabellare duplicata")
        for page in self.pages:
            expected_elements = {
                e.element_id
                for e in self.records.elements
                if e.document_id == page.document_id
                and page.page_number in e.page_numbers
            }
            expected_tables = {
                t.table_id
                for t in self.tables
                if t.document_id == page.document_id
                and any(f.page_number == page.page_number for f in t.fragments)
            }
            if (
                set(page.element_ids) != expected_elements
                or set(page.table_ids) != expected_tables
            ):
                raise ValueError("Riferimenti pagina tabellare incoerenti")
        required_pages = {
            (e.document_id, p) for e in self.records.elements for p in e.page_numbers
        }
        if not required_pages.issubset(set(keys)):
            raise ValueError("Pagina sorgente assente")
        return self
