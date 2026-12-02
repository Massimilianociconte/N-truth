# Estrattore rapido del Train A (pre-grafo) — piano pronto al lancio

Stato al 27 settembre 2026: corpus costruito e verificato, configurazione
collaudata con smoke e stress test di memoria, baseline del modello base
misurata. **Training completo non avviato** (istruzione del proprietario).

Ambito: `LOCAL_AUXILIARY_ENGINEERING_ONLY`. Dati pubblici e sintetici non sono
l'ancora reale: il gate `HOLD_PENDING_REAL_ANCHOR` resta valido per qualunque
claim sul modello.

## 1. Che cosa fa (e che cosa no)

Legge un passaggio (Metodi, legenda, protocollo) e restituisce, un task alla
volta, menzioni **copiate dal testo**:

| Task | Output | Stadio del Train A |
|---|---|---|
| `entities` | `[menzione, TIPO]` (con ruolo C/M per le entita biomediche) | entity_count (nodi) |
| `counts` | citazione, n, intervallo, quantificatore, unita (tipo di nodo) | entity_count (conteggi) |
| `quantities` | quantita, unita, entita e proprieta misurate | entity_count, misure |
| `events` | passi in ordine di esecuzione con oggetti, luogo, condizioni | procedural_event |
| `relations` | `[nested_in / derived_from / located_in / part_of, sorgente, destinazione]` | candidate_relations |

Non costruisce il grafo tipizzato, non assegna offset, non decide l'unita
sperimentale, l'allocazione o l'indipendenza: restano al codice deterministico,
al verificatore e al motore delle regole.

Contratto e codice: `ntruth/training/fast_extract.py` (prompt, parsing,
metriche), `ntruth/training/fast_sources.py` (adattatori).

### Scelte di progetto

- **Citazione invece di offset.** Il formato P0 faceva generare `start`/`end`;
  la baseline B4 aveva F1 circa 0 sulle evidenze. Ora il modello copia il testo
  e gli offset li calcola `locate` (come il guardrail delle citazioni).
- **Schema nel prompt.** Ogni esempio elenca tipi e campi richiesti. Le fonti
  annotano cose diverse; chiedendo solo cio che la fonte annota, nessun esempio
  insegna un falso "assente".
- **Inventari fissi.** Le unita usano sempre i 28 tipi allocabili
  dell'ontologia N-Truth; le entita biomediche i 9 tipi SourceData; i materiali i
  5 tipi WLP. Elencare i soli tipi presenti suggerirebbe la risposta.
- **Testo prima del task.** Piu task sullo stesso passaggio condividono il
  prefisso del prompt e la cache KV: il secondo, terzo e quarto task costano
  quasi solo la generazione.
- **JSON compatto** (array dove possibile): meno token generati.

## 2. Che cosa contengono i dati (e che cosa manca)

| Informazione per N-Truth | Fonti reali | Fonti sintetiche | Lacuna |
|---|---|---|---|
| Entita biomediche e ruolo controllato/misurato | SourceData (legende, 58 mila) | - | etichette SourceData rumorose (tetto circa 0.82-0.83) |
| Materiali, contenitori, strumenti | WLP | - | protocolli, non Metodi di articoli |
| Unita sperimentali (animali, gabbie, pozzetti...) | - | P0 1.1.0 | **nessuna fonte reale** |
| Conteggi con quantificatore e unita | - | P0 1.1.0 | **nessuna fonte reale**; lifecycle (pianificato, analizzato) assente |
| Quantita, unita, entita misurata | MeasEval, WLP | - | MeasEval piccolo (73 paragrafi) |
| Ordine dei passi | X-WLP (ordine di esecuzione), WLP (ordine del testo) | - | protocolli, non Metodi |
| Relazioni di contenimento e derivazione | X-WLP (located_in, part_of) | P0 (nested_in, derived_from) | nested_in e derived_from reali assenti |
| Non riportato contro assente esplicito | - | sonde | solo diagnostica |
| Allocazione contro applicazione | - | sonde | fuori dal perimetro dell'estrattore |

Conclusione onesta: i dati pubblici insegnano bene a leggere entita, materiali,
quantita e ordine dei passi in testo scientifico reale. I campi specifici di
N-Truth (unita sperimentali, conteggi con unita, nesting) hanno solo
supervisione sintetica: servono l'ancora reale annotata e, nel frattempo, silver
da sezioni Metodi reali annotate da un modello insegnante e filtrate.

## 3. Allineamento e pulizia (misurati)

| Problema | Intervento | Effetto |
|---|---|---|
| SourceData in token ("384 - well") | detokenizzazione reversibile | testo naturale; andata e ritorno F1 0.9998 entita, 0.9981 ruoli |
| WLP: 55 coppie di protocolli quasi identici tra split ufficiali | rimozione dal training dei 43 protocolli coinvolti | dev e test non gonfiati |
| X-WLP e sottoinsieme di WLP | split ereditato dal protocollo WLP | nessun protocollo in due split |
| WLP: 124 documenti con sole entita; azioni senza evento | task passi solo con supervisione completa | nessun "argomenti assenti" falso |
| X-WLP: prodotti mescolati agli input | campo "prodotti" non richiesto | nessuna etichetta incoerente |
| **P0-alpha: nel 26% dei conteggi espliciti testo e unita non coincidono** ("n = 8 batches" etichettato Aliquot) | bug del generatore corretto (renderer 1.1.0), test di regressione, P0 rigenerato fuori dagli asset | conteggi coerenti con il testo |
| Contaminazione (13-grammi) | 2 208 esempi di training rimossi (SourceData 1 008, WLP 695, P0 393, X-WLP 112) | nessuna sovrapposizione con dev, test, B4, sonde, casi locali |
| Lunghezza | token misurati con il chat template di MiniCPM | 161 esempi oltre 2 048 token esclusi |
| Menzioni non presenti nel testo | verifica su ogni target | 0 su circa 110 mila menzioni |
| MeasEval: licenza per articolo | tabella di attribuzione da Crossref (versione pubblicata) | 31 articoli CC BY 3.0; 1 CC BY-NC-ND escluso (9 esempi in meno, il resto del build identico) |

## 4. Corpus di training (build deterministico)

| Task | Esempi | Fonti |
|---|---|---|
| entities | 7 252 | SourceData 6 000, WLP 852, P0 400 |
| general (SciRIFF) | 2 261 | 15 sotto-task con licenza chiara |
| events | 1 241 | WLP 841, X-WLP 400 (229 unici, ripetuti) |
| quantities | 1 005 | WLP 852, MeasEval 153 (51 unici x 3) |
| relations | 531 | P0 400, X-WLP 131 |
| counts | 500 | P0 500 |
| **Totale** | **12 790** | 6.90 milioni di token, 1.64 milioni sulle risposte |

Token per esempio: mediana 485, p95 1 034, massimo 2 029. Tetti per fonte e
task e quota di target vuoti (massimo 25%) in `build_fast_extract.py`.

Sviluppo per la selezione: fino a 150 esempi per fonte e task, piu i 39 casi
B4 (unita, conteggi, relazioni). Test separato per fonte, usato una sola volta.

## 5. Pipeline per MiniCPM5-2B

Config: `training/configs/mlx/fast-extract-lora-bf16.yaml`.

| Parametro | Valore | Motivo |
|---|---|---|
| backend | Mac (MLX) oppure Colab GPU (stesso esperimento) | `COMPUTE_BACKEND_DECISION.md` |
| base | bf16 canonica (non quantizzata) | sta nei 24 GB; circa 1.6 volte piu veloce del 4-bit nello smoke; niente rumore di quantizzazione |
| LoRA | tutti i 42 layer, tutti i proiettori lineari | 50.2 M parametri (2.0%): estrazione multi-task |
| rank / scale / dropout | 32 / 2.0 (alpha 64) / 0.05 | in MLX scale = alpha/rank |
| learning rate | 1e-4, warmup 3%, coseno fino a 1e-5 | scheduler contato in aggiornamenti |
| batch | 2 x accumulo 8 = 16 | 9.6 GB tipici, picco 12.3 GB sui 40 esempi piu lunghi (4 x 4: 17.4 GB; i logits su 130 mila voci pesano) |
| durata | 2 epoche = 12 800 iterazioni = 1 600 aggiornamenti | checkpoint ogni quarto di epoca |
| loss | solo risposta (mask_prompt), pensiero spento | stesso template in inferenza |
| lunghezza | 2 048 token | p95 1 034 |

Stima: 4.3-6 ore di training (1.2 s per iterazione misurati) piu circa 2 ore di
selezione (1 444 esempi di sviluppo per la base e 8 checkpoint).

Ripresa: mlx-lm (`--resume-adapter-file`) ricarica solo i pesi; stato
dell'ottimizzatore e scheduler ripartono da zero. Un run interrotto si rilancia
da capo, oppure la ripresa si registra come deviazione nel manifest.

## 6. Valutazione e selezione

- Metriche per task (`fast_extract.score_example`): F1 delle menzioni tipizzate
  (e dei ruoli), F1 dei conteggi (n, intervallo, quantificatore, unita), F1 delle
  quantita (con entita e unita), F1 delle azioni piu tau di Kendall sull'ordine
  e F1 di oggetti, luogo e condizioni, F1 delle relazioni; JSON valido e tasso di
  menzioni non presenti nel testo.
- Punteggio composito per la selezione: conteggi 0.25, relazioni 0.20, passi
  0.20 (F1 e ordine), entita 0.20, quantita 0.15.
- Vincoli fissati prima: JSON valido >= 0.97 e tasso di menzioni inventate non
  superiore alla base (0.03 e un obiettivo riportato, non un veto: la base e a
  0.069). Se nessun checkpoint batte la base, resta la base.
- Checkpoint con pesi identici (l'adapter finale coincide con l'ultimo salvato)
  si valutano una volta sola (SHA-256).
- Test una sola volta sull'adapter scelto (registro anti-ripetizione).
- Confronto con l'83% della lane ausiliaria: `eval_fast_extract.py
  --sourcedata-benchmark` calcola lo stesso F1 seqeval sui token originali,
  anche nella finestra dell'encoder (riferimento: 0.8207 entita, 0.7966 ruoli).

## 7. Baseline del modello base (dev, 40 esempi per file)

MiniCPM5-2B senza adapter, stesso prompt, decodifica greedy, pensiero spento.
Punteggio composito 0.473; JSON valido 99.6%; menzioni non presenti nel testo
6.9%; 131 token generati al secondo.

| Task | Esempi | F1 | Nota |
|---|---|---|---|
| counts | 63 | 0.639 | P0 0.720, B4 0.455; valore e quantificatore 0.833 |
| events | 80 | 0.609 | tau di Kendall 0.969; WLP 0.725, X-WLP 0.481 |
| entities | 158 | 0.336 | recall bassa: SourceData 0.245, WLP 0.220 |
| relations | 96 | 0.293 | P0 0.536; X-WLP 0.000 (quasi sempre lista vuota) |
| quantities | 59 | 0.188 | MeasEval recall 0.062 |

SourceData, stessa metrica della lane ausiliaria (validation, 100 righe): F1
entita 0.397, ruoli 0.416, contro 0.8207 e 0.7966 dell'encoder sul test.

Il formato funziona gia senza training; mancano recall e tipi specifici. Il
training deve alzare soprattutto entita, quantita e relazioni.

## 8. Lancio

```bash
export NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets>
uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825
training/scripts/launch_fast_extract.sh --dry-run
training/scripts/launch_fast_extract.sh
```

Il lancio verifica pesi, hash dei dati, disco e memoria; poi allena, valuta
tutti i checkpoint sul dev (base compresa), sceglie e stampa i comandi del test
unico e del confronto SourceData. Durata complessiva circa 7-8 ore.

## 9. E19: silver dai Metodi reali

La lacuna della sezione 2 riguarda unita sperimentali, conteggi e nesting:
hanno solo supervisione sintetica. E19 la attacca con passaggi Metodi reali,
cioe articoli CC BY o CC0 annotati da un modello insegnante con doppia passata
e adjudication (`SILVER_METHODS_PLAN.md`).

Stessa configurazione di E18; il build aggiunge il silver con
`build_fast_extract.py --silver` e lascia invariato il resto, compreso
`valid.jsonl`. E18 ed E19 si confrontano sugli stessi file di sviluppo, quelli
del build E19 con il dev silver. Il test silver si usa una volta.

## 10. E20: dati v1.3, fase dei conteggi, varianti

Il 29 settembre il proprietario ha chiesto di portare il training al massimo
possibile senza revisione umana. Il limite era nei dati (sezione 2), quindi il
lavoro e soprattutto sui dati; la ricetta si confronta dopo, sullo sviluppo.

| Leva | Che cosa | Dove |
|---|---|---|
| A. Etichette coerenti | linee guida v1.3 e uniformazione deterministica del primo silver | `SILVER_METHODS_PLAN.md` sezione 6.1 |
| E. Ciclo di vita | ogni conteggio con la fase (`stage`) nel contratto e nel silver | sezione 6.2 del piano silver; `TaskSpec.count_stages` |
| D. Costrutti rari | silver mirato: 650 passaggi su gabbie, cucciolate, coorti, pool, lotti, repliche, esclusioni, n pianificati e analizzati | sezione 6.3 del piano silver |
| B. Decodifica vincolata | JSON dello schema del task, vocabolari chiusi, stringhe copiate dal passaggio | `ntruth/training/constrained.py`, `eval_fast_extract.py --constrained` |
| F. Ricetta | tre varianti fissate prima dei risultati, confrontate sullo stesso sviluppo | `training/scripts/sweep_fast_extract.py` |

### 10.1 Build E20

`training/silver/finalize_e20.sh`: riconciliazione dei due silver con
uniformazione e fasi (si ferma con contese aperte), attribuzione per articolo,
due build (`build-e20` e `build-e20-taskweights`), piano delle varianti e
impronta della tokenizzazione.

- `--silver` si ripete: primo silver (fonte `silver_methods`) e silver mirato
  (fonte `silver_targeted`, riconosciuto dal profilo della selezione), con
  tetti e file di sviluppo per fonte. I gruppi di leakage restano per articolo
  su tutte le fonti silver.
- `--silver-upsample TASK=K` ripete gli esempi silver di training del task dopo
  la scelta, senza consumare il generatore casuale: i file di sviluppo restano
  identici fra i due build (lo sweep lo verifica sugli hash).
- Senza `--silver` il build resta identico byte per byte a E18 (verificato di
  nuovo il 29 settembre: train `b86b676d`, valid e tutti i file di sviluppo).
- I conteggi con fase usano il prompt con la fase anche quando la lista e vuota
  (`_count_stages` nel record finale). P0 e B4 restano senza fase.

### 10.2 Varianti (F)

| Variante | Dati | Ricetta |
|---|---|---|
| `e20-base` | build E20 | quella di E18 (LoRA r32, scale 2, lr 1e-4, 2 epoche) |
| `e20-taskweights` | build E20 con conteggi e relazioni silver ripetuti 2 volte | come sopra |
| `e20-taskweights-lr2e-4` | come la precedente | lr di picco 2e-4, coseno fino a 2e-5 |

Iterazioni pari agli esempi di training (2 epoche con batch 2), 8 checkpoint,
scheduler contato in aggiornamenti come in E18. Ogni variante sceglie il suo
checkpoint sul dev con il composito; fra le varianti vince il composito piu
alto sullo stesso dev. Il test resta chiuso e si esegue una sola volta
sull'adapter scelto.

```bash
NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets> training/silver/finalize_e20.sh
uv run python training/scripts/sweep_fast_extract.py run      # circa 7-9 ore per variante
uv run python training/scripts/sweep_fast_extract.py summary
```

### 10.3 Decodifica vincolata (B), misurata sul modello base

Stesso dev della baseline (40 esempi per file), modello base senza adapter,
decodifica greedy contro vincolata (`eval_fast_extract.py --constrained`).

| | Greedy | Vincolata |
|---|---|---|
| Punteggio composito | 0,475 | 0,463 |
| JSON valido | 99,6% | 99,8% |
| Menzioni non presenti nel testo | 6,7% | 0,0% |
| Conteggi F1 | 0,639 | 0,639 |
| Entita F1 | 0,332 | 0,352 |
| Passi F1 | 0,609 | 0,593 |
| Quantita F1 | 0,188 | 0,177 |
| Relazioni F1 | 0,308 | 0,242 |

Tre versioni prima di questa:
- la prima vietava il blocco Markdown con cui il modello base apre quasi ogni
  risposta: cambiava la traiettoria e alcuni conteggi diventavano `[]`
  (composito 0,448);
- la seconda lo ammetteva, ma restavano cicli: quando il modello non puo copiare
  cio che vuole, ripete lo stesso elemento fino al limite di token (JSON valido
  su WLP 0,875);
- la terza chiude la lista quando un elemento si ripete piu volte delle
  occorrenze nel passaggio (o una relazione gia data): JSON valido sopra il
  greedy.

Il calo nelle relazioni e un artefatto del modello base: in greedy su X-WLP
risponde spesso `[[]]`, forma sbagliata che la metrica ignora; il vincolo la
vieta e lo obbliga a scrivere relazioni vere, che li sono falsi positivi. Il
modello allenato risponde gia nella forma giusta, quindi il confronto che conta
e sugli adapter di E20: la selezione resta in greedy (come E18) e la versione
vincolata si misura in piu sull'adapter scelto.

### 10.4 Stato al 30 settembre

Silver mirato completato e riconciliato (piano silver, sezione 6.3);
`finalize_e20.sh` eseguito senza contese aperte.

| Build | Esempi di training | Token | Silver nel training |
|---|---|---|---|
| E18 (`build`) | 12 790 | 6,9 M | nessuno |
| `build-e20` | 18 253 | 10,5 M | primo silver 3 601, silver mirato 1 862 |
| `build-e20-taskweights` | 20 725 | 12,0 M | primo silver 5 223, silver mirato 2 712 |

I file di sviluppo sono identici fra i due build E20 e comprendono quelli del
silver mirato; la tokenizzazione MLX coincide con quella di riferimento su
train e valid. Lo sweep e partito il 30 settembre alle 06:23 UTC sul Mac, in
sequenza: circa 0,64 iterazioni al secondo con picco di memoria 10,1 GB, quindi
circa 8 ore di training per `e20-base` e 9 per ciascuna variante con i pesi,
piu la selezione sul dev. Al termine: `sweep_fast_extract.py summary`, poi
`constrained` sull'adapter scelto.

### 10.5 E21: silver v1.4 e terzo giro

Lo sweep E20 si e interrotto il 30 settembre verso le 07:20 UTC a 1 200
iterazioni: il processo e scomparso senza errori nel log, probabilmente per
pressione di memoria mentre girava anche una build Xcode (24 GB in tutto).
Nessun checkpoint era ancora salvato. Il piano cambia:

- su E20 gira solo `e20-base`, rilanciato in una sessione staccata
  (`sweep_fast_extract.py run --only e20-base`): e il riferimento dei dati v1.3
  e il modello per l'audit del rumore (piano silver, sezione 7.4);
- le tre varianti (ricetta di E18, pesi per compito, lr 2e-4) girano sui dati
  E21 (`sweep_fast_extract.py --experiment e21 run`), con la stessa regola:
  scelta sul dev, test una volta sulla variante scelta.

`training/silver/finalize_e21.sh` riconcilia i silver con la v1.4 (i giri di
revisione `review-v14-*` entrano per ultimi), aggiunge il terzo giro se e
annotato, costruisce `build-e21` e `build-e21-taskweights` e controlla la
tokenizzazione. Negli esempi v1.4 lo schema dei conteggi ammette unita `""`
(`count_unit_optional`); gli esempi E20 restano identici.

Build E21 (30 settembre, 18:58 UTC), con il terzo giro:

| Build | Esempi di training | Token | Silver |
|---|---|---|---|
| `build-e21` | 19 704 | 11,6 M | primo 3 736, mirato 1 941, terzo giro 1 237 |
| `build-e21-taskweights` | 22 987 | 13,5 M | conteggi e relazioni silver ripetuti due volte |

Per compito, `build-e21` ha conteggi 2 165 (E20: 1 648), relazioni 2 149
(1 855), quantita 2 830 (2 508), entita 9 058 (8 740); eventi e generale
invariati. Controlli: `valid.jsonl` (il dev di selezione, 600 esempi) e
identico byte per byte a quello di E20, cosi come tutti i file di valutazione
non silver; cambiano solo i dev e i test del silver (etichette v1.4) e si
aggiungono quelli del terzo giro (`silver_targeted2`). La tokenizzazione MLX
coincide con quella di riferimento su train e valid. Il confronto fra `e20-base`
e le varianti E21 sui dev del silver va fatto sulle etichette v1.4: l'adapter
`e20-base` va valutato anche su `build-e21/eval`.

`e20-base` si e fermato una seconda volta a 900 iterazioni (Mac in stop con
il coperchio chiuso a batteria); e ripartito da zero alle 18:33 UTC con
`caffeinate -dimsu`, a circa 0,68 iterazioni al secondo. Il Mac deve restare
acceso e collegato alla corrente: senza checkpoint prima di 2 281 iterazioni
ogni stop riparte da zero, e la ripresa di MLX non conserva stato
dell'ottimizzatore e schedule, quindi non e equivalente.

`e20-base` ha completato il training il 1 ottobre alle 04:40 UTC (18 253
iterazioni, val loss 0,144). La selezione sul dev e stata fermata su richiesta
dopo tre candidati (composito: base 0,3625, 2 281 iterazioni 0,6809, 4 562
0,7161); riprende con `sweep_fast_extract.py run --only e20-base`, che non rifa
il training e salta i candidati gia valutati (`eval_fast_extract.py --resume`).

Selezione completata il 2 ottobre alle 00:02 UTC: scelto l'ultimo checkpoint
(`0018248`), composito sul dev 0,829 (base 0,362). Il composito cresce per tutto
il run (0,681 a 2 281 iterazioni, 0,794 a 6 843, 0,814 a 11 405, 0,829 alla fine)
con un plateau nelle ultime tre valutazioni; JSON valido 99,8%, menzioni non nel
testo 0,17% (base 7,4%).

| Compito | F1 base | F1 `0018248` |
|---|---|---|
| conteggi | 0,394 | 0,906 |
| entita | 0,278 | 0,818 |
| eventi | 0,618 | 0,762 |
| quantita | 0,126 | 0,911 |
| relazioni | 0,147 | 0,632 |

Per fonte: silver conteggi 0,916 e 0,844, relazioni 0,640 e 0,625; SourceData
entita 0,820 (metrica del build, non quella seqeval della lane); WLP eventi
0,896. Punti deboli: relazioni xWLP (`located_in`/`part_of`, 67 relazioni nel
dev) 0,088 e B4 entita con precisione 0,39 (41 entita annotate, il modello ne
trova il doppio). Il sintetico P0 e saturo (0,98-1,00) e non distingue piu i
checkpoint. Il test non e stato eseguito: si esegue una volta sulla variante
scelta fra E20 ed E21.

`write_run_manifest.py` leggeva la config come JSON e si fermava sulla config
YAML di MLX-LM: corretto (YAML o JSON per estensione; il modello di una config
MLX-LM e il suo percorso).

### 10.6 Correzioni dei dati prima del build E21 (2 ottobre)

L'analisi degli errori di `e20-base` sul dev ha trovato due difetti nei
convertitori, non nel modello. Si correggono prima di ricostruire E21; nessun
training.

**Offset X-WLP.** Le frasi del grafo X-WLP hanno gli spazi normalizzati (spazi
finali tolti, spazi multipli ridotti), ma gli offset dei nodi contano quelli del
testo WLP originale. Dopo ogni riga con spazi in piu gli span scivolano in avanti
di uno o piu caratteri ("eagent I " per "Reagent I", "ube " per "tube"). Il
confronto con i testi WLP degli stessi protocolli lo conferma: le righe
differiscono solo negli spazi.

| File (build E20/E21) | Menzioni | Pezzi di parola |
|---|---|---|
| dev eventi X-WLP | 2 087 | 667 (32%) |
| dev relazioni X-WLP | 134 | 33 (25%) |
| test eventi X-WLP | 2 398 | 525 (22%) |
| training, eventi tipizzati | 10 642 stringhe | 1 093 con spazi ai bordi |

Il modello imparava menzioni spezzate (gli eventi X-WLP sono ripetuti due volte
nel training) e risposte giuste contavano come errori. Il difetto spiega in parte
perche gli eventi X-WLP non migliorano rispetto alla base (F1 0,51 contro 0,49).
Non spiega le relazioni X-WLP: riallineando il gold a mano, `e20-base` passa solo
da 0,088 a 0,138. Il resto e convenzione (X-WLP annota poche relazioni
`located_in`, legate al grafo del processo) con 131 esempi di training contro
circa 1 900 relazioni silver.

Correzione (`xwlp_node_spans`), in tre passi per nodo:

1. le parole: ogni nodo ha `word_spans`, coppie (frase, parola separata da
   spazi) che non dipendono dagli spazi; lo span e quello delle sue parole se
   contiene il `display_name` del nodo;
2. l'offset in caratteri, se coincide con il nome;
3. l'unica occorrenza intera del nome fra 40 caratteri prima e 8 dopo l'offset
   (lo scarto viene dagli spazi in piu, quindi l'offset sta dopo la menzione);
   con due occorrenze nella finestra il nodo resta non ancorato.

Il testo WLP dello stesso protocollo non basta: in 65 protocolli su 275 X-WLP
usa un'altra versione del testo (frasi divise in altro modo, "30 %" contro
"30%", numeri di passo diversi). Sull'archivio, con i protocolli duplicati gia
tolti: 11 797 nodi ancorati su 11 821 (99,8%); una finestra che usa uno dei 24
nodi rimasti esce dal build, contata in `manifest.sources.xwlp.alignment` (il
build si ferma oltre il 5%): 497 finestre tenute, 13 scartate (2,5%); menzioni
che sono pezzi di parola dal 32% allo 0,2%.

**Bordi degli span WLP.** Le annotazioni WLP originali includono a volte lo
spazio indivisibile dopo la parola o perdono una lettera ("cell pelle",
"supernatan", "ysate", "paper towe"): dallo 0,2 all'1% delle menzioni di entita
ed eventi. `tidy_span` le porta alla parola intera quando mancano al piu due
lettere, mai fra cifre e lettere.

**Controllo nel build.** `manifest.gold_integrity` conta, per fonte e task, le
menzioni gold assenti dal passaggio o che sono pezzi di parola. Sui file E21
attuali: silver, SourceData e P0 a zero assenti; unita incollate ai numeri
("5g", "10x") non contano come pezzi; B4 ha 8 menzioni astratte ("primary
units") non copiabili, per costruzione.

**Composito sui dati reali.** P0 sintetico e saturo (0,98-1,00 su 150 esempi per
task) e B4 annota solo l'unita sperimentale, non tutte le menzioni di unita (da
qui la precisione 0,39 sulle entita B4). Da E21 i report riportano anche
`composite_real`, senza P0 e B4: misura in piu, fissata prima dei risultati; la
selezione resta sul composito. `e20-base` sul dev E20: composito 0,829,
`composite_real` 0,795 (relazioni 0,511 invece di 0,632).

Effetto sui confronti: cambiano i file X-WLP e WLP di sviluppo e test, oltre ai
silver. `e20-base` si rivaluta sul nuovo `build-e21/eval` prima di confrontarlo
con le varianti E21 (`local-data/fast-extract/runs/e20-base/dev-build-e21`).

**Colab.** Training e selezione girano su GPU Colab con la stessa pipeline;
sul Mac resta solo il test, una volta. Dettagli in
`COMPUTE_BACKEND_DECISION.md` sezione 7 e istruzioni in
`training/colab/LEGGIMI-drive.md`.

**Build E21 rifatto (2 ottobre, 08:38 UTC)** con le correzioni sopra e i silver
dopo l'audit del rumore e il giro di coerenza v1.5 (copie su FLASH128 in
`checkpoints/20261002T081351Z`; i build precedenti restano in
`build-e21*.v14-<ts>` e `build-e21*.prev-<ts>`).

| Build | Esempi di training | Conteggi | Relazioni | X-WLP |
|---|---|---|---|---|
| `build-e21` | 19 709 | 2 167 | 2 152 | 497 finestre in tutto, 13 scartate |
| `build-e21-taskweights` | 23 003 | conteggi e relazioni silver due volte | | |

Tokenizzazione identica a quella di riferimento su train e valid di entrambi i
build. Menzioni gold rotte sopra l'1%: solo B4 (menzioni astratte, per
costruzione).

**Campione di sviluppo, da E21 indipendente per fonte.** Fino al primo build del
2 ottobre il dev si estraeva con il generatore del build dopo il mix del
training: la correzione X-WLP (229 finestre di training contro 215) aveva
cambiato i campioni di tutte le fonti. Ora ogni (fonte, task) ha il suo
generatore (`dev_rng`, seme `dev:<seed>:<fonte>/<task>`) e `valid.jsonl` il suo:
una correzione futura cambia solo il dev della fonte toccata. Il dev E21 e quindi
un'estrazione nuova rispetto a E20 (B4 e il test SourceData restano identici);
nessun rischio di leakage, perche la contaminazione si controlla su tutti gli
split tenuti fuori. I numeri E20 sul vecchio dev non si confrontano con E21:
`e20-base` si rivaluta sul dev E21 (`MODE = "reference"` su Colab, oppure sul
Mac) prima del confronto. Da qui in poi il build senza `--silver` non e piu
identico byte per byte a E18.
