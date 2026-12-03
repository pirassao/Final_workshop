# Preparazione documentale — contratti e verifiche

La CLI condivisa è `uv run --frozen python main.py documents`, dalla radice.
Configurazione: `config/document-preparation.json`; manifest e annotazioni:
`data/fife/`. Unico `.venv`, `pyproject.toml` e `uv.lock` per chat e ingestion.
Gli originali del docente in `tmp/pdfs/dunfermline2` restano immutati.

## Fasi disponibili

1. `check`: attese contro file correnti, SHA-256, versione, dimensioni e pagine.
2. `inspect`: osservazioni PyMuPDF, immagini effettive e routing per regione.
3. `extract-native`: ordine, paragrafi, titoli, elenchi, sezioni e link nativi.
4. `prepare-ocr` / `extract-ocr`: modelli CPU locali e testo/coordinate inglesi.
5. `extract-tables`: celle, intestazioni, note, continuazioni e Markdown.
6. `normalize`: pulizia conservativa, esclusioni motivate, metadati e replay.
7. `chunk`: chunk strutturati, token misurati e riferimenti alle righe.
8. `deduplicate`: copie esatte, provenienze e registro corrente per scope.
9. `quality`: fedeltà delle informazioni e baseline misurabile sul corpus.
10. `export` / `validate-export`: snapshot completo, versione corrente atomica e replay offline.

OCR e nativo ripetono inventario/ispezione sugli originali correnti. Solo regioni
con azione `ocr` vengono riconosciute. Esclusioni e immagini sconosciute conservano
motivo e stato; i footer esclusi non chiamano l'adattatore. La fase 5 produce celle e tabelle; la fase 6 normalizza elementi/metadati;
la fase 7 costruisce chunk con provenienza, la fase 8 deduplica/confronta le versioni,
la fase 9 verifica la fedeltà e la fase 10 pubblica l'export accettato. Embedding e RAG restano successivi.

## Configurazione OCR e modelli

`extractor.image_backend=rapidocr`, `ocr_languages=[eng]`, 300 DPI, timeout 60 s,
un retry, cache attiva. `ocr.review_threshold=0.90`; `ocr.model_directory` deve
rimanere sotto work, separata da cache, rendering e risposte.
`ocr.annotations_path` è `data/fife/ocr_annotations.json`.

RapidOCR 3.9.2, ONNX Runtime CPU 1.30.0 nel lockfile. Tutti i modelli vengono dal
[catalogo v3.9.2](https://github.com/RapidAI/RapidOCR/blob/v3.9.2/python/rapidocr/default_models.yaml):

| Ruolo | File | SHA-256 |
| --- | --- | --- |
| Detection inglese | en_PP-OCRv3_det_mobile.onnx | ea07c15d38ac40cd69da3c493444ec75b44ff23840553ff8ba102c1219ed39c2 |
| Recognition inglese | en_PP-OCRv5_rec_mobile.onnx | c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8 |
| Orientamento | ch_ppocr_mobile_v2.0_cls_mobile.onnx | e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c |

Il detector inglese è catalogato sotto PP-OCRv4, pur mantenendo v3 nel nome del
file. Il classificatore v2 usa la voce di catalogo PP-OCRv4. L'engine riceve
lingua, versione, tipo mobile, backend CPU e percorsi assoluti espliciti;
CUDA e DirectML sono disabilitati. `Global.text_score=0.0` conserva i risultati
bassi per la revisione; max_side_len=4096 e thread CPU 2/1 sono registrati.

`prepare-ocr` è l'unico comando che scarica modelli. Verifica ogni SHA-256 e
sostituisce atomicamente il file temporaneo. L'estrazione verifica i tre modelli
prima/dopo, non scarica file e vieta connessioni di rete nel worker. Import e
inizializzazione del motore sono confinati al processo `spawn` dei comandi OCR.
Timeout o errori terminano il worker prima del retry; parsing, score e annotazioni
non causano retry. La configurazione effettiva del motore rimane nella risposta
originale, insieme ai parametri e alle versioni che definiscono la cache.

## Geometria, annotazioni e provenienza

I PDF usano bbox in punti non ruotati. Ogni crop registra bbox, PNG SHA-256,
DPI, dimensioni in pixel e matrice affine pixel → punti PDF. L'origine intera
del pixmap e la derotazione della pagina sono incluse; test a 0/90/180/270 gradi.
Le linee conservano quadrilatero pixel e bbox PDF ottenuta dalla stessa matrice.

`OcrAnnotation` lega documento/SHA-256/pagina/regione/bbox a ritagli non
sovrapposti, motivo ed evidenza. La pagina 12 del Written Statement separa
contenuto inglese, titolo Language Lines e cinque bande dei numeri. Le etichette
nelle altre scritture e i pittogrammi restano visibili nel rendering originale,
con motivazione di omissione esplicita. Non si traduce né si interpreta altro.

`OcrRegionResult` e `OcrLine` hanno identificativi deterministici, stato, testo
grezzo, score, geometria e risposta sorgente. Le linee di ciascun ritaglio sono
ordinate geometricamente in un blocco; le regioni tabellari rimangono un singolo
frammento. Numeri e spazi riconosciuti vengono conservati senza correzioni
semantiche. Uno score alto non attesta fedeltà e non sostituisce il confronto.

`Element.ocr_source_refs` è separato da `source_refs` nativo e ha default vuoto.
I riferimenti contengono pagina, regione e identificativi delle linee.
`OcrBundle` conserva il bundle nativo, risolve tutti i riferimenti e richiede
assegnazione esattamente una volta di ciascuna linea OCR; verifica anche testo,
geometria, piano sorgente e contenuto/metadati nativi. Il record combinato copia
gli elementi nativi e cambia solo reading_order per inserire i blocchi OCR nella
sequenza; identificativi e contenuto native-1.0 restano invariati.

Un'eventuale revisione di linea richiede `reviewed_cache_key`, testo grezzo,
line_id, motivo, evidenza e revisore. Revisioni obsolete richiedono controllo.
Sostituzioni documentate conservano comunque raw_text e risposta del motore.

## Tabelle e stati

Quattro regioni raster appartengono alle tre tabelle del centro di riciclo,
compresa una continuazione tra pagine. Ogni regione produce `table/pending`
con tutte le linee e coordinate, senza `rows`, celle finali o prosa duplicata.
Le otto tabelle native restano pendenti. Associazioni tra celle, continuazioni
e serializzazione sono responsabilità della fase 5.

Regioni: `ok`, `needs_review`, `extraction_failed`. Score sotto soglia, linea
vuota o ritaglio informativo senza output richiedono revisione; i dati disponibili
non vengono persi. Errori OCR mantengono diagnostica, risposta originale e
frammenti eventualmente già riconosciuti. Documenti con tabelle pendenti sono
`partial`; documenti con errori/revisioni sono `needs_review`.
Gli originali modificati durante l'esecuzione bloccano la fase.

La CLI restituisce 0 per completamento della fase OCR anche con tabelle pendenti,
1 per corpus bloccato/fallimenti/revisioni, 2 per configurazione, scope o schema
invalidi. `validate-ocr` e `validate-records` controllano gli artefatti salvati.
`export-schemas` produce 45 schemi compatibili, inclusi qualità, baseline ed export.

## Cache e artefatti

La chiave include SHA-256 fonte, regione/ruolo/bbox, PNG e geometria dei ritagli,
DPI, versioni di estrazione/RapidOCR/ONNX/PyMuPDF, modelli/hash e parametri.
Checksum del payload e validazione strutturale/geometrica individuano cache
corrotte, che vengono rigenerate. Revisioni e soglia sono rivalutate sulla
risposta grezza; `--no-cache` forza inferenza senza leggere o scrivere cache.
Le risposte originali restano in work anche in caso di errore.

`output/documents/ocr/<scope>/` contiene records.json, elements.jsonl,
region_results.jsonl, page_results.jsonl, ocr_report.json, ocr_bundle.json,
extraction.txt, index.html e assets/. Gli asset sono solo rendering e risposte
referenziati: la galleria è autosufficiente e verificabile offline. HTML esegue
solo filtri/ricerca/overlay propri; testo del corpus viene sempre escapato.
Il log è completo anche con `--summary`.

Il filtro pagina viene dopo l'intero documento; fonti degli elementi multipagina
rimangono risolvibili. `--no-render` omette i PNG salvati, genera i ritagli in
memoria e mantiene coordinate/risposte; `--dpi` accetta 72–600. I report filtrati
restano separati da all/. I modelli e gli artefatti work/output sono ignorati da
Git; un clone richiede corpus del docente e `prepare-ocr`.

## Verifica del corpus, 2026-10-08

12 PDF / 46 pagine; 11 regioni OCR ok; 721 elementi combinati, inclusi tutti i
704 nativi; quattro tabelle raster e otto native pendenti; nessun chunk.
Recapiti con zeri iniziali, orari e condizioni confrontati con i rendering.
I cinque numeri Language Lines conservano ciascuno banda e posizione sorgente.
Persistono alcuni artefatti di bullet/icone e case nel testo grezzo: la pulizia
controllata appartiene allo step 6, senza inventare o completare contenuti.

Suite: 318 passed / 14 skipped; test reale opt-in passato separatamente. Test
ordinari con adattatore simulato per timeout terminabili, retry, output basso o
vuoto, cache corrotta, modelli mancanti, geometrie e riferimenti manomessi.
Ruff e build wheel superati; 20 schemi, bundle e record validati. Browser desktop
1440 px e mobile 390 px: 46 pagine, 63 immagini, link, filtri, ricerca e overlay.
Riesecuzione offline identica per testo e identificativi, SHA-256 originali
invariati. I comandi riproducibili sono nel README della radice.

## Riuso didattico

Hashing da L12.3; routing per blocchi da L10.6/L10.7; contratti e configurazione
da L13.2/L13.6/L13.7. L'adattamento aggiunge PDF, provenienza geometrica, esclusioni
esplicite, processo CPU terminabile e validazione delle trasformazioni.

## Fase 5 — Tabelle ricostruite

La fase 5 riusa il routing, il nativo e RapidOCR inglese della fase 4. Ricostruisce
celle, intestazioni, note e continuazioni verificabili; non produce ancora
normalizzazione finale, chunk o integrazione RAG.

```powershell
uv run --frozen python main.py documents extract-tables --open
uv run --frozen python main.py documents extract-tables --document bulky-items --page 2 --open
uv run --frozen python main.py documents extract-tables --document dunfermline-recycling --open
uv run --frozen python main.py documents validate-tables output/documents/tables/all/table_bundle.json
uv run --frozen python main.py documents validate-records output/documents/tables/all/records.json
```

Per un nuovo ambiente: `uv sync --frozen`, predisporre il corpus del docente e
`documents prepare-ocr`. I modelli già verificati vengono riutilizzati. L'estrazione
lavora offline; `--no-cache` ripete OCR. Sono disponibili anche `--summary`,
`--dpi` e `--no-render`; quest'ultimo evita anteprime salvate, ma la geometria
raster richiede comunque il rendering in memoria. Il filtro pagina viene dopo
l'intero documento: una tabella multipagina mantiene tutti i suoi frammenti.

Output in `output/documents/tables/<scope>/`: `records.json`, `elements.jsonl`,
`tables.jsonl`, `fragments.jsonl`, `cells.jsonl`, `page_results.jsonl`,
`table_report.json`, `table_bundle.json`, `tables.md`, `extraction.txt`,
`index.html` e `assets/`. La galleria affianca fonte e celle, con overlay cliccabili,
filtri e ricerca; può essere aperta offline insieme alla propria cartella.

Le annotazioni strutturali in `data/fife/table_annotations.json` sono legate al
SHA-256 della fonte. Specificano intestazioni e continuazioni, senza trascrivere
valori manualmente. Nativo: celle PyMuPDF; raster: bordi rilevati tramite morfologia
OpenCV. Candidati ambigui, annotazioni obsolete e linee a cavallo dei bordi
richiedono revisione. Una cella vuota vale `""`; una cella illeggibile vale `null`
con motivo. Yes, No e N/A rimangono distinti; telefoni, unità e numeri restano
stringhe. Markdown preserva gli a-capo e protegge pipe, backslash e HTML.

Verifica del 9 ottobre 2026: **12 frammenti → 7 tabelle, 119 righe**, 387 celle
fisiche, due righe ricomposte e una nota incorporata. “Items we collect” contiene
57 righe su cinque pagine. I rettangoli vuoti di fine stampa nelle pagine 2–4 sono
bordi del contenitore, esclusi con evidenza esplicita; non sono righe dati.
Il centro di riciclo contiene 36 righe dei materiali ammessi, 5 degli esclusi e
10 dei veicoli. Il Written Statement contiene le altre tre tabelle, senza
intestazioni stampate: le etichette tecniche sono dichiarate e la prima riga è
conservata. Le 12 regioni pendenti diventano elementi tabellari completati;
715 elementi combinati, 708 non tabellari invariati, fonti originali nel bundle.

Confrontati note/unità, continuazione dei sacchi e di Mattresses, condizioni
Paint e associazioni di ammissione/prenotazione/limiti. Corpus immutato e replay
identico per contenuti, celle e identificativi. **347 test passati / 15 saltati**
(12 live, symlink Windows, due test corpus opt-in); accettazione fase 5 reale
passata separatamente. Ruff, wheel, 26 schemi e bundle validati; browser desktop
1440 px/mobile 390 px, 12 immagini e 387 overlay, filtri e link verificati.
Exit: 0 completato, 1 fallimenti/revisioni, 2 configurazione/scope/schema invalidi.

```powershell
$env:RUN_TABLE_CORPUS='1'
uv run --frozen pytest tests/ingestion/test_tables.py::test_real_tables_acceptance_and_repeatability -q
Remove-Item Env:RUN_TABLE_CORPUS
```

## Contratti tabellari

`TableBundle.source` conserva integralmente OcrBundle e il nativo a monte. Ogni
frammento riferisce l'elemento pendente; ogni cella fisica conserva bbox PDF,
linee/intervalli testuali, raw_text e valore. Ogni cella logica risolve gli ID
fisici, anche sulle continuazioni. I riferimenti coprono esattamente una volta
ogni carattere richiesto: l'intestazione OCR “Accepted Alternative” usa una
partizione annotata nelle due colonne. Intestazioni ripetute sono conservate
come fonti; le intestazioni tecniche hanno origine generated.

La griglia è validata contro le coordinate delle celle. Il bundle verifica
Markdown, elementi combinati, metadati/provenienza, note, contenuto e identificativi
non tabellari; cambia solo reading_order. Le note assorbite sono conservate con ID,
testo e riferimenti, senza duplicarle in prosa. Quando la struttura resta ambigua,
le linee vengono mantenute tra unassigned_sources e non si pubblicano righe finali.
Le revisioni OCR restano revisioni anche con griglia valida. I documenti completati
passano da partial a ok; gli errori a monte restano visibili.

La geometria viene ricalcolata dai file locali; si riusa la cache OCR verificata,
senza aggiungere una cache tabellare. Versioni OpenCV/NumPy/PyMuPDF, parametri,
PNG/hash e annotazioni/hash rimangono nel report. find_tables viene eseguito con
rotazione azzerata in memoria e poi ripristinata: nativo e griglia raster usano
punti PDF non ruotati. Nessun PDF viene salvato o modificato.

Riuso concettuale L13.7: serialise_table_to_markdown, con escape strutturale e
provenienza aggiunti. Rilevamento raster basato sul [tutorial ufficiale OpenCV 5](https://docs.opencv.org/5.0/tutorials/imgproc/morph_lines_detection/morph_lines_detection.html).

## Fase 6 — Pulizia, normalizzazione e metadati

La pipeline **0.5.0** aggiunge `normalize` dopo `extract-tables`. Elabora il
documento completo e poi applica il filtro pagina. Conserva il TableBundle
originale e produce un record per ogni elemento, inclusi quelli esclusi,
con ID, raw_text, geometrie, ordine e provenienza invariati.

```powershell
uv run --frozen python main.py documents normalize --open
uv run --frozen python main.py documents normalize --document bulky-items --page 2 --summary
uv run --frozen python main.py documents validate-normalized output/documents/normalized/all/normalization_bundle.json
uv run --frozen python main.py documents validate-records output/documents/normalized/all/records.json
uv run --frozen python main.py documents export-schemas
```

Sono disponibili `--document`, `--page` (richiede documento), `--dpi` 72–600,
`--no-render`, `--no-cache`, `--summary` e `--open`. La normalizzazione è
locale e riusa stack, modelli e cache esistenti. `--no-cache` forza l'OCR a monte;
`--no-render` omette anteprime salvate, conservando la geometria.
Exit **0** completato, **1** blocchi/revisioni, **2** configurazione/schema/scope invalidi.

NFC, terminatori di riga e spazi sono puliti con regole idempotenti. Gli a-capo
vengono uniti solo quando struttura e geometria confermano un paragrafo nella
stessa colonna. Elenchi, rubriche e titoli restano distinti. Intestazioni di
stampa, contatori e feedback diventano `excluded` con testo originale e motivo;
recapiti, moduli, responsabilità e informazioni dell'autorità sono preservati.
Nessuna soglia minima di testo, sintesi, traduzione o informazione esterna.

Le [annotazioni](../../../data/fife/normalization_annotations.json) fissano documento,
SHA-256, elemento o sezione, campo/cella, testo atteso, azione ed evidenza.
Nove revisioni coprono OCR/colonne/marker, sovrastampa, link protetto, etichette
senza contenuto e topic per sezione. Annotazioni obsolete/conflittuali o
riferimenti mancanti causano `needs_review`; gli stati upstream non migliorano
automaticamente. Ogni modifica registra prima/dopo, regola e annotazione.

`Element.metadata` eredita argomento, destinatari e ambito dal manifest,
con evidenza per ogni campo. Annotazioni della sezione esatta possono precisarli.
Lingua, autorità, date e versioni conservano le fonti documentate. I record
precedenti senza metadata rimangono validi; i chunk vengono controllati contro
i metadati effettivi di tutti gli elementi citati.

Le tabelle normalizzate sono separate dalle celle fisiche upstream; preservano
ID, associazioni, note, celle vuote `""`, `null`, Yes/No/N/A e intestazioni
tecniche dichiarate. Markdown rigenerato con il serializer esistente.
`validate-normalized` rigioca le trasformazioni e controlla registro, contenuti,
riferimenti, conteggi e stati.

Output `output/documents/normalized/<scope>/`: `records.json`,
`documents.jsonl`, `elements.jsonl`, `tables.jsonl`, `transformations.jsonl`,
`normalization_bundle.json`, `normalization_report.json`, `normalization.txt`,
`index.html` e `assets/`. La galleria mostra fonte, prima/dopo, modifiche,
esclusioni, metadati e provenienza; gli asset sono locali. Il log rimane integrale
con `--summary` e gli scope filtrati conservano `all/`.

Accettazione del 9 ottobre 2026: **12 documenti / 46 pagine / 715 elementi**,
**555 ok / 160 esclusi**, **7 tabelle / 119 righe / 387 celle fisiche upstream**,
1127 trasformazioni, PDF invariati e replay identico per contenuti/ID.
Verificati contatti/orari, Language Lines, tenants/homeowners, condizioni Paint,
limiti veicoli, note e continuazioni. **380 test passati / 16 saltati**;
accettazione reale opt-in passata separatamente. Ruff, 33 schemi, bundle/record
e wheel verificati; galleria desktop 1440/mobile 390 px, 63 immagini,
filtri, ricerca e link senza errori o overflow.

```powershell
$env:RUN_NORMALIZATION_CORPUS='1'
uv run --frozen pytest tests/ingestion/test_normalization.py::test_real_normalization_acceptance_and_repeatability -q
Remove-Item Env:RUN_NORMALIZATION_CORPUS
```

Il test reale usa `output/documents/tables/all/table_bundle.json` già verificato;
eseguire `extract-tables` se manca. Riuso adattato **L13.7**: pulizia e metadati
degli elementi, serializer tabellare. **L12.4**: controlli di qualità, fedeltà
e ripetibilità con replay. Il chunking è descritto nella fase seguente; deduplicazione,
baseline finale, export completo e RAG restano successivi.

## Fase 7 — Chunking

La pipeline `0.6.0` espone `documents chunk` e `validate-chunks`. Il primo
ricalcola la normalizzazione sul documento completo prima di applicare il filtro
pagina, poi crea chunk misurati con `tiktoken` 0.14.0 e `cl100k_base`.

```powershell
uv run --frozen python main.py documents chunk --open
uv run --frozen python main.py documents chunk --document bulky-items --page 2 --summary
uv run --frozen python main.py documents validate-chunks output/documents/chunks/all/chunking_bundle.json
uv run --frozen python main.py documents validate-records output/documents/chunks/all/records.json
uv run --frozen python main.py documents export-schemas
```

Configurazione: target 400, massimo 512. `text_same_section` riporta fino a
50 token dal contenuto nuovo precedente a ogni divisione per budget del gruppo
testuale, anche tra elementi distinti della stessa sezione. Preferisce frasi e
paragrafi completi, poi parole intere; riduce l'overlap per rispettare il massimo
senza troncare il contenuto nuovo. Il conteggio include contesto e overlap;
la provenienza cita gli elementi/pagine effettivamente ripetuti. L'overlap si
ferma a sezioni/metadati incompatibili, esclusioni e tabelle, senza propagarsi
a cascata. `text_fallback_same_section` conserva il replay dei bundle precedenti;
i report distinguono `chunk-1.1` e `chunk-1.0`. I gruppi conservano regole,
condizioni ed eccezioni vicine. Tabelle divise per righe intere, con intestazioni,
titolo e note necessari ripetuti; `source_row_ids` e le pagine delle celle
risalgono alle strutture fisiche. Nessuna riga viene troncata. Elementi esclusi
restano conteggiati; stati upstream non validi impediscono chunk utilizzabili.

Output `output/documents/chunks/<scope>/`: record, JSONL di documenti/elementi/
chunk, report, bundle, log e galleria statica. Il bundle conserva il
`NormalizationBundle` originale e replay deterministico; il report include
versioni/hash, distribuzione token, esclusioni, issue e hash PDF prima/dopo.
`ChunkingBundle`, `ChunkingReport` e `ChunkingIssue` portano l'export a 36 schemi.

Accettazione reale: 12 documenti, 46 pagine, 715 elementi; 555 chunkati e 160
esclusi. **171 chunk**, inclusi 11 chunk tabellari per tutte le 119 righe di
7 tabelle. Token: min 7, max 502 (limite 512), media 88,19; un chunk supera
il target 400. Tutti i documenti `ok`, nessuna issue, originali invariati.
Validati bundle e record. Galleria verificata con Edge a 1440/390 px: filtri,
ricerca e 564 link/ancore funzionano, senza overflow. Verifica dell'estensione:
392 test offline passati, 4 saltati e 12 live esclusi; Ruff/wheel riusciti,
bundle nuovo/legacy e record validi, 36 schemi esportati. I 160 gruppi testuali
entrano ciascuno in un chunk: nessun confine per budget e nessun overlap attivato
nel corpus attuale. Testi, 119 righe e 387 celle fisiche upstream invariati. Riuso adattato L13.7 per chunking strutturato e
L12.4 per controlli di metadati e ripetibilità; integrazione locale senza nuovi
modelli o servizi. Deduplicazione e baseline sono documentate nelle fasi 8 e 9;
l'export completo dei documenti e dei chunk resta alla fase 10.

## Fase 8 — Deduplicazione esatta, versioni e ripetibilità

La pipeline **0.7.0** aggiunge `documents deduplicate`: esegue automaticamente
le fasi precedenti usando la cache esistente, poi ricostruisce il risultato
corrente. Lavora su documenti completi; `--page` non è disponibile.

```powershell
uv run --frozen python main.py documents deduplicate --open
uv run --frozen python main.py documents deduplicate --document bulky-items --summary
uv run --frozen python main.py documents validate-deduplicated output/documents/deduplicated/all/deduplication_bundle.json
uv run --frozen python main.py documents validate-records output/documents/deduplicated/all/records.json
```

Supporta `--document`, `--dpi`, `--no-render`, `--no-cache`, `--summary` e
`--open`. Exit code **0** completato, **1** blocchi/revisioni, **2** configurazione,
schema o scope invalidi. Non modifica automaticamente il manifest.

Un PDF aggiuntivo è un alias soltanto se il suo SHA-256 coincide con una fonte
attesa presente e verificata. Il report conserva percorso, hash e documento
logico; la copia non viene estratta. Un alias non sostituisce una fonte
mancante. File aggiuntivi diversi/illeggibili e fonti modificate bloccano il
corpus: prima di accettare una nuova versione occorre aggiornare esplicitamente
manifest e annotazioni coinvolte.

La chiave di deduplicazione comprende `content_hash` del testo finale esatto,
documento/versione, sezione e percorso, argomento, destinatari, ambito, lingua e
tipo; per le tabelle anche `source_row_ids`. Conserva il primo chunk nell'ordine
della fase 7 e registra gli altri ID in `duplicates`. Non cambia il testo e non
elimina sottostringhe o righe distinte. `DeduplicationBundle` conserva l'intero
`ChunkingBundle`; documenti/elementi restano invariati e tutte le provenienze
si risolvono nel bundle sorgente. Overlap intenzionale e contesto ripetuto
restano presenti: una traccia opzionale generata dal chunker misura soltanto
il testo effettivamente sovrapposto, con ID, fonti e token separati dai duplicati.

Artefatti in `output/documents/deduplicated/<scope>/`: `records.json`,
`documents.jsonl`, `elements.jsonl`, `chunks.jsonl`, `deduplication_bundle.json`,
`deduplication_report.json`, `registry.json`, `deduplication.txt`, `index.html`.
La galleria mostra chunk, metadati, alias e link a tutte le provenienze. I file
correnti vengono riscritti integralmente. `registry.json` è l'ultimo registro
valido dello scope: con upstream incompleto si salvano diagnostica e chunk
vuoti, senza avanzarlo. Consultare sempre anche lo stato del report corrente.

Il registro usa `document_version = sha256:<PDF>` e `corpus_version` del
manifest. Confronta aggiunti, modificati, rimossi, rielaborati (stesso PDF,
risultato diverso) e invariati. Il primo avvio considera i documenti aggiunti;
un documento rimosso dal manifest aggiornato non conserva vecchi chunk.
Fingerprint e identità escludono i timestamp di esecuzione/acquisizione.
Il bundle incorpora il registro precedente: il validatore ripete chiavi,
provenienze, overlap, metriche e differenze senza leggere registri dal disco.

Accettazione reale del 9 ottobre 2026: **12 documenti, 46 pagine, 715 elementi,
171 chunk, 7 tabelle, 119 righe, 387 celle fisiche upstream**; zero duplicati
rimossi e PDF invariati. Le riesecuzioni conservano fingerprint, contenuti e ID;
i 12 documenti risultano invariati. Nessun overlap si attiva sul corpus attuale.
Verificati duplicati/overlap reali generati su PDF sintetici, alias, contesti
incompatibili, aggiornamento esplicito del manifest, riferimenti mancanti,
replay alterato e conservazione del registro dopo errori upstream.

**417 test offline passati**, 4 skip e 12 live esclusi; Ruff, bundle/record,
compatibilità legacy, **40 schemi esportati** e build wheel offline riusciti.
Galleria a 1440/390 px: filtri/ricerca corretti, 178 link/ancore validi, nessun
overflow orizzontale; 63 immagini della galleria normalizzata ancora leggibili.
Riuso adattato **L12.3** per SHA-256/versioni, **L13.5** per confronto fra versioni
correnti e **L13.6/L13.8** per deduplicazione esatta e verificabilità. Nessuna
nuova dipendenza, database, similarità semantica o archivio storico completo.
L'export completo appartiene alla fase 10; RAG successivo.

## Fase 9 — Verifica della fedeltà e baseline di qualità

La fase 9 misura se la pipeline ha conservato informazioni e relazioni presenti
nei PDF. Un'elaborazione conclusa senza errori tecnici non basta: i controlli
confrontano risultati normalizzati e chunk con 20 casi di evidenza verificati
sulle fonti, inclusi recapiti/orari, OCR, responsabilità, reclami e associazioni
tra celle e note tabellari.

```powershell
uv run --frozen python main.py documents quality
uv run --frozen python main.py documents quality --no-cache
uv run --frozen python main.py documents quality --set-baseline
uv run --frozen python main.py documents validate-quality output/documents/quality/all/quality_report.json
```

`quality` lavora sempre sull'intero corpus e ricostruisce la pipeline fino alla
fase 8. Riutilizza la cache per impostazione predefinita; `--no-cache` forza una
nuova elaborazione. Valida l'inventario dei PDF originali, esegue gli step
upstream, poi confronta testi, righe/celle e chunk con i casi di evidenza. Non
esegue l'export completo previsto dalla fase 10.

I controlli riportano `passed`, `failed`, `not_run` o `not_applicable`. Un
controllo non eseguito non conta come superato. Ogni anomalia indica la fase e,
quando disponibile, documento, percorso, pagina, elemento o chunk e motivo.
L'esito accettato richiede tutti i 12 PDF e le 46 pagine attesi, originali
immutati, nessun errore informativo irrisolto, riferimenti e metadati validi per
tutti i chunk utilizzabili, righe tabellari coperte, budget token rispettato,
nessun duplicato esatto accidentale e tutti i casi di evidenza superati. Un
corpus vuoto produce un esito bloccante e lascia le verifiche successive come
`not_run`.

`quality_report.json` registra esiti, problemi localizzati, hash/configurazione
e fingerprint. `quality.txt` fornisce il riepilogo leggibile. `baseline.json`
registra i denominatori e le metriche: conteggi di documenti/pagine e route,
stati ed esclusioni per motivo, copertura e anomalie per elemento, chunk per
documento, distribuzione/minimo/massimo/media dei token, copertura dei metadati,
duplicati e risultati dei casi di evidenza. Ogni confronto usa scope, corpus,
versione pipeline, configurazione e hash delle fonti; le variazioni a parità di
input/configurazione richiedono revisione. La baseline iniziale viene scritta
solo con un report accettato. Una baseline esistente resta invariata salvo
`--set-baseline`, che la sostituisce solo dopo un nuovo esito accettato.

`validate-quality` controlla fingerprint e schema del report, hash e pagine dei
casi contro il manifest e inventario corrente; rivalida il bundle autosufficiente
`deduplicated/all/deduplication_bundle.json` e ricalcola i controlli di qualità.
Riusa il replay delle fasi precedenti, senza inferenza OCR. Lo stato attuale
dell'implementazione e i dettagli dei contratti sono in [`.mex/context/quality.md`](../../../.mex/context/quality.md)
e [`.mex/ROUTER.md`](../../../.mex/ROUTER.md). Accettazione verificata sul corpus:
12 PDF / 46 pagine, 555/555 elementi coperti, 171 chunk validi, 119 righe
tabellari e 20/20 casi superati. La riesecuzione comparabile conserva contenuti,
metriche e baseline; il validatore offline restituisce zero problemi.

## Fase 10 — Export completo

```powershell
uv sync --frozen
uv run --frozen python main.py documents prepare-ocr
uv run --frozen python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
uv run --frozen python main.py documents export
uv run --frozen python main.py documents export --document bulky-items
uv run --frozen python main.py documents validate-export output/documents/exports/all/current.json
uv run --frozen python main.py documents validate-export output/documents/exports/all/current.json --check-sources
```

Per directory OneDrive che rifiutano gli hardlink, installare con
`uv sync --frozen --link-mode=copy`. La prima installazione, preparazione OCR e
preparazione del tokenizer possono richiedere rete; i controlli sull'export
salvato funzionano offline con l'ambiente già installato.

`export` esegue la pipeline completa usando la cache, con `--no-cache` per
forzare l'OCR. `--document` seleziona una fonte intera: gli altri PDF previsti
possono essere assenti; quelli presenti sono riconosciuti senza essere
estratti. File estranei al manifest restano bloccanti. Non è disponibile un
filtro pagina. Corpus e scope sconosciuti o invalidi non vengono accettati.

La suite generale resta di 20 casi. `quality_document_evidence.json` aggiunge
cinque casi verificati sulle pagine originali per booking, housing repairs,
make complaint, road maintenance e street lighting. Le esecuzioni per documento
usano soltanto i casi pertinenti, con denominatori e baseline del proprio scope.

Ogni tentativo ha una cartella distinta:
`output/documents/exports/<all|document_id>/runs/<run_id>/`. Contiene
`manifest.json`, `records.json`, i tre JSONL di documenti/elementi/chunk,
`quality_report.json`, `quality.txt`, `quality_evidence.json`, `baseline.json`
quando disponibile, `deduplication_bundle.json`, `schemas/`, `tokenizer-cache/`
e README. Il bundle conserva inventario delle pagine, tabelle/celle/righe,
esclusioni e input intermedi; gli elementi diagnostici restano tracciati e
i JSONL dei chunk contengono soltanto quelli utilizzabili. I PDF sono
distribuiti separatamente. I percorsi work sono tracce dell'elaborazione;
gli input necessari al replay sono incorporati nel bundle.

Prima della pubblicazione i file vengono riaperti, confrontati tramite hash,
schemi, riferimenti e replay. Gli hash dei PDF/alias sono verificati ancora
prima di sostituire atomicamente `exports/<scope>/current.json`. Un fallimento
conserva il puntatore e la baseline precedenti; la nuova cartella contiene
report bloccanti oppure `failure.json` per interruzioni/errori operativi.
Le cartelle precedenti vengono conservate. Ordinamento e identificativi restano
deterministici; timestamp e identificativo dell'esecuzione possono cambiare.

Il primo export del corpus usa la baseline della fase 9, se disponibile.
Successivamente la baseline di export è quella indicata dal puntatore corrente;
per un documento è sempre autonoma. La prima accettazione la crea se manca.
La sostituzione richiede `export --set-baseline` e un risultato accettato.
Il manifest conserva la baseline usata nel confronto; il cambio del puntatore
attiva insieme il nuovo export e la sua baseline. `quality` mantiene la propria
baseline diagnostica separata. La comparabilità considera scope, fonti,
configurazione, pipeline e casi di evidenza; variazioni inspiegate bloccano.

`validate-export` accetta un `current.json` oppure una cartella di esecuzione,
anche con percorso assoluto. Usa esclusivamente configurazione, manifest,
evidenze e cache del tokenizer salvati: si può spostare la cartella e verificare
senza PDF, OCR, cache globale, `.env` o rete. `--check-sources` controlla anche
i PDF/alias con i percorsi salvati, relativi a `--root`. Il validatore ricalcola
qualità e baseline di confronto e confronta JSON, JSONL e bundle. Hash mancanti,
tabelle perse, riferimenti orfani, metadati incoerenti e schemi alterati falliscono.
Il tokenizer locale è verificato prima del replay: cache assente/corrotta
produce un errore senza scaricare dati.

Exit: **0** accettato, **1** qualità/controlli falliti o errore operativo,
**2** configurazione, argomenti o schema invalidi. Le annotazioni e il manifest
non si aggiornano implicitamente; le fonti restano immutabili.

Accettazione reale: **12 PDF, 46 pagine, 715 elementi, 171 chunk,
555/555 elementi coperti, 119 righe tabellari e 20/20 evidenze**. I 12 export
per documento passano i propri casi, inclusi i cinque aggiuntivi. Test sintetici
coprono riesecuzione, baseline, fallimenti, interruzione della pubblicazione,
file/JSONL/schemi alterati, tabella persa e fonte modificata durante l'elaborazione.
Il replay è provato in un processo nuovo con rete e import dei motori bloccati.
Suite ingestion: 367 test passati e quattro skip; dopo gli ultimi affinamenti,
45 controlli mirati passati. Ruff pulito, 45 schemi e wheel offline validi.
Copia pulita installata dal lockfile con --link-mode=copy: un solo PDF presente,
export e verifica delle fonti accettati. Riesecuzione corpus: fingerprint,
contenuti e baseline invariati; validatore con --check-sources senza problemi.

Riuso L12.3/L13.2/L13.6/L13.7/L13.8 con gli stessi contratti e dipendenze.
La pagina didattica e il pacchetto iniziale degli studenti derivano da questa
soluzione verificata; embedding e RAG sono successivi.

## Revisione delle aree non leggibili negli upload

Per gli upload, un'immagine senza testo OCR o con OCR fallito genera un'area da
revisionare; una pagina senza alcun testo e senza area immagine già segnalata
usa l'intera pagina. L'interfaccia propone una revisione per ogni area, con
anteprima e pagina intera. Le decisioni `needed` e `not_needed` sono salvate
separatamente dagli artefatti di estrazione, legate a hash del PDF, pagina,
coordinate e motivo. Chiudere la finestra lascia le aree non risolte. Si può
riaprire la revisione caricando nuovamente lo stesso PDF, riconosciuto come
duplicato, e usando il pulsante di revisione.

Per `needed`, descrizione o trascrizione sono obbligatorie; le note sono
facoltative. I campi vengono distinti nel testo indicizzato e il chunk rimane
`review_required` con motivo `operator_supplied_content` e riferimento all'area.
Una descrizione non prova i dati della zona. `not_needed` non crea chunk manuali.
Ogni modifica aggiorna l'indice dell'intero documento; in caso di errore la
scelta rimane salvata, l'indice viene marcato non pronto e si può ritentare
salvando la scelta. Le aree che la pipeline non rileva non possono essere
proposte automaticamente per la revisione.

Un nuovo upload con più di 3 aree non leggibili viene rifiutato prima
dell'indicizzazione: il messaggio mostra quantità e limite e la copia temporanea
del nuovo documento viene rimossa. Il limite è inclusivo (3 aree sono ancora
revisionabili) e può essere configurato tramite `MAX_UNREADABLE_REGIONS`, intero
non negativo. La soglia conta le aree rilevate, non i chunk testuali incerti.

### Qualità degli upload e aree non leggibili

`uv run --frozen python -m final_workshop.ingestion.ingestion_quality.upload_quality` genera un
report JSON e testuale in una cartella `StdForQuality_RAG/results/run-*/`. Le annotazioni opzionali
`unreadable_regions` in `StdForQuality_RAG/quality/references.json` definiscono pagina e
bbox attese: solo i documenti annotati entrano nei conteggi di rilevamento e
falsi positivi. Il report separa aree riconosciute, mancate e non valutabili,
controlla la propagazione dell'incertezza tabellare nei chunk e riporta il
confronto fra stato atteso ed effettivo quando annotato. Il confronto con un
report precedente richiede anche lo stesso limite delle aree e configurazione.

Gli esempi sintetici in `StdForQuality_RAG/documents/unreadable/` hanno una, tre o quattro pagine
senza testo; il quarto verifica il rifiuto prima della revisione. Simulano
l'assenza di testo, non l'accuratezza su immagini illeggibili. Poiché il rifiuto
elimina gli artefatti, le singole coordinate delle quattro aree non sono
valutabili nel report e risultano `not_run`; si verificano separatamente numero
ed esito del rifiuto. Un'esecuzione con controlli non eseguiti non viene
indicata come completa né crea automaticamente una baseline.

Le prove automatiche in `tests/ingestion/test_unreadable_review.py` e
`tests/test_rag_integration.py` coprono revisione, indicizzazione, provenienza,
anteprima e ripetizione dopo errore. I controlli delle API e l'LLM simulato non
sostituiscono una prova dell'interfaccia in un browser o una valutazione delle
risposte di un modello reale.

Il report degli upload controlla anche embedding e indicizzazione per PDF in
uno SQLite isolato. Ogni cartella `StdForQuality_RAG/results/run-*/` contiene i riepiloghi
`aggregate_results.txt` e `non_aggregate_results.txt` e i dettagli completi. Le
run precedenti rimangono conservate. Per evitare chiamate al
provider embedding usare `--skip-indexing`: le relative metriche verranno
segnate come non eseguite, non come superate.
