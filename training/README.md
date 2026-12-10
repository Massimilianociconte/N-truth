# Pipeline di training del parser AI (MiniCPM5-2B)

Preparazione completa, pesi acquisiti e verificati, baseline eseguita, **nessun
training sostanziale**. Il gate del progetto (`HOLD_PENDING_REAL_ANCHOR`) blocca
il training sostanziale finche non esistono annotazioni reali riviste e split
reali congelati. Valutazione e pilot ingegneristici sono ammessi: gli smoke
QLoRA 4-bit e LoRA bf16 sono passati (vedi `plans/HYPERPARAMETER_PLAN.md`).

| Cartella | Contenuto |
|---|---|
| `plans/` | strategia, valutazione, iperparametri, matrice degli esperimenti, baseline eseguita, riferimento 83% e piano dati |
| `configs/mlx/` | bracci SFT LoRA bf16, QLoRA 4-bit, ablazione 1B (sopra `models/configs/*.json`); confronto ausiliario SourceData (`aux-sourcedata-lora-bf16.yaml`) |
| `configs/cuda/`, `configs/pytorch/` | TRL: SFT LoRA, full SFT (disattivato), DPO, KTO, ORPO; ripiego MPS |
| `configs/*.json` | calibrazione, criteri di selezione pre-registrati, mixing e curriculum |
| `scripts/` | livello canonico, audit, manifest degli split, viste SFT, coppie di preferenza, sonde e loro esecuzione, selezione, manifest del run, export e valutazione del confronto SourceData; build, valutazione e lancio dell'estrattore rapido |

Codice riusabile e testato in `packages/ntruth/training/`:

- `canonical.py`, `canonical_sources.py`: schema canonico e adattatori;
- `data_audit.py`: duplicati, MinHash, template, leakage, contaminazione;
- `preference_pairs.py`: coppie di preferenza;
- `contrast_probes.py`: sonde a coppie minime;
- `span_tags.py`: metrica span identica a seqeval e conversione BIO <-> lista generativa;
- `fast_extract.py`, `fast_sources.py`: contratto dell'estrattore rapido (prompt,
  parsing, metriche) e adattatori delle fonti;
- `selection.py`: selezione del checkpoint;
- `run_manifest.py`: manifest di riproducibilita.

## Ordine di esecuzione

```bash
export NTRUTH_DATA_ARCHIVE=/percorso/dell/archivio/dati   # mai nel repository
uv run python training/scripts/build_canonical.py
uv run python training/scripts/audit_data.py
uv run python training/scripts/make_split_manifest.py
uv run python training/scripts/export_sft.py
uv run python training/scripts/build_preference_pairs.py
uv run python training/scripts/build_probes.py
```

Pesi (esclusi da git, `models/local/`):

```bash
uv sync --extra dev --extra api --extra ml --locked
uv run python scripts/models/acquire_minicpm.py --confirm-license-and-download
uv run python scripts/models/acquire_minicpm.py --variant 2b-bf16 --confirm-license-and-download
```

Pilot ingegneristico (P0-alpha, nessun valore scientifico):

```bash
uv run python -m mlx_lm lora -c training/configs/mlx/pilot-p0-lora-bf16.yaml
uv run python training/scripts/run_probes.py --model models/local/minicpm5-2b-bf16 \
  --adapter local-data/pipeline/runs/pilot-p0-lora-bf16/adapter \
  --probes local-data/pipeline/evaluation/contrast_probes.jsonl --out <report.json>
```

In mlx-lm `iters` conta i micro-batch e lo scheduler del learning rate avanza per
aggiornamento dell'ottimizzatore (`iters / grad_accumulation_steps`): warmup e
decay vanno espressi in aggiornamenti.

In MLX `lora_parameters.scale` moltiplica direttamente l'update (alpha/rank di
PEFT): con lr 1e-4 usare scale 2.0, non 32.

Estrattore rapido del Train A (entita, conteggi, quantita, passi, relazioni;
nessun grafo tipizzato), pronto e non lanciato. Piano in
`plans/FAST_EXTRACTOR_PLAN.md`; il training gira sul Mac, Colab e stato
valutato e scartato (`plans/COMPUTE_BACKEND_DECISION.md`):

```bash
uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825
training/scripts/launch_fast_extract.sh --dry-run
training/scripts/launch_fast_extract.sh   # training, selezione sul dev, manifest (7-8 ore)
```

Silver dai Metodi reali per E19 (`silver/`, piano `plans/SILVER_METHODS_PLAN.md`):
raccolta degli articoli CC BY/CC0 (`harvest_methods.py`), selezione dei passaggi
(`select_passages.py`), linee guida (`GUIDELINES.md`), controllo dei lotti
(`check_batch.py`), riconciliazione e adjudication (`reconcile.py`), attribuzione
per articolo (`attribution.py`); nel build con `build_fast_extract.py --silver`.
La produzione riprende con `silver/annotate_codex.py`: due passate indipendenti,
adjudication, checkpoint validati e arresto sui limiti del provider. Comandi e
provenienza del cambio di annotatore sono nel piano silver.

Lane Colab (stesso esperimento su GPU NVIDIA, adapter nel formato mlx-lm):
`colab/` e `plans/COMPUTE_BACKEND_DECISION.md`. Verifica sul Mac, in un ambiente
con torch e mlx:

```bash
<venv con torch>/bin/python training/colab/check_equivalence.py --model models/local/minicpm5-2b-bf16 \
  --data local-data/fast-extract/build --config training/configs/mlx/fast-extract-lora-bf16.yaml \
  --out local-data/fast-extract/drive-lane/tokenization-fingerprint.json
```

Nei file JSONL non usare `str.splitlines()`: spezza anche su U+2028, che compare
dentro le stringhe JSON. Leggere riga per riga o con `fast_sources.read_jsonl`.

Gli output vanno in `local-data/` (esclusa da git): dati e report descrivono
materiale di terzi. La baseline e in `plans/MODEL_BASELINE_REPORT.md`; il
confronto con l'83% della lane ausiliaria e in `plans/DATA_SOURCING_PLAN.md`.
