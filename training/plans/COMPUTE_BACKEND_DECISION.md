# Backend di calcolo del fine-tuning E18: Mac o Colab GPU, stesso esperimento

Stato al 27 settembre 2026.

1. **Prima analisi.** Il Mac restava la scelta per un singolo run: ADR-0015
   limita il cloud e le determinazioni D1/D2 erano solo locali (sezioni 2-3).
2. **Decisione del proprietario.** Colab con Drive privato, per l'intero build.
   Registro: `DUR-20260927-COLAB-E18` e `RATIFICA-20260927.md` sul volume
   dati. È un'eccezione personale, provvisoria e revocabile.
3. **Lane Colab pronta** (sezione 5). Replica mlx-lm, con equivalenza misurata
   sul Mac (sezione 6).

Nessun backend autorizza il training sostanziale: `HOLD_PENDING_REAL_ANCHOR`
resta valido. E18 è ingegneria ausiliaria.

## 1. Carico di lavoro

| Voce | Valore |
|---|---|
| Modello | MiniCPM5-2B, `LlamaForCausalLM`, 42 layer, hidden 2 048, GQA 16/2, vocabolario 130 560, bf16 |
| Adattamento | LoRA r 32 su tutti i proiettori lineari: 50.2 M parametri (2.0%) |
| Dati | 12 790 esempi, 6.90 M token per epoca, 12 800 iterazioni (2 epoche) |
| Calcolo | circa 1.9e17 FLOP |

## 2. Confronto tecnico

| | Mac M5 Pro 24 GB, MLX | Colab A100 40 GB | Colab L4 24 GB | Colab TPU |
|---|---|---|---|---|
| Training | 4.3-6 h misurate | stima 0.5-1 h | stima 1.5-2.5 h | port del modello necessario |
| Selezione | circa 2 h sul Mac | sul Mac (adapter già in formato mlx-lm) | come A100 | come A100 |
| Costo | nessuno | circa 5.4 unità/ora | circa 1.7 unità/ora | variabile |
| Ripresa | solo pesi (mlx-lm) | completa (pesi, momenti, contatori, stato casuale) | come A100 | - |

**TPU esclusa:** richiede un port JAX o XLA con lunghezze fisse. Il guadagno non
ripaga la perdita di equivalenza. **T4 esclusa:** niente bf16 nativo.

Consumo in unità di calcolo da
[Chris McCormick, marzo 2026](http://mccormickml.com/2024/04/23/colab-gpus-features-and-pricing/).

## 3. Governance

| Vincolo | Stato |
|---|---|
| ADR-0015: cloud solo con grant e scope enumerato | eccezione personale del proprietario, scope enumerato nel record d'uso; da ratificare |
| D1 SourceData, solo locale | esteso dal proprietario al Drive privato e al runtime Colab |
| D2 MeasEval: tabella di attribuzione per articolo prima di ogni uso non locale | tabella fatta da Crossref: 31 articoli CC BY 3.0, 1 CC BY-NC-ND escluso dal build in ogni caso |
| Mai nel cloud | split di test, file di sviluppo per la selezione, sonde, casi locali, articoli della validazione locale, pesi del modello |

`valid.jsonl` contiene 49 casi B4 sintetici del progetto. Servono solo per la
loss di validazione, come nel run locale.

## 4. Organizzazione su Drive

Cartella privata `dataset-n-truth`, una sottocartella immutabile per ogni
versione del build:

```
dataset-n-truth/
├── fast_extract_colab.ipynb
├── lanes/fast-extract-<sha8 del train>/
│   ├── lane-manifest.json        SHA-256 e dimensione di ogni file
│   ├── data/                     train.jsonl.gz, valid.jsonl.gz, build-manifest.json
│   ├── code/train_lora_torch.py
│   ├── configs/fast-extract-lora-bf16.yaml
│   └── metadata/                 provenienza del modello, impronta della tokenizzazione,
│                                 attribuzione MeasEval, record d'uso
└── runs/<RUN_ID>/                creata dal notebook: adapter/, log, metriche, registro
```

**Flusso dei dati:**
1. Drive → verifica degli hash.
2. Copia e decompressione sul disco del runtime.
3. Training → checkpoint su Drive ogni 1 600 iterazioni.

Il training non legge mai da Drive. I gzip sono deterministici (mtime 0), quindi
lo stesso build produce gli stessi byte.

Il plugin Drive trasferisce i contenuti attraverso i messaggi dell'assistente:
va bene per i file di testo, non per i 5 MB di dati compressi. Quei due file si
trascinano nella cartella `data/`, oppure il notebook li chiede al primo avvio e
li verifica.

## 5. Lane Colab

| Componente | Ruolo |
|---|---|
| `training/colab/train_lora_torch.py` | backend PyTorch della config mlx-lm: stessa YAML, stessi dati, stessi batch, adapter in formato mlx-lm |
| `training/colab/fast_extract_colab.ipynb` | orchestrazione: GPU, librerie fissate, Drive, verifica hash, modello dal Hub, training, registro |
| `training/colab/prepare_lane.py` | cartella da caricare con `lane-manifest.json` |
| `training/colab/check_equivalence.py` | confronto con mlx-lm sul Mac (richiede torch e mlx) |

Comportamenti di mlx-lm 0.31.3 replicati alla lettera, perché valgono anche per
il run locale:

- **Ordine dei batch.** `CacheDataset.itemlen` restituisce il numero di chiavi
  del record, non il numero di token. Quindi i batch non sono ordinati per
  lunghezza: sono coppie consecutive del file, in ordine casuale per epoca.
- **Pensiero.** `TokenizerWrapper` aggiunge `enable_thinking=True`: il prompt
  mascherato termina con `<think>\n`.
- **Ultimo target.** La maschera della loss include il token dopo la fine della
  sequenza, cioè `<s>` preso dal padding.
- **Ottimizzatore.** AdamW di MLX non applica la bias correction e il primo
  aggiornamento usa `warmup_init`.

## 6. Equivalenza misurata sul Mac

| Controllo | Esito |
|---|---|
| Tokenizzazione | 12 790 + 600 esempi identici a `ChatDataset`; l'impronta è nel manifest e il notebook la ricontrolla |
| Batch e valutazioni | identici per 6 410 iterazioni, cambio d'epoca compreso, con 5 estrazioni di validazione |
| Scheduler e ottimizzatore | differenza massima 1.5e-11 e 6e-8 dopo 70 aggiornamenti |
| Loss, float32 | entro lo 0.2% (quattro batch, LoRA non nullo) |
| Loss, bf16 | entro l'1.6% (arrotondamento; mlx-lm calcola la cross-entropy in bf16) |
| 16 iterazioni affiancate | stessi token per report (620, 1 447, 2 446, 3 768), stesso learning rate, loss entro l'1% |
| Ripresa | interrotto a 8, ripreso, val loss finale identica |
| Formato | gli adapter prodotti da torch si caricano con `mlx_lm` e passano per `eval_fast_extract.py` |
| Notebook | eseguito per intero con Drive, Colab e CUDA simulati, compreso il caricamento dei dati mancanti |

Non verificabile senza una GPU NVIDIA: velocità reale e memoria su CUDA. Il
notebook offre `SMOKE = True`, circa 3 minuti, prima del run completo.

## 7. Varianti E21 e selezione su Colab (2 ottobre)

Su richiesta del proprietario anche la selezione dei checkpoint gira su Colab:
sul Mac resta solo il test, una volta, sull'adapter scelto. Registro d'uso
`DUR-20261002-COLAB-E21` (estende quello di E18: silver, file di sviluppo,
adapter di `e20-base`; mai file di test).

| Componente | Ruolo |
|---|---|
| `prepare_lane.py --variant` | una lane per variante dello sweep, con la sua config e l'attribuzione di ogni silver |
| `torch_infer.py` | generazione PyTorch di `eval_fast_extract.py --backend torch`: prompt, token di stop e decodifica greedy come `mlx_lm.batch_generate`, adapter caricato sugli stessi moduli LoRA del training |
| `prepare_selection.py` | cartella di selezione: codice di valutazione (zip), file di sviluppo di E21 ed E20 (zip, mai test), adapter di `e20-base` e le sue predizioni MLX |
| `fast_extract_select_colab.ipynb` | tre modalita: `equivalence` (prima, una volta), `reference` (`e20-base` sul dev E21), `select` (checkpoint di una variante e base, con ripresa e base riusata fra le varianti) |
| `LEGGIMI-drive.md` | ordine dei passi, tempi, costi |

Il notebook di training sceglie la lane dalla variante (`VARIANT`) e scrive i
checkpoint in `runs/<variante>/adapter`, dove il notebook di selezione li legge.

| Variante | Iterazioni | Training A100, stima | Training L4, stima |
|---|---|---|---|
| `e21-base` | 19 709 | 1-1,5 h | 3-4 h |
| `e21-taskweights` | 23 003 | 1,2-1,8 h | 3,5-5 h |
| `e21-taskweights-lr2e-4` | 23 003 | 1,2-1,8 h | 3,5-5 h |

Selezione: 2 327 esempi di sviluppo per candidato; 8 checkpoint per variante, la
base una volta sola. La stima iniziale (10-20 minuti per candidato) era
ottimista: l'equivalenza ne ha misurati circa 35 (sotto).

**Equivalenza della valutazione, misurata sul Mac** (modello Llama minuscolo con
il tokenizer di MiniCPM5, CPU):

| Controllo | Esito |
|---|---|
| Prompt, token di stop, `encode` | identici a `TokenizerWrapper` di mlx-lm (777 token) |
| Strato LoRA (q_proj, down_proj) | uguale entro un'unita di arrotondamento bf16 |
| Effetto dell'adapter sui logit | correlazione 0,9999 fra torch e MLX |
| Padding dei batch | batch 1 e batch 4 danno le stesse uscite in entrambi i backend |
| Pipeline completa | `eval_fast_extract.py --backend torch` e il notebook (Drive, Colab e Hub simulati): selezione, ripresa, base riusata, riepilogo |

Resta una differenza fra le implementazioni del modello base (transformers e
MLX): in float32 su CPU, logit entro 7e-3 (media 6e-4). Con il modello minuscolo
casuale, dove primo e secondo token distano circa 1e-2, la generazione greedy
diverge dopo qualche token. Sul modello vero la misura e la modalita
`equivalence`: `e20-base` sul dev E20 contro le sue predizioni MLX; la selezione
su Colab vale solo se il composito differisce al piu di 0,01 (regola fissata
prima del confronto), altrimenti la selezione torna sul Mac.

**Equivalenza sul modello vero, misurata su Colab il 2 ottobre** (`e20-base`,
dev E20, batch 32; `runs/e20-base/equivalence-build-e20-torch/equivalence.json`
su Drive): **superata**.

| Misura | Valore |
|---|---|
| Composito torch / MLX | 0,8284 / 0,8289 (delta -0,0005) |
| JSON valido (torch) | 0,998 |
| Uscite identiche al carattere | 90,6% |
| Delta F1 per compito | conteggi -0,007, entita -0,001, relazioni +0,008, quantita -0,001, eventi +0,001 |
| Tempo | circa 35 minuti per un candidato (dal log) |

La selezione dei checkpoint su Colab vale quindi come quella del Mac. Con circa 35
minuti per candidato, una variante (8 checkpoint e la base) richiede circa 5 ore;
la base si valuta una volta e si riusa per le varianti successive.

**Primi run E21 su Colab (2 ottobre, A100-SXM4 80 GB).**

| Run | Esito |
|---|---|
| Riferimento: `e20-base` sul dev E21 | composito 0,8115 (reale 0,778), JSON valido 0,999; 38 minuti, 124 token generati al secondo |
| Training `e21-base` | 19 709 iterazioni, 2 463 aggiornamenti, 8 checkpoint e finale; 1,66-1,77 it/s (circa 3,2 ore attive); memoria massima 8,7 GB |
| Ripresa | sessione caduta dopo l'iterazione 12 400, ripresa da 12 280: loss di training sulle stesse finestre 0,076/0,076 e 0,107/0,106; il contatore dei token addestrati perde le 30 iterazioni fra l'ultimo report e il checkpoint (circa 9 mila su 5,04 milioni, solo il registro) |
| Val loss di `e21-base` | 0,556 all'inizio; 0,174, 0,137, **0,109** (7 368), 0,117, 0,120, 0,131, 0,120, 0,116; finale 0,114 |

Rispetto al dev E20 (composito 0,829) il riferimento cambia per compito: eventi
da 0,762 a 0,860 (X-WLP da 0,512 a 0,815: i gold ora sono parole intere, come le
predizioni), conteggi da 0,906 a 0,812 (il valore regge, 0,929; cambia l'unita,
rietichettata dal silver v1.4 e dall'audit del rumore, che `e20-base` non ha
visto), entita 0,814, relazioni 0,617, quantita 0,913. Le varianti E21 si
confrontano con 0,8115, non con 0,829.

La memoria usata (8,7 GB) entra anche in una L4: piu lenta, ma con un costo
orario molto piu basso; la ricetta (batch 2, accumulo 8) resta la stessa.

**Selezione di `e21-base` e training di `e21-taskweights` (2-3 ottobre).**

| Run | Esito |
|---|---|
| Selezione `e21-base` (A100) | 10 candidati (base, 8 checkpoint, finale) in 6,25 ore, circa 37 minuti ciascuno |
| Curva del composito | base 0,346; 0,710, 0,758, 0,789, 0,780, 0,807, 0,822, 0,815, **0,8285** (19 648), finale 0,825 |
| Scelto | `0019648`: composito 0,8285 (reale 0,797), JSON valido 0,998, menzioni non supportate 0,05% (base 8%) |
| Training `e21-taskweights` (L4) | 23 003 iterazioni in 6 ore senza riprese, 1,09 it/s (A100: 1,7), memoria massima 9,0 GB |

Per compito, `e21-base` contro `e20-base` sullo stesso dev E21: conteggi 0,812 ->
0,832 (con la fase 0,578 -> 0,665), relazioni 0,617 -> 0,663 (silver terzo giro
0,446 -> 0,642, X-WLP 0,149 -> 0,208), eventi 0,860 -> 0,881, entita 0,814 ->
0,819 (ruoli 0,748 -> 0,785), quantita 0,913 -> 0,911. Da tenere d'occhio:
SciRIFF generale (fuori dal composito, misura di non dimenticanza) scende da
0,583 a 0,523 di F1 sui token, JSON valido da 0,83 a 0,77.

La val loss del training non predice il checkpoint: la minima di `e21-base` e a
7 368 (composito 0,789), il migliore e a 19 648. Ogni valutazione usa 100 batch
di validazione estratti a caso dai 300 (come mlx-lm), quindi le loss sono rumorose
e non confrontabili fra varianti; decide il composito sul dev.

**Selezione di `e21-taskweights` e training di `e21-taskweights-lr2e-4` (3 ottobre).**

| Run | Esito |
|---|---|
| Selezione `e21-taskweights` (A100) | 10 candidati in circa 6 ore; interrotta verso le 20:40 durante il penultimo candidato e ripresa dai candidati gia valutati |
| Curva del composito | base 0,346; 0,726, 0,754, 0,800, 0,813, 0,828, 0,828, 0,836, **0,8445** (22 976), finale 0,843 |
| Scelto | `0022976`: composito 0,8445 (reale 0,817), JSON valido 0,9986, menzioni non supportate 0,06% (base 8%) |
| Training `e21-taskweights-lr2e-4` (L4) | 23 003 iterazioni. A 18 750 Drive si e staccato (`FileNotFoundError` su `train-metrics.jsonl`, stessa ora della selezione); ripreso da 17 232, circa 25 minuti persi, 6,4 ore in tutto |

Per compito, `e21-taskweights` contro `e21-base` sullo stesso dev: conteggi 0,832 ->
0,861, relazioni 0,663 -> 0,695 (silver terzo giro 0,642 -> 0,691), quantita
0,911 -> 0,924, entita 0,819 -> 0,823, eventi 0,881 -> 0,875. SciRIFF generale
recupera in parte: 0,523 -> 0,569 di F1 sui token (JSON valido 0,77 -> 0,83).
Scendono di poco la fase dei conteggi (0,665 -> 0,647), i ruoli SourceData
(0,785 -> 0,771) e le relazioni X-WLP (0,208 -> 0,180). Il migliore cade a fine
schedule (22 976 su 23 003): la curva sale ancora fino all'ultimo checkpoint.

**Selezione di `e21-taskweights-lr2e-4` e scelta della variante (4 ottobre).**

| Run | Esito |
|---|---|
| Selezione `e21-taskweights-lr2e-4` (A100 40 GB) | 10 candidati in 6,2 ore; `0002872` scartato (JSON valido 0,955 < 0,97) |
| Curva del composito | base 0,346; 0,559, 0,741, 0,780, 0,794, 0,815, 0,823, 0,826, **0,8347** (22 976), finale 0,8346 |
| Per compito (22 976) | conteggi 0,829, entita 0,822, relazioni 0,699, quantita 0,912, eventi 0,871 |

| Variante | Checkpoint | Composito dev | Reale |
|---|---|---|---|
| **`e21-taskweights`** | 0022976 | **0,8445** | **0,8172** |
| `e21-taskweights-lr2e-4` | 0022976 | 0,8347 | 0,8075 |
| `e21-base` | 0019648 | 0,8285 | 0,7973 |
| `e20-base` (riferimento) | 0018248 | 0,8115 | 0,7780 |

Il passo di picco 2e-4 parte peggio (primo checkpoint fuori vincolo JSON) e resta
sotto 1e-4 per tutta la curva; perde soprattutto sui conteggi (0,861 -> 0,829).
Scelta sul dev: `e21-taskweights`. Il test si esegue una volta sul Mac con
`local-data/fast-extract/runs/e21-taskweights/test-tonight.sh` (verifica SHA-256
dell'adapter, prova tecnica sul dev, poi il test con il registro anti-ripetizione).
