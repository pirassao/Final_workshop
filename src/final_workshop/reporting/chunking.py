# ruff: noqa: E501
"""Report, JSONL e galleria locale dei chunk."""

import html
import json
from pathlib import Path

from final_workshop.ingestion.chunking.schemas import ChunkingBundle
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    jsonl,
    report_scope_name,
    write_artifacts,
)


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def terminal_report(bundle: ChunkingBundle, *, summary: bool = False) -> str:
    report = bundle.report
    lines = [
        "STEP 7 — Chunking coerente e misurato",
        "",
        f"Stato: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Elementi input/idonei/chunked: {report.input_element_count} / "
        f"{report.eligible_element_count} / {report.chunked_element_count}",
        f"Chunk: {report.chunk_count}; tabelle: {report.table_count}, "
        f"chunk tabellari: {report.table_chunk_count}",
        f"Righe tabellari con fonte: {report.chunked_row_count}/{report.source_row_count}",
        f"Token min/max/media: {report.token_min}/{report.token_max}/{report.token_mean}; "
        f"oltre target: {report.target_exceeded_count}",
        f"Tokenizer: {report.tokenizer} (tiktoken {report.tokenizer_version}); "
        f"budget {report.target_tokens}/{report.max_tokens}, overlap {report.overlap_tokens}",
        f"Distribuzione: {json.dumps(report.token_distribution, ensure_ascii=False, sort_keys=True)}",
        f"Documenti: {json.dumps(report.document_statuses, ensure_ascii=False, sort_keys=True)}",
        f"Problemi: {len(report.issues)}",
    ]
    if not summary:
        lines.extend(
            f"[{issue.code}] {issue.document_id}"
            f"{'/' + issue.element_id if issue.element_id else ''}"
            f"{'/' + issue.row_id if issue.row_id else ''}: {issue.message}"
            for issue in report.issues
        )
        lines.extend(f"- {note}" for note in report.notes)
    return "\n".join(lines) + "\n"


def gallery(bundle: ChunkingBundle) -> str:
    source_scope = report_scope_name(bundle.source.report.scope)
    cards = []
    elements = {
        element.element_id: element for element in bundle.source.records.elements
    }
    for chunk in bundle.records.chunks:
        metadata = chunk.metadata
        labels = (
            f"{metadata.document_id} · {metadata.section_id} · "
            f"pagine {', '.join(map(str, metadata.page_numbers))}"
        )
        sources = []
        for element_id in chunk.element_ids:
            element = elements[element_id]
            page = element.page_numbers[0]
            target = f"../../normalized/{source_scope}/index.html#p{page}-{element_id}"
            sources.append(f'<a href="{esc(target)}">{esc(element_id)}</a>')
        rows = (
            f"<p class=meta>Righe: {esc(', '.join(chunk.source_row_ids))}</p>"
            if chunk.source_row_ids
            else ""
        )
        cards.append(
            f'<article id="{esc(chunk.chunk_id)}" class=chunk data-doc="{esc(metadata.document_id)}" '
            f'data-type="{esc(metadata.element_type)}" data-tokens="{chunk.token_count}">'
            f"<h2>{esc(metadata.document_id)} · {chunk.token_count} token</h2>"
            f"<p class=meta>{esc(labels)}</p>"
            f"<p class=meta>Argomento: {esc(metadata.topic)} · "
            f"Destinatari: {esc(', '.join(metadata.audience))} · "
            f"Ambito: {esc(metadata.geographic_scope)} · "
            f"Tipo: {esc(metadata.element_type)}</p>"
            f"{rows}<p class=meta>Sorgenti: {' · '.join(sources)}</p>"
            f"<details><summary>Dettagli e ID</summary>"
            f"<p class=meta>{esc(chunk.chunk_id)}</p>"
            f"<pre>{esc(json.dumps(metadata.model_dump(mode='json'), ensure_ascii=False, indent=2))}</pre>"
            f"</details><pre class=content>{esc(chunk.text)}</pre></article>"
        )
    documents = "".join(
        f'<option value="{esc(doc.document_id)}">{esc(doc.document_id)}</option>'
        for doc in bundle.records.documents
    )
    report = bundle.report
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Step 7 — Chunk</title><style>
*{{box-sizing:border-box}}body{{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f3f6f8;color:#172b3a}}
main{{max-width:1120px;margin:auto;padding:24px}}.toolbar,.chunk{{background:white;border:1px solid #cad5df;border-radius:10px;padding:16px;margin:14px 0}}
.toolbar{{display:flex;gap:14px;flex-wrap:wrap;align-items:center;position:sticky;top:0}}.toolbar label{{min-width:0}}
select,input{{font:inherit;max-width:100%}}.meta{{color:#456;font-size:14px;overflow-wrap:anywhere}}
a{{color:#075985}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;max-height:460px;overflow:auto}}
.content{{background:#f8fafc;padding:14px;border-radius:6px}}[hidden]{{display:none!important}}
@media(max-width:600px){{main{{width:100%;padding:10px}}.toolbar{{position:static;display:grid;grid-template-columns:minmax(0,1fr);gap:10px}}.toolbar label{{display:grid;grid-template-columns:1fr;min-width:0}}.toolbar select,.toolbar input{{width:100%;min-width:0}}.chunk{{min-width:0}}}}
</style></head><body><main>
<h1>Step 7 — Chunking</h1>
<p>Stato: <strong>{esc(report.status)}</strong> · {report.chunk_count} chunk ·
{esc(report.tokenizer)} · budget {report.target_tokens}/{report.max_tokens} token.
Gli elementi di fonte e le righe tabellari sono linkati alla galleria della fase 6.</p>
<p><a href="../../normalized/{esc(source_scope)}/index.html">Galleria normalizzata</a> ·
<a href="chunks.jsonl">JSONL chunk</a> · <a href="chunking_report.json">Report</a> ·
<a href="chunking_bundle.json">Bundle validabile</a> · <a href="chunking.txt">Log</a></p>
<div class=toolbar><label>Documento <select id=doc><option value="">Tutti</option>{documents}</select></label>
<label>Tipo <select id=type><option value="">Tutti</option>
<option>text</option><option>list</option><option>table</option><option>mixed</option></select></label>
<label>Cerca <input id=search type=search></label><output id=count></output></div>
{"".join(cards)}
<h2>Distribuzione token</h2><pre>{esc(json.dumps(report.token_distribution, ensure_ascii=False, indent=2))}</pre>
</main><script>
const cards=[...document.querySelectorAll('.chunk')],doc=document.getElementById('doc'),
type=document.getElementById('type'),search=document.getElementById('search');
function filter(){{let n=0;for(const c of cards){{c.hidden=!!((doc.value&&c.dataset.doc!==doc.value)||
(type.value&&c.dataset.type!==type.value)||(search.value&&
!c.textContent.toLowerCase().includes(search.value.toLowerCase())));if(!c.hidden)n++;}}
document.getElementById('count').textContent=n+' / '+cards.length+' chunk';}}
for(const el of [doc,type,search])el.addEventListener('input',filter);filter();
</script></body></html>"""


def save_chunks(root: Path, config, bundle: ChunkingBundle) -> Path:
    base = (
        f"{config.directories.output}/chunks/{report_scope_name(bundle.report.scope)}"
    )
    write_artifacts(
        root,
        base,
        {
            "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
            "documents.jsonl": jsonl(
                d.model_dump(mode="json") for d in bundle.records.documents
            ),
            "elements.jsonl": jsonl(
                e.model_dump(mode="json") for e in bundle.records.elements
            ),
            "chunks.jsonl": jsonl(
                c.model_dump(mode="json") for c in bundle.records.chunks
            ),
            "chunking_report.json": dump(bundle.report.model_dump(mode="json")) + "\n",
            "chunking_bundle.json": dump(bundle.model_dump(mode="json")) + "\n",
            "chunking.txt": terminal_report(bundle),
            "index.html": gallery(bundle),
        },
    )
    return artifact_path(root, base, "index.html")
