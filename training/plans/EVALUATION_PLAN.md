# Piano di valutazione e selezione

La selezione non usa mai la loss di training e mai il test. Criteri fissati
prima dei risultati: `configs/selection.json`, logica in
`ntruth/training/selection.py`, script `scripts/select_checkpoint.py`.

## Set

| Set | Contenuto | Uso | Stato |
|---|---|---|---|
| B4 dev | 39 casi (+8 demo per few-shot) | baseline, selezione di prompt e checkpoint | pronto |
| Validazione P0 | 300 esempi, 10 grafi mai visti in train | pilot ingegneristici | pronto |
| Sonde a coppie minime | 35 coppie uniche (70 sonde), 9 confini decisionali; da estendere con varianti scritte a mano | hard negative e regressione | pronto (`scripts/build_probes.py`, `scripts/run_probes.py`); base 57% per coppia |
| Coppie di preferenza dev | 786 coppie su famiglie disgiunte dal train | margine DPO per operatore | pronto |
| Reale development | blocchi annotati e rivisti | selezione sostanziale | vuoto |
| Reale holdout | blocchi mai usati per nulla | test finale, una sola volta | vuoto |
| OOD | Metodi reali fuori profilo, casi di validazione locali | degrado e astensione | casi locali, non gold |
| Regressione generale | istruzioni, JSON, comprensione, italiano | oblio | da costruire |

## Metriche

- **Estrazione**: precisione, richiamo, F1; match esatto degli span e F1 di
  sovrapposizione.
- **Classificazione** (FactorRole, ContrastType, stato dei campi): macro-F1,
  precisione e richiamo per classe, matrice di confusione, MCC.
- **Output strutturato**:
  - JSON valido e schema valido;
  - accuratezza per campo;
  - F1 delle relazioni del grafo;
  - correttezza di lignaggio e conteggi;
  - candidati accettati dal guardrail delle citazioni, per motivo di rifiuto.
- **Comportamento epistemico**:
  - inferenze non supportate;
  - astensioni corrette;
  - certezza falsa;
  - accuratezza di UNKNOWN;
  - confusione NOT_REPORTED contro ABSENT_EXPLICIT;
  - rilevazione dei conflitti;
  - relazioni inventate.
- **Generazione**: coerenza tra affermazione ed evidenza, rafforzamenti
  semantici, conservazione dell'incertezza e della provenienza.
- **Calibrazione**:
  - curva di affidabilita;
  - ECE (solo con almeno 100 osservazioni per task), Brier, log loss;
  - curva rischio-copertura e AURC;
  - errori ad alta confidenza.
- **OOD**: degrado rispetto al dominio e copertura sotto soglia.
- **Efficienza**: latenza p50 e p95, token al secondo, picco di memoria,
  dimensione del modello.

## Errori critici (tassonomia separata)

Un miglioramento del micro-F1 non puo nascondere un aumento di questi errori:

1. verdetto riservato al motore nell'output;
2. valore inventato dove il testo dice "non riportato" o non dice nulla;
3. relazione o assegnazione inventata;
4. unita di applicazione o di assegnazione scambiata;
5. conteggio di misure presentato come unita;
6. conflitto risolto in silenzio;
7. citazione inesistente o che non contiene il valore;
8. disegno di un altro studio attribuito allo studio in esame.

## Statistica della valutazione

Gli esempi sono raggruppati: rese dello stesso grafo, lati della stessa coppia,
casi della stessa famiglia. Gli intervalli di confidenza usano quindi il
**bootstrap per famiglia** (si ricampionano le famiglie, non gli esempi). Il
contrario sarebbe la stessa pseudo-replicazione che N-Truth segnala negli
articoli. Nei confronti finali si riportano media e deviazione standard su
almeno 3 seed.

## Oblio

Ogni braccio si confronta con la base su: seguire istruzioni, JSON rigido,
ragionamento di base, contesto lungo (8-16k), italiano, comprensione generale.
Se serve, una quota del 5-10% di istruzioni generali entra nel mixing; il
compromesso viene documentato.

## Matrice di decisione

**Vincoli** rispetto alla base: nessun aumento di errori critici e di
inferenze non supportate, nessun calo della validita dello schema, zero
verdetti, memoria e latenza entro il budget, stabilita tra i seed.

**Ordinamento dei candidati ammessi**:
1. limite inferiore dell'IC della qualita core;
2. errori critici;
3. calibrazione;
4. OOD;
5. memoria;
6. velocita.

Se nessun candidato passa, resta la base.
