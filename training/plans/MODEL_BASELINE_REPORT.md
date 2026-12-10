# Baseline di MiniCPM5-2B (immutabile)

Eseguita il 27 settembre 2026. Ogni miglioramento successivo si misura contro
questi numeri; i file di origine non si rigenerano.

## Configurazione

| Campo | Valore |
|---|---|
| Modello | `openbmb/MiniCPM5-2B-MLX` @ `8a9ad7539ac86281d0ac2b017ba04a5de53fe9a3` |
| Peso | `model.safetensors`, 1 416 035 216 byte, SHA-256 `c207798696a4a454e7ac211b25227625466c693335941cee8904fb922f295cc1` |
| Canonico bf16 | `openbmb/MiniCPM5-2B` @ `12a3808a956f869c767195e9266b59c4d21d92e2`, SHA-256 `14fb8e7f0a18d53d1f239773758bf581cee7e456a4523a54622c3a245b64402c` |
| Backend | MLX-LM 0.31.3, MLX 0.32.0, Metal (MacBook Pro M5 Pro, 24 GB) |
| Decoding | greedy, temperatura 0, seed 0, pensiero spento (`enable_thinking=false`) |
| Suite | B4, 39 casi DEVELOPMENT, 3 demo per il few-shot |

## Comandi

```bash
uv sync --extra dev --extra api --extra ml --locked
uv run python scripts/models/acquire_minicpm.py --confirm-license-and-download
uv run python scripts/models/acquire_minicpm.py --variant 2b-bf16 --confirm-license-and-download
uv run python scripts/models/run_b4_constrained_matrix.py --all-stages \
  --profile models/configs/minicpm5-2b-mlx-qlora.json --out benchmarks/fewshot_p0/minicpm5-2b
uv run python scripts/models/score_b4_semantic_c.py --condition B \
  --profile models/configs/minicpm5-2b-mlx-qlora.json --out benchmarks/fewshot_p0/minicpm5-2b
uv run python training/scripts/run_probes.py --model models/local/minicpm5-2b-4bit \
  --probes <contrast_probes.jsonl> --out <probes-base.json>
```

## B4: validita dello schema (`benchmarks/fewshot_p0/minicpm5-2b/`)

| Stage | A zero-shot libero | B few-shot libero | C, D vincolati |
|---|---|---|---|
| evidence_extraction | 0% | 100% | non eseguiti |
| entity_count | 0% | 100% | non eseguiti |
| candidate_relations | 0% | 94.9% | non eseguiti |
| candidate_graph_minimal | 0% (51% troncati) | 97.4% | non eseguiti |

Zero campi riservati al motore in tutte le condizioni. C e D non sono stati
eseguiti: il backend MiniCPM rifiuta il decoding vincolato in modo esplicito
(`ConstrainedDecodingUnavailable`), senza fallback. Lo scorer ora rifiuta di
valutare una condizione non eseguita invece di assegnarle F1 0.

## B4: qualita semantica, condizione B (`SEMANTIC_B_REPORT.md`)

| Stage | F1 primario (IC 95%) | Output vuoti | F1 sui soli output non vuoti |
|---|---|---|---|
| evidence_extraction | 0.077 [0.000, 0.179] | 35.9% | 0.00 (n=25) |
| entity_count | 0.205 [0.103, 0.333] | 64.1% | 0.07 (n=14) |
| candidate_relations | 0.821 [0.692, 0.923] | 94.9% | 0.00 (n=2) |
| candidate_graph_minimal | 0.500 [0.397, 0.603] | 59.0% | 0.53 (n=16) |

Lettura corretta: lo scorer assegna F1 1 a un output vuoto quando il gold e
vuoto. Il valore alto sulle relazioni viene tutto da 32 casi senza relazioni
gold; quando il modello prova a estrarre, evidenze e relazioni valgono 0. La
capacita reale del modello base sui task P0 e quasi nulla: il margine per il
fine-tuning e ampio. La decisione `GO_LORA_P0` dello scorer e un'euristica
ingegneristica, non una selezione.

## Sonde a coppie minime (35 coppie, 9 famiglie)

| Misura | 4-bit | bf16 |
|---|---|---|
| accuratezza per etichetta | 78.6% | 77.1% |
| accuratezza per coppia (entrambi i lati corretti) | 57.1% | 54.3% |
| coppie con la stessa risposta ai due lati | 40.0% | 42.9% |

Le famiglie sempre sbagliate sono quelle decisive per la pseudoreplicazione:
unita di applicazione contro assegnazione (0/2), trattamento prima o dopo lo
split (0/4), misure contro unita (0/3), non riportato contro assente esplicito
(0/6). In tutte il modello da la stessa risposta ai due lati: non vede la
differenza. Corrette: pianificato contro analizzato, fonte condivisa contro
distinta, conteggio non riportato contro conflittuale, ruolo assegnato contro
intrinseco.

Con 35 coppie gli intervalli sono larghi: le sonde vanno estese con varianti
scritte a mano prima di usarle per selezionare checkpoint.

## Non eseguito

- Validazione P0 in formato parser: manca uno scorer per gli output
  CandidateGraphSet sui 300 esempi di validazione.
- Condizioni vincolate C e D: richiedono il decoding vincolato nel backend
  MiniCPM.

## Riferimento storico

Granite 4.1 3B (agosto 2026, condizione C vincolata): F1 semantico medio 0.17 (`benchmarks/fewshot_p0/constrained/`). Non e
confrontabile direttamente con la condizione B di MiniCPM (prompt e decoding
diversi).
