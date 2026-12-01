# Final workshop

La pipeline documentale di `FAI_Academy_workshop_5_solution` è disponibile per il corpus Latentia. I 12 PDF e le relative annotazioni, il manifest e le evidenze sono in `data/latentia/`; il profilo è `config/latentia-document-preparation.json`. Il codice di estrazione, OCR, tabelle, normalizzazione, chunking, deduplicazione, qualità ed export si trova in `src/final_workshop/ingestion/` e `src/final_workshop/reporting/`.

Il progetto usa Python 3.12 ed è configurato per macOS 12 su Intel. Le versioni di NumPy, OpenCV e ONNX Runtime sono fissate per questo ambiente; le fasi e i modelli OCR restano quelli della pipeline originale. Dalla radice del progetto:

```sh
uv sync --frozen
uv run --frozen python -m final_workshop.ingest check
uv run --frozen python -m final_workshop.ingest prepare-ocr
uv run --frozen python -m final_workshop.ingest export
```

`prepare-ocr` scarica i modelli OCR; l'export scrive in `output/latentia-documents/` e utilizza `work/documents/` per modelli, cache e file di lavoro. I PDF originali non vengono modificati. La documentazione copiata in `src/final_workshop/ingestion/README.md` descrive il progetto sorgente e contiene riferimenti al corpus Fife e alla sua CLI; qui usare invece il comando e il profilo Latentia indicati sopra.

Il primo uso di `cl100k_base` può scaricare il vocabolario del tokenizer. Cambiare versione del runtime OCR può invalidare le revisioni legate alla cache: verificare i report prima di accettare un export.
