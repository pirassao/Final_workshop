# Visualizzatore di ingestion

Dalla radice del progetto, dopo `uv sync --frozen`, avvia:

```bash
uv run --frozen python example/app.py
```

Apri nel browser **http://127.0.0.1:8765**. Premi **Scegli file**, seleziona uno dei PDF in questa cartella, quindi premi **Carica ed elabora** e attendi. Usa le frecce per scorrere le pagine e confrontarle con i chunk e gli avvisi sulla destra. Per riaprire un documento già caricato usa il menu a tendina. Un nuovo caricamento degli stessi byte segnala il duplicato e riusa i risultati precedenti.

Gli originali caricati, il manifest e i risultati vengono conservati in `example/storage/`, esclusa da Git. Questa cartella è separata da `work/uploads/`. È possibile selezionare anche altri PDF dal computer. Per terminare il server premi Ctrl+C nel terminale.

## Documenti sintetici

- `native_text/01_testo_digitale.pdf`: testo nativo selezionabile.
- `native_tables/02_tabella_digitale.pdf`: tabella con testo e righe digitali.
- `native_tables/03_scansione_e_tabella_foto_simulata.pdf`: prima pagina raster che simula una scansione e seconda pagina con tabella raster inclinata che simula una foto. Non è una fotografia reale e non riproduce tutte le difficoltà delle immagini fotografiche.

I contenuti e i recapiti sono inventati. Per le immagini l'OCR richiede i modelli locali: se necessario esegui prima `uv run --frozen python -m final_workshop.ingest prepare-ocr` dalla radice. L'operazione può richiedere tempo; lo stato `needs_review` e gli avvisi segnalano elementi da confrontare con l'originale. I tre PDF si possono rigenerare con `uv run --frozen python example/generate_pdfs.py`.

Per aggiornare un documento già caricato, selezionalo e premi **Rielabora documento**. Le tabelle digitali rilevate, gli avvisi e i chunk per righe sono mostrati accanto al PDF. Le celle riconosciute come vuote sono mantenute nei chunk; geometrie mancanti, immagini sovrapposte e altre strutture ambigue richiedono revisione.

## Altre tabelle digitali

I seguenti PDF sintetici hanno testo digitale selezionabile e sono pronti da caricare:

- `native_tables/04_tabella_breve_con_nota.pdf`: tabella a tre colonne con nota.
- `native_tables/05_tabella_senza_bordi_verticali.pdf`: quattro colonne senza linee verticali, rilevabili tramite allineamento e separatori orizzontali.
- `native_tables/06_tabella_celle_vuote.pdf`: tabella con celle lasciate intenzionalmente vuote.
- `native_tables/07_due_tabelle_con_testo.pdf`: due tabelle separate da testo, sulla stessa pagina.
- `native_tables/08_tabella_lunga_multipagina.pdf`: registro di 60 righe su tre pagine, con intestazione ripetuta. La pipeline attuale tratta le pagine separatamente e non ricostruisce ancora le continuazioni.

Per rigenerarli: `uv run --frozen python example/generate_table_examples.py`.

I PDF con tabelle sono in `native_tables/`, inclusa la tabella fotografica simulata del file 03, che è raster e non nativa. Tre ulteriori casi sintetici sono:

- `native_tables/09_testo_nativo_e_tabella_celle_vuote.pdf`: oltre mezza pagina di testo nativo, seguita da una tabella con celle vuote.
- `native_tables/10_tabella_fattura_griglia.pdf`: tabella tipo fattura con cinque colonne e griglia completa.
- `native_tables/11_tabella_matrice_senza_bordi.pdf`: matrice di responsabilità a righe alternate senza bordi disegnati.

Per rigenerare questi tre file: `uv run --frozen python example/generate_more_tables.py`.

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

I nuovi esempi si rigenerano con `uv run --frozen python example/generate_native_text_examples.py`. L'ordine corretto nelle due colonne e la conservazione di negazioni e numeri vanno verificati confrontando i chunk con gli originali.

Alcune candidate tabellari basate sul testo possono essere classificate come `ordinary_text` quando i segnali rilevati indicano chiaramente paragrafi o elenchi. La struttura candidata, i segnali e il motivo restano nel risultato di pagina e nel report. È una valutazione euristica: alcune tabelle senza bordi potrebbero non essere riconosciute; le candidate ambigue restano da revisionare. Per aggiornare un documento già caricato occorre rielaborarlo.
