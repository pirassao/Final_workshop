"""Pulizia conservativa e metadati, adattati da L13.7 e controlli L12.4.

Nessuna euristica di lunghezza minima: Yes, No, N/A, unità e recapiti sono
contenuti legittimi. La geometria permette solo join dimostrabili; le
correzioni semantiche richiedono annotazioni legate alla versione della fonte.
"""

import re
import unicodedata
from collections import Counter, defaultdict

from final_workshop.ingestion.config import resolve_path
from final_workshop.ingestion.extraction.extract_tables import (
    extract_tables_corpus,
    serialise_table_to_markdown,
    source_atoms,
)
from final_workshop.ingestion.inventory import hash_file
from final_workshop.ingestion.extraction.normalization_schemas import (
    NormalizationAnnotationSet,
    NormalizationBundle,
    NormalizationReport,
    NormalizedTable,
    Transformation,
    report_timestamp,
)
from final_workshop.ingestion.schemas import (
    ElementMetadata,
    MetadataEvidence,
    RecordSet,
    hash_json,
)
from final_workshop.ingestion.extraction.table_schemas import TableBundle

META_FIELDS = ("topic", "audience", "geographic_scope")


def clean_text(value):
    """NFC e spazi orizzontali; nessun case-folding o alterazione dei simboli."""
    value = unicodedata.normalize(
        "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
    )
    return "\n".join(
        re.sub(r"[^\S\n]+", " ", line).strip() for line in value.split("\n")
    ).strip()


def can_join_lines(value, atoms):
    lines = value.splitlines()
    if len(lines) < 2 or len(lines) != len(atoms):
        return False
    if any(
        not line.strip()
        or re.match(r"^\s*(?:[•●\-*]|\d+[.)])\s", line)
        or line.rstrip().endswith(":")
        for line in lines
    ):
        return False
    # Una singola colonna: margini allineati, avanzamento verticale normale,
    # stessa pagina. Un ritorno in alto è un cambio di colonna, non un a-capo.
    for first, second in zip(atoms, atoms[1:]):
        a, b = first["bbox"], second["bbox"]
        height = max(a[3] - a[1], b[3] - b[1], 1)
        if (
            first["page"] != second["page"]
            or abs(a[0] - b[0]) > height
            or not 0 < b[1] - a[1] <= 1.8 * height
            or first.get("status", "ok") != "ok"
            or second.get("status", "ok") != "ok"
        ):
            return False
    return True


def transform(element_id, field, before, after, rule, reason, annotation_id=None):
    data = {
        "element_id": element_id,
        "field": field,
        "before": before,
        "after": after,
        "rule": rule,
        "reason": reason,
        "annotation_id": annotation_id,
    }
    return Transformation(
        transformation_id="normalization." + hash_json(data)[:24], **data
    )


def table_fields(table):
    yield "title"
    for index in range(len(table.headers)):
        yield f"headers:{index}"
    for row in table.rows:
        for column in range(len(row.cells)):
            yield f"cell:{row.row_id}:{column}"
    for note in table.notes:
        yield f"note:{note.source_element_id}"


def table_field(table, field, *, value=None, write=False):
    parts = field.split(":")
    if field == "title":
        owner, name = table, "title"
    elif len(parts) == 2 and parts[0] == "headers":
        index = int(parts[1])
        if index < 0 or index >= len(table.headers):
            raise ValueError("Colonna intestazione inesistente")
        if write:
            table.headers[index] = value
        return table.headers[index]
    elif len(parts) == 3 and parts[0] == "cell":
        row = next((r for r in table.rows if r.row_id == parts[1]), None)
        column = int(parts[2])
        if row is None or column < 0 or column >= len(row.cells):
            raise ValueError("Cella logica inesistente")
        owner, name = row.cells[column], "value"
    elif len(parts) == 2 and parts[0] == "note":
        owner = next((n for n in table.notes if n.source_element_id == parts[1]), None)
        if owner is None:
            raise ValueError("Nota inesistente")
        name = "text"
    else:
        raise ValueError("Campo di normalizzazione tabellare invalido")
    if write:
        setattr(owner, name, value)
    return getattr(owner, name)


def boilerplate_reason(element, document, pages, feedback):
    """Posizione + forma/funzione: mai solo una ripetizione o una parola."""
    if element.element_type not in {"text", "heading"} or len(element.bbox) != 1:
        return None
    box = element.bbox[0]
    page = pages.get((element.document_id, box.page_number))
    if page is None:
        return None
    height = page.inspection.unrotated_bbox[3]
    top, bottom = box.coordinates[1] / height, box.coordinates[3] / height
    text = clean_text(element.text)
    if top < 0.055 and text.endswith(" | Fife Council"):
        return (
            "boilerplate_print_header",
            "Intestazione del browser nel margine di stampa.",
        )
    if top < 0.055 and re.fullmatch(r"\d{2}/\d{2}/\d{2}, \d{2}:\d{2}", text):
        return "boilerplate_print_date", "Timestamp di stampa nel margine superiore."
    if bottom > 0.945 and re.fullmatch(r"\d+/\d+", text):
        current, total = (int(v) for v in text.split("/"))
        if current == box.page_number and total == document.page_count:
            return (
                "boilerplate_page_number",
                "Contatore di pagina nel margine inferiore.",
            )
    if bottom > 0.945 and text == document.source_url:
        return (
            "boilerplate_source_url",
            "URL di stampa già conservato nei metadati della fonte.",
        )
    if text == "Was this page helpful?":
        return (
            "boilerplate_feedback",
            "Controllo di feedback del sito, senza contenuto procedurale.",
        )
    if (
        document.updated_at
        and text == "Last updated: " + document.updated_at.strftime("%d %b %Y")
        and any(
            box.coordinates[1] > a.coordinates[3]
            for a in feedback.get((element.document_id, box.page_number), [])
        )
    ):
        return (
            "boilerplate_updated_at",
            "Data di aggiornamento già verificata nel manifest.",
        )
    for anchor in feedback.get((element.document_id, box.page_number), []):
        a = anchor.coordinates
        if (
            a[1] <= box.coordinates[1] <= a[3] + 85
            and a[0] - 10 <= box.coordinates[0] <= a[2] + 180
            and text in {"Yes", "Yes, but", "No"}
        ):
            return (
                "boilerplate_feedback",
                "Pulsante o data del pannello feedback; data documentata nel manifest.",
            )
    return None


def normalization_metrics(source, records, tables, transformations):
    visible_pages = {
        (e.document_id, p) for e in records.elements for p in e.page_numbers
    }
    if source.report.scope.get("page_number") is None and len(records.elements) == len(
        source.records.elements
    ):
        visible_pages.update(
            (p.document_id, p.page_number) for p in source.source.native.pages
        )
    table_ids = {t.table_id for t in tables}
    return {
        "page_count": len(visible_pages),
        "element_count": len(records.elements),
        "element_counts": dict(Counter(e.extraction_status for e in records.elements)),
        "table_count": len(tables),
        "row_count": sum(len(t.rows) for t in tables),
        "source_cell_count": sum(
            len(f.cells)
            for t in source.tables
            if t.table_id in table_ids
            for f in t.fragments
        ),
        "transformation_count": len(transformations),
        "document_statuses": {d.document_id: d.status for d in records.documents},
    }


def normalize_records(source, annotations, *, manifest_path, page_number=None):
    """Funzione deterministica: il bundle la riusa per verificare il replay."""
    originals = {e.element_id: e for e in source.records.elements}
    documents = [d.model_copy(deep=True) for d in source.records.documents]
    docs = {d.document_id: d for d in documents}
    elements = [e.model_copy(deep=True) for e in source.records.elements]
    tables = [
        NormalizedTable.model_validate(
            {
                k: v
                for k, v in t.model_dump(mode="json").items()
                if k in NormalizedTable.model_fields
            }
        )
        for t in source.tables
    ]
    table_index = {t.table_id: t for t in tables}
    pages = {(p.document_id, p.page_number): p for p in source.source.native.pages}
    feedback = defaultdict(list)
    for e in originals.values():
        if clean_text(e.text) == "Was this page helpful?":
            for box in e.bbox:
                feedback[e.document_id, box.page_number].append(box)
    changes, issues, matched = [], list(source.report.issues), defaultdict(list)
    invalid_elements, invalid_sections = set(), set()
    section_annotations = {}

    def change(element, field, after, rule, reason, annotation_id=None):
        before = getattr(element, field)
        if hasattr(before, "model_dump"):
            before = before.model_dump(mode="json")
        journal_after = (
            after.model_dump(mode="json") if hasattr(after, "model_dump") else after
        )
        if before != journal_after:
            changes.append(
                transform(
                    element.element_id,
                    field,
                    before,
                    journal_after,
                    rule,
                    reason,
                    annotation_id,
                )
            )
            setattr(element, field, after)

    def problem(annotation, message):
        issues.append(
            {
                "code": "normalization_annotation_invalid",
                "document_id": annotation.document_id,
                "element_id": annotation.element_id,
                "annotation_id": annotation.annotation_id,
                "message": message,
            }
        )
        if annotation.element_id:
            invalid_elements.add(annotation.element_id)
        if annotation.section_id:
            invalid_sections.add((annotation.document_id, annotation.section_id))

    groups = defaultdict(list)
    for a in annotations.annotations:
        if a.document_id not in docs:
            if source.report.scope.get("document_id") is None:
                issues.append(
                    {
                        "code": "normalization_annotation_unknown_document",
                        "document_id": a.document_id,
                        "annotation_id": a.annotation_id,
                        "message": "Documento annotato assente dal corpus selezionato.",
                    }
                )
            continue
        groups[(a.document_id, a.element_id or a.section_id, a.field)].append(a)
    for group in groups.values():
        if len(group) > 1:
            for a in group:
                problem(a, "Annotazioni conflittuali sullo stesso campo o sezione.")
            continue
        a = group[0]
        if docs[a.document_id].source_sha256 != a.source_sha256:
            problem(a, "SHA-256 dell'annotazione diverso dalla fonte.")
            continue
        if a.action == "metadata":
            own = [
                e
                for e in elements
                if (e.document_id, e.section_id) == (a.document_id, a.section_id)
            ]
            if not own or any(e.section_path[-1] != a.expected_text for e in own):
                problem(a, "Sezione o titolo atteso non corrispondente.")
                continue
            section_annotations[a.document_id, a.section_id] = a
        else:
            original = originals.get(a.element_id)
            if original is None or original.document_id != a.document_id:
                problem(a, "Elemento dell'annotazione non risolvibile.")
                continue
            try:
                expected = (
                    original.text
                    if a.field == "text"
                    else table_field(table_index[a.element_id], a.field)
                )
            except (ValueError, KeyError):
                problem(a, "Campo o cella dell'annotazione non risolvibile.")
                continue
            if expected != a.expected_text or (
                original.element_type == "table"
                and (
                    a.field == "text" and a.action == "replace" or a.action == "exclude"
                )
            ):
                problem(
                    a,
                    "Testo atteso diverso o azione tabellare non strutturata.",
                )
                continue
            if (
                a.action == "replace"
                and a.field == "title"
                and not clean_text(a.replacement)
            ):
                problem(a, "Titolo tabellare svuotato dall'annotazione.")
                continue
            matched[a.element_id].append(a)

    for element in elements:
        original, doc = originals[element.element_id], docs[element.document_id]
        sec_key = element.document_id, element.section_id
        own_annotations = (
            []
            if element.element_id in invalid_elements
            else matched[element.element_id]
        )
        annotation = (
            None if sec_key in invalid_sections else section_annotations.get(sec_key)
        )
        values = {field: getattr(doc, field) for field in META_FIELDS}
        evidence = {
            field: MetadataEvidence(
                field=field,
                origin="manifest",
                reference=f"{manifest_path}#{doc.document_id}",
                reason="Metadato documentale verificato nel manifest.",
            )
            for field in META_FIELDS
        }
        if annotation:
            for field, value in annotation.metadata.model_dump(
                exclude_none=True
            ).items():
                values[field] = value
                evidence[field] = MetadataEvidence(
                    field=field,
                    origin="section_annotation",
                    reference=annotation.evidence,
                    reason=annotation.reason,
                    annotation_id=annotation.annotation_id,
                )
        change(
            element,
            "metadata",
            ElementMetadata(**values, evidence=list(evidence.values())),
            "metadata",
            "Eredità dal manifest e precisazioni documentate della sezione.",
        )
        if original.extraction_status == "ok":
            keep = any(a.action == "keep" for a in own_annotations)
            excluded = next((a for a in own_annotations if a.action == "exclude"), None)
            boilerplate = (
                None
                if keep or excluded
                else boilerplate_reason(element, doc, pages, feedback)
            )
            if excluded or boilerplate:
                reason = excluded.reason if excluded else boilerplate[1]
                rule = "annotation_exclude" if excluded else boilerplate[0]
                aid = excluded.annotation_id if excluded else None
                change(element, "extraction_status", "excluded", rule, reason, aid)
                change(element, "exclusion_reason", reason, rule, reason, aid)
            else:
                table = table_index.get(element.element_id)
                fields = list(table_fields(table)) if table else ["text"]
                for field in fields:
                    before = table_field(table, field) if table else element.text
                    value = before
                    applied = next(
                        (
                            a
                            for a in own_annotations
                            if a.action == "replace" and a.field == field
                        ),
                        None,
                    )
                    if applied:
                        value = applied.replacement
                        if value != before:
                            changes.append(
                                transform(
                                    element.element_id,
                                    field,
                                    before,
                                    value,
                                    "annotation_replace",
                                    applied.reason,
                                    applied.annotation_id,
                                )
                            )
                    if value is None:
                        continue
                    cleaned = clean_text(value)
                    if cleaned != value:
                        changes.append(
                            transform(
                                element.element_id,
                                field,
                                value,
                                cleaned,
                                "unicode_spaces",
                                "Unicode NFC, a-capo e spazi orizzontali normalizzati.",
                            )
                        )
                    # OCR multilinea conserva rubriche, titoli e colonne. La
                    # struttura nativa e le celle fisiche forniscono geometria.
                    atoms = []
                    if (
                        not table
                        and original.element_type == "text"
                        and original.extraction_method == "native"
                    ):
                        atoms = source_atoms(source.source, original)
                    elif table and field.startswith("cell:"):
                        _, row_id, column = field.split(":")
                        row = next(r for r in table.rows if r.row_id == row_id)
                        ids = row.cells[int(column)].source_cell_ids
                        upstream = next(
                            t for t in source.tables if t.table_id == table.table_id
                        )
                        cells = {
                            c.cell_id: (c, f)
                            for f in upstream.fragments
                            for c in f.cells
                        }
                        if len(ids) == 1:
                            cell, fragment = cells[ids[0]]
                            atom_index = {
                                a["line_id"]: a
                                for a in source_atoms(
                                    source.source,
                                    next(
                                        e
                                        for e in source.source.records.elements
                                        if e.element_id == fragment.source_element_id
                                    ),
                                )
                            }
                            atoms = [atom_index[r.line_id] for r in cell.source_refs]
                    if can_join_lines(cleaned, atoms):
                        joined = " ".join(cleaned.splitlines())
                        changes.append(
                            transform(
                                element.element_id,
                                field,
                                cleaned,
                                joined,
                                "line_wrap",
                                "Linee allineate nella stessa colonna/cella.",
                            )
                        )
                        cleaned = joined
                    if table:
                        table_field(table, field, value=cleaned, write=True)
                    else:
                        element.text = cleaned
                if table:
                    table.markdown = serialise_table_to_markdown(table)
                    change(
                        element,
                        "headers",
                        table.headers,
                        "table_serialization",
                        "Intestazioni normalizzate.",
                    )
                    change(
                        element,
                        "rows",
                        [[c.value for c in r.cells] for r in table.rows],
                        "table_serialization",
                        "Celle logiche normalizzate; struttura e fonti preservate.",
                    )
                    change(
                        element,
                        "text",
                        table.markdown,
                        "table_serialization",
                        "Markdown rigenerato dalle celle e note.",
                    )
        if element.element_id in invalid_elements or sec_key in invalid_sections:
            message = "Annotazione obsoleta o conflittuale; verificare la fonte."
            if element.extraction_status not in {"extraction_failed", "excluded"}:
                change(element, "extraction_status", "needs_review", "review", message)
            change(
                element,
                "review_notes",
                element.review_notes + [message],
                "review",
                message,
            )
            if element.element_id in table_index:
                table_index[element.element_id].status = "needs_review"
        if element.extraction_status == "ok" and not element.text.strip():
            message = "Elemento informativo svuotato senza esclusione documentata."
            change(element, "extraction_status", "needs_review", "review", message)
            change(
                element,
                "review_notes",
                element.review_notes + [message],
                "review",
                message,
            )
            issues.append(
                {
                    "code": "normalization_empty",
                    "document_id": doc.document_id,
                    "element_id": element.element_id,
                    "message": message,
                }
            )
    for doc in documents:
        own = [e for e in elements if e.document_id == doc.document_id]
        if doc.status not in {"extraction_failed", "excluded"} and (
            any(
                e.extraction_status in {"needs_review", "extraction_failed", "pending"}
                for e in own
            )
            or any(i.get("document_id") == doc.document_id for i in issues)
        ):
            doc.status = "needs_review"
    visible = [
        e for e in elements if page_number is None or page_number in e.page_numbers
    ]
    ids = {e.element_id for e in visible}
    return (
        RecordSet(documents=documents, elements=visible, chunks=[]),
        [t for t in tables if t.table_id in ids],
        [t for t in changes if t.element_id in ids],
        issues,
    )


def normalize_corpus(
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
    annotation_path = resolve_path(root, config.normalization.annotations_path)
    annotations_hash = hash_file(annotation_path)
    annotations = NormalizationAnnotationSet.model_validate_json(
        annotation_path.read_text(encoding="utf-8")
    )
    source = source or extract_tables_corpus(
        root,
        config,
        manifest,
        document_id=document_id,
        dpi=dpi,
        render=render,
        use_cache=use_cache,
    )
    source = TableBundle.model_validate(source.model_dump(mode="json"))
    if source.report.scope != {"document_id": document_id, "page_number": None}:
        raise ValueError(
            "Normalizzazione richiede una fonte completa per lo scope documento"
        )
    expected_docs = {d.document_id: d for d in selected}
    if {d.document_id for d in source.records.documents} != set(expected_docs):
        raise ValueError(
            "Copertura documenti upstream diversa dal manifest selezionato"
        )
    for d in source.records.documents:
        expected = expected_docs.get(d.document_id)
        if expected is None or any(
            getattr(d, field) != getattr(expected, field)
            for field in (
                "source_sha256",
                "document_version",
                "corpus_version",
                "source_path",
                "source_url",
                "publisher",
                "language",
                "topic",
                "audience",
                "geographic_scope",
                "published_at",
                "updated_at",
                "date_status",
                "acquired_at",
                "acquired_at_source",
            )
        ):
            raise ValueError("Metadati upstream diversi dal manifest corrente")
    records, tables, transformations, issues = normalize_records(
        source, annotations, manifest_path=config.manifest_path, page_number=page_number
    )
    unchanged = source.report.originals_unchanged
    for doc in source.records.documents:
        try:
            current_hash = hash_file(resolve_path(root, doc.source_path))
        except OSError:
            current_hash = None
        if current_hash != doc.source_sha256:
            unchanged = False
            issues.append(
                {
                    "code": "source_changed",
                    "document_id": doc.document_id,
                    "message": "PDF modificato rispetto alla fonte.",
                }
            )
    changed = hash_file(annotation_path) != annotations_hash
    if changed:
        issues.append(
            {
                "code": "annotations_changed",
                "message": "Annotazioni modificate durante la normalizzazione.",
            }
        )
    status = (
        "blocked"
        if not unchanged or changed or source.report.status == "blocked"
        else "needs_review"
        if issues
        or source.report.status != "ok"
        or any(d.status not in {"ok", "excluded"} for d in records.documents)
        else "ok"
    )
    report = NormalizationReport(
        checked_at=report_timestamp(),
        annotations_sha256=hash_json(annotations.model_dump(mode="json")),
        config_sha256=hash_json(config.model_dump(mode="json")),
        pipeline_version=config.pipeline_version,
        manifest_path=config.manifest_path,
        scope={"document_id": document_id, "page_number": page_number},
        **normalization_metrics(source, records, tables, transformations),
        issues=issues,
        originals_unchanged=unchanged,
        status=status,
        notes=[
            "Fase 6: elementi normalizzati; fonti e raw_text invariati; chunk vuoti.",
            "Boilerplate escluso con motivo; correzioni specifiche solo con evidenza.",
            "Metadati dal manifest, precisazioni sulla sola sezione annotata.",
            "Rubriche OCR e colonne restano multilinea senza join dimostrabili.",
        ],
    )
    return NormalizationBundle(
        source=source,
        annotations=annotations,
        report=report,
        records=records,
        tables=tables,
        transformations=transformations,
    )
