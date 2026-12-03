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

## Qualità dei PDF di esempio

I PDF e i riferimenti per la qualità si trovano in `StdForQuality_RAG/`. Gli
strumenti sono in `src/final_workshop/ingestion/ingestion_quality/`; per
generare il report unico di ingestion e retrieval eseguire:

```sh
uv run --frozen python -m final_workshop.ingestion.ingestion_quality.upload_quality
```

Ogni esecuzione crea una cartella `StdForQuality_RAG/results/run-*/` con i
due riepiloghi aggregato e per PDF/domanda e i dettagli completi; le run precedenti
sono conservate. La verifica usa il server Qdrant separato `QDRANT_TEST_URL` e il
servizio embedding configurati in `.env`; `--skip-indexing` evita la chiamata e
segna i controlli relativi come non eseguiti. Dettagli in `StdForQuality_RAG/README.md`.

## Ingestion dei PDF caricati

Il percorso per gli upload è separato dalla baseline annotata. Conserva gli originali e un manifest aggiornato in `work/uploads/` (directory configurabile), estrae testo nativo e OCR e produce chunk per pagina. La sola ingestion non crea embedding: la fase di indicizzazione è separata e l’endpoint la avvia dopo l’ingestion.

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

Il consumer deve usare `chunk_usage(chunk)` da `final_workshop.ingestion.uploads`: restituisce `unknown` per chunk precedenti o contratti non riconosciuti/incoerenti. Rielaborare esplicitamente i documenti già caricati per ottenere il nuovo contratto. Il retrieval usa solo i chunk `usable_with_checks`; quelli da revisionare o non riconosciuti vengono esclusi.

## Client embedding condiviso

Il client in `final_workshop.clients.embeddings` legge direttamente `.env`, senza richiedere l'esportazione di variabili nel terminale. `.env.example` contiene i parametri e nessuna chiave. Copiare `.env.example` in `.env` e inserire la chiave OpenRouter nel campo `EMBEDDING_API_KEY` del file locale. La configurazione iniziale usa `https://openrouter.ai/api/v1`, il modello `baai/bge-m3` e 1024 dimensioni.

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

.env è ignorato nel branch corrente; eventuali credenziali presenti nella storia Git richiedono rotazione. Non inserire segreti in `.env.example`.

Configurare nello stesso `.env` l'endpoint e il modello embedding. L'indice operativo predefinito è Qdrant locale (`RAG_INDEX_BACKEND=qdrant`, `QDRANT_URL=http://127.0.0.1:6333`). All'avvio dell'interfaccia il server locale viene avviato automaticamente se necessario; il suo storage è `work/qdrant-local/operational`. Per i test viene usata una seconda istanza separata su `127.0.0.1:6343`, avviata automaticamente dalla run. Entrambe richiedono il binario `work/qdrant-local/bin/qdrant`; istruzioni in `StdForQuality_RAG/README.md`. La precedente opzione SQLite resta disponibile con `RAG_INDEX_BACKEND=local`, ma i suoi vettori non vengono trasferiti automaticamente a Qdrant.

In Python, `DocumentIndexer.from_env_file('work/uploads', root=Path.cwd())` espone `index_document(document_id)` e `ingest_and_index(pdf_path, original_filename)`. Il manifest distingue `index_status`: `not_indexed`, `indexing`, `indexed`, `stale` e `failed`. Rielaborare l'originale rende l'indice `stale` finché non viene aggiornato. `is_indexed_for_current_configuration(record)` controlla stato e collection correnti; `indexed` non sostituisce una verifica di disponibilità del servizio o un test di ricerca. L'indice conserva testo, pagine e campi di incertezza anche per chunk da revisionare.

L’indice locale e la collection Qdrant hanno identità separate e richiedono una nuova indicizzazione quando si cambia backend. La collection include un fingerprint dell'URL, nome e dimensioni del modello di embedding, separando ad esempio OpenRouter e vLLM: dopo il cambio si deve reindicizzare. Il nome non garantisce identità di pesi o provider. Nel backend Qdrant la sostituzione dei punti è svolta per documento con delete e upsert sequenziali: un errore può lasciare Qdrant incompleto anche se il manifest indica `failed`. Il retrieval considera solo documenti indicizzati nella collection corrente e condivide il lock locale con l’indicizzazione; tutti i processi devono condividere lo stesso storage e usare la stessa implementazione di lock. L'immagine Docker, Qdrant e la chiamata reale OpenRouter/vLLM richiedono una verifica nell'ambiente disponibile.


## API integrata

Copiare `.env.example` in `.env` e configurare le credenziali LLM e embedding. L’indice locale è il valore predefinito e non richiede Docker. Il client embedding e Qdrant leggono il file indicato da `RAG_CONFIG` (predefinito `.env` nella radice); il server legge anche le variabili d'ambiente. Impostare `RAG_STORAGE` per uno storage persistente condiviso. Per OCR configurare prima i modelli come descritto sopra.

```sh
uv sync --frozen
uv run uvicorn dummy_case_service.main:app --port 8001
# In un altro terminale:
uv run uvicorn final_workshop.serve:app --port 8000
# In un terzo terminale:
uv run final-workshop
curl -F 'file=@documento.pdf' http://127.0.0.1:8000/documents
```

Aprire `http://127.0.0.1:8000/` per usare l'interfaccia operatore: permette di inviare messaggi, caricare PDF e vedere le citazioni. L'indicatore di connessione verifica `/health` dell'API; non garantisce la disponibilità degli altri servizi. I pulsanti e i messaggi mostrano l'esito effettivo delle operazioni.

L’upload è sincrono dal punto di vista del client: può richiedere tempo per OCR ed embedding. La risposta indica separatamente `status` e `index_status`; solo `indexed` rende il documento ricercabile. Per domande sui documenti l’agente cerca i passaggi nell’indice e restituisce `citations`. La qualità dei chunk viene controllata, ma l’accuratezza del testo OCR e delle risposte va verificata. Per pratiche e note rimangono in uso il servizio dummy e la conferma prima delle scritture. Il dummy conserva i dati solo in memoria.

Nel container montare il file `.env` in `/app/.env`, montare uno storage persistente in `/app/work` e configurare URL raggiungibili dal container per Qdrant, embedding e servizio pratiche. OCR e tokenizer possono richiedere modelli o dati scaricati.

### Rimuovere documenti dall’indice

L'interfaccia elenca i documenti caricati e permette di rimuoverli dall'indice
configurato dopo una conferma. La rimozione elimina i vettori di quel documento
dall'indice corrente, ma conserva PDF originale, risultati e decisioni locali.
Il documento non sarà disponibile alla ricerca finché non viene reindicizzato;
caricare nuovamente lo stesso PDF avvia la reindicizzazione del duplicato.

Da terminale, dalla radice del progetto e con la stessa configurazione `.env`:

```sh
uv run --frozen python -m final_workshop.ingestion.indexing.manage list
uv run --frozen python -m final_workshop.ingestion.indexing.manage remove doc-IDENTIFICATIVO
```

La rimozione agisce sulla collection configurata; se il documento risulta
indicizzato in un'altra collection, ripristinare la configurazione originale.
Un errore marca il documento non ricercabile e la rimozione può essere ritentata.

Il retrieval esclude i risultati con similarità coseno inferiore a `RAG_SIMILARITY_THRESHOLD` (default 0.50). La soglia è iniziale, non calibrata, e può escludere fonti utili; è configurabile in `.env` e viene applicata anche ai test di qualità.
