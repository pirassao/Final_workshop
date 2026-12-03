"""Chunking locale, misurato e citabile su elementi e tabelle normalizzate."""

import importlib.metadata
import re
from collections import defaultdict
from datetime import UTC, datetime

import tiktoken
from tiktoken.core import Encoding

from final_workshop.ingestion.config import ChunkingConfig
from final_workshop.ingestion.extraction.extract_tables import markdown_cell
from final_workshop.ingestion.extraction.normalization_schemas import (
    NormalizationBundle,
    NormalizedTable,
)
from final_workshop.ingestion.schemas import (
    Chunk,
    ChunkMetadata,
    Document,
    Element,
    RecordSet,
    chunk_identifier,
    hash_json,
    hash_text,
)

TOKEN_BINS = ((1, 100), (101, 200), (201, 300), (301, 400), (401, 512))


def chunking_config_hash(config: ChunkingConfig) -> str:
    return hash_json(config.model_dump(mode="json"))


def get_tokenizer(config: ChunkingConfig) -> Encoding:
    version = importlib.metadata.version(config.tokenizer_library)
    if version != config.tokenizer_version:
        raise ValueError(
            f"Versione {config.tokenizer_library} {version}; "
            f"configurazione richiede {config.tokenizer_version}"
        )
    try:
        return tiktoken.get_encoding(config.tokenizer)
    except ValueError as exc:
        raise ValueError(f"Tokenizer configurato non disponibile: {exc}") from exc


def encode(encoding: Encoding, text: str) -> list[int]:
    return encoding.encode(text, disallowed_special=())


def section_prefix(document: Document, section_path: list[str]) -> str:
    labels = list(section_path)
    if labels and labels[0] == document.title:
        labels = labels[1:]
    return "\n".join([document.title, *labels])


def flow_body(element: Element) -> str:
    text = element.text
    if element.element_type != "list":
        return text
    marker = element.list_marker or "•"
    if text.lstrip().startswith(marker):
        marker = ""
    prefix = f"{'  ' * ((element.list_level or 1) - 1)}{marker}"
    if prefix and not prefix.endswith((" ", "\t")):
        prefix += " "
    return prefix + text


def unique_ids(elements: list[Element]) -> list[str]:
    return list(dict.fromkeys(element.element_id for element in elements))


def split_text(
    text: str,
    context: str,
    *,
    encoding: Encoding,
    target_tokens: int,
    overlap_tokens: int,
    overlap_texts: list[str] | None = None,
) -> list[str]:
    """Separa un blocco lungo su confini leggibili, con overlap locale."""
    pieces: list[str] = []
    start = 0
    previous_end = 0
    while start < len(text):
        low, high, best = start + 1, len(text), start
        while low <= high:
            middle = (low + high) // 2
            if len(encode(encoding, context + text[start:middle])) <= target_tokens:
                best, low = middle, middle + 1
            else:
                high = middle - 1
        if best == start:
            raise ValueError("Il contesto da solo supera il budget per lo split")
        end = best
        if end < len(text):
            floor = start + max(1, (end - start) * 3 // 4)
            boundaries = [
                match.end() + start
                for match in re.finditer(r"\s+", text[start:end])
                if match.end() + start >= floor
            ]
            sentence_boundaries = [
                match.end() + start
                for match in re.finditer(r"[.!?;:]\s+", text[start:end])
                if match.end() + start >= floor
            ]
            if sentence_boundaries:
                end = sentence_boundaries[-1]
            elif boundaries:
                end = boundaries[-1]
            while (
                end > start
                and len(encode(encoding, context + text[start:end])) > target_tokens
            ):
                end -= 1
            if end == start:
                end = best
        if overlap_texts is not None:
            overlap_texts.append(
                text[start:previous_end] if start < previous_end else ""
            )
        previous_end = end
        pieces.append(text[start:end])
        if end == len(text):
            break
        if overlap_tokens == 0:
            start = end
            continue
        segment = text[start:end]
        tokens = encode(encoding, segment)
        decoded, offsets = encoding.decode_with_offsets(tokens)
        if decoded != segment or len(offsets) != len(tokens):
            start = end
            continue
        index = max(0, len(tokens) - overlap_tokens)
        offset = offsets[index] if index < len(offsets) else len(segment)
        boundaries = [
            m.start() for m in re.finditer(r"\s+", segment) if m.start() <= offset
        ]
        overlap_start = boundaries[-1] if boundaries else offset
        if overlap_start <= 0 or start + overlap_start >= end:
            start = end
        else:
            start += overlap_start
    return pieces


def chunk_object(
    text: str,
    elements: list[Element],
    document: Document,
    source: NormalizationBundle,
    config: ChunkingConfig,
    encoding: Encoding,
    *,
    row_ids: list[str] | None = None,
    pages: list[int] | None = None,
) -> Chunk:
    text = text.strip()
    if not text:
        raise ValueError("Un chunk vuoto non è valido")
    ids = unique_ids(elements)
    metadata_values = [e.metadata for e in elements]
    topics = {m.topic if m else document.topic for m in metadata_values}
    audiences = {tuple(m.audience if m else document.audience) for m in metadata_values}
    scopes = {
        m.geographic_scope if m else document.geographic_scope for m in metadata_values
    }
    sections = {(e.section_id, tuple(e.section_path)) for e in elements}
    if (
        len(topics) != 1
        or len(audiences) != 1
        or len(scopes) != 1
        or len(sections) != 1
    ):
        raise ValueError("Un chunk non può fondere sezioni o metadati incompatibili")
    types = {element.element_type for element in elements}
    methods = {element.extraction_method for element in elements}
    metadata = ChunkMetadata(
        document_id=document.document_id,
        document_version=document.document_version,
        corpus_version=document.corpus_version,
        source_sha256=document.source_sha256,
        source_url=document.source_url,
        source_path=document.source_path,
        publisher=document.publisher,
        page_numbers=sorted(
            set(pages or [p for e in elements for p in e.page_numbers])
        ),
        section_id=elements[0].section_id,
        section_path=elements[0].section_path,
        topic=next(iter(topics)),
        audience=list(next(iter(audiences))),
        geographic_scope=next(iter(scopes)),
        language=document.language,
        element_type=next(iter(types)) if len(types) == 1 else "mixed",
        extraction_method=next(iter(methods)) if len(methods) == 1 else "mixed",
        extraction_status="ok",
        ingested_at=document.acquired_at,
        pipeline_version=source.report.pipeline_version,
        config_sha256=source.report.config_sha256,
    )
    digest = hash_text(text)
    row_ids = row_ids or []
    return Chunk(
        chunk_id=chunk_identifier(metadata, digest, ids, row_ids),
        text=text,
        token_count=len(encode(encoding, text)),
        content_hash=digest,
        element_ids=ids,
        metadata=metadata,
        source_row_ids=row_ids,
    )


def group_document(elements: list[Element]):
    ordered = sorted(
        elements,
        key=lambda e: (e.reading_order or 2**31, min(e.page_numbers), e.element_id),
    )
    group: list[Element] = []
    key = None
    for element in ordered:
        if element.extraction_status != "ok":
            if group:
                yield group
            group, key = [], None
            continue
        if element.element_type == "table":
            if group:
                yield group
            group, key = [], None
            yield element
            continue
        meta = element.metadata
        current = (
            element.section_id,
            tuple(element.section_path),
            meta.topic if meta else None,
            tuple(meta.audience) if meta else None,
            meta.geographic_scope if meta else None,
        )
        if group and current != key:
            yield group
            group = []
        group.append(element)
        key = current
    if group:
        yield group


def overlap_items(
    previous: list[tuple[Element, str]],
    body: str,
    context: str,
    config: ChunkingConfig,
    encoding: Encoding,
) -> list[tuple[Element, str]]:
    """Riporta una coda leggibile con le sole fonti effettivamente ripetute."""
    if not previous or config.overlap_tokens == 0:
        return []
    text = "\n\n".join(value for _, value in previous)

    def fits(start: int) -> bool:
        tail = text[start:]
        return (
            bool(tail.strip())
            and len(encode(encoding, tail)) <= config.overlap_tokens
            and len(encode(encoding, context + tail + "\n\n" + body))
            <= config.max_tokens
        )

    # Prima frasi/paragrafi completi. Per una frase troppo lunga, parole intere.
    starts = [0, *(m.end() for m in re.finditer(r"[.!?]\s+|\n\n", text))]
    start = next((offset for offset in starts if fits(offset)), None)
    if start is None:
        starts = [m.end() for m in re.finditer(r"\s+", text)]
        start = next((offset for offset in starts if fits(offset)), None)
    if start is None:
        return []
    result: list[tuple[Element, str]] = []
    cursor = 0
    for element, value in previous:
        if cursor + len(value) > start:
            result.append((element, value[max(0, start - cursor) :]))
        cursor += len(value) + 2
    return result


def flow_chunks(
    group: list[Element],
    document: Document,
    source: NormalizationBundle,
    config: ChunkingConfig,
    encoding: Encoding,
    output: list[Chunk],
    *,
    overlap_trace: list[dict] | None = None,
) -> str | None:
    prefix = section_prefix(document, group[0].section_path)
    context = prefix + "\n\n"
    prefix_tokens = len(encode(encoding, context))
    if prefix_tokens >= config.max_tokens:
        return "Titolo/percorso di sezione oltre il budget massimo."
    headings = [e for e in group if e.element_type == "heading"]
    labels = set(group[0].section_path)
    content = [e for e in group if e.element_type != "heading" or e.text not in labels]
    if not content:
        if headings:
            output.append(
                chunk_object(prefix, headings, document, source, config, encoding)
            )
        return None

    current: list[tuple[Element, str]] = []
    previous: list[tuple[Element, str]] = []
    section_overlap = config.overlap_scope == "text_same_section"

    def with_overlap(items: list[tuple[Element, str]]) -> list[tuple[Element, str]]:
        body = "\n\n".join(value for _, value in items)
        tail = (
            overlap_items(previous, body, context, config, encoding)
            if section_overlap
            else []
        )
        return tail + items

    def emit(items: list[tuple[Element, str]], legacy_overlap: str = "") -> None:
        nonlocal previous
        included = with_overlap(items)
        used = headings + [element for element, _ in included]
        body = "\n\n".join(value for _, value in included)
        output.append(
            chunk_object(context + body, used, document, source, config, encoding)
        )
        if overlap_trace is not None:
            tail = included[: -len(items)]
            overlap = "\n\n".join(value for _, value in tail) or legacy_overlap
            if overlap:
                overlap_trace.append(
                    {
                        "chunk_id": output[-1].chunk_id,
                        "previous_chunk_id": output[-2].chunk_id,
                        "text": overlap,
                        "token_count": len(encode(encoding, overlap)),
                        "element_ids": unique_ids([e for e, _ in tail or items]),
                    }
                )
        # Solo contenuto nuovo: evita di propagare ripetizioni a cascata.
        previous = items

    for element in content:
        body = flow_body(element)
        candidate = current + [(element, body)]
        candidate_text = context + "\n\n".join(
            value for _, value in with_overlap(candidate)
        )
        count = len(encode(encoding, candidate_text))
        if count <= config.target_tokens:
            current = candidate
            continue
        if current:
            emit(current)
            current = []
        atom_count = len(encode(encoding, context + body))
        if atom_count <= config.max_tokens:
            current = [(element, body)]
            continue
        marker = ""
        if element.element_type == "list" and not element.text.lstrip().startswith(
            element.list_marker or "•"
        ):
            marker = flow_body(element)[: len(flow_body(element)) - len(element.text)]
        split_context = context + marker
        split_target = min(
            config.max_tokens,
            max(config.target_tokens, len(encode(encoding, split_context)) + 1),
        )
        split_overlaps: list[str] = []
        try:
            pieces = split_text(
                element.text,
                split_context,
                encoding=encoding,
                target_tokens=split_target,
                overlap_tokens=0 if section_overlap else config.overlap_tokens,
                overlap_texts=split_overlaps,
            )
        except ValueError as exc:
            return str(exc)
        for piece, legacy_overlap in zip(pieces, split_overlaps):
            final_text = context + marker + piece
            if len(encode(encoding, final_text)) > config.max_tokens:
                return "Blocco testuale oltre il massimo dopo lo split."
            emit([(element, marker + piece)], legacy_overlap)
    if current:
        emit(current)
    return None


def table_pages(source: NormalizationBundle, table_id: str, row) -> list[int]:
    upstream = next(t for t in source.source.tables if t.table_id == table_id)
    physical = {
        cell.cell_id: cell.bbox.page_number
        for fragment in upstream.fragments
        for cell in fragment.cells
    }
    return sorted(
        {
            physical[cell_id]
            for cell in row.cells
            for cell_id in cell.source_cell_ids
            if cell_id in physical
        }
    )


def table_chunks(
    table: NormalizedTable,
    element: Element,
    document: Document,
    source: NormalizationBundle,
    config: ChunkingConfig,
    encoding: Encoding,
    output: list[Chunk],
) -> tuple[list[str], str | None, str | None]:
    prefix = section_prefix(document, element.section_path)
    lines = [
        prefix,
        f"Table: {markdown_cell(table.title)}",
        "| " + " | ".join(markdown_cell(header) for header in table.headers) + " |",
        "| " + " | ".join("---" for _ in table.headers) + " |",
    ]
    lines.extend(
        "Note: " + markdown_cell(note.text) for note in table.notes if note.text
    )
    fixed = "\n".join(lines) + "\n"
    if len(encode(encoding, fixed)) >= config.max_tokens:
        return [], None, "Titolo, intestazioni e note oltre il budget massimo."
    upstream = next(t for t in source.source.tables if t.table_id == table.table_id)
    physical = {
        cell.cell_id: cell for fragment in upstream.fragments for cell in fragment.cells
    }
    native_elements = source.source.source.native.records.elements
    note_pages = set()
    for note in table.notes:
        origin = next(
            (e for e in native_elements if e.element_id == note.source_element_id),
            None,
        )
        if origin:
            note_pages.update(origin.page_numbers)

    pending_rows = []
    pending_pages = set()
    pending_ids: list[str] = []
    all_row_ids: list[str] = []

    def emit() -> None:
        body = "\n".join(
            "| " + " | ".join(markdown_cell(cell.value) for cell in row.cells) + " |"
            for row in pending_rows
        )
        text = fixed + body
        output.append(
            chunk_object(
                text,
                [element],
                document,
                source,
                config,
                encoding,
                row_ids=list(pending_ids),
                pages=sorted(pending_pages | note_pages) or element.page_numbers,
            )
        )

    for row in table.rows:
        if any(cell.value is None for cell in row.cells):
            return (
                pending_ids,
                row.row_id,
                "Cella illeggibile: la riga richiede revisione.",
            )
        row_line = (
            "| " + " | ".join(markdown_cell(cell.value) for cell in row.cells) + " |"
        )
        candidate = fixed + "\n".join(
            "| " + " | ".join(markdown_cell(cell.value) for cell in item.cells) + " |"
            for item in [*pending_rows, row]
        )
        if len(encode(encoding, candidate)) <= config.target_tokens:
            pending_rows.append(row)
            pending_ids.append(row.row_id)
            all_row_ids.append(row.row_id)
            pending_pages.update(
                physical[cell_id].bbox.page_number
                for cell in row.cells
                for cell_id in cell.source_cell_ids
                if cell_id in physical
            )
            continue
        if pending_rows:
            emit()
            pending_rows, pending_pages, pending_ids = [], set(), []
        if len(encode(encoding, fixed + row_line)) > config.max_tokens:
            return (
                pending_ids,
                row.row_id,
                (
                    f"La riga eccede il massimo di {config.max_tokens} token; "
                    "richiede split strutturato o revisione, senza troncamento."
                ),
            )
        pending_rows.append(row)
        pending_ids.append(row.row_id)
        all_row_ids.append(row.row_id)
        pending_pages.update(
            physical[cell_id].bbox.page_number
            for cell in row.cells
            for cell_id in cell.source_cell_ids
            if cell_id in physical
        )
    if pending_rows:
        emit()
    return all_row_ids, None, None


def build_chunk_records(
    source: NormalizationBundle,
    config: ChunkingConfig,
    *,
    overlap_trace: list[dict] | None = None,
):
    from final_workshop.ingestion.chunking.schemas import (
        ChunkingIssue,
        ChunkingReport,
    )

    if source.records.chunks:
        raise ValueError("La fase 7 richiede un NormalizationBundle senza chunk")
    encoding = get_tokenizer(config)
    documents = [doc.model_copy(deep=True) for doc in source.records.documents]
    by_document: dict[str, list[Element]] = defaultdict(list)
    for element in source.records.elements:
        by_document[element.document_id].append(element)
    tables = {table.table_id: table for table in source.tables}
    chunks_by_document: dict[str, list[Chunk]] = defaultdict(list)
    issues_by_document: dict[str, list[ChunkingIssue]] = defaultdict(list)
    all_issues = []
    eligible_count = sum(e.extraction_status == "ok" for e in source.records.elements)
    emitted_rows: set[str] = set()
    table_chunk_count = 0

    if source.report.status != "blocked":
        for document in documents:
            elements = by_document[document.document_id]
            if document.status == "excluded":
                continue
            if document.status != "ok":
                issues_by_document[document.document_id].append(
                    ChunkingIssue(
                        code="document_not_ready",
                        document_id=document.document_id,
                        message=(
                            f"Documento in stato {document.status}; chunking sospeso."
                        ),
                    )
                )
                continue
            unusable = [
                e
                for e in elements
                if e.extraction_status not in {"ok", "excluded", "empty"}
            ]
            if unusable:
                issues_by_document[document.document_id].extend(
                    ChunkingIssue(
                        code="element_not_usable",
                        document_id=document.document_id,
                        element_id=e.element_id,
                        message=(
                            f"Elemento in stato {e.extraction_status}; escluso "
                            "dall'insieme utilizzabile."
                        ),
                    )
                    for e in unusable
                )
                continue

            pending: list[Chunk] = []
            pending_trace: list[dict] = []
            doc_rows: set[str] = set()
            doc_table_chunks = 0
            failed = False
            for group in group_document(elements):
                if isinstance(group, Element):
                    table = tables.get(group.element_id)
                    if table is None or table.status != "ok":
                        issues_by_document[document.document_id].append(
                            ChunkingIssue(
                                code="element_not_usable",
                                document_id=document.document_id,
                                element_id=group.element_id,
                                message="Tabella normalizzata assente o non ok.",
                            )
                        )
                        failed = True
                        continue
                    before = len(pending)
                    row_ids, bad_row, error = table_chunks(
                        table, group, document, source, config, encoding, pending
                    )
                    doc_table_chunks += len(pending) - before
                    if error:
                        issues_by_document[document.document_id].append(
                            ChunkingIssue(
                                code=(
                                    "table_cell_unresolved"
                                    if bad_row and "Cella illeggibile" in error
                                    else "table_row_too_large"
                                ),
                                document_id=document.document_id,
                                element_id=group.element_id,
                                row_id=bad_row,
                                message=error,
                            )
                        )
                        failed = True
                    doc_rows.update(row_ids)
                    continue
                error = flow_chunks(
                    group,
                    document,
                    source,
                    config,
                    encoding,
                    pending,
                    overlap_trace=pending_trace if overlap_trace is not None else None,
                )
                if error:
                    issues_by_document[document.document_id].append(
                        ChunkingIssue(
                            code="context_too_large",
                            document_id=document.document_id,
                            element_id=group[0].element_id,
                            message=error,
                        )
                    )
                    failed = True
            if failed:
                issues_by_document[document.document_id].append(
                    ChunkingIssue(
                        code="document_not_ready",
                        document_id=document.document_id,
                        message=(
                            "Chunking del documento annullato: almeno un blocco non "
                            "è stato rappresentato integralmente."
                        ),
                    )
                )
                continue
            chunks_by_document[document.document_id].extend(pending)
            if overlap_trace is not None:
                overlap_trace.extend(pending_trace)
            emitted_rows.update(doc_rows)
            table_chunk_count += doc_table_chunks
    else:
        all_issues.append(
            ChunkingIssue(
                code="document_not_ready",
                document_id=documents[0].document_id,
                message="Fonte normalizzata bloccata; nessun chunk prodotto.",
            )
        )

    for document in documents:
        if issues_by_document[document.document_id]:
            document.status = "needs_review"
            all_issues.extend(issues_by_document[document.document_id])

    chunks = [
        chunk
        for document in documents
        for chunk in chunks_by_document[document.document_id]
    ]
    records = RecordSet(
        documents=documents,
        elements=[e.model_copy(deep=True) for e in source.records.elements],
        chunks=chunks,
    )
    token_counts = [chunk.token_count for chunk in chunks]
    distribution = {
        f"{start:03d}-{end:03d}": sum(start <= count <= end for count in token_counts)
        for start, end in ((1, 100), (101, 200), (201, 300), (301, 400), (401, 512))
    }
    chunked_ids = {element_id for chunk in chunks for element_id in chunk.element_ids}
    row_count = sum(len(table.rows) for table in source.tables)
    report = ChunkingReport(
        chunking_version=(
            "chunk-1.1" if config.overlap_scope == "text_same_section" else "chunk-1.0"
        ),
        checked_at=datetime.now(UTC),
        scope=source.report.scope,
        pipeline_version=source.report.pipeline_version,
        source_config_sha256=source.report.config_sha256,
        chunking_config_sha256=chunking_config_hash(config),
        tokenizer=config.tokenizer,
        tokenizer_library=config.tokenizer_library,
        tokenizer_version=config.tokenizer_version,
        target_tokens=config.target_tokens,
        max_tokens=config.max_tokens,
        overlap_tokens=config.overlap_tokens,
        input_element_count=len(source.records.elements),
        eligible_element_count=eligible_count,
        chunked_element_count=len(chunked_ids),
        skipped_element_count=len(source.records.elements) - len(chunked_ids),
        chunk_count=len(chunks),
        table_count=len(source.tables),
        table_chunk_count=table_chunk_count,
        source_row_count=row_count,
        chunked_row_count=len(emitted_rows),
        token_min=min(token_counts) if token_counts else None,
        token_max=max(token_counts) if token_counts else None,
        token_mean=round(sum(token_counts) / len(token_counts), 2) if chunks else None,
        target_exceeded_count=sum(n > config.target_tokens for n in token_counts),
        token_distribution=distribution,
        document_statuses={d.document_id: d.status for d in documents},
        issues=all_issues,
        originals_unchanged=source.report.originals_unchanged,
        status=(
            "blocked"
            if source.report.status == "blocked"
            or not source.report.originals_unchanged
            else "needs_review"
            if source.report.status != "ok" or all_issues
            else "ok"
        ),
        notes=[
            "Il conteggio usa il testo finale, inclusi titolo e sezione.",
            (
                "Le tabelle si dividono tra righe intere, ripetendo titolo, "
                "intestazioni e note."
            ),
            (
                f"L'overlap riporta fino a {config.overlap_tokens} token "
                "tra chunk testuali "
                "della stessa sezione, preferendo frasi complete e citando le fonti."
                if config.overlap_scope == "text_same_section"
                else (
                    "L'overlap di testo si applica solo a blocchi lunghi "
                    "della stessa sezione."
                )
            ),
            (
                "Blocchi non rappresentabili o documenti upstream incompleti "
                "non sono pubblicati."
            ),
            "Gli ID non includono timestamp.",
        ],
    )
    return records, report


def create_chunking_bundle(source: NormalizationBundle, config: ChunkingConfig):
    from final_workshop.ingestion.chunking.schemas import ChunkingBundle

    records, report = build_chunk_records(source, config)
    return ChunkingBundle(source=source, config=config, records=records, report=report)
