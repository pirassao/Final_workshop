"""Artefatti fase 5: celle, fonti e Markdown, con galleria autosufficiente."""
# ruff: noqa: E501

import hashlib
import shutil

import pymupdf

from final_workshop.ingestion.config import resolve_path
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    report_scope_name,
    write_artifacts,
)
from final_workshop.reporting.native import display_box


def terminal_report(bundle, *, summary=False):
    r = bundle.report
    lines = [
        "FASE 5 — Ricostruzione e serializzazione delle tabelle",
        f"Stato: {r.status}; originali immutati: {r.originals_unchanged}",
        f"Frammenti: {r.fragment_count}; tabelle: {dump(r.table_counts)}; righe: {r.row_count}; celle fisiche: {r.cell_count}",
        f"Righe ricomposte: {r.joined_rows}; note incorporate: {r.attached_notes}; elementi non tabellari preservati: {r.non_table_preserved}",
        *r.notes,
    ]
    if not summary:
        lines.extend(["REPORT COMPLETO", dump(r.model_dump(mode="json"))])
        for t in bundle.tables:
            lines.extend([t.markdown, dump(t.model_dump(mode="json"))])
    lines.extend(dump(i) for i in r.issues)
    return "\n\n".join(lines) + "\n"


def gallery_assets(root, config, bundle, base):
    paths = set()
    observations = {
        (p.document_id, p.page_number): p.inspection for p in bundle.source.native.pages
    }
    for table in bundle.tables:
        for fragment in table.fragments:
            preview = (
                fragment.preview_path
                or observations[table.document_id, fragment.page_number].render_path
            )
            if preview:
                paths.add(preview)
            if fragment.geometry_method == "raster_lines":
                region = next(
                    r
                    for r in bundle.source.regions
                    if r.region_id == fragment.source_key
                )
                paths.add(region.raw_response_path)
    allowed = [
        resolve_path(root, config.directories.renders),
        resolve_path(root, config.directories.raw_responses),
    ]
    urls = {}
    for path in sorted(paths):
        source = resolve_path(root, path)
        if not any(source.is_relative_to(directory) for directory in allowed):
            raise ValueError("Asset tabellare fuori dalle directory di lavoro")
        name = (
            "assets/" + hashlib.sha256(source.read_bytes()).hexdigest() + source.suffix
        )
        shutil.copyfile(source, artifact_path(root, base, name))
        urls[path] = name
    return urls


def cell_content(value):
    if value is None:
        return '<span class="illegible">Illeggibile — revisione</span>'
    if value == "":
        return '<span class="empty" aria-label="Cella vuota">∅</span>'
    return esc(value).replace("\n", "<br>")


def table_html(table):
    header = "".join(
        '<th scope="col">'
        + "".join(f'<span id="cell-{cid}"></span>' for cid in ids)
        + cell_content(h)
        + "</th>"
        for h, ids in zip(table.headers, table.header_cell_ids)
    )
    rows = []
    for index, row in enumerate(table.rows, 1):
        cells = "".join(
            "<td>"
            + "".join(f'<span id="cell-{cid}"></span>' for cid in cell.source_cell_ids)
            + cell_content(cell.value)
            + "</td>"
            for cell in row.cells
        )
        rows.append(f'<tr><th scope="row">{index}</th>{cells}</tr>')
    notes = "".join(f'<p class="note">Nota: {esc(n.text)}</p>' for n in table.notes)
    return f'<div class="table-scroll" tabindex="0" role="region" aria-label="Tabella {esc(table.title)}"><table><caption>{esc(table.title)}</caption><thead><tr><th scope="col">Riga</th>{header}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>{notes}'


def gallery(bundle, urls):
    observations = {
        (p.document_id, p.page_number): p.inspection for p in bundle.source.native.pages
    }
    cards = []
    for table in bundle.tables:
        sources = []
        for fragment in table.fragments:
            observation = observations[table.document_id, fragment.page_number]
            preview = fragment.preview_path or observation.render_path
            boxes = []
            if fragment.preview_path:
                params = fragment.grid_parameters
                width, height = params["pixel_width"], params["pixel_height"]
                inverse = ~pymupdf.Matrix(params["pixel_to_pdf"])

                def position(box):
                    return list(pymupdf.Rect(box.coordinates) * inverse)
            else:
                width, height = observation.displayed_bbox[2:]

                def position(box):
                    return display_box(box.coordinates, observation)

            for cell in fragment.cells:
                x0, y0, x1, y1 = position(cell.bbox)
                boxes.append(
                    f'<a class="box {cell.role} {cell.status}" href="#cell-{cell.cell_id}" title="{esc(cell.value)}" style="left:{100 * x0 / width:.4f}%;top:{100 * y0 / height:.4f}%;width:{100 * (x1 - x0) / width:.4f}%;height:{100 * (y1 - y0) / height:.4f}%"><span>{cell.row},{cell.column}</span></a>'
                )
            image = (
                f'<div class="sheet"><img src="{urls[preview]}" alt="{esc(table.document_id)} pagina {fragment.page_number}" loading="lazy"><div class="overlays">{"".join(boxes)}</div></div>'
                if preview
                else "<p>Anteprima non salvata; geometria disponibile nei record.</p>"
            )
            raw = ""
            if fragment.geometry_method == "raster_lines":
                region = next(
                    r
                    for r in bundle.source.regions
                    if r.region_id == fragment.source_key
                )
                raw = f'<a href="{urls[region.raw_response_path]}">Risposta OCR originale</a>'
            sources.append(
                f'<section class="fragment"><h3>Pagina {fragment.page_number} · {fragment.geometry_method}</h3><p>{esc(fragment.source_key)} · {fragment.status}</p>{image}{raw}<details><summary>Celle, fonti e annotazione</summary><pre>{esc(dump(fragment.model_dump(mode="json")))}</pre></details></section>'
            )
        labels = []
        if table.header_origin == "generated":
            labels.append(
                "Intestazioni tecniche: la fonte non ha intestazioni stampate."
            )
        if table.title_origin == "technical":
            labels.append("Titolo tecnico per identificare la rappresentazione.")
        diagnostics = "".join(
            f'<p class="illegible">{esc(i["message"])}</p>' for i in table.issues
        )
        cards.append(
            f'<section class="table-card" data-document="{esc(table.document_id)}" data-status="{table.status}"><h2>{esc(table.title)}</h2><p>{esc(table.document_id)} · {table.status} · {len(table.fragments)} frammenti · {len(table.rows)} righe</p><p>{esc(" ".join(labels))}</p>{diagnostics}<div class="comparison"><div>{"".join(sources)}</div><div>{table_html(table)}<details><summary>Serializzazione Markdown</summary><pre>{esc(table.markdown)}</pre></details><details><summary>Record completo</summary><pre>{esc(dump(table.model_dump(mode="json")))}</pre></details></div></div></section>'
        )
    options = "".join(
        f"<option>{esc(d.document_id)}</option>" for d in bundle.records.documents
    )
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Fase 5 — Tabelle</title><link rel="icon" href="data:,"><style>
body{{margin:0;background:#f3f6f8;color:#172b3a;font:16px/1.5 system-ui}}main{{max-width:1500px;margin:auto;padding:24px}}h1,h2,h3{{line-height:1.3;overflow-wrap:anywhere}}a{{color:#075985}}.toolbar{{display:flex;flex-wrap:wrap;gap:16px;background:white;padding:16px;position:sticky;top:0;z-index:5}}label{{display:flex;align-items:center;gap:8px}}input,select{{font:inherit;max-width:100%}}.table-card{{background:white;border:1px solid #cbd5df;padding:20px;border-radius:8px;margin:24px 0}}.comparison{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;align-items:start}}.comparison>*{{min-width:0}}.sheet{{position:relative}}img{{display:block;width:100%;height:auto}}.overlays{{position:absolute;inset:0}}.box{{position:absolute;border:1px solid #3670ac;box-sizing:border-box}}.box.header{{border-color:#b45309}}.box.needs_review{{border-color:#b91c1c}}.box span{{font-size:10px;background:#fff9}}.hide-boxes .overlays{{display:none}}.fragment{{margin-bottom:20px}}.table-scroll{{overflow:auto;max-width:100%}}table{{border-collapse:collapse;width:100%;min-width:500px;font-size:14px}}caption{{text-align:left;font-weight:700;padding:8px}}th,td{{border:1px solid #bccbd5;padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}}thead{{background:#e8eef2}}tbody th{{font-weight:400;color:#456}}td:target,td:has(span:target),th:has(span:target){{background:#fff2b9}}.empty{{color:#718096}}.illegible{{color:#991b1b}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-height:500px;overflow:auto}}summary{{cursor:pointer}}[hidden]{{display:none!important}}@media(max-width:760px){{main{{padding:12px}}.table-card{{padding:12px}}.comparison{{grid-template-columns:1fr}}.toolbar{{position:static}}}}
</style></head><body><main><h1>Fase 5 — Tabelle ricostruite</h1><p>Stato: <strong>{bundle.report.status}</strong> · {len(bundle.tables)} tabelle logiche · {bundle.report.fragment_count} frammenti · {bundle.report.row_count} righe. ∅ indica una cella vuota; illeggibile richiede revisione. Numeri e valori rimangono stringhe.</p><p><a href="records.json">Record combinati</a> · <a href="table_report.json">Report</a> · <a href="tables.jsonl">Tabelle JSONL</a> · <a href="cells.jsonl">Celle JSONL</a> · <a href="tables.md">Markdown</a> · <a href="table_bundle.json">Bundle validabile</a> · <a href="extraction.txt">Log completo</a></p><div class="toolbar"><label>Documento <select id="document"><option value="">Tutti</option>{options}</select></label><label>Stato <select id="status"><option value="">Tutti</option><option>ok</option><option>needs_review</option><option>extraction_failed</option></select></label><label>Cerca <input id="search" type="search"></label><label><input id="boxes" type="checkbox" checked>Coordinate</label><span id="count"></span></div>{"".join(cards) or "Nessuna tabella nel perimetro selezionato."}<details><summary>Report completo</summary><pre>{esc(dump(bundle.report.model_dump(mode="json")))}</pre></details></main><script>
const cards=[...document.querySelectorAll('.table-card')],doc=document.getElementById('document'),status=document.getElementById('status'),search=document.getElementById('search');function filter(){{let count=0;for(const card of cards){{card.hidden=!!((doc.value&&card.dataset.document!==doc.value)||(status.value&&card.dataset.status!==status.value)||(search.value&&!card.textContent.toLowerCase().includes(search.value.toLowerCase())));if(!card.hidden)count++;}}document.getElementById('count').textContent=count+' / '+cards.length+' tabelle';}}for(const input of [doc,status,search])input.addEventListener('input',filter);document.getElementById('boxes').addEventListener('change',event=>document.body.classList.toggle('hide-boxes',!event.target.checked));filter();
</script></body></html>"""


def save_tables(root, config, bundle):
    base = (
        f"{config.directories.output}/tables/{report_scope_name(bundle.report.scope)}"
    )
    urls = gallery_assets(root, config, bundle, base)
    write_artifacts(
        root,
        base,
        {
            "records.json": dump(bundle.records.model_dump(mode="json")) + "\n",
            "table_report.json": dump(bundle.report.model_dump(mode="json")) + "\n",
            "table_bundle.json": dump(bundle.model_dump(mode="json")) + "\n",
            "elements.jsonl": jsonl(
                e.model_dump(mode="json") for e in bundle.records.elements
            ),
            "tables.jsonl": jsonl(t.model_dump(mode="json") for t in bundle.tables),
            "fragments.jsonl": jsonl(
                {"table_id": t.table_id, **f.model_dump(mode="json")}
                for t in bundle.tables
                for f in t.fragments
            ),
            "cells.jsonl": jsonl(
                {
                    "table_id": t.table_id,
                    "fragment_id": f.fragment_id,
                    **c.model_dump(mode="json"),
                }
                for t in bundle.tables
                for f in t.fragments
                for c in f.cells
            ),
            "page_results.jsonl": jsonl(
                p.model_dump(mode="json") for p in bundle.pages
            ),
            "tables.md": "\n\n".join(t.markdown for t in bundle.tables) + "\n",
            "extraction.txt": terminal_report(bundle),
            "index.html": gallery(bundle, urls),
        },
    )
    return artifact_path(root, base, "index.html")
