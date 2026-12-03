"""Report, registro delle modifiche e confronto offline della fase 6."""
# Template statico coerente con le gallerie degli step precedenti.
# ruff: noqa: E501

from collections import defaultdict
from difflib import SequenceMatcher

from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    report_scope_name,
    write_artifacts,
)
from final_workshop.reporting.native import display_box
from final_workshop.reporting.ocr import copy_gallery_assets


def terminal_report(bundle, *, summary=False):
    report = bundle.report
    lines = [
        "STEP 6 — Pulizia, normalizzazione e metadati",
        f"Stato fase: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Pagine: {report.page_count}; elementi: {report.element_count} {dump(report.element_counts)}",
        f"Tabelle: {report.table_count}; righe: {report.row_count}; celle fisiche: {report.source_cell_count}",
        f"Trasformazioni: {report.transformation_count}",
        *report.notes,
    ]
    if not summary:
        originals = {e.element_id: e for e in bundle.source.records.elements}
        lines.extend(["REPORT COMPLETO", dump(report.model_dump(mode="json"))])
        for element in bundle.records.elements:
            lines.extend(
                [
                    f"ELEMENTO {element.element_id}: {element.extraction_status}",
                    "PRIMA",
                    dump(originals[element.element_id].model_dump(mode="json")),
                    "DOPO",
                    dump(element.model_dump(mode="json")),
                ]
            )
        lines.extend(
            [
                "TRASFORMAZIONI",
                dump([t.model_dump(mode="json") for t in bundle.transformations]),
            ]
        )
    lines.extend(dump(issue) for issue in report.issues)
    return "\n\n".join(lines) + "\n"


def diff_text(before, after):
    result = []
    for op, a0, a1, b0, b1 in SequenceMatcher(
        None, before, after, autojunk=False
    ).get_opcodes():
        if op == "equal":
            result.append(esc(before[a0:a1]))
        else:
            if op in {"delete", "replace"}:
                result.append("<del>" + esc(before[a0:a1]) + "</del>")
            if op in {"insert", "replace"}:
                result.append("<ins>" + esc(after[b0:b1]) + "</ins>")
    return "".join(result)


def gallery(bundle, urls):
    originals = {e.element_id: e for e in bundle.source.records.elements}
    changes = defaultdict(list)
    for change in bundle.transformations:
        changes[change.element_id].append(change)
    visible_pages = {
        (e.document_id, p) for e in bundle.records.elements for p in e.page_numbers
    }
    requested = bundle.report.scope["page_number"]
    if requested is None:
        visible_pages.update(
            (p.document_id, p.page_number) for p in bundle.source.source.native.pages
        )
    else:
        visible_pages.add((bundle.report.scope["document_id"], requested))
    cards = []
    for page in bundle.source.source.native.pages:
        if (page.document_id, page.page_number) not in visible_pages:
            continue
        observation = page.inspection
        own = [
            e
            for e in bundle.records.elements
            if e.document_id == page.document_id and page.page_number in e.page_numbers
        ]
        own.sort(key=lambda e: e.reading_order or 0)
        articles, overlays = [], []
        for element in own:
            original = originals[element.element_id]
            anchor = f"p{page.page_number}-{element.element_id}"
            journal = changes[element.element_id]
            modified = any(t.rule != "metadata" for t in journal)
            metadata = element.metadata
            articles.append(
                f'''<article class="element" id="{anchor}" data-status="{element.extraction_status}" data-changed="{str(modified).lower()}"><h3>#{element.reading_order} · {esc(element.element_type)} · {element.extraction_status}</h3><p class="meta">{esc(" / ".join(element.section_path))}</p><p class="meta">{esc(metadata.topic)} · {esc(", ".join(metadata.audience))} · {esc(metadata.geographic_scope)}</p>{f'<p class="excluded">Escluso: {esc(element.exclusion_reason)}</p>' if element.exclusion_reason else ""}<div class="texts"><section><h4>Prima</h4><pre>{esc(original.text)}</pre></section><section><h4>Normalizzato</h4><pre>{esc(element.text)}</pre></section></div><details><summary>Modifiche ({len(journal)})</summary><pre class="diff">{diff_text(original.text, element.text)}</pre><pre>{esc(dump([t.model_dump(mode="json") for t in journal]))}</pre></details><details><summary>Testo grezzo e provenienza</summary><pre>{esc(element.raw_text or "")}</pre><pre>{esc(dump(element.model_dump(mode="json")))}</pre></details></article>'''
            )
            width, height = observation.displayed_bbox[2:]
            for box in element.bbox:
                if box.page_number == page.page_number:
                    x0, y0, x1, y1 = display_box(box.coordinates, observation)
                    overlays.append(
                        f'<a class="box" data-owner="{anchor}" href="#{anchor}" title="#{element.reading_order} · {esc(element.text[:100])}" style="left:{100 * x0 / width:.4f}%;top:{100 * y0 / height:.4f}%;width:{100 * (x1 - x0) / width:.4f}%;height:{100 * (y1 - y0) / height:.4f}%"><span>{element.reading_order}</span></a>'
                    )
        preview = (
            "<p>Anteprima non salvata (--no-render). Fonti disponibili nel bundle.</p>"
        )
        if observation.render_path and observation.render_path in urls:
            preview = f'<div class="sheet"><img src="{urls[observation.render_path]}" alt="{esc(page.document_id)} pagina {page.page_number}" loading="lazy"><div class="overlays">{"".join(overlays)}</div></div>'
        crops = []
        for region in bundle.source.source.regions:
            if (region.document_id, region.page_number) == (
                page.document_id,
                page.page_number,
            ):
                for crop in region.crops:
                    if crop.preview_path and crop.preview_path in urls:
                        crops.append(
                            f'<figure><img src="{urls[crop.preview_path]}" alt="{esc(crop.purpose)}" loading="lazy"><figcaption>{esc(crop.purpose)}</figcaption></figure>'
                        )
        crop_details = (
            f"<details><summary>Ritagli OCR della fonte ({len(crops)})</summary>{''.join(crops)}</details>"
            if crops
            else ""
        )
        cards.append(
            f'<section class="page" data-document="{esc(page.document_id)}"><h2>{esc(page.document_id)} · pagina {page.page_number}</h2><div class="comparison"><div>{preview}{crop_details}</div><div>{"".join(articles) or "<p>Pagina senza elementi; esclusioni e routing nel bundle sorgente.</p>"}</div></div></section>'
        )
    options = "".join(
        f"<option>{esc(d.document_id)}</option>" for d in bundle.records.documents
    )
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Step 6 — Normalizzazione</title><link rel="icon" href="data:,"><style>
body{{font:16px/1.5 system-ui;color:#172b3a;background:#f3f6f8;margin:0}}main{{max-width:1700px;padding:24px;margin:auto}}h1,h2,h3,h4{{line-height:1.3;overflow-wrap:anywhere}}a{{color:#075985}}.toolbar{{display:flex;gap:16px;flex-wrap:wrap;padding:16px;background:white;position:sticky;top:0;z-index:5}}label{{display:flex;gap:8px;align-items:center}}select,input{{font:inherit;max-width:100%}}.page{{background:white;border:1px solid #cbd5df;border-radius:8px;padding:20px;margin:24px 0}}.comparison{{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,3fr);gap:24px;align-items:start}}.comparison>*,.texts>*{{min-width:0}}.texts{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.texts section{{background:#f8fafc;padding:8px}}.sheet{{position:relative}}img{{display:block;width:100%;height:auto}}.overlays{{position:absolute;inset:0;width:100%;height:100%}}.box{{position:absolute;border:1px solid #3670ac;box-sizing:border-box}}.box span{{font-size:10px;background:#fff8;color:#172b3a}}.hide-boxes .overlays{{display:none}}.element{{padding:12px;border-bottom:1px solid #d7e0e6;scroll-margin-top:100px}}.meta{{font-size:13px;color:#456}}.excluded{{color:#854d0e;background:#fef9c3;padding:8px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px;max-height:450px;overflow:auto}}del{{background:#fee2e2}}ins{{background:#dcfce7;text-decoration:none}}summary{{cursor:pointer}}[hidden]{{display:none!important}}figure{{margin:12px 0}}@media(max-width:850px){{main{{padding:12px}}.page{{padding:12px}}.comparison,.texts{{grid-template-columns:1fr}}.toolbar{{position:static}}.element{{scroll-margin-top:12px}}}}
</style></head><body><main><h1>Step 6 — Pulizia, normalizzazione e metadati</h1><p>Stato: <strong>{bundle.report.status}</strong> · {bundle.report.element_count} elementi · {bundle.report.table_count} tabelle · {bundle.report.row_count} righe. Le esclusioni conservano il testo e la provenienza. I chunk saranno costruiti nella fase successiva.</p><p><a href="records.json">Record</a> · <a href="documents.jsonl">Documenti</a> · <a href="elements.jsonl">Elementi</a> · <a href="tables.jsonl">Tabelle</a> · <a href="transformations.jsonl">Trasformazioni</a> · <a href="normalization_report.json">Report</a> · <a href="normalization_bundle.json">Bundle validabile</a> · <a href="normalization.txt">Log completo</a></p><div class="toolbar"><label>Documento <select id="document"><option value="">Tutti</option>{options}</select></label><label>Stato <select id="status"><option value="">Tutti</option><option>ok</option><option>excluded</option><option>needs_review</option><option>extraction_failed</option></select></label><label>Cerca <input id="search" type="search"></label><label><input id="changed" type="checkbox">Solo modifiche al contenuto</label><label><input id="boxes" type="checkbox" checked>Coordinate</label><span id="count" role="status"></span></div>{"".join(cards)}<details><summary>Report completo</summary><pre>{esc(dump(bundle.report.model_dump(mode="json")))}</pre></details></main><script>
const pages=[...document.querySelectorAll('.page')],doc=document.getElementById('document'),status=document.getElementById('status'),search=document.getElementById('search'),changed=document.getElementById('changed');function filter(){{let count=0;for(const page of pages){{let visible=0;for(const article of page.querySelectorAll('.element')){{article.hidden=!!((status.value&&article.dataset.status!==status.value)||(changed.checked&&article.dataset.changed!=='true')||(search.value&&!article.textContent.toLowerCase().includes(search.value.toLowerCase())));if(!article.hidden)visible++;}}for(const box of page.querySelectorAll('.box'))box.hidden=document.getElementById(box.dataset.owner).hidden;page.hidden=!!((doc.value&&page.dataset.document!==doc.value)||((status.value||search.value||changed.checked)&&visible===0));if(!page.hidden)count++;}}document.getElementById('count').textContent=count+' / '+pages.length+' pagine';}}for(const input of [doc,status,search,changed])input.addEventListener('input',filter);document.getElementById('boxes').addEventListener('change',event=>document.body.classList.toggle('hide-boxes',!event.target.checked));filter();
</script></body></html>"""


def save_normalized(root, config, bundle):
    base = f"{config.directories.output}/normalized/{report_scope_name(bundle.report.scope)}"
    urls = copy_gallery_assets(root, config, bundle.source.source, base)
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
            "tables.jsonl": jsonl(t.model_dump(mode="json") for t in bundle.tables),
            "transformations.jsonl": jsonl(
                t.model_dump(mode="json") for t in bundle.transformations
            ),
            "normalization_report.json": dump(bundle.report.model_dump(mode="json"))
            + "\n",
            "normalization_bundle.json": dump(bundle.model_dump(mode="json")) + "\n",
            "normalization.txt": terminal_report(bundle),
            "index.html": gallery(bundle, urls),
        },
    )
    return artifact_path(root, base, "index.html")
