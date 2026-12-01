"""Artefatti e galleria offline step 4: sorgente, crop, score e coordinate."""
# Il template include CSS/JS integrali come le gallerie precedenti.
# ruff: noqa: E501

import hashlib
import shutil

from final_workshop.ingestion.config import resolve_path
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    relative_asset_url,
    report_scope_name,
    write_artifacts,
)
from final_workshop.reporting.native import display_box


def terminal_report(bundle, *, summary=False):
    report = bundle.report
    lines = [
        f"STEP 4 — RapidOCR {report.engine_version} CPU",
        f"Stato fase: {report.status}; originali immutati: {report.originals_unchanged}",
        f"Pagine: {report.page_count}; regioni: {dump(report.region_counts)}",
        f"Elementi: {dump(report.element_counts)}; differiti: {dump(report.deferred_counts)}",
        f"Continuità tabellari tra pagine: {len(bundle.table_continuities)}",
        *report.notes,
    ]
    if not summary:
        lines.extend(["REPORT COMPLETO", dump(report.model_dump(mode="json"))])
        for region in bundle.regions:
            lines.extend(
                [
                    f"REGIONE {region.region_id}: {region.status}; cache={region.cache_hit}",
                    dump(region.model_dump(mode="json")),
                ]
            )
        for continuity in bundle.table_continuities:
            lines.extend(
                [
                    f"CONTINUITÀ {continuity.continuity_id}: {continuity.status}",
                    dump(continuity.model_dump(mode="json")),
                ]
            )
    lines.extend(dump(issue) for issue in report.issues)
    return "\n\n".join(lines) + "\n"


def gallery(bundle, root, directory, asset_urls=None):
    def asset_url(path):
        if asset_urls is not None:
            return asset_urls[path]
        return relative_asset_url(root, path, directory)

    originals = {(p.document_id, p.page_number): p for p in bundle.native.pages}
    elements = {e.element_id: e for e in bundle.records.elements}
    regions = {region.region_id: region for region in bundle.regions}
    continuity_cards, continuity_notes = [], {}
    for continuity in bundle.table_continuities:
        previous = regions[continuity.previous_region_id]
        following = regions[continuity.next_region_id]
        anchor = "continuity-" + continuity.continuity_id
        for region, label in (
            (previous, f"Riga che prosegue a pagina {following.page_number}"),
            (following, f"Riga iniziata a pagina {previous.page_number}"),
        ):
            continuity_notes.setdefault(region.region_id, []).append(
                f'<p><a href="#{anchor}">{esc(label)}: vedi la riga ricomposta</a>.</p>'
            )
        headers = "".join(
            f'<th scope="col">Colonna {index}</th>'
            for index in range(1, len(continuity.cells) + 1)
        )
        cells = []
        for cell in continuity.cells:
            links = " · ".join(
                f'<a href="#line-{line_id}">p. {ref.page_number}, frammento {index}</a>'
                for ref in cell.source_refs
                for index, line_id in enumerate(ref.line_ids, 1)
            )
            cells.append(
                f'<td><p class="transcript">{esc(cell.text)}</p><p class="meta">{links or "Nessun testo rilevato"}</p></td>'
            )
        issues = "".join(f"<li>{esc(issue)}</li>" for issue in continuity.issues)
        source_links = (
            f'<a href="#region-{previous.region_id}">pagina {previous.page_number}</a>'
            f' · <a href="#region-{following.region_id}">pagina {following.page_number}</a>'
        )
        continuity_cards.append(
            f'<section id="{anchor}" class="continuity" data-document="{esc(continuity.document_id)}" data-status="{continuity.status}"><h3>{esc(continuity.document_id)} · pagine {previous.page_number}–{following.page_number}</h3><p>Riga ricomposta · stato {continuity.status}. Ogni frammento rimanda al testo e alle coordinate della pagina originale.</p><p>Fonti: {source_links}.</p><div class="table-scroll" tabindex="0" role="region" aria-label="Riga tabellare ricomposta"><table><thead><tr>{headers}</tr></thead><tbody><tr>{"".join(cells)}</tr></tbody></table></div>{"<ul>" + issues + "</ul>" if issues else ""}<details><summary>Provenienza della continuità</summary><pre>{esc(dump(continuity.model_dump(mode="json")))}</pre></details></section>'
        )
    continuity_section = (
        '<section class="continuity-section"><h2>Continuità tra pagine</h2>'
        + "".join(continuity_cards)
        + "</section>"
        if continuity_cards
        else ""
    )
    cards = []
    for page in bundle.pages:
        observation = originals[(page.document_id, page.page_number)].inspection
        page_elements = [elements[eid] for eid in page.element_ids]
        page_elements.sort(key=lambda e: e.reading_order or 0)
        overlays, articles = [], []
        for element in page_elements:
            anchor = "element-" + element.element_id
            articles.append(
                f'<article id="{anchor}" class="element"><p class="meta">#{element.reading_order} · {esc(element.extraction_method)} · {esc(element.element_type)} · {esc(element.extraction_status)}</p><p class="transcript">{esc(element.text)}</p><details><summary>Record e provenienza</summary><pre>{esc(dump(element.model_dump(mode="json")))}</pre></details></article>'
            )
            width, height = observation.displayed_bbox[2:]
            for box in element.bbox:
                if box.page_number != page.page_number:
                    continue
                x0, y0, x1, y1 = display_box(box.coordinates, observation)
                overlays.append(
                    f'<a class="box {element.extraction_method}" href="#{anchor}" title="{esc(element.text[:100])}" style="left:{100 * x0 / width:.4f}%;top:{100 * y0 / height:.4f}%;width:{100 * (x1 - x0) / width:.4f}%;height:{100 * (y1 - y0) / height:.4f}%"><span>{element.reading_order}</span></a>'
                )
        rendered = "<p>Anteprima non salvata (--no-render); OCR eseguito sui ritagli in memoria.</p>"
        if observation.render_path:
            url = asset_url(observation.render_path)
            rendered = f'<div class="sheet"><img src="{url}" alt="{esc(page.document_id)} pagina {page.page_number}" loading="lazy"><div class="overlays">{"".join(overlays)}</div></div>'
        region_cards = []
        for region in bundle.regions:
            if (region.document_id, region.page_number) != (
                page.document_id,
                page.page_number,
            ):
                continue
            crop_cards = []
            for crop in region.crops:
                polygons = []
                crop_lines = [
                    line for line in region.lines if line.crop_id == crop.crop_id
                ]
                for line in crop_lines:
                    points = " ".join(f"{x},{y}" for x, y in line.quad_pixels)
                    polygons.append(
                        f'<a href="#line-{line.line_id}"><polygon points="{points}" class="{line.status}"><title>{esc(line.raw_text)}</title></polygon></a>'
                    )
                preview = "<p>Ritaglio generato in memoria, senza PNG salvato.</p>"
                if crop.preview_path:
                    url = asset_url(crop.preview_path)
                    preview = f'<div class="sheet"><img src="{url}" alt="{esc(crop.purpose)}" loading="lazy"><svg class="crop-overlay" viewBox="0 0 {crop.pixel_width} {crop.pixel_height}" aria-label="Coordinate delle linee OCR">{"".join(polygons)}</svg></div>'
                texts = "".join(
                    f'<li id="line-{line.line_id}" class="{line.status}"><span class="meta">score {line.score:.4f} · {line.status}{" · revisionato" if line.review else ""}</span><p class="transcript">{esc(line.text)}</p></li>'
                    for line in crop_lines
                )
                crop_cards.append(
                    f'<section class="crop"><h4>{esc(crop.purpose)}</h4><div class="comparison">{preview}<ol>{texts}</ol></div></section>'
                )
            raw_url = asset_url(region.raw_response_path)
            region_cards.append(
                f'<section id="region-{region.region_id}" class="region"><h3>{esc(region.region_id)} · {region.status}</h3><p>{"Tabella: testo e coordinate; celle pendenti per la fase 5." if region.role == "table" else "Testo informativo OCR."}</p>{"".join(continuity_notes.get(region.region_id, []))}<p>{esc(region.omitted_content_reason or "")}</p><a href="{raw_url}">Risposta originale</a>{"".join(crop_cards)}<details><summary>Geometria, configurazione e anomalie</summary><pre>{esc(dump(region.model_dump(mode="json")))}</pre></details></section>'
            )
        cards.append(
            f'<section class="page" data-document="{esc(page.document_id)}" data-status="{page.status}"><h2>{esc(page.document_id)} · pagina {page.page_number}</h2><p>Stato: {page.status} · regioni OCR {len(page.region_ids)} · esclusioni {len(page.excluded_region_ids)}</p><div class="comparison"><div>{rendered}</div><div>{"".join(articles) or "Nessun elemento informativo; consultare le esclusioni nel routing."}</div></div>{"".join(region_cards)}</section>'
        )
    options = "".join(
        f"<option>{esc(d.document_id)}</option>" for d in bundle.records.documents
    )
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Step 4 — RapidOCR</title><link rel="icon" href="data:,"><style>
body{{font:16px/1.5 system-ui;color:#172b3a;background:#f3f6f8;margin:0}}main{{max-width:1500px;padding:24px;margin:auto}}h1,h2,h3,h4{{line-height:1.3;overflow-wrap:anywhere}}a{{color:#075985}}.toolbar{{display:flex;gap:16px;flex-wrap:wrap;padding:16px;background:white;position:sticky;top:0;z-index:5}}label{{display:flex;gap:8px;align-items:center}}select,input{{font:inherit;max-width:100%}}.page,.continuity{{background:white;border:1px solid #cbd5df;border-radius:8px;padding:20px;margin:24px 0}}.comparison{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;align-items:start}}.comparison>*{{min-width:0}}.sheet{{position:relative}}img{{display:block;width:100%;height:auto}}.overlays,.crop-overlay{{position:absolute;inset:0;width:100%;height:100%}}.box{{position:absolute;border:1px solid #3670ac;box-sizing:border-box}}.box.ocr{{border-color:#b45309}}.box span{{font-size:10px;background:#fff8;color:#172b3a}}.crop-overlay polygon{{fill:#ffb00018;stroke:#b45309;stroke-width:2}}.crop-overlay .needs_review{{stroke:#b91c1c;fill:#dc262622}}.hide-boxes .overlays,.hide-boxes .crop-overlay{{display:none}}.element{{padding:10px;border-bottom:1px solid #d7e0e6}}.meta{{font-size:13px;color:#456}}.transcript{{white-space:pre-wrap;overflow-wrap:anywhere}}.region{{border-top:3px solid #b45309;margin-top:24px;padding-top:12px}}.crop{{margin:20px 0;padding:12px;background:#f8fafc}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-height:450px;overflow:auto}}li{{margin:12px 0}}.needs_review .meta{{color:#991b1b}}summary{{cursor:pointer}}.table-scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;vertical-align:top;border:1px solid #cbd5df;padding:10px;min-width:110px}}.continuity{{border-top:3px solid #075985}}[hidden]{{display:none!important}}@media(max-width:760px){{main{{padding:12px}}.page{{padding:12px}}.comparison{{grid-template-columns:1fr}}.toolbar{{position:static}}}}
</style></head><body><main><h1>Step 4 — Estrazione OCR con RapidOCR</h1><p>Stato fase: <strong>{bundle.report.status}</strong>. Testo inglese e recapiti; tabelle disponibili come testo e coordinate. Celle, pulizia e chunking appartengono alle fasi successive.</p><p><a href="records.json">Record combinati</a> · <a href="ocr_report.json">Report</a> · <a href="region_results.jsonl">Regioni JSONL</a> · <a href="page_results.jsonl">Pagine JSONL</a> · <a href="table_continuities.jsonl">Continuità JSONL</a> · <a href="ocr_bundle.json">Bundle validabile</a> · <a href="extraction.txt">Log completo</a></p><div class="toolbar"><label>Documento <select id="document"><option value="">Tutti</option>{options}</select></label><label>Stato <select id="status"><option value="">Tutti</option><option>ok</option><option>excluded</option><option>needs_review</option><option>extraction_failed</option></select></label><label>Cerca <input id="search" type="search"></label><label><input id="boxes" type="checkbox" checked>Coordinate</label><span id="count"></span></div>{continuity_section}{"".join(cards)}<details><summary>Report completo</summary><pre>{esc(dump(bundle.report.model_dump(mode="json")))}</pre></details></main><script>
const pages=[...document.querySelectorAll('.page')],continuities=[...document.querySelectorAll('.continuity')],items=[...pages,...continuities],doc=document.getElementById('document'),status=document.getElementById('status'),search=document.getElementById('search');function filter(){{let count=0;for(const page of items){{page.hidden=!!((doc.value&&page.dataset.document!==doc.value)||(status.value&&page.dataset.status!==status.value)||(search.value&&!page.textContent.toLowerCase().includes(search.value.toLowerCase())));if(!page.hidden&&page.classList.contains('page'))count++;}}document.getElementById('count').textContent=count+' / '+pages.length+' pagine';const heading=document.querySelector('.continuity-section>h2');if(heading)heading.hidden=!continuities.some(card=>!card.hidden);}}for(const input of [doc,status,search])input.addEventListener('input',filter);document.getElementById('boxes').addEventListener('change',event=>document.body.classList.toggle('hide-boxes',!event.target.checked));document.addEventListener('click',event=>{{const link=event.target.closest('a[href^="#"]');if(!link)return;const target=document.getElementById(link.getAttribute('href').slice(1)),card=target&&target.closest('.page,.continuity');if(card&&card.hidden){{doc.value='';status.value='';search.value='';filter();}}}});filter();
</script></body></html>"""


def copy_gallery_assets(root, config, bundle, base):
    """Copia solo anteprime e risposte referenziate nella galleria esportabile."""
    pages = {(p.document_id, p.page_number) for p in bundle.pages}
    paths = {
        p.inspection.render_path
        for p in bundle.native.pages
        if (p.document_id, p.page_number) in pages and p.inspection.render_path
    }
    paths.update(r.raw_response_path for r in bundle.regions)
    paths.update(
        c.preview_path for r in bundle.regions for c in r.crops if c.preview_path
    )
    allowed = [
        resolve_path(root, config.directories.renders),
        resolve_path(root, config.directories.raw_responses),
    ]
    urls = {}
    for path in sorted(paths):
        source = resolve_path(root, path)
        if not any(source.is_relative_to(directory) for directory in allowed):
            raise ValueError(
                "La sorgente della galleria esce dalle directory di lavoro"
            )
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        name = f"assets/{digest}{source.suffix}"
        target = artifact_path(root, base, name)
        shutil.copyfile(source, target)
        urls[path] = name
    return urls


def save_ocr(root, config, bundle):
    base = f"{config.directories.output}/ocr/{report_scope_name(bundle.report.scope)}"
    index = artifact_path(root, base, "index.html")
    originals = {(p.document_id, p.page_number): p for p in bundle.native.pages}
    asset_urls = copy_gallery_assets(root, config, bundle, base)
    write_artifacts(
        root,
        base,
        {
            "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
            "ocr_report.json": dump(bundle.report.model_dump(mode="json")) + "\n",
            "ocr_bundle.json": dump(bundle.model_dump(mode="json")) + "\n",
            "elements.jsonl": jsonl(
                e.model_dump(mode="json") for e in bundle.records.elements
            ),
            "region_results.jsonl": jsonl(
                r.model_dump(mode="json") for r in bundle.regions
            ),
            "table_continuities.jsonl": jsonl(
                continuity.model_dump(mode="json")
                for continuity in bundle.table_continuities
            ),
            "page_results.jsonl": jsonl(
                {
                    **p.model_dump(mode="json"),
                    "native_source": originals[
                        (p.document_id, p.page_number)
                    ].model_dump(mode="json"),
                }
                for p in bundle.pages
            ),
            "extraction.txt": terminal_report(bundle),
            "index.html": gallery(bundle, root, index.parent, asset_urls),
        },
    )
    return index
