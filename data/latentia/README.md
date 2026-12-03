# Corpus Latentia per il Workshop 5

`documents/` contiene i 12 PDF (46 pagine) forniti per gli studenti. I file
sono copie byte per byte della cartella `latentia-workshop-5/documents`
del progetto `workshop_frontend`, con hash verificati. Questa cartella è
inclusa nella repository e non richiede materiale nella directory `tmp/`.

Le fonti Fife Council sono state adattate al principato immaginario di
Latentia per uso didattico. `provenance.json` conserva URL, nomi e hash
degli originali insieme agli hash dei PDF adattati. I recapiti e gli URL
`civic.latentia.example` appartengono allo scenario didattico.

Il profilo `config/latentia-document-preparation.json` usa questo corpus.
Il frontend lo seleziona automaticamente nella tab **Workshop 5 · Documenti**.
I PDF restano immutati: output e rendering sono salvati in
`output/latentia-documents/` e `work/documents/`, ignorati da Git.

- `manifest.expected.json`: attese, versioni, SHA-256, pagine e trattamenti.
- `examples.json`: esempio minimo per la validazione dei contratti comuni.
- `routing_annotations.json`: revisione delle immagini e delle regioni.
- `native_annotations.json`: candidati tabellari e ordine di lettura.
- `ocr_annotations.json`: ritagli e correzioni OCR verificate, legate alla cache.
- `table_annotations.json`: celle, continuazioni e nota delle tabelle.
- `normalization_annotations.json`: esclusioni didattiche e metadati.
- `quality_evidence.json`, `quality_document_evidence.json`: evidenze corpus
  e aggiuntive per l'export di un singolo documento.

Le annotazioni sono legate agli hash e alle coordinate dei PDF Latentia;
quelle del corpus storico Fife rimangono in `data/fife/`. Le soglie OCR
e i controlli di qualità rimangono attivi. Le due righe telefoniche
corrette conservano il testo grezzo e il riferimento alla risposta OCR.

Accettazione verificata: 7 tabelle, 119 righe, 387 celle, 677 elementi
informativi coperti nei chunk, 211 chunk utilizzabili e 20/20 evidenze.
Le revisioni curate fanno parte della soluzione di riferimento; gli
studenti possono confrontarle con i risultati grezzi nelle gallerie.
