"""Strategia L10.6/L10.7: osservazioni fisiche + evidenze, senza soglia testo."""

from final_workshop.ingestion.extraction.inspection_schemas import (
    ExtractionDecision,
    ImageObservation,
)


def decide_route(
    document_id: str,
    page_number: int,
    native_block_ids: list[str],
    images: list[ImageObservation],
    has_vectors: bool,
) -> ExtractionDecision:
    regions = [region for image in images for region in image.regions]
    ocr = [r.region_id for r in regions if r.action == "ocr"]
    excluded = [r.region_id for r in regions if r.action == "exclude"]
    unknown = [i.image_id for i in images if i.classification == "unknown"]
    reasons = []
    if native_block_ids:
        reasons.append(
            "Testo nativo presente: conservarne tutti i blocchi, anche se breve."
        )
    if ocr:
        reasons.append(
            "Regioni raster informative revisionate: pianificare OCR/struttura "
            "tabellare per regione; la trascrizione non è ancora eseguita."
        )
    if excluded:
        reasons.append("Regioni escluse con ruolo e motivazione registrati.")
    if unknown:
        route = "needs_review"
        reasons.append(
            "Immagini senza annotazione valida per hash, pagina e coordinate: "
            "revisione necessaria; nessuna esclusione automatica."
        )
    elif native_block_ids and ocr:
        route = "mixed"
    elif ocr:
        route = "ocr"
    elif native_block_ids:
        route = "native"
    elif excluded:
        route = "excluded"
        reasons.append("Nessun blocco nativo o raster informativo da estrarre.")
    else:
        route = "needs_review"
        reasons.append(
            "Solo grafica vettoriale, significato da revisionare."
            if has_vectors
            else "Nessun testo o immagine visibile rilevato: verificare pagina vuota."
        )
    return ExtractionDecision(
        document_id=document_id,
        page_number=page_number,
        route=route,
        reasons=reasons,
        native_block_ids=native_block_ids,
        ocr_region_ids=ocr,
        excluded_region_ids=excluded,
        review_image_ids=unknown,
        status=(
            "needs_review"
            if route == "needs_review"
            else "excluded"
            if route == "excluded"
            else "planned"
        ),
    )
