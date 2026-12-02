# Revisione esperta: pseudoreplicazione e falsi positivi (2026-09-24)

Revisione condotta con il punto di vista di un revisore di disegno sperimentale
(riferimenti principali: Lazic 2010; Lazic 2016; Lazic, Clarke-Williams e Munafo
2018; Hurlbert 1984; Aarts et al. 2014; Vaux, Fidler e Cumming 2012). Nessun
blocker scientifico e chiuso: validazione `NOT_STARTED`, Reality Gate `HOLD`, le
regole restano `candidate_pending_external_review` e ogni conseguenza richiede
conferma umana, come previsto dal brief di collaborazione (l'AI non emette
verdetti; le conseguenze spettano al motore deterministico dopo conferma).

## Metodo

Dodici scenari classici (esperimento rappresentativo, controllo normalizzato,
trattamento nell'acqua della gabbia, madri trattate e cuccioli analizzati, modello
misto corretto, split-plot, triplicati tecnici mediati, "biological replicates",
giorni come blocchi, misure ripetute con test per tempo, dati pooled, esiti
multipli) sono stati passati al percorso reale del desktop ("Importa fonti",
`analyzeV7`: estrattore testuale + motore di regole + politica di output). Otto
sono ora fixture normative (`tests/scientific_fixtures/uc13`-`uc20`).

| Scenario | Prima | Dopo |
|---|---|---|
| Esperimento rappresentativo, n = pozzetti | solo GEN-010 | GEN-012 (high) |
| Controllo al 100% + test a un campione sui rapporti | GEN-003 | invariato (analisi sostanzialmente valida: nessun falso allarme) |
| Farmaco nell'acqua di ogni gabbia, n = topi | fattore non rilevato | GEN-011 (high), rischio `likely_pseudoreplication` |
| Madri trattate, n = cuccioli | solo GEN-010 | GEN-011 (high) |
| Cellule da animali, modello misto con `(1\|mouse)` | fattore non rilevato | nessun alert pubblico di pseudoreplicazione (controllo negativo) |
| Split-plot: genotipo per animale, farmaco per fetta | nessun fattore | GEN-011 sul solo genotipo; il farmaco non e segnalato |
| Triplicati tecnici mediati, n = colture | GEN-010 | GEN-004 (cautela sull'indipendenza delle sorgenti) |
| Pozzetti in tre giorni, t-test non appaiato | nessun fattore | CC-004 (giorno come blocco) |
| Misure settimanali + t-test per tempo | nessun fattore | ANI-004 + GEN-014 |
| Otto esiti, nessuna correzione | nulla | GEN-014 |

## Difetti trovati e corretti

| ID | Difetto | Correzione | Test |
|---|---|---|---|
| L1 | Il motore aspettava di conoscere l'allocazione per segnalare la pseudoreplicazione. Ma il livello a cui il fattore e **applicato** basta: osservazioni che condividono l'unita di applicazione condividono il trattamento (madre -> cuccioli, gabbia -> topi, genotipo -> fette dello stesso animale) | predicati `analysis_finer_than_application()` e `model_accounts_for_application_unit()`; regola candidata GEN-011 (high, conferma umana, eccezione per modello con termine sull'unita di applicazione o aggregazione per quell'unita); segnaposto `{application_unit}`, `{n_application_units}` | `test_rules_contract.py`, UC13, UC15, UC03/UC05 |
| L2 | La politica di output nascondeva **qualunque** alert il cui testo contenesse "n indipendente" o "unita sperimentale" fuori da DETERMINATE, cioe quasi sempre. Avvertimenti che negano l'indipendenza (GEN-004, ANI-004) non arrivavano mai all'utente | un alert e trattenuto se la regola e decisiva o se nella stessa proposizione del termine compare un valore (numero o nome di livello con rango). La prima versione dipendeva dalla lingua ("Count" contato come livello): corretta e protetta da un test su tutte le regole in IT/EN | `test_output_policy_cautionary_alerts.py` (45 casi) |
| L3 | Fattori non riconosciuti in formulazioni comuni: "randomly assigned to X or Y", "received / injected with / fed X or Y", "the drug was administered ..." | pattern dedicati con parole generiche escluse ("assigned to groups" non crea livelli) | UC13, UC16, UC17, UC20 |
| L4 | "Two slices per mouse were randomly assigned" risolveva il soggetto come *mouse* (ultimo sostantivo) | testa del sintagma prima di "per / from each / of each" | UC15 |
| L5 | Il genotipo senza verbo di assegnazione non era un fattore; nello split-plot l'effetto del genotipo sulle fette non era mai valutato | "six wild-type and six knockout mice": fattore genotipo attaccato al portatore (animale) | UC15 |
| L6 | "In the drinking water of each cage" non assegnava l'applicazione alla gabbia | veicolo condiviso (acqua, cibo, dieta, lettiera, aria, terreno) + "of/in each" | UC13 |
| L7 | Misure ripetute nel tempo ("weekly", "at each time point") non rilevate | processo `repeated_measure` da calendari di misura | UC16 |
| L8 | Nessun segnale per esperimento rappresentativo, controllo fissato a costante, test multipli | processi dedicati; regole candidate GEN-012 (high), GEN-013 (medium), GEN-014 (medium). Una correzione per la molteplicita o un esito primario dichiarato **ovunque** nel disegno annulla il segnale | UC14, UC19, UC16/UC17 |
| L9 | Giorni o lotti non rappresentati come blocchi | livello Batch con conteggio da "on each of three days", "in two separate batches" | UC20 |
| L10 | Nessun rimedio concreto finche l'unita sperimentale non e determinata | strategie candidate derivate dai fatti (riassumere per unita di applicazione, includere tutti gli esperimenti, esito primario o molteplicita, profilo delle misure ripetute, blocco per giorno/lotto), con etichette localizzate e senza raccomandare un test | `test_design_specific_strategies.py` |
| L11 | CDF della t noncentrale per quadratura: errore fino a ~1e-4 con pochi gradi di liberta, sufficiente a spostare di uno il minimo N nei disegni piccoli | serie di Lenth (1989, AS 243), come R `pnt`; errore massimo 1.7e-11 su 728 combinazioni contro scipy, anche ~10 volte piu veloce; quadratura solo come ripiego per delta^2 > ~1415 o df > 4e5 | `test_power_distributions.py` |
| L12 | Nessun supporto alla domanda di disegno "piu animali o piu cellule?" | `ntruth.power.subsampling`: unita per gruppo per ogni numero di osservazioni per unita (effetto sulle medie per unita `d/sqrt(rho+(1-rho)/m)`), pavimento di unita non sostituibile, ottimo di costo `sqrt((c_u/c_o)(1-rho)/rho)`; API `/v1/power/subsampling`, CLI `ntruth power subsampling`. Verificato con scipy (tutte le righe identiche) e Monte Carlo 40k | `test_power_subsampling.py`, `test_power_api.py` |

## Decisioni scientifiche documentate

- **UC03 e UC05**: il rischio passa da `insufficient_information` a
  `likely_pseudoreplication` e GEN-011 e atteso. Unita sperimentale e n indipendente
  restano non determinati: si deduce solo che 300 cellule da 6 animali (o 48 cuccioli
  da 8 madri) non sono altrettante repliche. La nota e registrata nei file
  `expected.json`.
- **Controllo normalizzato**: un test a un campione sui rapporti per esperimento
  contro 1 equivale di fatto a un confronto appaiato ed e sostanzialmente valido;
  GEN-013 scatta solo quando il controllo fissato a una costante e poi confrontato
  come gruppo con un test a due campioni.
- **Nessun tasso di falsi positivi calcolato dal testo**: i conteggi estratti hanno
  ambito incerto ("n = 20 mice per group" e per gruppo o totale?). Il calcolo esatto
  resta nei percorsi con conteggi strutturati (card D0, planner, CLI/API).
- **Snapshot golden**: gli snapshot per ruleset 0.2.0/0.3.0 sono stati rigenerati
  perche la correzione L2 cambia il report a parita di ruleset. La riproducibilita
  byte per byte di un report storico richiede la stessa versione del software, non
  solo lo stesso ruleset (la promessa del terzo giro era piu forte del vero).
- `PARSER_VERSION` non e stato incrementato: identifica i parser dei documenti ed
  entra negli ID delle evidenze e nei pin del bundle v8.

## Aperto (richiede decisioni o lavoro dedicato)

- Nomi dei livelli localizzati nei messaggi di tutte le regole (oggi `CellCulture`,
  `Animal`): richiede modelli di frase neutri per ogni regola e cambia gli ID delle
  domande, derivati dal testo.
- Interfaccia desktop per il pianificatore del sottocampionamento e un calcolatore
  del costo in falsi positivi accanto agli alert, con conteggi precompilati ma
  modificabili dall'utente.
- Potenza dei disegni a blocchi o appaiati (guadagno del blocking), oggi solo via
  simulazione.
- Revisione esterna delle regole candidate GEN-011..GEN-014 e calibrazione su casi
  annotati da esperti (vedi brief di collaborazione).

## Seconda revisione (2026-09-26): qualita, prestazioni, solidita

Metodo: fuzz della pipeline v7 (600 documenti, nessun crash), fuzz dei pattern
regex su input degeneri, fuzz degli endpoint di potenza con Hypothesis (oltre
2.000 piani, timeout per chiamata), dieci controlli negativi di disegni corretti
passati nel percorso reale, profiling della conferma guidata Quick Design.

| ID | Difetto | Correzione | Test |
|---|---|---|---|
| Q1 | La correzione L2 spezzava le proposizioni anche ai due punti: "Unita sperimentale: Animal", "n indipendente: 6" e i conteggi in lettere uscivano fuori da DETERMINATE | forma "termine: valore" riconosciuta esplicitamente; numeri in lettere IT/EN senza omografi ("una", "due to") | `test_output_policy_cautionary_alerts.py` |
| Q2 | `_sentence_around` scandiva il paragrafo per ogni menzione e la "frase" di un testo senza punteggiatura era l'intero paragrafo: 80k caratteri di numeri = 76 s | confini delle frasi calcolati una volta (bisezione) e contesto limitato a 1.000 caratteri attorno alla menzione | `tests/security/test_extractor_complexity.py`, `test_extraction_precision.py` |
| Q3 | Regex di relazione con `\s+` e `\s*` adiacenti: 800 spazi tra due parole = 60 s per un solo pattern | quantificatori possessivi (Python >= 3.12); nessuna differenza nei match su 20.146 testi | idem |
| Q4 | `ExtractionResult.register` cercava i duplicati in lista (quadratico) | indice degli ID legato alla lista, ricostruito se la lista cambia dall'esterno | `test_extraction_precision.py` |
| Q5 | "given food or water ad libitum", "received training or habituation" diventavano livelli del fattore | alternative di routine e ad libitum escluse | idem |
| Q6 | GEN-011 scattava con un solo topo per gabbia | `per_parent == 1` o stabulazione singola: nessuna unita di applicazione condivisa | UC21 |
| Q7 | CC-004 scattava anche con t-test appaiato per giorno | blocco/appaiamento dell'analisi e `(1\|day)` come termine del modello per il lotto; CC-004 1.1.0 con eccezione | UC22, `test_extraction_precision.py` |
| Q8 | Power: alpha < ~1e-16 (quantile non rappresentabile), potenza calcolata 1.0 (`lt=1`), overflow della sensitivity, `eu_statement` oltre 2.000 caratteri con molti gruppi: errori 500 | `PowerComputationError` anche dalle distribuzioni; alpha minima 1e-10; potenza `<= 1`; overflow saltato; elenco per gruppo riassunto | `test_power_numeric_domain.py`, `test_power_api.py` |
| Q9 | Effetti e disegni implausibili (f = 5.282, k = 4.027 gruppi, rapporto di allocazione 7.744) tenevano occupato il server fino a 20 minuti | limiti di dominio espliciti in `PowerPlanInput`; con df > 4e5 quantili Wilson-Hilferty (errore identico a quello dei quantili esatti, 6e-8, calcolo da >15 s a 10 ms); cache dei quantili limitata a 256 voci | idem |
| Q10 | `declare_rule_fixtures.py` non riproduceva il ruleset | eccezione obsoleta rimossa; test di non deriva | `test_rules_contract.py` |
| Q11 | `chi2_ppf` non terminava con p minuscola e df = 1 (alpha vicina a 1: richiesta bloccata); tolleranza assoluta 1e-12 della bisezione: errore relativo 0,3% sul quantile chi2(1) a p = 1e-5 | limite inferiore che scende fino a 0; tolleranza relativa; confronto con scipy su 288 quantili t/chi2/F | `test_power_numeric_domain.py` |

Non corretto, per scelta:

- La conferma guidata Quick Design v8 impiega ~8 s via API (preview 0,7 s). Il
  costo e nel kernel v8 (`schemas/knowledge.py`, `derivation_theory/runtime.py`),
  nella closure con pin del valutatore: ottimizzarlo richiede una transizione dei
  pin revisionata. Qui l'accessor pubblico rivalida dentro un solo scope.
- GEN-002 (0.2.0-0.4.0) non conosce ancora il caso "una unita di analisi per
  unita sperimentale" (un topo per gabbia con gabbia confermata come unita):
  cambiarlo richiede un nuovo predicato e nuove versioni di regola.
- GEN-004 resta prudenziale quando n dichiarato e osservazioni coincidono.
