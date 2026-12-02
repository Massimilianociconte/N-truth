# Piano degli iperparametri

Si parte da piccoli pilot (200-400 passi, un seme) sulla vista SFT di sviluppo;
si scelgono sul development set, mai sul test; ogni run scrive il suo manifest
(`scripts/write_run_manifest.py`).

## Spazio di ricerca SFT (LoRA e QLoRA)

| Parametro | Valori | Motivo |
|---|---|---|
| learning rate | 5e-5, 1e-4, 2e-4 | il profilo base usa 1e-5, basso per LoRA |
| rank | 8, 16, 32 | capacita dell'adapter |
| alpha | 2 x rank (in MLX `scale` = alpha/rank = 2.0) | in MLX `scale` moltiplica direttamente l'update; il profilo base (scale 32, lr 1e-5) ha lo stesso passo effettivo di scale 2 con lr circa 1.6e-4 |
| dropout | 0, 0.05 | pochi dati: regolarizzazione |
| moduli | attenzione; attenzione + MLP | qkvo contro qkvo + gate/up/down |
| layer adattati (MLX) | 8, 16, 42 | il profilo base ne adatta 8 |
| lunghezza di sequenza | 2 048 (P0); 4 096 (Metodi reali) | p95 P0 circa 1 035 token |
| batch effettivo | 16, 32 | con accumulo dei gradienti |
| warmup | 3% dei passi | |
| scheduler | coseno | |
| weight decay | 0 (LoRA), 0.01 (full) | |
| clipping | 1.0 | |
| epoche | al massimo 3, early stopping sulla qualita di dev | non sulla loss |
| ottimizzatore | AdamW | |
| seed | 13, 37, 101 | nei confronti finali |

Ordine: prima learning rate e layer adattati (effetto maggiore), poi rank e
moduli, infine dropout e lunghezza. Ricerca a griglia ridotta o bayesiana su al
massimo 12 configurazioni; le 2-3 migliori passano ai 3 seed.

## Preferenze

| Parametro | DPO | KTO | ORPO |
|---|---|---|---|
| beta | 0.05, 0.1, 0.3 | 0.1 | 0.1 |
| learning rate (LoRA) | 1e-5 - 5e-5 | 5e-6 - 2e-5 | 2e-5 - 5e-5 |
| epoche | 1 | 1 | 1-2 |
| tetto per operatore | 300 coppie | idem | idem |

## Memoria (MacBook Pro M5 Pro, 24 GB)

| Braccio | Pesi | Adapter e ottimizzatore | Attivazioni (seq 2 048, checkpoint) | Totale stimato |
|---|---|---|---|---|
| QLoRA 4-bit | 1.4 GB | circa 0.4 GB | 3-6 GB | 6-9 GB |
| LoRA bf16 | 5.0 GB | circa 0.4 GB | 3-6 GB | 9-12 GB |
| Full SFT bf16 | 5.0 GB | circa 25 GB (gradienti e AdamW fp32) | 5-10 GB | 35-40 GB: solo CUDA |

Misure dello smoke del 27 settembre 2026 (30-40 passi, batch 1, rank 8, 16 layer, P0-alpha):
QLoRA 4-bit picco 3.4 GB e 240-690 token/s; LoRA bf16 picco 7.2 GB e 750-1 130 token/s.
Il bf16 e piu veloce (niente dequantizzazione) e sta largamente nei 24 GB: e il braccio
locale preferito. Le stime vanno riverificate a batch e lunghezze reali.

## Durata (stime da misurare)

- Una epoca P0 vale circa 1.22 milioni di token (circa 0.6 milioni sulle sole risposte).
- A 500-1 500 token/s di training MLX (da misurare), servono 15-40 minuti per
  epoca; per braccio (3 epoche, 3 seed) da 2 a 6 ore.
- Baseline B4 (39 casi, 4 stadi, 2-4 condizioni): 1-3 ore.
