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

## Ingestion dei PDF caricati

Il percorso per gli upload è separato dalla baseline annotata. Conserva gli originali e un manifest aggiornato in `work/uploads/` (directory configurabile), estrae testo nativo e OCR e produce chunk per pagina. Non crea embedding o un indice di ricerca.

```sh
uv run --frozen python -m final_workshop.ingestion.uploads --storage work/uploads upload /percorso/documento.pdf
uv run --frozen python -m final_workshop.ingestion.uploads --storage work/uploads reprocess doc-IDENTIFICATIVO
```

Per integrarlo con FastAPI, dopo aver salvato l'upload in un file temporaneo, chiamare il servizio in un thread di lavoro (l'OCR è sincrono):

```python
from pathlib import Path
from final_workshop.ingestion.uploads import UploadIngestion

service = UploadIngestion(Path('work/uploads'), root=Path('/percorso/progetto'))
result = service.ingest_document(Path('/percorso/temporaneo.pdf'), 'nome-originale.pdf')
```

`result` contiene `document_id`, `duplicate`, `status`, `warnings` e i percorsi degli `artifacts` relativi allo storage. Un duplicato esatto restituisce ID e stato precedenti senza nuova elaborazione. `reprocess_document(document_id)` rielabora esplicitamente anche un documento già completato, usando lo stesso ID e originale. Il manifest e gli originali devono risiedere su storage persistente; la scrittura è serializzata tra processi sulla stessa macchina tramite lock POSIX.

Gli stati `completed` e `needs_review` descrivono la sola ingestion, non la ricercabilità: il futuro endpoint non deve dichiarare `ready` finché il documento non è anche indicizzato. I risultati parziali sono disponibili in `pages.json`, `chunks.json` e `report.json`; pagine, elementi e risposte OCR mantengono provenienza e avvisi. Le tabelle native che superano controlli geometrici producono chunk per righe con intestazioni e note esplicite; quelle ambigue mantengono testo e avvisi. La struttura automatica non certifica celle o significato. Le note sono associate solo quando iniziano con “Note:” o “Nota:” e sono immediatamente sotto la tabella; verificare sempre il PDF originale. Le immagini senza testo OCR non vengono interpretate semanticamente. Prima di elaborare scansioni, eseguire `prepare-ocr` come indicato sopra; se i modelli mancano, l'errore viene riportato tra gli avvisi della pagina. Il tokenizer può richiedere il download iniziale del vocabolario.

### Contratto di utilizzo dei chunk

I nuovi chunk includono `usage_contract_version: "1.0"`, `usage_status` (`usable_with_checks` oppure `review_required`), `reason_codes`, `warnings`, `document_id` e `pages`. `usable_with_checks` indica soltanto che i controlli disponibili non hanno individuato problemi: non certifica l'accuratezza. I chunk `unstructured_table` mantengono testo e riferimenti alle tabelle, ma non supportano associazioni certe tra celle. I conflitti conservano valori alternativi e coordinate; righe non coinvolte possono appartenere a chunk distinti. Se un'analisi di pagina fallisce o l'OCR è incerto, l'incertezza si propaga ai chunk della pagina. Il report contiene motivi e avvisi per pagina, incluse pagine senza testo.

Il consumer deve usare `chunk_usage(chunk)` da `final_workshop.ingestion.uploads`: restituisce `unknown` per chunk precedenti o contratti non riconosciuti/incoerenti. Rielaborare esplicitamente i documenti già caricati per ottenere il nuovo contratto. Nessun embedding, retrieval o controllo delle risposte è implementato: il futuro RAG dovrà rispettare questi stati e verificare la propria gestione dei conflitti.

## Client embedding condiviso

Il client in `final_workshop.clients.embeddings` legge direttamente `.env`, senza richiedere l'esportazione di variabili nel terminale. `.env.example` contiene i parametri e nessuna chiave. Attenzione: in questa repository `.env` è già tracciato da Git; la voce in `.gitignore` non lo protegge finché resta tracciato. Dopo avere rimosso `.env` dal tracciamento Git come descritto sotto, inserire la chiave OpenRouter nel campo `EMBEDDING_API_KEY` del file locale. La configurazione iniziale usa `https://openrouter.ai/api/v1`, il modello `baai/bge-m3` e 1024 dimensioni.

Per una prova con una frase sintetica:

```sh
uv run --frozen python -m final_workshop.clients.embeddings
```

Il comando mostra solo numero e dimensione dei vettori, non la chiave né il testo. Da Python:

```python
from final_workshop.clients.embeddings import EmbeddingClient

client = EmbeddingClient.from_env_file('.env')
vectors = client.embed(['A resident reports a damaged gate.'])
```

Per vLLM modificare nello stesso `.env` `EMBEDDING_BASE_URL` (per esempio `http://127.0.0.1:8000/v1`), `EMBEDDING_MODEL` (`BAAI/bge-m3` se servito con questo nome) e `EMBEDDING_API_KEY` (vuota se l'endpoint non richiede autenticazione). La base URL non deve terminare in `/embeddings`; il client aggiunge quel percorso. I vettori OpenRouter e vLLM non sono automaticamente intercambiabili: quando si cambia endpoint, ricostruire l'indice finché la compatibilità non è verificata. Con OpenRouter i testi inviati per l'embedding lasciano il computer; il client non crea indici né avvia vLLM.

## Embedding e indicizzazione dei documenti caricati

La pipeline upload è organizzata in `ingestion/extraction`, `ingestion/chunking`, `ingestion/embedding` e `ingestion/indexing`. Il client HTTP condiviso rimane in `clients/embeddings.py`. L'ingestion può essere usata separatamente senza chiave; l'indicizzazione è una fase esplicita, oppure può essere invocata insieme all'upload tramite `DocumentIndexer.ingest_and_index`.

**Prima di inserire chiavi:** `.env` è attualmente tracciato da Git, anche se compare in `.gitignore`. Non inserirvi credenziali finché non è stato rimosso dal tracciamento. Per conservare il file locale e smettere di tracciarlo: `git rm --cached -- .env` (la rimozione va poi registrata nel commit; eventuali credenziali già finite nella storia richiedono rotazione). `.env.example` deve rimanere senza segreti.

Configurare nello stesso `.env` l'endpoint e il modello embedding, `QDRANT_URL`, `QDRANT_COLLECTION`, `QDRANT_TIMEOUT_SECONDS`, l'eventuale `QDRANT_API_KEY` e `INDEXING_BATCH_SIZE`. Dopo avere installato Docker, per avviare Qdrant locale:

```sh
docker compose -f compose.qdrant.yaml up -d
```

Lo storage Qdrant è in `work/qdrant/`. Dalla radice del progetto, una volta elaborato un PDF con `final_workshop.ingestion.uploads`, indicizzarlo con:

```sh
uv run --frozen python -m final_workshop.ingestion.indexing.service --storage work/uploads doc-IDENTIFICATIVO
```

In Python, `DocumentIndexer.from_env_file('work/uploads', root=Path.cwd())` espone `index_document(document_id)` e `ingest_and_index(pdf_path, original_filename)`. Il manifest distingue `index_status`: `not_indexed`, `indexing`, `indexed`, `stale` e `failed`. Rielaborare l'originale rende l'indice `stale` finché non viene aggiornato. `is_indexed_for_current_configuration(record)` controlla stato e collection correnti; `indexed` non sostituisce una verifica di disponibilità del servizio o un test di ricerca. L'indice conserva testo, pagine e campi di incertezza anche per chunk da revisionare.

La collection include un fingerprint dell'URL, nome e dimensioni del modello di embedding, separando ad esempio OpenRouter e vLLM: dopo il cambio si deve reindicizzare. Il nome non garantisce identità di pesi o provider. La sostituzione dei punti è svolta per documento con delete e upsert sequenziali: un errore può lasciare Qdrant incompleto anche se il manifest indica `failed`. Non è ancora implementata una ricerca che filtri i documenti non pronti; un futuro retrieval deve verificare stato e collection e non esporre punti parziali o obsoleti. L'immagine Docker, Qdrant e la chiamata reale OpenRouter/vLLM richiedono una verifica nell'ambiente disponibile.
