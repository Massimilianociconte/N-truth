# Changelog

Tutte le modifiche rilevanti sono registrate in questo file. Il progetto segue
[Semantic Versioning](https://semver.org/) per codice, schema, grafo, parser, ruleset e
ontologia; queste versioni possono avanzare indipendentemente.

## [Unreleased]

### 2026-12-02 — strumenti per il ricercatore: potenza completa, piano in vivo, controllo degli articoli, interfaccia in linguaggio semplice

Nessun file vincolato toccato (schemi, teoria, ruleset, ontologia, contratti,
pin del valutatore); validazione scientifica sempre `not_performed`, uscite
sempre candidate e `HANDOFF_ONLY`.

#### Added

- **Potenza** (`packages/ntruth/power/`): modalita sensibilita (effetto minimo
  rilevabile con N dato), post hoc e compromesso; famiglie correlazione (r
  esatta), ANCOVA, ANOVA a misure ripetute (within, between, interazione;
  convenzione G*Power 3.1), Wilcoxon-Mann-Whitney e signed-rank (A.R.E.),
  log-rank (Schoenfeld); aiuti per l'effetto (d da medie e SD, Hedges g, d da t,
  dz, f, f2, w, r-d, SD conservativa da pilota secondo Browne 1995); curve di
  potenza; testo di giustificazione per comitato etico o finanziamento (IT/EN);
  facciata semplice senza ID interni con gli stessi gate. CLI `ntruth power
  calc|sensitivity|posthoc|compromise|curve|effect-size`, API
  `/v1/power/calculate|effect-size|curve|justification`. Riferimenti calcolati
  in modo indipendente (scipy e simulazione del test reale) in
  `scripts/verify_power_reference.py`.
- **Controllo degli articoli** (`packages/ntruth/forensics/`): statistiche in
  didascalie e tabelle, ricalcolo di t e ANOVA da medie, SD/SEM e n,
  percentuali contro n, GRIM solo per dati interi dichiarati, ausilio ARRIVE 2.0
  Essential 10 (mai un giudizio di conformita). `ntruth check-stats` esteso,
  API `/v1/forensics/*`.
- **Piano in vivo** (`packages/ntruth/prospective/in_vivo.py`): animale
  singolo, madre trattata con cuccioli misurati, gabbia; unita dichiarate e non
  derivate, sample sheet, randomizzazione con seme delle unita di allocazione,
  Methods controllati, collegamento a potenza e subsampling. CLI `ntruth
  plan-in-vivo`, API `/v1/prospective/in-vivo/plan`.
- **Desktop**: strumenti Potenza (con curva SVG e testo per il comitato), Piano
  in vivo e Controlla un articolo, utilizzabili senza progetto aperto; lingua
  iniziale dal browser (ADR-0020, PROVISIONAL); testi in linguaggio semplice
  con i valori tipati in "Dettagli tecnici" (ADR-0018 rispettato).
- `ntruth power plan` e `plan-sim` stampano anche il totale da arruolare con il
  dropout.

#### Fixed

- La procedura guidata per colture cellulari etichettava come
  `simple_cell_culture` un disegno con unita in vivo (madre, nidiata, gabbia):
  ora lo blocca con un messaggio semplice e rimanda al piano in vivo.
- `reporting/safe_methods.py`: "randomised", "blinded", "masked" e conteggi
  scritti in parole passavano senza fatti che li sostenessero; i riferimenti ora
  devono risolversi nel record. La bozza dei Methods della procedura guidata
  passa da questi controlli ed e strutturata in paragrafi.
- Parser DOCX: didascalie di tabelle e figure riconosciute, intestazioni uniche.

### 2026-10-02 — dati e build prima di E21: offset X-WLP, span WLP, lane Colab per variante

Correzioni ai dati senza training, trovate analizzando gli errori di `e20-base`.
Dettagli in `training/plans/FAST_EXTRACTOR_PLAN.md` sezione 10.6.

| | |
|---|---|
| Build E21 rifatto | 19 709 esempi di training (con i pesi 23 003); conteggi 2 167, relazioni 2 152; X-WLP 497 finestre, 13 scartate; tokenizzazione identica; dev estratto di nuovo con un generatore per fonte, `e20-base` da rivalutare |
| Colab | training e selezione dei checkpoint su GPU, cartella pronta per Drive (230 MB); sul Mac solo il test |

#### Fixed

- **X-WLP: menzioni spostate** (`fast_sources.xwlp_examples`). Le frasi del
  grafo hanno gli spazi normalizzati, ma gli offset in caratteri contano quelli
  del testo WLP originale: dove una riga aveva spazi finali o doppi, gli span
  scivolavano in avanti ("eagent I " per "Reagent I"). Nei build E20 ed E21 il
  32% delle menzioni degli eventi X-WLP di sviluppo e il 25% delle relazioni
  erano pezzi di parola; nel training 1 093 stringhe su 10 642 negli eventi
  tipizzati. Ora ogni nodo si ancora alle parole (`word_spans`, verificate con
  il `display_name` del nodo) e solo in subordine all'offset, se coincide con il
  nome, poi all'unica occorrenza del nome vicina all'offset (`xwlp_node_spans`):
  99,8% dei nodi ancorati; una finestra con un nodo non ancorato esce dal build
  e si conta (`manifest.sources.xwlp.alignment`; il build si ferma oltre il 5%).
  Sull'archivio: 497 finestre, 13 scartate (2,5%), menzioni pezzi di parola 0,2%.
- **WLP: bordi degli span** (`tidy_span` in `parse_brat`): niente spazi o
  spazi indivisibili ai bordi, parola intera quando l'annotazione perde una o
  due lettere ("cell pelle", "supernatan", "ysate"). Mai fra cifre e lettere
  ("10mM" resta due parole).
- **Checkpoint E21 a fine accumulo** (`sweep_fast_extract.config_for`):
  `save_every` era `iters // 8` (2463 e 2875), non multiplo di
  `grad_accumulation_steps` 8; mlx-lm lo accetta, la replica PyTorch di Colab no
  (un checkpoint a meta accumulo non si riprende esattamente) e il primo training
  su Colab si fermava prima della prima iterazione. Ora si arrotonda per difetto
  a un multiplo dell'accumulo (2456 e 2872, sempre 8 checkpoint);
  `prepare_lane.py` rifiuta sul Mac una config con lo stesso problema. Le config
  E20 restano quelle con cui `e20-base` e stato allenato.
- **Selezione su Colab solo a training finito**: il notebook controlla
  `adapters.safetensors` finale, cosi non sceglie fra i soli checkpoint gia
  scritti se lanciato in parallelo al training.

#### Added

- **Integrita dei gold nel build** (`fast_sources.gold_integrity`,
  `manifest.gold_integrity`): menzioni assenti dal passaggio o pezzi di parola,
  per fonte e task, su training e valutazione; il riepilogo del build elenca le
  fonti sopra il 2%.
- **`composite_real`** nei report di `eval_fast_extract.py` e nel riepilogo
  dello sweep: lo stesso composito senza i casi scritti dal progetto (P0, saturo,
  e B4, che annota solo l'unita sperimentale). Misura in piu, mai selezione;
  fissata prima dei risultati E21. `e20-base` sul dev E20: 0,795 (composito 0,829).
- **Selezione dei checkpoint su Colab**: `eval_fast_extract.py --backend torch`
  (`training/colab/torch_infer.py`: stessa valutazione, generazione PyTorch),
  `prepare_selection.py` e `fast_extract_select_colab.ipynb` (equivalenza con il
  Mac, riferimento `e20-base`, selezione con ripresa); istruzioni in
  `training/colab/LEGGIMI-drive.md`. Il notebook di training sceglie la lane
  dalla variante.
- **Notebook Colab che si chiudono da soli** (`AUTO_DISCONNECT = True`): a fine
  lavoro, o se il training o la valutazione si fermano per un errore, chiudono
  Drive e il runtime (`google.colab.runtime.unassign`); log e risultati restano
  su Drive. GPU predefinita nei metadati: L4 per il training, A100 per la
  selezione (prima Colab assegnava la T4, rifiutata dal controllo bf16). Tempi
  misurati nelle istruzioni.
- **Campione di sviluppo indipendente per fonte** (`build_fast_extract.dev_rng`):
  una correzione a una fonte non cambia piu il dev delle altre.
- **Lane Colab per variante** (`training/colab/prepare_lane.py --variant`,
  `--silver-attribution` ripetibile): una cartella per variante dello sweep con
  la sua config e l'attribuzione di ogni silver; notebook non piu legato a E18.
  `finalize_e21.sh` calcola l'impronta della tokenizzazione anche del build con
  i pesi per compito.

### 2026-09-30 (seconda parte) — linee guida v1.4 sui silver, terzo giro mirato, E21

Il proprietario ha chiesto di portare al massimo tecnico e qualitativo tutto il
dataset annotato e annotabile, senza revisione umana. Dettagli in
`training/plans/SILVER_METHODS_PLAN.md` sezione 7 e
`training/plans/FAST_EXTRACTOR_PLAN.md` sezione 10.5.

| | |
|---|---|
| Revisione v1.4 (doppia + adjudication) | conteggi 218 ordini, relazioni 256, unita 56, fasi 32; secondo giro relazioni 203 |
| Accordo fra le due passate | conteggi 79%, relazioni 90%, unita 93%, fasi 81%; secondo giro: 123 conferme su 203, 62 accordi, 15 contese |
| Silver riconciliati v1.4 | primo 1 250 passaggi, mirato 636; 0 contese aperte, 0 errori di validazione |
| Terzo giro mirato | 393 passaggi (7 bloccati dal classificatore e tolti), due passate e adjudication, 0 contese aperte; accordo F1 unita 0,960, conteggi 0,933, relazioni 0,914, quantita 0,947; 999 conteggi con fase |
| `e20-base` (dev) | checkpoint finale scelto, composito 0,829 (base 0,362): conteggi 0,906, entita 0,818, eventi 0,762, quantita 0,911, relazioni 0,632; test non eseguito |
| Audit del rumore (`e20-base`) | 344 candidati + 9 incoerenze conteggio/unita: 352 ordini, 290 confermati, 55 cambiati (14 per adjudication), 5 illeggibili; 0 contese aperte |
| Build E21 | 19 704 esempi di training (E20: 18 253), 11,6 M token; con i pesi per compito 22 987; dev di selezione e valutazioni non silver identici a E20 |

#### Added

- **Linee guida v1.4** (`training/silver/GUIDELINES.md`): unita `""` come
  astensione per i conteggi con unita non detta o fuori inventario; parole di
  legame nuove ("to a/each", "consisting of", "containing", "belonging to",
  "each" finale, "for/in each" come "per", assegnati o trasferiti a un
  contenitore, "converted into", "removed from" diviso fra materiale e
  organismi); dati non sono materiale; strumenti mai contenitori; bordi delle
  quantita; medie e mediane non sono conteggi; tre regole di fase.
- **Uniformazione `silver-normalize/1.4`** (possessivi, `n = X`, "between",
  trattino e unita prima del numero, "old" nelle eta, medie non conteggi) e
  `TaskSpec.count_unit_optional` (unita `""` nello schema e nel prompt solo per
  gli esempi v1.4; E20 identico).
- **`training/silver/v14_orders.py`**: ordini di revisione mirati (`counts`,
  `relations`, `relations2`, `units`, `stages`, `audit-*`), controllo, unione
  delle due passate e seconda passata condizionata (`second`: la seconda
  lettura solo dove la prima cambia un valore gia deciso).
- **`training/silver/noise_audit.py`**: esempi di training del silver dove
  l'adapter e l'etichetta divergono, candidati alla revisione doppia.
- **Terzo giro mirato** (profilo `targeted2`, fonte `silver_targeted2`):
  organoidi, colture primarie, passaggi e scongelamenti, pannelli di linee,
  corse e librerie, coorti umane, lotti, pool, oggetti e piastre per unita.
- `sweep_fast_extract.py --experiment e21`; `training/silver/finalize_e21.sh`.
- **Linee guida v1.5**: corsie di sequenziamento e flow cell non sono unita ne
  conteggi; colonie di un isolato microbico non sono unita; nome descrittivo
  accanto a una linea nominata non e un'unita a parte; "reverse transcribed /
  fragmented / digested / dissociated / differentiated into" danno
  `derived_from`; "or more" dopo il numero fuori dall'unita (uniformazione
  `silver-normalize/1.5`). Lo schema non cambia: l'unita `""` vale per v1.4 e
  v1.5 (`COUNT_UNIT_OPTIONAL_GUIDELINES`).
- **`training/silver/consistency_candidates.py`**: passaggi dei silver toccati
  dai chiarimenti v1.5 e conteggi la cui unita contraddice il task delle unita
  (`--rules`); ordini `consistency-*` in `v14_orders.py`, `--candidates`
  ripetibile. Giro di coerenza: 62 ordini, 49 etichette cambiate, 4
  adjudication.

#### Fixed

- `write_run_manifest.py` legge la config YAML di MLX-LM (prima solo JSON: il
  lancio si fermava dopo la selezione, senza `run-manifest.json`).

#### Changed

- `eval_fast_extract.py --resume` (solo dev): riusa il `report.json` di un
  candidato quando la sua impronta (`fingerprint.json`: pesi dell'adapter, file di
  valutazione, impostazioni di generazione) coincide; ogni valutazione dev scrive
  l'impronta. `launch_fast_extract.sh` non rifa ne sovrascrive un training gia
  completo (pesi finali e "Saved final weights" nel log) e riprende la selezione
  con `--resume`: una selezione interrotta riparte senza perdere i checkpoint gia
  valutati.
- `v14_orders.py`: i giri successivi alla v1.4 scrivono in `review-v15-1-*`
  (coerenza) e `review-v15-2-*` (audit), cosi `reconcile.py`, che applica i giri
  in ordine di nome, li mette dopo i giri v1.4 invece che prima.
- Lo sweep E20 si e interrotto a 1 200 iterazioni (processo scomparso senza
  errori, probabile pressione di memoria). Su E20 gira solo `e20-base`
  (riferimento v1.3 e modello per l'audit del rumore); le tre varianti girano
  sui dati E21.
- `e20-base` si e fermato di nuovo a 900 iterazioni (Mac in stop a batteria) ed
  e ripartito da zero con `caffeinate`; serve il Mac acceso e alla corrente.

### 2026-09-30 — silver mirato completato, build E20, varianti avviate

Seguito della terza parte del 29 settembre. Dettagli in
`training/plans/SILVER_METHODS_PLAN.md` sezione 6.3 e
`training/plans/FAST_EXTRACTOR_PLAN.md` sezione 10.4.

| | |
|---|---|
| Silver mirato | 636 passaggi (14 bloccati dal classificatore di sicurezza e tolti), due passate e adjudication, 0 contese aperte |
| Accordo prima dell'adjudication (F1) | unita 0,967; conteggi 0,954; relazioni 0,940; quantita 0,937 |
| Conteggi del silver mirato | 1 314, tutti con fase; gabbie 41, cucciolate 33, lotti 27, pool 19, coorti 14 (nel primo silver: gabbie 3, coorti 1, lotti 2) |
| Build E20 | 18 253 esempi di training (E18: 12 790), 10,5 M token; con i pesi per compito 20 725 |

#### Fixed

- `numbers_in` legge anche il prefisso di un numero con le migliaia separate da
  spazi ("2 885 293T cells": 2 885 cellule della linea 293T).

### 2026-09-29 (terza parte) — dati di training dell'estrattore rapido: v1.3, fasi dei conteggi, silver mirato

Il proprietario ha chiesto di portare il training di MiniCPM5-2B al massimo senza
revisione umana. Il limite era nei dati per conteggi, unita e relazioni: il
lavoro e soprattutto sui dati. Piani: `training/plans/SILVER_METHODS_PLAN.md`
sezione 6, `training/plans/FAST_EXTRACTOR_PLAN.md` sezione 10.

#### Added

- **Fase del ciclo di vita dei conteggi.** `TaskSpec.count_stages` chiede per
  ogni conteggio la fase (pianificato, allocato, trattato, osservato, escluso,
  analizzato, o vuota), dal vocabolario chiuso del registro canonico. Solo gli
  esempi che la annotano la chiedono: P0, B4 ed E18 restano identici. Il
  punteggio aggiunge `with_stage` senza cambiare l'F1 principale dei conteggi.
- **Linee guida v1.3** (`training/silver/GUIDELINES.md`): regola della testa per
  le unita (modificatori, nomi a due sostantivi, organismi davanti a un'unita,
  "HeLa cells"), lacune dell'inventario (covate, vasche, recipienti di coltura),
  fase dei conteggi con regole per i casi ricorrenti, convenzioni delle
  relazioni ("per", barra, "cut into", fornitori, collocamento), nessuna entita
  per i parametri di un passo.
- **Uniformazione deterministica** (`silver_methods.normalize_final`,
  `reconcile.py --normalize`), controllata a campione regola per regola.
- **Fasi sul silver gia annotato** (`training/silver/stage_orders.py`): ordini di
  lavoro con impronta dei conteggi, due passate, adjudication e revisioni di
  coerenza (`reconcile.py --stages`).
- **Silver mirato**: profilo `targeted` di `harvest_methods.py` (15 strati sui
  costrutti rari, esclusione delle raccolte precedenti, attese crescenti sugli
  errori di Europe PMC) e di `select_passages.py` (costrutti rari prima,
  negativi difficili); `check_batch.py --stages` e `--allow-missing`.
- **Build E20**: `--silver` ripetibile (fonte `silver_targeted` per il silver
  mirato) e `--silver-upsample TASK=K`; `training/silver/finalize_e20.sh`.
- **Decodifica vincolata** (`ntruth/training/constrained.py`,
  `eval_fast_extract.py --constrained`): JSON dello schema del task, vocabolari
  chiusi, stringhe copiate dal passaggio con la normalizzazione della metrica,
  blocco Markdown facoltativo, freno sulle ripetizioni.
- **Varianti di training** (`training/scripts/sweep_fast_extract.py`): tre
  varianti fissate prima dei risultati e confrontate sullo stesso sviluppo.

#### Fixed

- Il generatore P0 dipendeva da `PYTHONHASHSEED` (famiglie estratte da un set):
  ora l'ordine e quello del mescolamento. Lo snapshot salvato resta l'asset di
  E18; il build senza silver e ancora identico byte per byte a E18.

### 2026-09-29 (seconda parte) — sezioni dei PDF: legende, sommario, statistica

Stesso banco e stessa divisione sviluppo/controllo della prima parte
(`docs/pdf-layout.md`). Controllo: 412 PDF, misurati una volta a fine lavoro.

| Controllo, 412 PDF | prima | dopo |
|---|---|---|
| Precisione del testo Metodi | 0.905 | 0.937 |
| Richiamo del testo Metodi | 0.924 | 0.919 |
| F1 medio del testo Metodi | 0.905 | 0.918 |
| Articoli con F1 ≥ 0.8 | 366 | 371 |
| Sommario riconosciuto | non misurato | 392 (F1 0.79) |
| Sottosezione statistica trovata | non misurato | 287 su 299 |
| Legende lette come sezione propria | 0 | 2 339 |

Sullo sviluppo (444 PDF) il sommario passa da 256 articoli (F1 0.47) a 432
(F1 0.84) e la sottosezione statistica da 272 a 313 su 325.

#### Changed

- **Didascalie.** Ogni didascalia di figura o tabella diventa una sezione propria
  (`figure_legend`, `table_caption`); il testo che segue riprende la sezione
  interrotta con lo stesso ruolo.
  - Prima una legenda prendeva il ruolo della pagina in cui cadeva: circa 900
    su 2 700 stavano in Discussione o Bibliografia e i loro n per gruppo non
    venivano letti.
  - Una figura fra due pagine o colonne spezzava la frase del testo corrente
    (1 672 didascalie su 2 711). Ora la frase si ricompone e la didascalia
    viene dopo.
  - Una didascalia in corpo minore non ingloba più il testo della pagina o della
    colonna successiva.
  - "Figure 3 shows ..." in tondo resta testo corrente. L'etichetta su riga
    propria si unisce alla legenda.
- **Sommario.**
  - I titoli di un sommario strutturato ("Methods:", "Results:") non sono più
    sezioni dell'articolo: si riconoscono perché si ripetono dopo, in sezioni
    lunghe.
  - Il sommario senza titolo è il primo paragrafo lungo, in frasi e senza
    affiliazioni, prima delle grandi sezioni.
- **Statistica.** "Data analysis", "Statistical procedures" e "Analisi dei
  dati" sono sottosezioni statistiche. I titoli in linea senza grassetto
  dichiarato ("Statistical Analysis. Data were ...") e quelli in cima a una
  colonna senza rientro vengono riconosciuti.
- **Testo più pulito.**
  - Apici di citazione e pedici su riga propria tornano nella riga del testo.
  - Le testatine si riconoscono dalle lettere, anche con numeri di pagina
    alterni o errori di OCR.
  - Copyright, DOI e indirizzi web a piè della prima pagina non spezzano più
    la frase.
  - Il simbolo "■" dei titoli ACS non impedisce la classificazione.
- Un sottotitolo dei Metodi prima dell'Introduzione o del titolo "Methods"
  (per esempio "Subjects:" nel sommario) non apre i Metodi. Un corsivo apre un
  titolo in linea solo se è un titolo di sezione vero: in bibliografia le riviste
  in corsivo non diventano titoli.
- `PARSER_VERSION` 0.5.0. Gli snapshot golden cambiano solo per la versione del
  parser: con 0.4.0 il codice nuovo li riproduceva identici.
- `scripts/bench_pdf_sections.py` misura anche sommario, sottosezione
  statistica e legende.
- Terzo giro sugli articoli di sviluppo sotto 0.8 (dettagli in
  `docs/pdf-layout.md`): titoli "Results" dei manoscritti NIH non piu cancellati
  come note di margine, vocabolario dei Metodi ampliato, bibliografie senza
  titolo riconosciute, sottosezioni statistiche in linea numerate o senza
  punteggiatura, sommari strutturati per rivista, piedi NIH e righe di solo DOI
  tolti. Controllo (412 PDF): precisione dei Metodi 0.956, F1 0.931 (378 ≥ 0.8),
  sommario 394 (F1 0.812), statistica 290 su 299, 0.54 s per PDF.
- Silver: `training/silver/reconcile.py` applica per ultime le correzioni del
  controllo di qualita (`annotations/review/`), anche sui task concordi;
  `check_batch.py --corrections` le valida. `silver_methods.validate_quantities`
  prendeva unita, entita e proprieta dalla prima occorrenza nel passaggio senza
  distinguere maiuscole ("μm" diventava "μM"): ora vince l'occorrenza a parola
  intera, con le stesse maiuscole, dentro o vicino alla quantita.

### 2026-09-29 — lettura dei PDF, estrazione su testo reale, controllo delle statistiche, portabilita

Misure su articoli preclinici reali (PreClinIE). Metodo e dettagli in
`docs/pdf-layout.md`. Il banco resta locale perché usa i testi degli articoli.

#### Added

- `ntruth.parsers.pdf_layout`: il PDF viene ricostruito dalle parole di
  pdfplumber, con coordinate e font:
  - colonne per regione della pagina;
  - ordine di lettura a bande;
  - paragrafi;
  - titoli dallo stile o dal vocabolario, con livelli;
  - titoli in linea;
  - testatine, filigrane e note di margine rimosse;
  - maiuscoletto ed esponenti ("10^4") ricomposti.

  Misura su 412 PDF mai visti durante lo sviluppo:

  | | prima | dopo |
  |---|---|---|
  | Articoli con una sezione Metodi riconosciuta | quasi nessuno | 402 |
  | F1 medio del testo Metodi | 0.37 | 0.90 |
  | Tempo mediano per PDF | 1.64 s | 0.71 s |
- `ntruth.forensics`: ricalcola il p da t, F, chi2, r e z riportati, come
  statcheck.
  - Tiene conto dell'arrotondamento e dei test a una coda dichiarati.
  - Distingue incoerenze ed errori di decisione rispetto a 0.05.
  - Ricava dai gradi di libertà quante unità sono entrate nell'analisi.
  - L'estrattore produce tre processi con evidenza:
    - `reported_statistic_inconsistent`;
    - `reported_statistic_decision_error`;
    - `reported_df_exceeds_declared_units`, per esempio 20 madri allocate e
      F(1, 98).
  - I valori coincidono con scipy su 3 000 casi casuali (errore relativo
    < 1e-10).
- `ntruth check-stats <file>`: lo stesso controllo su PDF, DOCX o testo, in
  locale e senza creare un progetto. Esce con codice 1 se trova errori di
  decisione.
- Desktop, schermata Questioni: elenco "Statistiche riportate da verificare",
  con collegamento all'evidenza.
- `ntruth.fs_portable`: pubblicazione atomica dei file che funziona anche su
  exFAT e FAT32, e sostituzione con ritentativi su Windows.
- `.gitattributes`: fine riga LF su ogni piattaforma, file binari marcati.
- `scripts/bench_pdf_sections.py`: banco del sezionamento PDF contro i Metodi
  curati di PreClinIE.
- `scripts/bench_extraction_preclinie.py`: banco dell'estrattore sulle etichette
  di PreClinIE (numero di animali, cecità, randomizzazione).

#### Changed

- Estrattore di testo (`extract/text_extract.py`, `numbers.py`, `lexicon.py`).
  - **Conteggi.** La testa del sintagma si trova oltre aggettivi, ceppi, età,
    parentesi e virgole: "118 adult Sprague Dawley rats", "Sixty-two 6-week-old
    female ICR mice", "297 C57BL/6J mice".
    - Numeri in lettere fino alle centinaia.
    - 40 specie oltre ratto e topo, in inglese e italiano.
    - Non contano come conteggi: diluizioni ("1:500 goat anti-rabbit"),
      giorni ("postnatal day 21 pups"), identificativi ("Flp-In-293 cells"),
      esponenti ("1x10 7 cells"), punteggi.
  - **n tra parentesi.** È legato al gruppo che lo precede: "control dams
    (vehicle; n = 10)" dà madri, 10, gruppo "control".
  - **Randomizzazione.** Riconosciuta solo quando riguarda l'allocazione:
    "randomly divided into", "randomized to", "in a randomized fashion".
    - Diventa il processo `randomization` e il flag del fattore.
    - Non contano la scelta casuale di campi da misurare, "quasi-random" e le
      negazioni.
  - **Cecità.** Riconosciute anche le varianti "blind to", "blindly",
    "double-blind", "unaware of the treatment", "observer-blinded". Le negazioni
    sono escluse.
  - **Allocazione in gruppi.** "divided into four groups: sham, vehicle, ..."
    dà livelli, unità allocata e randomizzazione.
  - **Unità di applicazione.** "given orally to the dams" e "added to each well"
    danno l'unità di applicazione.

  Misura su 355 sezioni Metodi mai viste:

  | | prima (su sezioni di sviluppo) | dopo |
  |---|---|---|
  | Richiamo del numero di animali | 0.15 | 0.92 |
  | Cecità (precisione / richiamo) | 0.95 / 0.66 | 0.94 / 0.95 |
  | Randomizzazione (precisione / richiamo) | 1.00 / 0.02 | 0.99 / 0.89 |
- Sezioni.
  - Titoli numerati ("2.1. Animals", "2 | METHODS"), a lettere spaziate e in
    maiuscoletto sono classificati.
  - Nuovo vocabolario delle parti finali: ringraziamenti, finanziamenti,
    conflitti di interesse, disponibilità dei dati.
  - Un titolo ignoto allo stesso livello dei Metodi resta nei Metodi.
  - Gli indizi dei Metodi non valgono dentro Risultati, Discussione o
    Introduzione.
- `PARSER_VERSION` 0.4.0. Gli snapshot golden cambiano solo per la versione del
  parser e per gli identificativi che la includono. Con 0.3.0 l'output è
  identico: verificato.
- UC17: "Twenty mice" ora è letto come 20 animali (`n_observational` 20).
- Il manifest del progetto registra i percorsi con "/" su ogni sistema.

#### Fixed

- **Progetti su exFAT/FAT32** (chiavette, dischi condivisi fra Mac e Windows):
  l'importazione falliva con "Operation not supported" perché usava i
  collegamenti fisici.
- **Windows e checkout del repository.** Con `core.autocrlf` i sorgenti
  diventavano CRLF: le impronte SHA-256 del valutatore v8 non coincidevano e il
  valutatore si bloccava. Report, manifest e artefatti ora sono scritti con fine
  riga LF.
- **File di sistema.** Nelle cartelle importate, i file `._nome` (AppleDouble),
  `.DS_Store`, `Thumbs.db` e i blocchi di Office (`~$nome.docx`) entravano come
  documenti illeggibili. Ora sono scartati con motivo.
- **`ntruth.runtime_resources`** non si importava su Windows (modulo `resource`
  solo POSIX).
- **Rumore su stderr.** Gli avvisi di sintassi di pypdf e pdfminer non vengono
  più stampati a ogni PDF.

### 2026-09-28 — silver dai Metodi reali per l'estrattore rapido (E19)

#### Added

- `packages/ntruth/training/silver_methods.py`: passaggi Metodi dal JATS,
  segnali di selezione, validatori fail-closed delle annotazioni (citazioni
  copiate, numeri nella citazione, inventario delle unita, forma dei
  quantificatori), espansione delle unita a ogni occorrenza, accordo e
  riconciliazione tra passate, esempi con gli stessi `TaskSpec` di P0, B4 e
  MeasEval.
- `training/silver/`: raccolta Europe PMC con licenza CC BY/CC0 verificata per
  articolo e rifiuti registrati, selezione stratificata dei passaggi con
  controllo di contaminazione, linee guida di annotazione v1.1, controllo dei
  lotti, riconciliazione con adjudication, tabella di attribuzione.
- `build_fast_extract.py --silver`: il silver entra dopo il resto del build con
  un generatore casuale separato; senza l'opzione il build resta identico byte
  per byte; `valid.jsonl` non cambia.
- `check_equivalence.py --tokenization-only`: impronta della tokenizzazione di un
  nuovo build nell'ambiente del progetto.
- `prepare_lane.py --silver-attribution`: la lane con silver porta la tabella di
  attribuzione per articolo.
- `training/plans/SILVER_METHODS_PLAN.md`, riga E19 in `EXPERIMENT_MATRIX.csv`.

### 2026-09-27 — lane Colab per E18 e filtro di licenza MeasEval

#### Added

- `training/colab/train_lora_torch.py`: backend PyTorch/CUDA delle config LoRA
  di mlx-lm. Replica tokenizzazione, batch, scheduler, AdamW di MLX e loss.
  Salva gli adapter nel formato di mlx-lm e riprende in modo completo dopo
  un'interruzione.
- `training/colab/fast_extract_colab.ipynb`: notebook che orchestra la lane
  (GPU, librerie fissate, Drive, verifica hash, modello dal Hub, training,
  registro del run).
- `training/colab/prepare_lane.py`: cartella da caricare con
  `lane-manifest.json`, file gzip deterministici.
- `training/colab/check_equivalence.py`: confronto con mlx-lm sul Mac
  (tokenizzazione, batch, scheduler, ottimizzatore, loss, formato).
- `tests/unit/test_colab_backend.py`: le parti pure del backend contro mlx-lm.
- `build_fast_extract.py`: filtro di licenza per articolo MeasEval da una
  tabella Crossref. Viene applicato per ultimo, quindi il resto del build non
  cambia.

#### Changed

- Build fast-extract: 12 790 esempi (prima 12 799). Escluso un articolo
  MeasEval con licenza CC BY-NC-ND; sviluppo e `valid.jsonl` identici.
- `COMPUTE_BACKEND_DECISION.md`: decisione del proprietario per Colab,
  governance, organizzazione su Drive, equivalenza misurata.

### 2026-09-27 — estrattore rapido del Train A pronto al lancio (nessun training eseguito)

#### Added

- `ntruth.training.fast_extract`: contratto dell'estrattore rapido pre-grafo
  (entita, conteggi, quantita, passi ordinati, relazioni esplicite). Il modello
  copia le menzioni e gli offset li calcola `locate`; ogni prompt elenca tipi e
  campi richiesti; metriche per task, tau di Kendall sull'ordine, tasso di
  menzioni non presenti nel testo e punteggio composito di selezione.
- `ntruth.training.fast_sources`: adattatori per SourceData (detokenizzazione
  reversibile), MeasEval, WLP, X-WLP, P0 sintetico, sviluppo B4 e SciRIFF
  (15 sotto-task con licenza chiara).
- `training/scripts/build_fast_extract.py`: build deterministico con tetti per
  fonte e task, quota massima di target vuoti, rimozione dei protocolli WLP
  duplicati tra split, contaminazione a 13-grammi contro sviluppo, test, B4,
  sonde e casi locali, filtro di lunghezza con il template di MiniCPM.
- `training/scripts/eval_fast_extract.py`: selezione sul dev con la base tra i
  candidati, checkpoint identici valutati una volta, test una sola volta con
  registro, confronto SourceData con la metrica della lane ausiliaria.
- `training/scripts/launch_fast_extract.sh` e
  `configs/mlx/fast-extract-lora-bf16.yaml`: preflight (pesi, hash, disco,
  memoria), training, selezione e manifest del run.
- `training/plans/FAST_EXTRACTOR_PLAN.md` (copertura dei dati, allineamento,
  pipeline, baseline) e `COMPUTE_BACKEND_DECISION.md` (Mac contro Colab GPU e
  TPU: resta il Mac per ADR-0015 e per le determinazioni D1/D2 locali).

#### Changed

- `eval_fast_extract.py`: il tasso di menzioni inventate non deve superare
  quello della base; 0.03 resta un obiettivo riportato (la base e a 0.069).
- `configs/cuda/sft-lora.yaml`: avviso che `assistant_only_loss` di TRL non si
  applica al template di MiniCPM5-2B, privo del marcatore `{% generation %}`.

#### Fixed

- `ntruth.training.p0_synthetic` (renderer 1.1.0): nella frase del conteggio
  il nome dell'unita veniva da un'entita qualsiasi del grafo; nel 26% dei
  conteggi espliciti testo ed etichetta non coincidevano ("n = 8 batches"
  etichettato Aliquot). Ora il nome e quello dell'unita contata.
- Lettura dei JSONL con `splitlines()`, che spezza anche su U+2028 dentro le
  stringhe JSON: il benchmark SourceData falliva con `JSONDecodeError`.
- `write_run_manifest.py` legge anche le configurazioni YAML di mlx-lm.

### 2026-09-27 — pesi MiniCPM5-2B acquisiti, baseline eseguita, confronto con la lane ausiliaria

#### Added

- `scripts/models/acquire_minicpm.py --variant 2b-bf16`: checkpoint canonico
  bf16 fissato per revisione e SHA-256 dei metadati LFS del Hub (braccio LoRA
  bf16; mlx-lm carica il layout Llama senza conversione).
- `ntruth.training.span_tags`: metrica span identica a `seqeval` (verificata su
  3 000 sequenze casuali) e conversione BIO <-> lista generativa, per
  confrontare MiniCPM con il classificatore ModernBERT-bio della lane ausiliaria
  sullo stesso test e con la stessa metrica.
- `training/scripts/export_sourcedata_generative.py`,
  `eval_sourcedata_generative.py` e `configs/mlx/aux-sourcedata-lora-bf16.yaml`:
  export, valutazione (testo intero e finestra dell'encoder) e braccio di
  training del confronto; senza la chiusura di licenza del manifest producono
  solo un campione di formato.
- `training/scripts/run_probes.py`: esecuzione delle sonde a coppie minime con
  accuratezza per coppia e tasso di risposta identica ai due lati.
- `training/plans/DATA_SOURCING_PLAN.md`: che cosa era l'83% (ModernBERT-bio,
  NER SourceData), evidenza del trasferimento negativo dei dati NER esterni,
  candidati con licenza verificata.
- Baseline MiniCPM5-2B in `benchmarks/fewshot_p0/minicpm5-2b/` e
  `training/plans/MODEL_BASELINE_REPORT.md`.

#### Changed

- `score_b4_semantic_c.py`: opzione `--condition`; rifiuta una condizione non
  eseguita dal backend invece di assegnarle F1 0 e `GO_LORA_P0`; nel manifest
  registra il modello del profilo (prima sempre Granite); il recupero dei testi
  troncati non forza piu `schema_valid` a vero; non riscrive il manifest della
  suite se il contenuto non cambia.
- Configurazioni MLX: `lora_parameters.scale` 2.0 invece di 32. In MLX `scale`
  moltiplica direttamente l'update (alpha/rank di PEFT); con lr 1e-4 il valore
  32 dava un passo circa 10 volte quello del profilo base. Warmup e decay delle
  YAML espressi in aggiornamenti dell'ottimizzatore (`iters / accumulo`).
- `acquire_minicpm.py`: la provenienza registra hash e dimensione di ogni file
  dello snapshot (tokenizer, template di chat, config), cosi
  `ntruth-ml verify-model` controlla tutto e non solo i pesi.

#### Fixed

- `check_contract_packages.py`, `check_current_target_map.py`,
  `check_normative_examples.py`: con PyYAML installato (dipendenza indiretta
  dell'extra `ml`) un YAML malformato faceva crashare il checker invece di
  produrre la diagnostica di fallimento; ora fallisce chiuso con un messaggio.

### 2026-09-27 — pipeline di training MiniCPM5-2B preparata (nessun training eseguito)

#### Added

- `training/`: strategia, piano di valutazione e degli iperparametri, matrice
  degli esperimenti, protocollo della baseline B4; configurazioni MLX (LoRA
  bf16, QLoRA 4-bit, ablazione 1B), TRL/CUDA (SFT LoRA, full SFT disattivato,
  DPO, KTO, ORPO), ripiego MPS, calibrazione, mixing e criteri di selezione
  pre-registrati.
- `ntruth.training.canonical` e `canonical_sources`: schema canonico di staging
  con tassonomia dei task N-Truth; non promuove mai l'idoneita delle fonti e
  rifiuta i target con verdetti riservati al motore.
- `ntruth.training.data_audit`: duplicati esatti, quasi-duplicati MinHash-LSH,
  firme di template, leakage per famiglia tra split, contaminazione a 13-grammi.
- `ntruth.training.preference_pairs`: coppie DPO/KTO/ORPO come corruzioni
  tipizzate del target, un solo errore per coppia, chosen verificato sul testo.
- `ntruth.training.contrast_probes`: 35 coppie minime uniche su 9 confini
  decisionali (diagnostica hard-negative e regressione).
- `ntruth.training.selection` e `run_manifest`: selezione del checkpoint sul
  development set con vincoli rispetto alla base e test autorizzato una sola
  volta; manifest di riproducibilita.

#### Changed

- `scripts/models/run_b4_constrained_matrix.py` e `score_b4_semantic_c.py`:
  `--profile` e `--out` per valutare MiniCPM5-2B senza sovrascrivere la serie
  storica di Granite (default invariati).

### 2026-09-26 — guardrail delle citazioni e validazione locale su articoli reali

#### Added

- `ntruth.parser_ai.citation_guard`: il modello AI fornisce solo citazioni
  letterali; il guardrail le ritrova nel testo e calcola gli offset. Tollera solo
  spazi, sillabazione PDF, legature, virgolette e maiuscole. Rifiuta citazioni
  inesistenti, parafrasate, spezzate, ambigue, troppo corte o prese da
  Introduzione, Discussione e Bibliografia. Rifiuta anche le frasi che rimandano
  ad altri lavori quando la segmentazione non e affidabile. Ogni numero, livello,
  unita o nome dichiarato deve comparire nelle frasi citate. Rifiuti a cascata e
  copertura declassata; `run_guarded_parser_adapter` fa passare ogni backend dal
  guardrail prima della verifica v8.
- `ntruth.validation` e `scripts/run_local_validation.py`: casi di riferimento
  locali (esclusi da git) valutati sul percorso reale del desktop; guida in
  `docs/local-validation.md`.
- `docs/spark-x2.5-assessment.md`: Spark-X2.5 (4B e 1.7B) contro MiniCPM5-2B;
  nessuna migrazione, braccio di confronto a condizioni.

### 2026-09-26 — qualita, prestazioni e solidita

Dettaglio nella sezione "Seconda revisione" di
`docs/audits/pseudoreplication-review-2026-09-24/REVIEW.md`.

#### Fixed

- Politica di output: "Unita sperimentale: Animal" e "n indipendente: 6" (valore
  dopo i due punti) e i conteggi in lettere ("pari a sei") venivano pubblicati
  fuori da DETERMINATE dopo la correzione del 2026-09-24. Ora sono trattenuti;
  gli omografi ("una", "due to") non trattengono avvertimenti.
- Estrattore: tempo quadratico su paragrafi senza punteggiatura (80k caratteri di
  numeri: 76 s -> 2 s) e backtracking polinomiale delle regex di relazione su
  spazi lunghi (testo in colonne: minuti -> millisecondi). Match identici su
  20.146 testi di confronto; registrazione delle evidenze in tempo costante.
- Falsi positivi dei pattern 0.4.0 sui controlli negativi: "given food or water
  ad libitum" e "received training or habituation" non creano livelli di un
  fattore; un solo animale per gabbia (o stabulazione singola) non attiva
  GEN-011; un t-test appaiato o un blocco per giorno nell'analisi e un termine
  del modello per il lotto.
- Power planner: alpha sotto 1e-10, potenza calcolata pari a 1.0, overflow della
  sensitivity sui rapporti ed elenchi per gruppo troppo lunghi producevano errori
  500; effetti e disegni implausibili (per esempio f = 5000) bloccavano una
  richiesta fino a 20 minuti. Ora sono errori di validazione o di calcolo (409/422)
  con limiti di dominio espliciti; con df > 4e5 i quantili chi2 usano
  Wilson-Hilferty (stesso errore, calcolo da >15 s a 10 ms); cache dei quantili
  limitata. `chi2_ppf` non terminava con p minuscola e df = 1 (alpha vicina a 1);
  la bisezione dei quantili usa una tolleranza relativa (prima 0.3% di errore
  sui quantili piccoli).
- `scripts/declare_rule_fixtures.py` non riproduceva piu il ruleset (eccezione
  obsoleta per GEN-002): ora un test verifica che lo rigeneri identico.

#### Changed

- `ntruth-core@0.4.0`: CC-004 1.1.0 con eccezione `model_accounts_for(Batch)`.
- Fixture normative UC21 (un topo per gabbia) e UC22 (t-test appaiato per giorno)
  come controlli negativi.
- `run_confirmed_guided_quick_design` rivalida dentro un unico scope di verifica.

### 2026-09-24 — revisione esperta: pseudoreplicazione e falsi positivi

Dettaglio in `docs/audits/pseudoreplication-review-2026-09-24/REVIEW.md`. Nessun
blocker scientifico chiuso; regole nuove `candidate_pending_external_review`.

#### Added

- Ruleset `ntruth-core@0.4.0` (default; 0.3.0 invariato, SHA fissato) con regole
  candidate GEN-011 (osservazioni che condividono l'unita a cui il fattore e
  applicato), GEN-012 (esperimento rappresentativo), GEN-013 (controllo fissato a
  una costante e confrontato come gruppo), GEN-014 (test separati senza controllo
  della molteplicita). Registry `scientific-references-0.2.0` con R07-R13 (DOI
  verificati su Crossref).
- Fixture normative UC13-UC20 (gabbia, esperimento rappresentativo, split-plot,
  misure ripetute, esiti multipli, modello misto corretto, controllo fissato,
  giorni come blocchi).
- Strategie candidate derivate dai fatti del blocco anche con unita sperimentale
  non determinata.
- `ntruth power subsampling` / `POST /v1/power/subsampling`: unita per gruppo vs
  osservazioni per unita, pavimento di unita e ottimo di costo.

#### Fixed

- La politica di output nascondeva ogni avvertimento che nominava "n
  indipendente" o "unita sperimentale" fuori da DETERMINATE: ora trattiene solo
  i testi che dichiarano un valore, con decisione identica in italiano e inglese.
- Estrattore: fattori da "assigned to X or Y", "received/injected/fed X or Y",
  "the drug was administered"; soggetto "slices per mouse" risolto come *slices*;
  genotipo attaccato all'animale portatore; applicazione a gabbia/dieta/acqua
  condivise; misure ripetute nel tempo; giorni e lotti come blocchi; esperimenti
  rappresentativi, controlli normalizzati, test a un campione e test multipli.
- CDF della t noncentrale con la serie di Lenth (AS 243): errore < 1e-10 invece
  di ~1e-4, anche piu veloce.
- UC03/UC05: rischio `likely_pseudoreplication` (decisione documentata);
  snapshot golden rigenerati per il cambio del software.

### 2026-09-23 — remediation dell'audit scientifico 2026-09-12

Correzioni di correttezza del software con controesempi conservati come test;
nessun blocker scientifico chiuso (validation `NOT_STARTED`, Reality Gate
`HOLD`). Dettaglio per finding in
`docs/audits/scientific-audit-2026-09-12/REMEDIATION-2026-09-23.md`.

#### Fixed

- `confidence`: la metrica di errori critici ad alta confidenza contava i casi
  corretti; la curva rischio/copertura non spezza piu i pareggi di score.
- `training/calibration`: la soglia di astensione e scelta solo ai confini dei
  pareggi e riproduce esattamente coverage e rischio quando applicata.
- `scientific/design_matrix`: missingness non e variazione; aliasing
  per-fattore; un fattore costante dentro cluster multi-unita di un altro
  fattore limita il supporto del contrasto a `PARTIALLY_SUPPORTED`.
- `parsers`: collisioni di intestazioni non cancellano piu celle (CSV/XLSX/PDF);
  righe vuote CSV non diventano record; troncamenti PDF e pagine senza testo
  sono dichiarati con stato `PARTIAL`; la pipeline legacy tratta `PARTIAL` in
  modo coerente (contenuto utilizzabile, report `partial`, limite esplicito).
- `verifier/v8`: fatti duplicati discordanti (`DUPLICATE_FACT_CONFLICT`),
  completezza senza ricerca di controesempi e valori di predicato fuori dominio
  (`PREDICATE_DOMAIN_MISMATCH`) sono rifiutati al confine dei fatti.
- `graph/index`: assegnazioni parziali non producono conteggi esatti di gruppo.
- `power`: cache della t noncentrale per df non interi, `t_ppf` in coda
  sinistra, allocazione G*Power (bilanciamento e ratio rispettati), McNemar
  secondo Connor (1987), Poisson con allocazione reale, minimo esatto per il
  binomiale con N stabile dichiarato, caveat di validita per logistica/Poisson;
  chi2/F noncentrali esatti anche per lambda grandi (niente approssimazione
  normale ne underflow) e beta incompleta stabile per parametri grandi.
- `scripts/check_normative_examples.py`: zero esempi e `NO_COVERAGE`, non
  `PASS`; registry non importabile e un errore.
- README: comando `ntruth quick-design reality-gate`; i comandi documentati
  sono verificati da test contro la CLI.
- Desktop: pin di conformance del client fermi al registry 0.1.0 (ogni anteprima
  guidata reale falliva); fixture rigenerata dal backend e test anti-drift;
  navigazione coerente con un ReportBundle v8 aperto (niente badge della demo);
  voce attiva evidenziata, etichette non troncate, campi obbligatori con
  `aria-required`; test desktop isolati dal checkpoint in localStorage; proxy
  Vite per `/v9`.
- `power/simulation`: il pattern sbilanciato dei cluster segue l'indice ordinale
  dichiarato invece di un hash del percorso.

#### Pseudoreplicazione e falsi positivi (2026-09-24)

- Ruleset `ntruth-core@0.3.0` (default; `0.2.0` invariato e riproducibile): nelle
  regole di sottocampionamento un effetto casuale per un livello superiore
  all'unita sperimentale non sopprime piu l'alert (nuovo predicato
  `model_accounts_for_experimental_unit()`). Client D0 e compiler allineati.
- Estrazione dei termini del modello: riconosce formule lme4/nlme, "X incluso
  come effetto casuale", liste coordinate e identificatori (`animal_id`);
  ignora frasi di disegno e menzioni negate.
- Power planner: diagnostica cluster in osservazioni (`n·m`, `n·m/DEFF`) invece
  di dividere il numero di EU per il design effect.
- Nuovo: alpha effettiva esatta di un'analisi pseudoreplicata
  (`ntruth power false-positive`, `POST /v1/power/pseudoreplication-risk`,
  `naive_false_positive_rate` nei piani con cluster) e card on demand nella
  verifica D0 del desktop.
- D0: valori mancanti in una dimensione di contesto non escludono piu il
  confondimento in silenzio (`confounding_undeterminable_missing_values`).
- Sviluppo: il proxy Vite accetta `NTRUTH_API_URL` (default invariato).

#### Performance

- Scope di verifica per operazione (`ntruth/verification_scope.py`): la conferma
  guidata passa da 20,5 s a 6,0 s (API da ~34 s a 8,2 s) senza indebolire i
  controlli anti-manomissione; fuori scope ogni validazione riverifica da capo.

### 2026-08-25 — baseline unificata PRD v9 (`integration/prd-v9-unified`)

Merge di unificazione della linea v8-hardening con i contratti sidecar v8/v9 e
consolidamento del programma corrente su PRD v9.

#### Added

- Contract Packages canonici: `contracts/cp-sci|epi|data|eval|run.yaml`
  (owner di ruolo, version, status, gate, dipendenze acicliche, evidenze
  verificate) con `scripts/check_contract_packages.py` fail-closed.
- ScenarioCompleteness v9 (§10.8): assumption-set-bounded; rimozione della
  scrittura `EXHAUSTIVE_WITHIN_PROFILE`.
- Team protocol preregistrato H/A/H+A: `packages/ntruth/team_evaluation/`
  (PRD §18.9/§24/Appendice AM) e `docs/team-evaluation-protocol-v0.1.md`.
- Confidence/OOD/MQR: `ConfidenceRecord` con metriche di calibrazione,
  risk–coverage e stati OOD (`packages/ntruth/confidence/`);
  `ModelQualificationRecord` con ledger a catena di stati
  (`model_backends/qualification.py`, `model_backends/registry.py`).
- Challenge lifecycle e DataUseGrant: `governance/challenge_lifecycle.py`
  (FROZEN → ACTIVE → RETIRED_DIAGNOSTIC → PUBLIC_ARCHIVE, item-level feedback
  `PROHIBITED_WHILE_ACTIVE`) e `governance/data_use.py`.
- Tier di complessità canonici C0–C4 con mapping legacy
  (`complexity/tiers.py`).
- RTM: requirement traceability mantenuta in
  `docs/audits/prd-v8-full-migration/REQUIREMENT_TRACEABILITY_MATRIX.md`
  (alla baseline committata non è ancora meccanizzata da uno script dedicato).
- Reality Gate: sei dimensioni di readiness e blocker tipati confermati sulla
  baseline unificata; decisione corrente resta HOLD (nessun flag v9 nel gate
  committato alla baseline).
- Safe Methods AN: `reporting/safe_methods.py` (frasi con provenanza
  sentence/claim-level, round-trip non-strengthening).
- Sample sheet v9: `sample_sheet/v9_schema.py` (in working tree, commit pending
  su questa linea).
- Quick Design v9: sessione FactorRole/ContrastType-first
  (`quick_design/v9.py`).
- Clean-checkout verifier: `scripts/verify_clean_checkout.sh` (worktree
  detached effimero di HEAD, sync locked, unit selection, ruff, mypy, lock e
  SBOM check) con primo report datato
  `docs/clean-checkout-report-2026-08-25.md`: verdetto onesto
  CONDITIONAL_FAIL — BLOCKER residuo di portabilità interprete (pin evaluator
  derivati da bytecode; `uv` risolve Python 3.14 in ambienti freschi);
  rivalutazione registrata in
  `docs/documentation-clean-checkout-verification.md`.
- ADR-0014 package split (modular monolith confermato), ADR-0015 cloud policy
  local-first hard, ADR-0016 calibration task-specific o UNQUALIFIED, ADR-0017
  challenge feedback lifecycle, ADR-0018 UI defaults wizard-first.

#### Changed

- README radice e `docs/status-snapshot.md` riallineati alla baseline unificata
  PRD v9 con stato onesto: scientific validation NOT_STARTED, training
  HOLD_PENDING_REAL_ANCHOR, gold data non annotati, External Challenge senza
  custodia reale, crosswalk hash pending first pin.

### Added

- PRD v9 P2: estrazione e validazione dei fenced block normativi in prd/ e
  docs/ via `scripts/check_normative_examples.py` (PRD v9 §0.4/§26.5/AI.2),
  tollerante a zero blocchi; step CI dedicato senza rimozioni.

### Changed

- Engineering pin transition `reviewed-evaluator-registry` 0.1.1 -> 0.1.2 per
  la semantica v9 di ScenarioCompleteness: `EXHAUSTIVE_WITHIN_PROFILE` non è
  più scrivibile (lettura legacy via adapter fail-closed); nuova terna
  `COMPLETE_UNDER_DECLARED_ASSUMPTION_SET` / `INCOMPLETE_KNOWN` /
  `UNKNOWN_COMPLETENESS` con assumption set versionato+finalizzato e
  counterexample search obbligatori. Transizione registrata in
  `docs/audits/prd-v8-full-migration/EVALUATOR_PIN_TRANSITIONS.md`.

### Added

- Second hardening sprint: expected-positive/negative tests for the Appendix-A
  PRD-example scanner (SRR-002/004/005/006/007), qualitative-only boundary
  status sealed (SRR-016), and the ExternalReferenceFreeze contract giving the
  reference custodian a fail-closed, checksum-carrying mechanism for the
  SRR-021 snapshot freeze (rights closure stays external).
- O_NOFOLLOW hardening on source hashing and manifest reads (TOCTOU).
- Correction-ledger integrity and materialization memoized per immutable
  instance (removes the O(n²) replay per correction session).
- SBOM records the component version and an explicit deterministic
  timestamp policy; CI adds the ML CLI contract smoke; a dated clean-checkout
  verification record (3340 tests from a virgin clone) is archived under
  docs/audits.

### Changed (earlier in this release)

- Executable SRR mechanization matrix: 17 positive/negative conformance tests
  sealing the code-level mechanisms prescribed by the scientific-review
  register (vocabulary pinning, legacy-key rejection, state-payload blockers,
  UNKNOWN_WITH_REASON source classes and more). External scientific closure
  remains explicitly out of scope.
- Visual span locator for EvidenceSpan corrections: two-click selection with
  absolute document coordinates, appended to the immutable correction patch as
  an auditable `ntruth.evidence_span.refine` entry.
- Opt-in durable session journal (`NTRUTH_SESSION_JOURNAL_DIR`) with explicit
  replay via `POST /v1/sessions/{id}/resume`; corrupted lines quarantined,
  default behaviour unchanged (ephemeral in-memory registry).
- Optional OCR adapter contract (`ntruth.ocr`) with mandatory per-page
  provenance and a fail-closed empty registry; no engine bundled.
- Accessibility invariants for dialogs (Escape-to-close, initial focus) plus a
  permanent test that every button exposes an accessible name.
- CI: third-party actions pinned by commit SHA; `CITATION.cff` gains
  `date-released`.

### Changed

- Engineering pin transition `reviewed-evaluator-registry` 0.1.0 -> 0.1.1 to
  carry the EvidenceSpan offset-domain hardening onto the canonical line
  without invalidating SRR-V8-024; transition recorded in
  `docs/audits/prd-v8-full-migration/EVALUATOR_PIN_TRANSITIONS.md`.

### Fixed

- Graph core: the allocated/analysed count heuristic now requires an exclusion
  process typed for the same unit type; untyped or foreign-type exclusions keep
  the conservative contradiction path instead of fabricating an aggregate `n`.
- Graph core: aggregate node provenance origin is selected via an explicit
  priority order, never by set iteration (NFR-02 determinism).
- Graph core: declared-n group matching is casefolded consistently; truncated
  contrast pairs (>6 per factor) emit an explicit question instead of losing
  scope silently; `derived_count` gains a cycle guard.
- Rules: alert conflict linkage no longer depends on precondition text;
  malformed predicate arity raises `UnknownPredicate` (fail-closed) instead of
  `IndexError`.
- Parsers: archive limits are enforced on actually decompressed bytes (zip-bomb
  route via forged central-directory metadata closed); DOCX/JATS table cells are
  formula-neutralized like CSV/XLSX; JATS ENTITY scan covers UTF-16/32 ASCII
  representations; `.csv` delimiter pinned to comma; leading `+` numerics
  neutralized for spreadsheet round-trips.
- API: `/v7/report` and `/v8/report` read only paths inside run directories
  registered in this API process; TrustedHost allowlist drops the test host.
- Governance: constant-time hash comparisons in the authorization path.

### Desktop

- First-run welcome keeps the synthetic demo behind an explicit action.
  Determinability, HOLD and HANDOFF_ONLY stay visible as limits, not approval.
- Replaced the inert settings control with a status sheet. Visual system is a
  single paper/ink palette; client PREVIEW is labeled non-canonical.

### Added

- PRD v9 engineering sidecar (not a rename of the v8 kernel): Canonical Schema
  Registry 9.0.0, FactorRole/ContrastType EU eligibility, assignment-anchored
  ExperimentalUnitClaim, ContrastSupport evaluation, MaterialLineage count
  identity, SupportProfile writer, Safe Methods sentence contract, Quick Design
  v9 (role before levels), and combined `gate_experimental_unit_claim`.
  Strategy remains `HANDOFF_ONLY`. Scientific validation remains `NOT_STARTED`.

### Security

- Directory ingest no longer follows directory or file symlinks
  (`discover_ingest_candidates`); escaped trees outside the source folder are
  rejected instead of copied.

### Documentation

- Added the PRD v9 final system review of this v8 tree, including operational
  dispositions for the four `MISSING` rows and the 48 `PARTIAL` rows. Scientific
  validation remains `NOT_STARTED`; training and External Challenge remain `HOLD`.

### PRD v8.0 migration

- Migrated the repository to the PRD v8 semantic kernel: query-scoped
  `DerivedClaimSet`, claim-specific determinability, independent design adequacy,
  open-world `KnowledgeState`, structured coverage and canonical count registry.
- Separated Derivation Theory, Rulebook, conformance fixtures and unavailable
  external reference/gold assets; runtime derivation and adequacy implementations are
  pinned and fail closed on unreviewed drift.
- Added candidate-only parser boundaries, protected TEST/EXTERNAL views, Reality Gate
  v8 custody contracts, neutral planned/executed reports and a `HANDOFF_ONLY`
  statistical interface. Training and External Challenge use remain `HOLD`.
- Added a guided, non-JSON Quick Design PREVIEW/CONFIRM workflow. Confirmation emits
  the canonical result atomically, keeps its audit snapshot non-executable and exposes
  question priority/evidence ordering as the explicit `SRR-V8-025` review gap.
- Added packaged runtime-derived JSON Schema, verbatim expected-negative PRD examples,
  machine-readable current-to-target architecture truth and explicit CI gates.
- Qualified incompatible v7 behavior behind warning-emitting
  `DEPRECATED_V7_ADAPTER` surfaces. Current engineering status is
  `IMPLEMENTED_WITH_EXPLICIT_BLOCKERS`; no scientific validation is claimed.

### Documentation

- Full documentation refresh (2026-08-02): verified status snapshot
  (`docs/status-snapshot.md`), documentation map (`docs/README.md`), README/system
  card/model card/migration report/ADR-0010 aligned to registry
  (`PARTIALLY_VERIFIED` artifact-bound; science `NOT_STARTED`; training HOLD;
  annotation protocol draft; human second packet ready, not complete).
- ADR index lists 0011 (Outlines) and 0012 (P0 LoRA protocol + HOLD).
- Public specification FR-018: determinability derived via rules/output policy, not
  free-form model classification.
- Scientific claim hygiene: candidate-only AI; dry-run ≠ real data; AI review ≠ human
  IAA; synthetic P0 ≠ gold; engineering smoke ≠ trained product model.

### Added

- Constrained decoding adapter **Outlines + MLX-LM** (`model_backends/constrained.py`)
  with explicit status codes (no silent free-decode fallback).
- Stage-level decoding schemas (evidence / entity_count / relations / minimal graph)
  and B4 matrix A/B/C/D runner (`scripts/models/run_b4_constrained_matrix.py`).
- ADR-0011 (Outlines/MLX constrained decoding choice).
- B4 reports: free vs constrained on 39 frozen eval cases
  (`benchmarks/fewshot_p0/constrained/`).
- Semantic stage scorer `1.0.0` + report C (DEV): bootstrap CI, failure
  taxonomy, decisione `GO_LORA_P0` (i 39 casi restano DEVELOPMENT, non train/test).
- Training program **P0_LORA_APPROVED** (sperimentale): TDS P0-alpha, factory
  sintetica graph-first, snapshot `data/training/p0-alpha/`, config LoRA
  `granite-4.1-3b-p0-lora.json`, ADR-0012. Non modifica scientific validation.
- **HOLD_PENDING_REAL_ANCHOR**: snapshot P0-alpha congelato `SYN_G1_UNANCHORED`;
  substantive LoRA bloccato; smoke ingegneristico autorizzato; piano calibration
  umano in `docs/training/human-anchored-calibration-plan.md`.
- Reality-check P0: guideline `annotation-reality-check-p0-v0.1`, schema/template
  Real Experiment Bundle, pilot-internal 3–5, validator; formal 10–20 ancora vuoto.
- Pilot constraints: sources immutabili+hash, second review cieca, triade
  UNKNOWN/NOT_REPORTED/NOT_APPLICABLE, no train auto, batteria eterogenea 3–5,
  gate esplicito verso 10–20, versioning guideline senza rewrite retroattivo.

### Changed

- `GenerationRequest` / `GenerationResult`: optional `output_schema`, `constrained`,
  explicit `max_tokens` diagnostics (EOS / truncation / mlx default 256).
- **Train A default model (architectural migration):** IBM Granite 4.1 3B Instruct
  (`ibm-granite/granite-4.1-3b`) replaces Qwen3-4B on all default paths. **Runtime
  multipiattaforma, benchmark scientifici e fine-tuning restano aperti** (vedi
  `docs/granite-migration-report.md`).
- Qwen profile moved to `models/configs/legacy/`; caricamento solo con opt-in
  esplicito (`allow_legacy=True` o `NTRUTH_ALLOW_LEGACY_QWEN=1`).
- Provider-agnostic `ModelBackend` / `GraniteBackend`; registry e `NTRUTH_MODEL_*`.
- MLX bootstrap descritto come **conversione community** (`mlx-community/...`);
  **configured maximum context 131072** (non host-validato); LoRA targets verificati
  su state dict Granite.
- ADR-0010 e report di migrazione allineati al verdetto di stato.
- Registry `qualification` (schema **1.3.0**): fingerprint canonico SHA-256,
  gate con reason code, coerenza schema, prerequisiti `PARTIALLY_VERIFIED`.
- Ledger SQLite append-only e **tamper-evident** delle transizioni
  (`qualification_ledger.sqlite3`): trigger anti UPDATE/DELETE, monotonia
  `sequence=max+1` in `BEGIN IMMEDIATE`, GENESIS + anti-reseed, hash chaining,
  evidence content-addressed; policy ledger-first (JSON mirror rigenerabile).

### Added (PRD v6.1 refresh)

- Revisione PRD v6.1 con Synthetic Task Use Matrix, Runtime Resource Budget, Lean
  Governance Matrix, registro delle affermazioni assolute, response matrix e
  changelog occurrence-aware; scopo AI finale e validazione reale restano invariati.
- Runtime Resource Manager backend-agnostic con profili `LOW_MEMORY`, `BALANCED` e
  `QUALITY`, fingerprint del benchmark, load/unload sequenziale, context cap, CPU
  fallback, cache LRU e telemetria bundle/stage.
- Bridge opzionale MLX → Resource Manager (`mlx_resource_bridge`, `budget_io`,
  `runtime_env`) e template di budget non misurato in `benchmarks/runtime/`.
- Protocollo `ntruth-ml benchmark-resources` e budget reale M5 Pro 24 GB
  (`benchmarks/runtime/m5-pro-24g-*.budget.json`, stage `mlx_generate` /
  `rules_engine` / `hard_verifier` / `semantic_verifier`).
- Semantic verifier runtime `algorithmic_v1` (`ntruth.verifier.semantic`), wired
  in pipeline; backend modello fail-closed finché non c’è lineage indipendente.
- Persistenza SQLite append-only `plan_execution_records` (migrazione v4), API
  `/v1/prospective/plan-execution` e pannello desktop piano vs esecuzione.
- `ValidationStackReport` che separa esplicitamente sintassi/JSON da accettabilità
  scientifica (schema, referential, hard verifier, human confirmation).
- Contratto prospettico che conserva separatamente piano, esecuzione, sample sheet
  finale, deviazioni, sostituzioni, esclusioni, pooling, campioni persi e cambi di
  trattamento, con promotion gold fail-closed.
- ADR 0002-0009 per architettura, backend/resource manager, quantizzazione,
  structured decoding, verifier, storage, rules language e piano/esecuzione.
- Invarianti CI positivi, negativi e controfattuali per split/eligibility, leakage,
  count semantics, inference scope, allocation validity e `AUTHOR_ASSERTION`.
- Draft v6 operational documents for independence, Derivation Gold, graph-first
  synthetic generation and record-to-facsimile review. They define gates without
  claiming that expert review, governed datasets or the renderer already exist.
- Provenance completa delle correzioni: gli eventi `apply`, `undo` e `redo`
  conservano ruolo privacy-safe, timestamp con fuso e metadati inclusi nell'ID
  verificabile; i locator EvidenceSpan corretti vengono confrontati con il Document IR
  immutabile.
- Separazione evidence-aware nel report fra fatti osservati, asserzioni degli autori,
  conferme utente, inferenze e ipotesi; l'HTML rende entrambi i rami condizionali e le
  interpretazioni trattenute dei conflitti.
- Separazione fra registro sorgente e vista positiva: i `CountRecord` restano
  auditabili, mentre un `INDEPENDENT_N` numerico e soppresso dalla vista pubblicabile
  fuori da `DETERMINATE` e il relativo ID viene registrato.
- Riconciliazione completa con il PRD v6: Train D/Train A, micro-dominio D0,
  matrice dei sette `DeterminabilityState` e separazione esplicita tra supporto
  software e validazione scientifica.
- Core Profile `d0_core` predefinito per TXT, Markdown e CSV semplice; i parser
  complessi restano opt-in `extended_experimental` e fuori dai claim D0.
- Contratto di indipendenza operativa tri-state con meccanismo obbligatorio quando
  `TRUE`; allocation e ID restano candidati e non provano da soli l'unita
  sperimentale.
- `CountRecord`, lifecycle completo, quantificatori, scope con reason code per i
  null, `ExclusionRecord` ed `effective_n` esclusivamente diagnostico.
- Hard verifier sempre attivo, output policy per i sette stati e dieci stage envelope
  del futuro parser con esiti `complete`, `partial` e `failed`.
- Ruleset `ntruth-core@0.2.0`; le modifiche semantiche a `GEN-001` e `GEN-002`
  avanzano entrambe a `1.1.0`, mentre l'asset storico `0.1.0` resta immutato e
  caricabile per riproducibilita.
- `SampleSheetSpec` v6, CLI di generazione/validazione, ingest MIME-aware e blocco di
  macro, XML con DTD/entity, traversal, symlink e codice eseguibile.
- Persistenza locale SQLite e blob store content-addressed con migrazioni,
  transazioni, revisioni/audit append-only, deduplica e tamper detection.
- Checksum v6 dell'intero `ProjectManifest`, verifica prima di qualsiasi backfill e
  migrazione esplicita dei soli manifest legacy riconoscibili dopo verifica sorgenti.
- Eligibility distinte per training, evaluation e release; `TEST` ed
  `EXTERNAL_CHALLENGE` non sono mai training-eligible e i gruppi anti-leakage
  includono famiglie articolo/dataset/lab/facility/synthetic/counterfactual.
- Workspace prospettico D0 nella UI con wizard, sample sheet, conteggi lifecycle,
  evidence/proof view e canvas esteso dietro opt-in post-v0.1-D.
- Compiler prospettico D0 canonico con API locale, hard verifier, capability gate,
  audit/checksum di sessione, limiti fail-closed e collegamento end-to-end dal wizard;
  i controlli client restano marcati come preview non autorevole.
- Il SampleSheet del wizard rende osservabili per riga anche giornata, operatore
  pseudonimizzato e incubatore, cosi il gate di confondimento non dipende da JSON
  preparato a mano.
- Il confine di ingestione rifiuta output o workspace annidati in una directory
  sorgente, impedendo che copie di run precedenti vengano reingerite dopo la modifica
  o rimozione dei file originali.
- Documentazione operativa v6 per Core Profile, sample sheet, designazione dei dati,
  bootstrap 10-20, calibration 30-50 e feasibility 100-150.
- Contratti PRD v3 per evidenze tipizzate, determinabilità, provenance e grafo esteso.
- Separazione tra `allocation_level` e `application_level`, supporto a contrasti
  multifattoriali ed estimando minimo esplicito.
- Scenari condizionali di `n` e supporto di schema/motore/report alle tre classi
  scientifiche di alert: `DESIGN_REPLICATION`, `ANALYTICAL_DEPENDENCE` e
  `INFERENCE_SCOPE`; tutte le 32 regole dichiarano una classe e un test vieta il
  fallback implicito e congela la mappatura candidata (10/17/5).
- Baseline deterministica locale per ingestione, parsing, estrazione, grafo, regole e report.
- Dodici casi sintetici di regressione, matrice di 128 scenari di contratto per le
  32 regole e test di sicurezza/offline. Le fixture non sono gold né expert-reviewed.
- Draft di Annotation Guideline, Data Management Plan, validation protocol e cards.
- Segmentazione multi-blocco, coreference deterministica e grafo instance-level da sample sheet.
- Target inferenziale, estimando esplicito e compilatore conservativo della
  `DesignSpecification`.
- Correzioni append-only con audit trail, undo/redo, ricalcolo ed export candidate annotations.
- API FastAPI loopback, export RO-Crate/JSON-LD e interfaccia locale di revisione.
- Contratto di fixture positive, negative, ambigue ed eccezioni per tutte le 32 regole.
- Fixture end-to-end generate come file DOCX, XLSX, PDF e JATS autentici; challenge set ampliato.
- Workflow CI, lockfile riproducibili, SBOM e benchmark locale rules-only.
- Run e revisioni append-only isolati, pubblicazione atomica e lock di sessione contro lost update;
  RO-Crate finale con candidate annotations, audit e stato undo/redo/branching verificati.
- Import R/Python/R Markdown read-only (`never_execute`), con estrazione del clustering
  dichiarato come evidenza silver e senza inferire l'allocazione.
- Contratto parser AI v2.0.0 conservato come superficie legacy esplicita; i nuovi
  backend usano i dieci contratti staged v6 e `CandidateGraphSet` candidate-only.
- Contratti fail-closed per autorizzazioni, licenze, snapshot corpus, gruppi anti-leakage,
  lineage e scansione privacy stand-off.
- `privacy-scan.json`, `share-readiness.json`, endpoint e comando CLI per valutare
  esplicitamente `share`/`redistribute`; il gate non esegue trasferimenti e non inferisce
  diritti dai documenti.
- Dieci JSON Schema staged v6 e schema input inclusi negli export/RO-Crate; lo schema
  output v2 storico è rinominato `parser-ai-output-legacy-v2.schema.json`. La crate attribuisce
  Apache-2.0 al software ma non inferisce o sostituisce licenze e diritti del dataset/input.
- Percorso positivo bilingue con Methods statement, tabella di `n`, livelli epistemici e
  checklist DRIVER-aligned informativa e non certificante.
- Riconciliazione documentata tra PRD v1 e v3, checklist dei primi passi umani e template
  di revisione esterna.
- Specifica pubblica autosufficiente, registry machine-readable dei riferimenti R01-R06,
  README operativo, policy di sicurezza/supporto e documentazione open source.
- Gate negativi della distribuzione contro cache, dati locali, `.env` e chiavi private;
  smoke test isolato di wheel e sdist con dipendenze vincolate dal lockfile e modalità
  offline opzionale.
- Contratto CLI coerente: lingua limitata a `it|en`, errori workspace sintetici e
  acknowledgement obbligatorio per domini non validati.
- Pipeline deterministica per supervision records: gate di licenza/review, normalizzazione,
  deduplica esatta/near, conflitti di label, leakage group transitivi, split group-aware,
  synthetic train-only e manifest content-addressed.
- Corsia opzionale `ntruth-ml` per Apple Silicon con profilo Granite 4.1 3B MLX 4-bit
  (ex bootstrap Qwen rimosso dai default),
  doctor e budget disco, download esplicito, verifica checksum, token audit, QLoRA,
  checkpoint/ripresa, early stopping a fasi e logging dell'ambiente.
- Training e generazione v6 vincolati a `GoldParserTarget` adjudicato e
  `CandidateGraphSet` con autorità model; task legacy, determinability e verdict sono
  rifiutati. Un solo retry, metriche candidate-only, temperature scaling
  validation-only, risk-coverage ed export dell'adapter restano fail-closed.
- Valutazione pubblicabile delle fonti dati, budget complessivo da 35,5 GiB e guida
  riproducibile della pipeline MLX; dati, modello e artefatti di lavoro restano ignorati.
- Snapshot e run state MLX schema v2 con verifica content-addressed dei record, deduplica,
  approvazioni, split e checkpoint; i link near-duplicate anti-leakage ignorano il
  target e i conflitti di split sono fail-closed.
- Lineage obbligatoria per prediction, calibrazione ed export: binding tra nome file e
  split, ricostruzione di score/metriche/confidence, ricalcolo della calibrazione e
  blocco di adapter o snapshot estranei.

### Known release blockers

- Il requisito delle 30–60 fixture canoniche complete e revisionate non è soddisfatto
  dalla sola matrice sintetica del test harness.
- La classificazione delle 32 regole, mantenuta nel PRD v6, è implementata ma non
  ancora revisionata da
  biostatistico e wet-lab reviewer indipendenti.
- Dieci Experiment Bundle reali o pubblici con autorizzazione/licenza verificata non sono
  ancora disponibili.
- Gold pilot con doppia annotazione e IAA non disponibile.
- Regole e definizioni non ancora approvate da biostatistico e wet-lab reviewer indipendenti.
- Revisione esterna v0.1 e risultati CI cross-platform su una revisione candidata non sono
  ancora documentati.
- Baseline few-shot su casi reali, fine-tuning scientifico, calibrazione appresa ed
  external validation non sono stati eseguiti; lo smoke MLX sintetico non li sostituisce.
- Nessuna release scientifica o dichiarazione di conformità è autorizzata da questa baseline.
