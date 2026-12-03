"""Report step 3: record, JSONL, log UTF-8 e confronto visivo offline."""

# Il template HTML/CSS/JS e le stringhe di markup sono intenzionalmente integrali.
# ruff: noqa: E501

from pathlib import Path
from urllib.parse import urlsplit

from final_workshop.ingestion.config import PipelineConfig
from final_workshop.ingestion.extraction.native_schemas import NativeBundle
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    relative_asset_url,
    report_scope_name,
    write_artifacts,
)


def display_box(box, page):
    x0, y0, x1, y1 = box
    width, height = page.unrotated_bbox[2:]
    if page.rotation == 90:
        return [height - y1, x0, height - y0, x1]
    if page.rotation == 180:
        return [width - x1, height - y1, width - x0, height - y0]
    if page.rotation == 270:
        return [y0, width - x1, y1, width - x0]
    return [x0, y0, x1, y1]


def terminal_report(bundle, *, summary=False):
    report = bundle.report
    lines = [
        f"STEP 3 — {len(bundle.records.documents)} documenti, {report.page_count} pagine",
        f"Stato fase: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Elementi: {dump(report.element_counts)}",
        f"Differiti: {dump(report.deferred_counts)}",
        *report.notes,
    ]
    if not summary:
        lines.extend(["REPORT COMPLETO", dump(report.model_dump(mode="json"))])
    index = {e.element_id: e for e in bundle.records.elements}
    for page in bundle.pages:
        lines.append(
            f"PAGINA {page.document_id}/{page.page_number}: {page.native_status}; copertura {dump(page.coverage)}"
        )
        if not summary:
            for eid in page.element_ids:
                e = index[eid]
                lines.extend(
                    [
                        f"#{e.reading_order} {e.element_type} | {' > '.join(e.section_path)} | {e.extraction_status}",
                        e.text,
                        dump(e.model_dump(mode="json")),
                    ]
                )
            lines.append(dump(page.model_dump(mode="json")))
    lines.extend(dump(i) for i in report.issues)
    return "\n\n".join(lines) + "\n"


def gallery(bundle: NativeBundle, root: Path, directory: Path):
    cards = []
    elements = {e.element_id: e for e in bundle.records.elements}
    for page in bundle.pages:
        observation = page.inspection
        rendered = "<p class='missing'>Rendering non generato (--no-render).</p>"
        overlays, texts = [], []
        for eid in page.element_ids:
            e = elements[eid]
            links = []
            for link in e.links:
                target = link.target
                if target and urlsplit(target).scheme.lower() in {
                    "http",
                    "https",
                    "mailto",
                    "tel",
                }:
                    links.append(
                        f'<li><a href="{esc(target)}" target="_blank" rel="noopener noreferrer">{esc(link.label)}</a> — {esc(target)}</li>'
                    )
                else:
                    links.append(
                        f"<li>{esc(link.label)} — {esc(target or link.reason or 'destinazione interna')}</li>"
                    )
            item_marker = (
                f"{esc(e.list_marker or '')} " if e.element_type == "list" else ""
            )
            anchor = f"element-{e.element_id}"
            texts.append(
                f'<article id="{anchor}" class="element {e.element_type}"><div class="meta">#{e.reading_order} · {esc(e.element_type)} · {esc(e.extraction_status)}</div><div class="section">{esc(" > ".join(e.section_path))}</div><p>{item_marker}{esc(e.text)}</p><ul>{"".join(links)}</ul><details><summary>Provenienza e record</summary><pre>{esc(dump(e.model_dump(mode="json")))}</pre></details></article>'
            )
            for box in e.bbox:
                if box.page_number != page.page_number:
                    continue
                x0, y0, x1, y1 = display_box(box.coordinates, observation)
                width, height = observation.displayed_bbox[2:]
                style = f"left:{x0 / width * 100:.4f}%;top:{y0 / height * 100:.4f}%;width:{(x1 - x0) / width * 100:.4f}%;height:{(y1 - y0) / height * 100:.4f}%"
                overlays.append(
                    f'<a class="box {e.element_type}" href="#{anchor}" style="{style}" title="{esc(e.text[:120])}"><span>{e.reading_order}</span></a>'
                )
        if observation.render_path:
            source = relative_asset_url(root, observation.render_path, directory)
            rendered = f'<div class="sheet"><a href="{source}" target="_blank"><img src="{source}" alt="{esc(page.document_id)} pagina {page.page_number}" loading="lazy"></a><div class="overlays">{"".join(overlays)}</div></div>'
        cards.append(
            f'<section class="page" data-document="{esc(page.document_id)}" data-status="{page.native_status}"><h2>{esc(page.document_id)} · pagina {page.page_number}</h2><p class="meta">{page.native_status} · linee {page.coverage["assigned_lines"]}/{page.coverage["informative_lines"]} · regioni OCR pendenti {len(page.deferred_regions)}</p><div class="comparison"><div>{rendered}</div><div class="contents">{"".join(texts) or "<p>Nessun testo nativo. Consultare routing e regioni differite.</p>"}</div></div><details><summary>Pagina, link grezzi, revisioni e diagnostica</summary><pre>{esc(dump(page.model_dump(mode="json")))}</pre></details></section>'
        )
    options = "".join(
        f'<option value="{esc(d.document_id)}">{esc(d.title)}</option>'
        for d in bundle.records.documents
    )
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Step 3 — Struttura nativa</title><style>
body{{margin:0;background:#f3f5f7;color:#172331;font:16px/1.5 system-ui,sans-serif}}main{{max-width:1500px;margin:auto;padding:24px}}h1,h2{{line-height:1.2}}.toolbar{{display:flex;gap:12px;flex-wrap:wrap;padding:16px;background:#fff;border:1px solid #c5cdd6;border-radius:8px;position:sticky;top:0;z-index:4}}input,select{{font:inherit;padding:8px;max-width:100%;box-sizing:border-box}}.page{{background:#fff;padding:20px;margin:24px 0;border:1px solid #c5cdd6;border-radius:8px}}.comparison{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px}}.sheet{{position:relative}}.sheet img{{width:100%;display:block}}.overlays{{position:absolute;inset:0;pointer-events:none}}.box{{position:absolute;border:1px solid #276b99;box-sizing:border-box;pointer-events:auto;text-decoration:none}}.box span{{position:absolute;left:-20px;top:0;background:#276b99;color:white;font-size:10px;padding:0 3px}}.box.table{{border-color:#a96a11}}.box.heading{{border-color:#008274}}.element{{padding:12px 0;border-bottom:1px solid #d7dfe6;scroll-margin-top:100px}}.element.heading>p{{font-weight:700}}.element.list>p{{padding-left:12px}}.element.table{{background:#fff5dc}}.meta,.section{{font-size:13px;color:#4a5b6c}}.section{{font-weight:600}}p{{white-space:pre-wrap;overflow-wrap:anywhere}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}}a{{color:#155c9c;overflow-wrap:anywhere}}details{{margin:10px 0}}[hidden]{{display:none!important}}body.hide-boxes .overlays{{display:none}}@media(max-width:800px){{main{{padding:12px}}.comparison{{grid-template-columns:1fr}}.toolbar{{position:static}}.page{{padding:12px}}}}
.toolbar label{{min-width:0;max-width:100%}}.contents{{min-width:0}}h2,li,.section,.meta{{overflow-wrap:anywhere}}
</style><link rel="icon" href="data:,"></head><body><main><h1>Step 3 — Struttura del testo nativo</h1><p>Stato della fase: <strong>{bundle.report.status}</strong>. OCR, tabelle finali, pulizia e chunking sono differiti. I documenti parziali restano indicati nel report.</p><p><a href="records.json">Record validabili</a> · <a href="native_report.json">Report</a> · <a href="page_results.jsonl">Pagine JSONL</a> · <a href="extraction.txt">Log integrale</a></p><div class="toolbar"><label>Documento <select id="document"><option value="">Tutti</option>{options}</select></label><label>Stato <select id="status"><option value="">Tutti</option><option>ok</option><option>deferred</option><option>excluded</option><option>needs_review</option><option>extraction_failed</option></select></label><label>Cerca <input id="search" type="search"></label><label><input id="boxes" type="checkbox" checked> Ordine sulla pagina</label><span id="count"></span></div>{"".join(cards)}<details><summary>Report completo della fase</summary><pre>{esc(dump(bundle.report.model_dump(mode="json")))}</pre></details></main><script>
const pages=[...document.querySelectorAll('.page')];const doc=document.getElementById('document'),status=document.getElementById('status'),search=document.getElementById('search');function filter(){{let count=0;for(const page of pages){{page.hidden=(doc.value&&page.dataset.document!==doc.value)||(status.value&&page.dataset.status!==status.value)||(search.value&&!page.textContent.toLowerCase().includes(search.value.toLowerCase()));if(!page.hidden)count++;}}document.getElementById('count').textContent=count+' / '+pages.length+' pagine';}}for(const input of [doc,status,search])input.addEventListener('input',filter);document.getElementById('boxes').addEventListener('change',event=>document.body.classList.toggle('hide-boxes',!event.target.checked));filter();
</script></body></html>"""


def save_native(root: Path, config: PipelineConfig, bundle: NativeBundle) -> Path:
    name = report_scope_name(bundle.report.scope)
    base = f"{config.directories.output}/native/{name}"
    # Tutti i percorsi dei singoli artefatti passano per il resolver anti-symlink.
    files = {
        "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
        "native_report.json": dump(bundle.report.model_dump(mode="json")) + "\n",
        "page_results.jsonl": jsonl(p.model_dump(mode="json") for p in bundle.pages),
        "elements.jsonl": jsonl(
            e.model_dump(mode="json") for e in bundle.records.elements
        ),
        "extraction.txt": terminal_report(bundle),
    }
    index = artifact_path(root, base, "index.html")
    files["index.html"] = gallery(bundle, root, index.parent)
    write_artifacts(root, base, files)
    return index
