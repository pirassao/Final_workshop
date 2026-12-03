"""Artefatti verificabili: JSON completi, log terminale e galleria HTML offline."""

from pathlib import Path

from final_workshop.ingestion.config import PipelineConfig
from final_workshop.ingestion.extraction.inspection_schemas import (
    InspectionReport,
    PageInspection,
)
from final_workshop.reporting.artifacts import (
    artifact_path,
    dump,
    esc,
    jsonl,
    relative_asset_url,
    report_scope_name,
    write_artifacts,
)


def terminal_report(
    report: InspectionReport,
    pages: list[PageInspection],
    *,
    summary: bool = False,
) -> str:
    parts = [
        f"STEP 2 — {len(report.documents)} documenti, {report.page_count} pagine",
        f"Tipi fisici: {dump(report.physical_counts)}",
        f"Routing: {dump(report.route_counts)}",
        f"Stato: {report.status}; originali immutati: {report.originals_unchanged}",
        "OCR NON ESEGUITO: le immagini leggibili e i ritagli sono nella galleria.",
    ]
    if not summary:
        parts.extend(
            [
                "INFORMAZIONI DOCUMENTI / CONFIGURAZIONE / INVENTARIO",
                dump(report.model_dump(mode="json")),
            ]
        )
    for page in pages:
        parts.append(
            f"PAGINA {page.document_id} / {page.page_number} — "
            f"fisico={page.physical_type}; routing={page.decision.route}; "
            f"caratteri nativi={page.native_character_count}; "
            f"immagini={len(page.images)}; "
            f"tabelle candidate={len(page.table_candidates)}"
        )
        parts.extend(page.decision.reasons)
        if not summary:
            parts.extend(
                [
                    "TESTO NATIVO INTEGRALE (ordine grezzo del PDF)",
                    page.native_text
                    or "[Nessun testo nativo: consultare il rendering]",
                    "DETTAGLIO: blocchi, font, bbox, immagini, vettori, regioni",
                    dump(page.model_dump(mode="json")),
                ]
            )
    for issue in report.inventory.issues:
        parts.append(f"[{issue.code}] {issue.source_path}: {issue.message}")
    parts.extend(dump(issue) for issue in report.issues)
    return "\n\n".join(parts) + "\n"


def gallery(
    report: InspectionReport, pages: list[PageInspection], root: Path, directory: Path
) -> str:
    def image(path: str | None, label: str, css="") -> str:
        if path is None:
            return "<p>Rendering disabilitato o regione fuori pagina.</p>"
        url = esc(relative_asset_url(root, path, directory))
        return (
            f'<a href="{url}" target="_blank" rel="noopener">'
            f'<img class="{css}" src="{url}" loading="lazy" '
            f'alt="{esc(label)}"></a>'
            f'<a class="full" href="{url}" target="_blank" '
            f'rel="noopener">Apri {esc(label)} alla risoluzione originale</a>'
        )

    cards = []
    for page in pages:
        title = f"{page.document_id} · pagina {page.page_number}"
        images = []
        for observation in page.images:
            regions = []
            for region in observation.regions:
                regions.append(
                    '<div class="region">'
                    f"<h4>{esc(region.role)} · {esc(region.action)}</h4>"
                    f"<p>{esc(region.reason)}</p><p>Bbox: {esc(region.bbox)}</p>"
                    + image(region.preview_path, region.region_id)
                    + "</div>"
                )
            original_url = (
                relative_asset_url(root, observation.original_path, directory)
                if observation.original_path
                else None
            )
            embedded = (
                f'<a href="{esc(original_url)}" '
                'target="_blank" rel="noopener">Immagine embedded originale</a>'
                if observation.original_path
                else "Originale embedded non disponibile"
            )
            images.append(
                '<section class="observation">'
                f"<h3>{esc(observation.image_id)} · "
                f"{esc(observation.classification)}</h3>"
                f"<p>{esc(observation.reason)}</p>"
                f"<p>{observation.pixel_width} × {observation.pixel_height} pixel; "
                f"copertura {observation.coverage_fraction:.1%}; "
                f"bbox {esc(observation.bbox)}; maschera: {observation.has_mask}</p>"
                + image(observation.preview_path, observation.image_id)
                + f"<p>{embedded}. Il ritaglio conserva maschere e resa PDF.</p>"
                + '<p class="evidence">'
                + esc(observation.evidence or "Da revisionare")
                + "</p>"
                + '<div class="regions">'
                + "".join(regions)
                + "</div></section>"
            )
        cards.append(
            f'<article data-document="{esc(page.document_id)}" '
            f'data-route="{esc(page.decision.route)}" '
            f'id="{esc(page.document_id)}-p{page.page_number}">'
            f'<h2>{esc(title)} <span class="badge">'
            f"{esc(page.decision.route)}</span></h2>"
            f"<p>Tipo fisico: {esc(page.physical_type)} · "
            f"{page.native_character_count} caratteri nativi · "
            f"{len(page.native_blocks)} blocchi · {len(page.images)} immagini · "
            f"{len(page.vector_drawings)} tracciati vettoriali · "
            f"{len(page.table_candidates)} tabelle candidate · "
            f"{page.render_dpi} DPI</p>"
            "<ul>"
            + "".join(f"<li>{esc(r)}</li>" for r in page.decision.reasons)
            + "</ul>"
            '<div class="page-content"><div class="page-preview">'
            + image(page.render_path, title, "page-image")
            + "</div><div>"
            "<h3>Testo nativo integrale</h3>"
            "<pre>"
            + esc(page.native_text or "Nessun testo nativo. OCR da eseguire.")
            + "</pre>"
            "<h3>Immagini e regioni</h3>"
            + ("".join(images) or "<p>Nessuna immagine raster.</p>")
            + "</div></div><details><summary>Tutti i dati della pagina (JSON)</summary>"
            f"<pre>{esc(dump(page.model_dump(mode='json')))}</pre></details></article>"
        )
    options = "".join(
        f'<option value="{esc(doc["document_id"])}">{esc(doc["document_id"])}</option>'
        for doc in report.documents
    )
    return (
        """<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,">
<title>Workshop 5 · Ispezione documentale</title><style>
:root{font:16px/1.5 system-ui,sans-serif;color:#172c3c;background:#eef2f5}
body{margin:0} header,main{max-width:1440px;margin:auto;padding:24px}
header{background:#122d40;color:white;border-radius:0 0 12px 12px}
h1{margin:0 0 8px;font-size:28px} h2{font-size:21px} h3{font-size:18px}
h4{font-size:16px;margin:8px 0} p{margin:8px 0} a{color:#075d96}
header a{color:#b8e7ff}
.notice{padding:12px;background:#fff3cc;color:#493800;border-radius:6px}
.filters{display:flex;flex-wrap:wrap;gap:16px;margin-top:16px}
select,input{font:inherit;padding:7px;border-radius:4px;border:1px solid #a0b3c0}
article{padding:20px;background:white;border:1px solid #cfdae2;
border-radius:8px;margin-bottom:24px}
.badge{font-size:14px;background:#dff0f8;color:#143b51;
border-radius:4px;padding:4px 8px}
.page-content{display:grid;
grid-template-columns:minmax(300px,1fr) minmax(350px,1.2fr);gap:24px}
img{display:block;max-width:100%;height:auto;border:1px solid #bdcbd5;margin:8px 0}
.page-preview{align-self:start;position:sticky;top:10px}
.full{display:block;font-size:14px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;
background:#f2f5f7;max-height:640px;overflow:auto;font-size:13px}
.observation{margin:16px 0;padding:12px;border:1px solid #c9d7e2;border-radius:6px}
.regions{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}
.region{padding:10px;background:#f5f8fa} .evidence{font-size:13px;color:#536575}
details{margin-top:14px} summary{cursor:pointer;font-weight:600}
[hidden]{display:none!important}
@media(max-width:800px){.page-content{display:block}.page-preview{position:static}
header,main{padding:12px}}
</style></head><body><header><h1>Workshop 5 · Ispezione delle fonti</h1>"""
        + (
            f"<p>{len(report.documents)} documenti · {report.page_count} pagine · "
            f"stato {esc(report.status)} · "
            f"originali immutati: {report.originals_unchanged}</p>"
            f"<p>Tipi fisici: {esc(report.physical_counts)}<br>"
            f"Routing: {esc(report.route_counts)}</p>"
            '<p class="notice">OCR non eseguito. Questo step mostra testo grezzo, '
            "immagini e aree da elaborare. Clicca una pagina o un ritaglio: leggilo "
            "alla risoluzione originale. Esclusioni e revisioni sono esplicite.</p>"
            '<p><a href="routing_report.json">Report completo</a> · '
            '<a href="page_inventory.jsonl">Inventario pagine</a> · '
            '<a href="extraction_plan.json">Piano estrazione</a> · '
            '<a href="inspection.txt">Output integrale del terminale</a></p>'
            '<div class="filters"><label>Documento <select id="document">'
            '<option value="">Tutti</option>' + options + "</select></label>"
            '<label>Routing <select id="route"><option value="">Tutti</option>'
            + "".join(f"<option>{esc(r)}</option>" for r in report.route_counts)
            + '</select></label><label>Cerca <input id="search" type="search" '
            'placeholder="Testo, immagine, motivazione"></label></div></header><main>'
            "<details><summary>Metadati, configurazione, "
            "diagnostica e duplicati</summary>"
            f"<pre>{esc(dump(report.model_dump(mode='json')))}</pre></details>"
            f'<p id="visible-count">{len(pages)} pagine visibili</p>' + "".join(cards)
        )
        + """</main><script>
const doc=document.getElementById('document'),route=document.getElementById('route'),
search=document.getElementById('search'),cards=[...document.querySelectorAll('article')];
function filter(){let n=0;for(const c of cards){c.hidden=!!(
(doc.value&&c.dataset.document!==doc.value)||
(route.value&&c.dataset.route!==route.value)||
(search.value&&!c.textContent.toLowerCase().includes(search.value.toLowerCase())));
if(!c.hidden)n++;}
document.getElementById('visible-count').textContent=n+' pagine visibili';}
for(const el of [doc,route,search])el.addEventListener('input',filter);
</script></body></html>"""
    )


def save_inspection(
    root: Path,
    config: PipelineConfig,
    report: InspectionReport,
    pages: list[PageInspection],
) -> Path:
    name = report_scope_name(report.scope)
    base = f"{config.directories.output}/inspection/{name}"
    files = {
        "routing_report.json": dump(report.model_dump(mode="json")) + "\n",
        "page_inventory.jsonl": jsonl(p.model_dump(mode="json") for p in pages),
        "extraction_plan.json": dump(
            {
                "schema_version": "1.0",
                "status": report.status,
                "annotations_sha256": report.annotations_sha256,
                "pages": [p.decision.model_dump(mode="json") for p in pages],
            }
        )
        + "\n",
        "inspection.txt": terminal_report(report, pages),
    }
    index = artifact_path(root, base, "index.html")
    files["index.html"] = gallery(report, pages, root, index.parent)
    write_artifacts(root, base, files)
    return index
