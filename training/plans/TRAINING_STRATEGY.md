# Strategia di training di MiniCPM5-2B per N-Truth

Stato: **preparata, non eseguita**. Gate di progetto: `HOLD_PENDING_REAL_ANCHOR`
(`models/registry/training_program.json`). Nessun training sostanziale parte
finche non esistono annotazioni reali riviste (30-50 blocchi, doppia revisione
sui campi decisivi) e split reali congelati. La valutazione del modello base e
i pilot ingegneristici sono ammessi.

## Obiettivo

Un parser che propone fatti candidati sostenuti da evidenze citate
letteralmente, sa astenersi e non emette verdetti: unita sperimentale finale,
n indipendente, pseudoreplicazione, determinabilita e validita dello studio
restano al motore deterministico (`FORBIDDEN_TARGET_KEYS`,
`ntruth/training/canonical.py`). Ogni output passa dal guardrail delle citazioni
(`ntruth/parser_ai/citation_guard.py`) prima della verifica strutturale v8.

## Dati (sintesi dell'audit del 2026-09-27)

- Addestrabile oggi: solo P0-alpha, sintetico e non ancorato, 2 000 esempi da 72
  grafi; solo per pilot ingegneristici.
- Reale: SourceData, PreClinIE, MeasEval e CRAFT sono tutti `BLOCKED` da decisioni
  di licenza o provenienza ancora aperte. Coprono solo abilita ausiliarie (NER,
  ruoli sperimentali, indicatori di rigore, misure, coreferenza).
- Task P1 (assegnazione, applicazione, esposizione, lignaggio, misure ripetute,
  ordine procedurale) e trappole epistemiche: zero esempi addestrabili.
- Contaminazione con i set di valutazione: 0 (13-grammi e scheletri di frase).

I report completi sono locali (`local-data/pipeline/reports/`), perche
descrivono dati di terzi.

## Stadi e bracci

| Stadio | Bracci | Quando | Dipende da |
|---|---|---|---|
| 0. Baseline | B4: MiniCPM5-2B base, zero-shot e few-shot, libero e vincolato | subito, dopo il download autorizzato | pesi MLX |
| A. SFT | A1 LoRA bf16, A2 QLoRA 4-bit, A2b 1B, A3 full (solo condizionato) | pilot ora (ingegneria); sostanziale dopo l'ancora reale | baseline, dati reali |
| B. Hard negative | sonde a coppie minime (9 confini decisionali) prima come diagnostica, poi come SFT | dopo la calibrazione della factory su testo reale | A |
| C. Preferenze | DPO (default), KTO e ORPO in ablazione | dopo un SFT stabile | A, B |
| D. Calibrazione | temperatura e soglie di astensione per task | dopo ogni braccio candidato | set di calibrazione separato |
| E. Distillazione | teacher, poi schema, guardrail, verificatore e revisione umana | opzionale, dopo C | casi reali difficili |
| F. RL | ricompense verificabili (schema, citazione, astensione) | ricerca, solo dopo E | ricompense validate |

**LoRA o QLoRA.** A 2.5B parametri il bf16 sta in 24 GB (circa 9-12 GB di picco
con checkpoint dei gradienti), quindi LoRA bf16 e QLoRA 4-bit si confrontano
entrambi in locale. QLoRA non e superiore a priori: si misura se la
quantizzazione della base costa qualita.

**Full SFT** solo se i dati reali sono abbastanza, LoRA mostra un plateau
documentato e l'oblio resta sotto controllo. Richiede circa 30-40 GB (pesi,
gradienti e stati AdamW), quindi CUDA; configurazione in `configs/cuda/sft-full.yaml`,
disattivata.

**Preferenze.** Le coppie sono corruzioni tipizzate del target corretto:
- valore inventato su "non riportato";
- quantificatore rafforzato;
- relazione inventata o invertita;
- livello inventato;
- evidenza tolta o spostata;
- unita scambiata;
- verdetto aggiunto.

Ogni coppia differisce in un solo punto e il chosen e sostenuto dal testo
(`ntruth/training/preference_pairs.py`). C'e un tetto per operatore. SFT e DPO
restano separati per attribuire i guadagni; ORPO e solo un'ablazione.

## Contesto e sequenze

- P0-alpha: p95 circa 1 035 token per esempio. Il profilo base a 1 024 troncava
  circa il 5% degli esempi: bracci a 2 048.
- Metodi reali: PreClinIE mediana circa 740 token, p90 circa 3 500. Per documenti
  lunghi si usano routing per blocco sperimentale, finestre di evidenza e
  sovrapposizione controllata, non il contesto massimo (131k).
- Bucket da valutare: 2k, 4k, 8k. Packing solo dopo il confronto ON/OFF, con
  maschere per esempio.

## Mixing e curriculum

Campionamento a temperatura per task (T=0.7, sovracampionamento massimo 2x),
tetto per fonte e peso maggiore alle classi critiche (NOT_REPORTED, UNKNOWN,
ABSENT_EXPLICIT, CONFLICTING, unita di applicazione contro assegnazione).
Curriculum contro mescolato in ablazione, a parita di passi e seme
(`configs/mixing.json`, `scripts/export_sft.py`).

## Hardware e stack

- **Locale** (MacBook Pro M5 Pro, 24 GB): MLX-LM 0.31.3 (`ntruth-ml`) per SFT
  LoRA e QLoRA, con loss solo sulle risposte, checkpoint e ripresa.
- **DPO, KTO, ORPO e full SFT**: MLX-LM non li offre, quindi TRL su CUDA
  (`configs/cuda/`). PyTorch MPS resta un ripiego (`configs/pytorch/`).
- **Nessun dato privato** verso servizi cloud.

## Rischi principali

1. **Imparare il generatore invece del compito.** P0-alpha ha 72 grafi e frasi
   brevi: servono dati reali e sonde fuori distribuzione.
2. **Zero copertura P1.** Il modello non puo imparare cio che non vede: la
   factory di coppie minime va calibrata su testo reale.
3. **Blocchi di licenza.** Senza decisioni umane i corpora pubblici restano
   inutilizzabili, anche come ausiliari.
4. **Valutazione gonfiata.** B4 ha solo 39 casi, e le sonde e P0 sono
   raggruppati per famiglia. Si usa il bootstrap per famiglia e si riportano
   gli intervalli, mai solo il punto.
5. **Oblio.** Si controllano instruction following, output strutturato,
   comprensione generale e lingua italiana contro la base.
