# Validazione locale su casi di riferimento

Strumento per misurare cosa estrae N-Truth da articoli reali, confrontandolo con
un riferimento redatto da un revisore. I testi e i riferimenti restano sulla
macchina, perche spesso sono protetti da licenza, inediti o contengono giudizi
su lavori di persone identificabili. Nel repository ci sono solo il codice e
questa guida.

## Struttura di un caso

```
local-data/validation/<nome>/          # esclusa da git
  reference_<id>.json                  # riferimento (bozza finche non aggiudicato)
  results_<id>.json                    # scritto dallo script
```

Il riferimento (`ntruth-reference-annotation/0.1-draft`) contiene:

- `source`: citazione, DOI, licenza, PDF locale, se e ridistribuibile;
- `provenance`: chi ha annotato e lo stato (`DRAFT_PENDING_EXPERT_ADJUDICATION`
  finche un esperto indipendente non lo rivede; mai gold per costruzione);
- `study` e `blocks`: fattore, livelli, unita di applicazione e di allocazione,
  gerarchia, unita sperimentale per blocco, n allocato e analizzato. Ogni
  affermazione ha una citazione e un livello di certezza (esplicito, aritmetico,
  inferito forte, inferito debole);
- `reporting_checks`: incoerenze numeriche verificate ricalcolando i valori
  riportati;
- `software_expectations`: cio che la piattaforma dovrebbe produrre, con
  `text_only` per distinguere cio che un estrattore testuale puo raggiungere.

## Esecuzione

```bash
uv run python scripts/run_local_validation.py
```

Per ogni caso lo script analizza il PDF con il percorso reale del desktop
(profilo `extended_experimental`, l'unico che accetta PDF). Poi verifica che ogni
citazione del riferimento compaia nel testo estratto, con lo stesso guardrail
imposto al modello AI, e valuta le aspettative (`ntruth.validation`).

## Regole d'uso

- **Sviluppo, non test.** Chi migliora l'estrattore guardando un caso lo
  trasforma in un caso di sviluppo; per valutare servono casi mai visti.
- **Nessun gold implicito.** Il punteggio misura la distanza da una bozza. Diventa
  una misura di validita solo dopo aggiudicazione indipendente.
- **Consenso.** Analisi critiche di lavori identificabili restano locali, salvo
  accordo con gli autori.

## Prima misura (2026-09-26)

Tre documenti preclinici su topo: due articoli pubblicati (2021, 2022) e una
bozza. Senza modelli AI la piattaforma ottiene 0.28 e 0.56 sulle aspettative.
Senza contare le aspettative che richiedono tabelle o controlli numerici, ottiene
0.36 e 0.63. Riconosce il fattore e alcuni processi (esclusioni, misure
ripetute), ma non l'unita a cui e applicato il trattamento (la madre), non lega
gli n alle unita e produce livelli spuri.

Cause, tutte generiche:

1. il PDF finisce in un'unica sezione, Introduzione e Discussione comprese;
2. i sintagmi con modificatori ("pregnant dams") non si risolvono nell'unita;
3. gli n tra parentesi dopo il gruppo non vengono legati;
4. formule di somministrazione "to the dams" non sono riconosciute;
5. un test post hoc (Tukey) spegne il segnale di molteplicita tra esiti;
6. mancano controlli numerici sulle statistiche riportate. Ricalcolare p da F e
   gradi di liberta ha rivelato, in un caso, cuccioli analizzati come unita
   (df₂ ≈ 100 contro 30 cucciolate) e, nell'altro, un attrito non dichiarato.

Su testo Markdown a colonne mescolate la piattaforma ha prodotto un falso
positivo di pseudoreplicazione. La correzione della segmentazione viene prima di
qualunque modello.

## Seconda misura (2026-09-29)

Stessi due articoli, dopo le correzioni generiche (1)-(4) e (6).

| Articolo | Punteggio 26 settembre | Punteggio 29 settembre | Solo testo 26 settembre | Solo testo 29 settembre |
|---|---|---|---|---|
| 2021 | 0.28 | 0.72 | 0.36 | 0.93 |
| 2022 | 0.56 | 0.72 | 0.63 | 0.81 |

Le correzioni non sono state tarate su questi casi. Ognuna è stata sviluppata e
misurata su corpora separati: PDF e Metodi annotati di PreClinIE, con una parte
mai guardata (`docs/pdf-layout.md`). Ogni correzione ha test su frasi sintetiche.
Questi due articoli restano casi di sviluppo, non un test.

**Che cosa è corretto adesso**

- **Sezioni:** il PDF ha le sue sezioni reali.
- **Unità:** la madre è riconosciuta come unità di applicazione e di allocazione.
- **n:** i dieci per gruppo sono legati alle madri.
- **Unità sperimentale:** la candidata è quella attesa.

**Che cosa manca ancora**

- Livelli spuri nella precisione dei fattori.
- Il segnale di molteplicità, che richiede le tabelle.
- I controlli numerici sulle tabelle (somme, percentuali, p ricalcolati da medie
  e deviazioni standard).

I controlli sulle statistiche riportate nel testo sono ora disponibili:
`ntruth check-stats` e il processo `reported_df_exceeds_declared_units`
nell'analisi. Il punteggio `reporting_forensics` del riferimento riguarda però
proprio le tabelle.

## Terza misura (2026-12-02)

Correzioni generiche dell'estrattore, sviluppate su frasi sintetiche e sullo
split di sviluppo di PreClinIE (lo split di controllo è stato eseguito una sola
volta, alla fine):

- trattamento applicato alla madre: modificatori materni (pregnant, time-mated,
  lactating, gravid) e formule come "dams received", "offspring of treated
  dams", "in utero / gestational exposure";
- precisione dei livelli del fattore: dosi, vie di somministrazione, reagenti,
  apparecchi e fornitori non diventano più livelli;
- divisione in frasi comune (`extract/sentences.py`) che non spezza S.r.l.,
  et al., Fig., e.g. e simili; i blocchi PDF portano il numero di pagina.

| Misura | Prima | Dopo |
|---|---|---|
| Caso 2021 | 0.722 | 0.722 (precisione dei livelli da 1/4 a 1/3) |
| Caso 2022 | 0.722 | 0.889 (unità di applicazione riconosciuta, livelli 1.0) |
| PreClinIE sviluppo, richiamo numero di animali | 0.942 | 0.949 |
| PreClinIE controllo (cecità, randomizzazione, animali) | — | invariato |
| Sezioni PDF, sviluppo e controllo | — | invariato |

I due casi restano casi di sviluppo: il miglioramento non è una prova di
validità. I banchi ufficiali non misurano unità e livelli. Su una misura
provvisoria dei livelli contro le etichette di terapia di PreClinIE (solo
sviluppo) i livelli corretti salgono da 339 a 465 e quelli errati scendono da
793 a 231, ma 32 documenti perdono un livello corretto (per esempio "HF diet"
diventa "HF") e 64 ne guadagnano uno errato.

`ntruth check-stats` legge ora anche didascalie e tabelle e ricalcola t e ANOVA
da medie, SD/SEM e n. Nel caso 2022 le statistiche lette passano da 21 a 45; nel
caso 2021 le righe di tabella restano non verificabili perché l'articolo non
riporta n per gruppo.
