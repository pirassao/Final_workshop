# Visualizzatore di ingestion

Dalla radice del progetto, dopo `uv sync --frozen`, avvia:

```bash
uv run --frozen python StdForQuality_RAG/app.py
```

Apri nel browser **http://127.0.0.1:8765**. Premi **Scegli file**, seleziona uno dei PDF in questa cartella, quindi premi **Carica ed elabora** e attendi. Usa le frecce per scorrere le pagine e confrontarle con i chunk e gli avvisi sulla destra. Per riaprire un documento già caricato usa il menu a tendina. Un nuovo caricamento degli stessi byte segnala il duplicato e riusa i risultati precedenti.

Gli originali caricati, il manifest e i risultati vengono conservati in `StdForQuality_RAG/storage/`, esclusa da Git. Questa cartella è separata da `work/uploads/`. È possibile selezionare anche altri PDF dal computer. Per terminare il server premi Ctrl+C nel terminale.

## Documenti sintetici

I percorsi degli esempi elencati sotto sono relativi a `documents/`.

- `native_text/01_testo_digitale.pdf`: testo nativo selezionabile.
- `native_tables/02_tabella_digitale.pdf`: tabella con testo e righe digitali.
- `native_tables/03_scansione_e_tabella_foto_simulata.pdf`: prima pagina raster che simula una scansione e seconda pagina con tabella raster inclinata che simula una foto. Non è una fotografia reale e non riproduce tutte le difficoltà delle immagini fotografiche.

I contenuti e i recapiti sono inventati. Per le immagini l'OCR richiede i modelli locali: se necessario esegui prima `uv run --frozen python -m final_workshop.ingest prepare-ocr` dalla radice. L'operazione può richiedere tempo; lo stato `needs_review` e gli avvisi segnalano elementi da confrontare con l'originale. I tre PDF si possono rigenerare con `uv run --frozen python StdForQuality_RAG/generate_pdfs.py`.

Per aggiornare un documento già caricato, selezionalo e premi **Rielabora documento**. Le tabelle digitali rilevate, gli avvisi e i chunk per righe sono mostrati accanto al PDF. Le celle riconosciute come vuote sono mantenute nei chunk; geometrie mancanti, immagini sovrapposte e altre strutture ambigue richiedono revisione.

## Altre tabelle digitali

I seguenti PDF sintetici hanno testo digitale selezionabile e sono pronti da caricare:

- `native_tables/04_tabella_breve_con_nota.pdf`: tabella a tre colonne con nota.
- `native_tables/05_tabella_senza_bordi_verticali.pdf`: quattro colonne senza linee verticali, rilevabili tramite allineamento e separatori orizzontali.
- `native_tables/06_tabella_celle_vuote.pdf`: tabella con celle lasciate intenzionalmente vuote.
- `native_tables/07_due_tabelle_con_testo.pdf`: due tabelle separate da testo, sulla stessa pagina.
- `native_tables/08_tabella_lunga_multipagina.pdf`: registro di 60 righe su tre pagine, con intestazione ripetuta. La pipeline attuale tratta le pagine separatamente e non ricostruisce ancora le continuazioni.

Per rigenerarli: `uv run --frozen python StdForQuality_RAG/generate_table_examples.py`.

I PDF con tabelle sono in `native_tables/`, inclusa la tabella fotografica simulata del file 03, che è raster e non nativa. Tre ulteriori casi sintetici sono:

- `native_tables/09_testo_nativo_e_tabella_celle_vuote.pdf`: oltre mezza pagina di testo nativo, seguita da una tabella con celle vuote.
- `native_tables/10_tabella_fattura_griglia.pdf`: tabella tipo fattura con cinque colonne e griglia completa.
- `native_tables/11_tabella_matrice_senza_bordi.pdf`: matrice di responsabilità a righe alternate senza bordi disegnati.

Per rigenerare questi tre file: `uv run --frozen python StdForQuality_RAG/generate_more_tables.py`.

Quando due metodi di rilevamento della stessa tabella divergono, i chunk generati riportano l'avviso e i valori discordanti. Il valore della tabella con linee viene mantenuto solo se l'attribuzione delle parole native alle celle supera i controlli; il PDF originale resta la fonte da verificare. Nei JSON dei chunk `needs_review`, `warnings` e `conflicts` conservano l'incertezza: un futuro RAG dovrà usarli esplicitamente. La tabella multipagina rimane suddivisa per pagina.

I chunk mostrano lo stato di utilizzo e i motivi di revisione. Il pulsante **Apri PDF originale** apre il documento conservato; per chunk vecchi con stato sconosciuto, seleziona **Rielabora documento**. Uno stato utilizzabile rispecchia solo i controlli disponibili e non certifica l'accuratezza del PDF.

## Testo nativo

I PDF in `native_text/` contengono testo digitale selezionabile e dati sintetici:

- `01_testo_digitale.pdf`: testo semplice.
- `02_elenchi_puntati_e_numerati.pdf`: elenchi puntati e procedura numerata.
- `03_testo_lungo_multipagina.pdf`: documento lungo su tre pagine, per verificare chunk e provenienza.
- `04_numeri_date_negazioni.pdf`: importi, date, recapiti con zeri iniziali, negazioni e condizioni.
- `05_testo_due_colonne.pdf`: due colonne con ordine di lettura atteso dichiarato nel PDF.
- `06_titoli_paragrafi_eccezioni.pdf`: sezioni, regole ed eccezioni.
- `07_pagine_con_testo_breve.pdf`: due pagine con poco testo.

I nuovi esempi si rigenerano con `uv run --frozen python StdForQuality_RAG/generate_native_text_examples.py`. L'ordine corretto nelle due colonne e la conservazione di negazioni e numeri vanno verificati confrontando i chunk con gli originali.

Alcune candidate tabellari basate sul testo possono essere classificate come `ordinary_text` quando i segnali rilevati indicano chiaramente paragrafi o elenchi. La struttura candidata, i segnali e il motivo restano nel risultato di pagina e nel report. È una valutazione euristica: alcune tabelle senza bordi potrebbero non essere riconosciute; le candidate ambigue restano da revisionare. Per aggiornare un documento già caricato occorre rielaborarlo.

## Scansioni e tabelle fotografiche simulate

`scanner_text/` contiene tre PDF raster con testo semplice, elenchi e dati come date, numeri e negazioni. `table_foto/` contiene quattro PDF con tabelle a griglia: tre dritte e una leggermente inclinata. I contenuti sono inventati; le immagini simulano scansioni e fotografie, non sono acquisizioni reali. Il testo è incorporato nelle immagini e richiede OCR.

Per rigenerare i sette esempi, con Pillow e Arial o DejaVu Sans disponibili:

```bash
uv run --frozen python StdForQuality_RAG/generate_raster_examples.py
```

## Qualità ingestion e retrieval

Il comando di qualità avvia automaticamente Qdrant di test su `127.0.0.1:6343` se non è già attivo, senza Docker. L'interfaccia operativa avvia autonomamente un'altra istanza su `127.0.0.1:6333`. I server restano attivi anche dopo l'uscita e riusano rispettivamente `work/qdrant-local/test` e `work/qdrant-local/operational`. I log sono nei rispettivi file `qdrant.log`.

Serve il binario in `work/qdrant-local/bin/qdrant`. Se manca, scaricare la release ufficiale compatibile dalla [pagina GitHub](https://github.com/qdrant/qdrant/releases/tag/v1.14.1) e inserirlo in quella cartella. Per Mac Intel il file è `qdrant-x86_64-apple-darwin.tar.gz`; per Apple Silicon `qdrant-aarch64-apple-darwin.tar.gz`.

Nel `.env` impostare `QDRANT_TEST_URL=http://127.0.0.1:6343`. Il servizio embedding è configurato nel file `.env` e può essere locale o remoto; un servizio remoto riceve i testi di prova e può comportare costi. Usare un modello compatibile con le dimensioni configurate; cambiare il modello dell'app può richiedere la ricostruzione dell'indice operativo. Aprire un secondo terminale e avviare la run:

```bash
uv run --frozen python -m final_workshop.ingestion.ingestion_quality.upload_quality
```

Ogni esecuzione crea una nuova cartella `results/run-*/`, senza cancellare quelle precedenti. `aggregate_results.txt` raggruppa i risultati di ingestion e retrieval; `non_aggregate_results.txt` contiene i risultati per PDF e per domanda. `report.json`, `report.txt`, storage isolato e `qdrant_collection.json` contengono i dettagli. Viene creata una collection temporanea con nome unico nel solo Qdrant di test, poi eliminata con verifica; se la verifica fallisce, il nome resta nel file e il report segnala la pulizia non confermata. Un'interruzione improvvisa può lasciare la collection: verificare il journal e rimuoverla manualmente dal server di test.

Il benchmark usa le domande e le fonti annotate in `quality/retrieval_questions.json`: PDF elaborati dalla pipeline e chunk preparati in `documents/embedding_indexing/chunks.json` sono misurati separatamente. Hit@5, Recall@5, MRR@5 e Precision@5 sono medie sulle sole domande valutabili; la precisione usa sempre denominatore 5. Per il contenuto dubbio si controllano stato, motivi e avvisi sui chunk rilevanti effettivamente recuperati. Se un chunk atteso manca per estrazione o indicizzazione, la domanda è non eseguita, non un errore di retrieval. Una domanda senza fonti annotate mostra i candidati, ma non misura l'astensione dell'agente. Le annotazioni sono un campione e non certificano la rilevanza di ogni altro chunk.

Se il backend operativo è Qdrant, il controllo separato legge configurazione e conteggio della collection e, se contiene punti, prova una ricerca senza leggere i payload. Non scrive né cancella dati operativi; se il backend è locale viene indicato come non configurato. Una collection operativa vuota non consente di verificare la ricerca. `--skip-indexing` evita embedding e ricerca, indicandoli come non eseguiti. Se Qdrant di test non è configurato o non è disponibile, le fasi dipendenti risultano non eseguite. `--config` seleziona un altro file di configurazione; `--compare percorso/report.json` confronta le ingestion comparabili.
