# Riferimento 83% e piano di approvvigionamento dati

Stato al 27 settembre 2026. Download autorizzati ed eseguiti lo stesso giorno;
provenienza, hash e decisioni d'uso sono registrati sul volume dati
(`external_corpora/20260927/PROVENANCE.md`, `RATIFICA-20260927.md`). Il corpus
e la pipeline che li usano sono descritti in `FAST_EXTRACTOR_PLAN.md`.

## 1. Che cosa era l'83%

Il risultato viene dalla lane ausiliaria documentata in
`docs/auxiliary-training-lane-status-2026-08-28.md`, non da MiniCPM:

| Voce | Valore |
|---|---|
| Modello | ModernBERT-bio-base (encoder, circa 150 M parametri) |
| Compito | classificazione di token: 9 tipi di entita e 2 ruoli sulle legende di SourceData v2.0.3 |
| Metrica | micro-F1 seqeval sugli span di parola |
| Validazione | 0.828 (entita, miglior epoca) |
| Test | 0.8207 singolo, 0.8222 ensemble (entita); 0.7966 (ruoli) |
| Classi deboli | EXP_ASSAY circa 0.68 su 10 mila span; DISEASE 0.63-0.66 |

Non e un'accuratezza sui compiti di N-Truth (unita, conteggi, relazioni): e un
compito ausiliario di riconoscimento di entita. Per confrontare MiniCPM5-2B alla
pari servono lo stesso test e la stessa metrica:

- `ntruth/training/span_tags.py` riproduce la metrica della lane (identita con
  `seqeval` verificata su 3 000 sequenze casuali) e converte etichette BIO in una
  lista generativa `[menzione, tipo, ruolo]` e ritorno (tetto del formato sul
  test locale: F1 0.9993 entita, 0.9978 ruoli);
- `training/scripts/export_sourcedata_generative.py` e
  `eval_sourcedata_generative.py` producono la vista chat e valutano in due
  modi: testo intero e finestra dell'encoder (solo le parole viste dal
  classificatore della lane, cioe la vista confrontabile);
- `training/configs/mlx/aux-sourcedata-lora-bf16.yaml` e il braccio di training.

Tutti e tre richiedono la chiusura di licenza della lane (`licence_closure_id`
nel manifest dell'export) ripetuta esplicitamente; senza, producono solo un
campione di formato.

## 2. Che cosa dicono i dati gia raccolti

1. **Piu dati NER esterni non hanno aiutato.** La lane ha aggiunto 16 corpora
   BioNER armonizzati (176 771 righe): test 0.8126, cioe peggio del modello
   senza esterni (0.8207). Linee guida di annotazione diverse producono
   trasferimento negativo.
2. **Non esiste una versione piu recente di SourceData.** Il commit su Hugging
   Face e lo stesso dell'export locale.
3. **Il plateau e del compito, non delle epoche.** Encoder diversi convergono
   tra 0.818 e 0.821: il margine residuo sta nella capacita del modello, nel
   trattamento di EXP_ASSAY e DISEASE e nel rumore delle etichette.

Conclusione: per superare 0.82 su quel test non conviene scaricare altro NER. Le
leve sono il modello e il metodo:

- **MiniCPM5-2B generativo con LoRA bf16** (pronto). Esito incerto: in
  letteratura i decoder generativi sul NER a span esatti spesso restano sotto
  gli encoder addestrati.
- **MiniCPM5-2B come classificatore di token bidirezionale** (maschera causale
  rimossa, LoRA e testa di classificazione). La letteratura recente riporta che
  batte BERT, RoBERTa e DeBERTa sul NER. Richiede un trainer dedicato, non ancora
  scritto.
- **Ensemble MiniCPM + ModernBERT**: l'intersezione tra modelli diversi ha gia
  dato +0.15 punti nella lane.

## 3. Dataset candidati per i compiti di N-Truth

Criterio: insegnare abilita adiacenti (quantita e unita, procedure, citazione
dell'evidenza) senza diluire il compito. Quota ausiliaria massima 20-30% del
mixing, con transfer misurato sul dev B4 e sulle sonde.

| Dataset | Contenuto utile | Licenza verificata | Dimensione | Decisione proposta |
|---|---|---|---|---|
| X-WLP | 279 protocolli di laboratorio con grafi di processo eseguibili: ordine delle operazioni, oggetti, misure | MIT (repository dati) | 2.7 MB | **scaricato e in uso** (passi tipizzati in ordine di esecuzione, relazioni located_in/part_of) |
| WLP / WNUT-2020 | 726 protocolli con entita (Reagent, Amount, Concentration, Device, Action) e relazioni | MIT (repository) | 5.1 MB | **scaricato e in uso** (passi, materiali, quantita); 43 protocolli di training duplicati di dev/test rimossi |
| Evidence Inference 2.0 | RCT a testo pieno: intervento, confronto, esito ed evidenza citata | MIT (annotazioni); articoli PMC a licenza mista | 155 MB | **scaricato, escluso dal training** finche non c'e un filtro di licenza per articolo |
| SciRIFF | 137 mila dimostrazioni su 54 task di letteratura scientifica con output strutturati | ODC-By, ma licenza per sotto-task | 1.42 GB | **scaricato e in uso** per 15 sotto-task con licenza chiara (MIT, CC BY, CC0) |
| MeasEval | conteggi e misure con entita e proprieta misurate | testi CC-BY; D2 del 2026-08-25; tabella di attribuzione per articolo (Crossref): 31 CC BY 3.0, 1 CC BY-NC-ND | gia locale | **in uso** (train e validation, senza l'articolo NC-ND; il test solo per smoke di formato, come da D2) |
| PreClinIE | randomizzazione, cecita e dimensione campionaria in studi preclinici | diritti sui testi non chiariti | gia locale | resta bloccato |
| SourceData | entita e ruoli sperimentali (controllato o misurato) | D1 + chiusura LSC-SOURCEDATA-20260825, estesa a MiniCPM il 2026-09-27 (registro sul volume dati) | gia locale | **in uso** |
| SPIRIT-CONSORT-TM | 200 RCT con voci CONSORT e SPIRIT per frase | CC BY-NC 4.0 | - | escluso finche l'uso commerciale non e deciso |
| CONSORT-TM | 50 RCT con voci CONSORT per frase | nessuna licenza nel repository | - | escluso |
| EBM-NLP | 4 993 abstract PICO, incluse le dimensioni campionarie | "unknown" | - | escluso |
| RoB preclinico (Wang et al. 2022) | 7 840 articoli su animali con voci di rischio di bias | testi pieni non pubblici | - | escluso |

## 4. Che cosa alzerebbe davvero la qualita

1. **Ancora reale**: 30-50 esperimenti annotati e rivisti in doppio. Nessun
   dataset pubblico la sostituisce: e l'unica via per sbloccare il training
   sostanziale (`HOLD_PENDING_REAL_ANCHOR`).
2. **Silver da testi reali**: sezioni Metodi di articoli open access CC BY o
   CC0 (Europe PMC, licenza verificata per articolo), annotate da un modello
   insegnante e filtrate da validatori deterministici. Da la varieta di
   scrittura che manca a P0-alpha. **In corso (E19):** il proprietario ha scelto
   come insegnante Claude al posto di un modello locale, con doppia annotazione
   indipendente e adjudication (determinazione D6 da ratificare). Piano:
   `SILVER_METHODS_PLAN.md`.
3. **Hard negative a coppie minime scritte a mano** sui 9 confini decisionali.
