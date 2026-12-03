# ruff: noqa: E501
"""Artefatti locali della fase 8; registro aggiornato solo dopo esito ok."""

from pathlib import Path
from urllib.parse import quote

from final_workshop.ingestion.deduplicate import scoped_aliases
from final_workshop.ingestion.deduplication_schemas import DeduplicationBundle
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    report_scope_name,
    write_artifacts,
)


def terminal_report(bundle: DeduplicationBundle, *, summary: bool = False) -> str:
    report = bundle.report
    lines = [
        "STEP 8 — Deduplicazione esatta e versioni",
        f"Stato: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Documenti/elementi: {report.document_count}/{report.element_count}; "
        f"elementi esclusi: {report.excluded_element_count}",
        f"Chunk input/conservati/duplicati: {report.input_chunk_count}/"
        f"{report.retained_chunk_count}/{report.duplicate_chunk_count}; "
        f"non utilizzabili: {report.unavailable_chunk_count}",
        f"Alias PDF: {report.file_alias_count}; gruppi duplicati: {report.duplicate_group_count}",
        f"Overlap intenzionale: {report.intentional_overlap_chunk_count} chunk, "
        f"{report.intentional_overlap_tokens} token di testo",
        f"Tabelle/righe/celle fisiche: {report.table_count}/{report.source_row_count}/"
        f"{report.physical_cell_count}; righe conservate: {report.retained_row_count}",
        f"Fingerprint: {report.fingerprint or 'nessun nuovo registro valido'}",
        f"Cambiamenti: {dump(report.changes)}",
    ]
    if not summary:
        lines.extend(dump(issue) for issue in report.issues)
        lines.extend(
            f"{group.canonical_chunk_id}: " + ", ".join(group.duplicate_chunk_ids)
            for group in bundle.duplicates
        )
    return "\n".join(lines) + "\n"


def gallery(bundle: DeduplicationBundle) -> str:
    scope = report_scope_name(bundle.report.scope)
    originals = {c.chunk_id: c for c in bundle.source.records.chunks}
    duplicates = {
        g.canonical_chunk_id: g.duplicate_chunk_ids for g in bundle.duplicates
    }
    cards = []
    for chunk in bundle.records.chunks:
        ids = [chunk.chunk_id, *duplicates.get(chunk.chunk_id, [])]
        links = []
        for key in ids:
            source = originals[key]
            links.append(
                f'<li><a href="../../chunks/{esc(scope)}/index.html#{esc(key)}">'
                f"{esc(key)}</a> · pagine {esc(source.metadata.page_numbers)} · "
                f"elementi {esc(source.element_ids)}</li>"
            )
        cards.append(
            f'<article class=chunk data-doc="{esc(chunk.metadata.document_id)}">'
            f"<h2>{esc(chunk.metadata.document_id)} · {chunk.token_count} token</h2>"
            f"<p>{esc(' / '.join(chunk.metadata.section_path))}</p>"
            f"<p>Destinatari: {esc(', '.join(chunk.metadata.audience))} · "
            f"Ambito: {esc(chunk.metadata.geographic_scope)}</p>"
            f"<pre>{esc(chunk.text)}</pre><details><summary>Provenienze ({len(ids)})</summary>"
            f"<ul>{''.join(links)}</ul></details></article>"
        )
    aliases = "".join(
        f'<li><a href="../../../../{quote(a.source_path, safe="/")}">'
        f"{esc(a.source_path)}</a> → {esc(a.canonical_source_path)} "
        f"· SHA-256 {esc(a.source_sha256)}</li>"
        for a in scoped_aliases(bundle.source)
    )
    options = "".join(
        f"<option>{esc(d.document_id)}</option>" for d in bundle.records.documents
    )
    registry_link = (
        '<a href="registry.json">Ultimo registro valido</a> · '
        if (bundle.registry or bundle.previous_registry)
        else ""
    )
    return f"""<!doctype html><html lang=it><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Fase 8 — Deduplicazione</title><style>
*{{box-sizing:border-box}}body{{margin:0;font:16px/1.5 system-ui;background:#f3f6f8;color:#172b3a}}
main{{max-width:1120px;margin:auto;padding:24px}}.chunk,.toolbar{{background:white;border:1px solid #cad5df;border-radius:10px;padding:16px;margin:14px 0}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:460px;overflow:auto}}li,p,a{{overflow-wrap:anywhere}}a{{color:#075985}}
.toolbar{{display:flex;gap:14px;flex-wrap:wrap;align-items:center}}input,select{{font:inherit;max-width:100%}}[hidden]{{display:none!important}}
@media(max-width:600px){{main{{padding:10px}}.toolbar{{display:grid;grid-template-columns:minmax(0,1fr)}}input,select{{width:100%}}}}
</style></head><body><main><h1>Fase 8 — Deduplicazione e versioni</h1>
<pre>{esc(terminal_report(bundle, summary=True))}</pre>
<p>{registry_link}<a href="deduplication_bundle.json">Bundle validabile</a> ·
<a href="deduplication_report.json">Report</a> · <a href="records.json">Record</a> ·
<a href="chunks.jsonl">Chunk JSONL</a> · <a href="deduplication.txt">Log</a> ·
<a href="../../chunks/{esc(scope)}/index.html">Galleria fase 7</a></p>
<h2>Copie PDF</h2><ul>{aliases or "<li>Nessun nuovo alias nel risultato corrente.</li>"}</ul>
<div class=toolbar><label>Documento <select id=doc><option value="">Tutti</option>{options}</select></label>
<label>Cerca <input id=search type=search></label><output id=count></output></div>
{"".join(cards)}<h2>Diagnostica</h2><pre>{esc(dump(bundle.report.issues))}</pre>
</main><script>
const cards=[...document.querySelectorAll('.chunk')],doc=document.getElementById('doc'),search=document.getElementById('search');
function filter(){{let n=0;for(const c of cards){{c.hidden=!!((doc.value&&c.dataset.doc!==doc.value)||(search.value&&!c.textContent.toLowerCase().includes(search.value.toLowerCase())));if(!c.hidden)n++;}}document.getElementById('count').textContent=n+' / '+cards.length+' chunk';}}
for(const el of [doc,search])el.addEventListener('input',filter);filter();
</script></body></html>"""


def save_deduplicated(root: Path, config, bundle: DeduplicationBundle) -> Path:
    base = f"{config.directories.output}/deduplicated/{report_scope_name(bundle.report.scope)}"
    files = {
        "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
        "documents.jsonl": jsonl(
            d.model_dump(mode="json") for d in bundle.records.documents
        ),
        "elements.jsonl": jsonl(
            e.model_dump(mode="json") for e in bundle.records.elements
        ),
        "chunks.jsonl": jsonl(c.model_dump(mode="json") for c in bundle.records.chunks),
        "deduplication_bundle.json": dump(bundle.model_dump(mode="json")) + "\n",
        "deduplication_report.json": dump(bundle.report.model_dump(mode="json")) + "\n",
        "deduplication.txt": terminal_report(bundle),
        "index.html": gallery(bundle),
    }
    write_artifacts(root, base, files)
    if bundle.registry is not None and bundle.report.status == "ok":
        write_artifacts(
            root,
            base,
            {"registry.json": dump(bundle.registry.model_dump(mode="json")) + "\n"},
        )
    return artifact_path(root, base, "index.html")
