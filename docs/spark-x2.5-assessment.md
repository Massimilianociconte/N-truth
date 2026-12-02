# Valutazione di Spark-X2.5 come alternativa a MiniCPM5-2B

Data: 2026-09-26. Stato: **valutazione documentale, nessuna migrazione**. Nessun
peso scaricato, nessun codice del modello eseguito. Le cifre sono dichiarate dai
vendor e non sono state riprodotte.

## Esito

**Non migrare ora.** MiniCPM5-2B resta il modello primario provvisorio
(ADR-0019). Spark-X2.5 entra solo come **braccio di confronto** quando esisteranno
il benchmark decisivo di N-Truth (estrazione con citazioni verificate su casi
aggiudicati) e un audit del suo codice di modellazione.

Nota sulle taglie: Spark-X2.5 esiste in **4B e 1.7B**, non in 2.5B (il "2.5" e la
versione). Il modello da circa 2.5 miliardi di parametri gia in uso e
MiniCPM5-2B (2 516 756 480 parametri); il piu piccolo (circa 1 miliardo) e
MiniCPM5-1B, braccio di ablazione.

## Fatti

| Voce | MiniCPM5-2B (in uso) | Spark-X2.5-1.7B | Spark-X2.5-4B |
|---|---|---|---|
| Vendor, rilascio | OpenBMB, settembre 2026 | iFlytek (XHToken/SparkLLM), 1 settembre 2026 | idem |
| Licenza | Apache-2.0 | Apache-2.0 | Apache-2.0 |
| Parametri | 2.52B (1.98B senza embedding) | 1.7B | 4B |
| Architettura | `LlamaForCausalLM` standard, 42 layer, GQA 16/2 | attenzione ibrida: 1 layer pieno ogni 3 a finestra scorrevole | idem |
| Codice remoto | no | `trust_remote_code=True` richiesto | idem |
| Contesto | 131 072 | 1M dichiarato | 1M dichiarato |
| Pesi MLX | ufficiali del vendor, gia fissati per revisione e SHA-256 in N-Truth | supporto MLX dichiarato; pesi ufficiali da verificare | idem |
| Fine-tuning | TRL+PEFT, LLaMA-Factory, ms-swift, unsloth | LLaMA-Factory | LLaMA-Factory |
| Modalita di pensiero | flag `enable_thinking` (N-Truth: sempre spento) | idem; **benchmark misurati con il pensiero attivo** | idem |

Benchmark dichiarati (non riprodotti; harness diversi tra vendor):

| Benchmark | MiniCPM5-2B | Spark-X2.5-1.7B | Spark-X2.5-4B |
|---|---|---|---|
| IFEval | 86.7 | 89.5 | 93.0 |
| IFBench | 66.3 | 66.3 | 75.0 |
| BFCL v4 (chiamata di funzioni) | 66.6 | 46.9 | 65.1 |
| GPQA | 70.2 (Diamond) | 43.8 | 67.4 |
| Contesto lungo | NoLiMa 68.1 | AA-LCR 24.3 | AA-LCR 56.3 |

## Lettura per il compito di N-Truth

Il compito non e il ragionamento generale. E l'estrazione di fatti candidati
in JSON rigido, **con il pensiero spento**, citando alla lettera frasi di una
sezione Metodi (poche migliaia di token), in inglese e italiano, su un Mac con
MLX e QLoRA.

- **Nessun benchmark pubblicato misura questo compito.** Solo il benchmark di
  N-Truth puo decidere: percentuale di candidati accettati dal guardrail delle
  citazioni (`packages/ntruth/parser_ai/citation_guard.py`) e aderenza ai casi di
  riferimento (`scripts/run_local_validation.py`).
- I numeri di Spark sono misurati con il pensiero attivo. N-Truth lo spegne, e
  spento nessun numero e confrontabile.
- A parita di taglia MiniCPM5-2B e alla pari su IFBench e migliore su BFCL, il
  segnale piu vicino all'output strutturato. Spark-4B e simile ma pesa 1.6 volte
  tanto.
- **Rischio ingegneristico**: il codice di modellazione di Spark va eseguito da
  remoto. L'attenzione ibrida richiede un'implementazione dedicata in MLX e nomi
  dei moduli LoRA diversi da quelli Llama. MiniCPM non ha nessuno di questi
  costi ed e gia fissato per SHA.
- Il contesto da 1M non serve: una sezione Metodi sta in 8-16k token.

## Condizioni per aggiungere Spark come braccio di confronto

1. Il benchmark decisivo esiste: casi aggiudicati da esperti, separati tra
   sviluppo e valutazione.
2. Codice remoto rivisto e fissato a una revisione; pesi con SHA-256; percorso
   MLX verificato in locale.
3. Nuovo profilo in `models/configs/` e nuovo backend accanto a `MiniCPMBackend`,
   con ADR dedicato (la factory rifiuta profili che mescolano provider).
4. Regola di decisione pre-registrata: si cambia solo se, su casi mai visti,
   aumenta il richiamo dei candidati accettati dal guardrail senza aumentare i
   rifiuti per citazioni inesistenti o valori non citati, a pari o minor costo
   di memoria e latenza.

## Fonti

- Model card e README ufficiali: https://huggingface.co/XHToken/Spark-X2.5-4B,
  https://huggingface.co/XHToken/Spark-X2.5-1.7B, https://github.com/XHToken/Spark-X2.5
- Rilascio e contesto: https://www.orcarouter.ai/blog/spark-x2-5-4b-1-7b-release
- MiniCPM5-2B: https://huggingface.co/openbmb/MiniCPM5-2B;
  https://artificialanalysis.ai/articles/openbmb-releases-minicpm5-2b
- Decisione in vigore: `docs/adr/0019-minicpm5-2b-migration.md`,
  `docs/minicpm-migration-report.md`
