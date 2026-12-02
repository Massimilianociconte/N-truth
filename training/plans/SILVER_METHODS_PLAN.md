# Silver dai Metodi reali per l'estrattore rapido (E19)

Stato al 28 settembre 2026. Il silver porta testo reale di sezioni Metodi nei
compiti dell'estrattore che oggi hanno solo supervisione sintetica (unita
sperimentali, conteggi, relazioni `nested_in`/`derived_from`) o poca (quantita).

Il silver non e gold, non e l'ancora reale e non sblocca
`HOLD_PENDING_REAL_ANCHOR`. Serve a E19 = E18 + silver, confrontato con E18 sullo
stesso sviluppo.

## 1. Fonte

- **Articoli:** Europe PMC, open access, una ricerca per strato tematico nella
  sezione `METHODS`. Sono 18 strati:
  - roditori (stabulazione, riproduzione, gruppi);
  - colture in pozzetti e linee cellulari, colture primarie;
  - donatori e campioni di pazienti;
  - imaging (campi, ROI), istologia;
  - organoidi, espianti e fettine;
  - librerie di sequenziamento;
  - zebrafish;
  - struttura delle repliche;
  - citometria, elettrofisiologia.
- **Quattro fasce di anni** (2014-2026) per variare lo stile. Tetto dell'8% per
  rivista.
- **Ammissione per articolo, fail-closed:**
  - campo licenza dell'API e nodo `<license>` del JATS con CC BY (qualsiasi
    versione) o CC0;
  - rifiuto se compare NC, ND o SA;
  - articolo di ricerca con sezione Metodi.

  Ogni rifiuto e registrato.
- **Esclusioni:**
  - articoli di SourceData e MeasEval;
  - pilot JATS, riservato all'ancora reale;
  - bootstrap locale e casi di validazione locali.
- **Archivio sul volume dati** `raw/silver_methods/v2026-09-27/`: XML,
  `provenance.jsonl`, `rejected.jsonl`, manifest. Mai nel repository.

Codice: `training/silver/harvest_methods.py`.

## 2. Passaggi

**Estrazione** (`silver_methods.methods_passages`):
- paragrafi Metodi di 40-300 parole;
- niente tabelle, figure o formule a blocco;
- esponenti numerici scritti con `^` (`2 × 10^4`, non `2 × 104`);
- esclusi etica, disponibilita dei dati, finanziamenti e simili.

**Selezione** (`training/silver/select_passages.py`):
1. Scarto per contaminazione: 13-grammi condivisi con dev e test del build, B4,
   sonde, casi locali.
2. Scarto dei quasi-duplicati tra passaggi scelti (boilerplate ripetuto).
3. A rotazione sugli strati, prima il passaggio piu ricco di conteggi e relazioni
   di ogni articolo, poi un secondo da un'altra sottosezione.
4. Infine una quota di passaggi senza conteggi ma con quantita, come negativi
   naturali.

Split per articolo 80/10/10. Obiettivo: 950 passaggi ricchi e 300 senza
conteggi.

## 3. Annotazione

| Elemento | Scelta |
|---|---|
| Compiti | unita (inventario canonico di 28 tipi), conteggi, relazioni `nested_in`/`derived_from`, quantita (formato MeasEval) |
| Contratto | stessi `TaskSpec` di P0, B4 e MeasEval: nessun prompt nuovo |
| Linee guida | `training/silver/GUIDELINES.md` v1.2: v1.1 dopo un pilota di 13 passaggi; v1.2 dopo una prova in doppio su 2 lotti (confini delle quantita, frasi escluse per le unita, legami espliciti). Tutto il silver e annotato in v1.2; la prova resta archiviata a parte |
| Annotatore | modello insegnante, due passate indipendenti per lotto di 25 passaggi; pilota Claude, produzione Codex autorizzata dal proprietario il 28 settembre (modello registrato per chiamata) |
| Adjudication | un terzo agente risolve solo i compiti in disaccordo, giudicando sul testo, non a maggioranza |
| Incertezza | un compito non annotabile con sicurezza va in `skip` ed esce, non diventa una risposta vuota |

**Controlli deterministici** (`silver_methods.validate_annotation`), che
invalidano il compito:
- ogni stringa deve essere copiata dal passaggio;
- ogni numero di un conteggio deve stare nella sua citazione;
- tipi dell'inventario;
- forma coerente con il quantificatore;
- chiavi nell'ordine del prompt.

Le unita sono date come forme distinte e il codice le espande a ogni occorrenza
(convenzione P0). L'accordo tra passate e misurato prima dell'adjudication
(`reconcile.py`).

### Ripresa del 28 settembre con Codex

Il workflow Claude `wf_94308bf1-318` ha tentato 100 annotatori ma ha incontrato
il limite di sessione in ogni chiamata: **0/50 lotti di produzione completati**.
Il suo stato tecnico `completed` non indica annotazioni completate. Il pilota
v1.1 resta in `local-data/silver-methods/pilot-v1.1/` e non entra nella produzione.
Il proprietario ha autorizzato il passaggio a Codex nella chat del 28 settembre.

Verifica iniziale salvata in `resume_inventory.json` nella cartella dei dati:
810 XML verificati contro gli SHA-256 della provenienza, 1.250 passaggi unici,
50 lotti da 25, 783 articoli, split 1.002/124/124 senza articoli condivisi.

`training/silver/annotate_codex.py` riprende la produzione su disco interno:

1. Ogni annotatore riceve solo linee guida e passaggi del proprio lotto, in una
   sessione nuova di sola lettura; il runner conserva l'output e lo valida.
2. Ogni checkpoint riporta hash di input, linee guida e output, versione CLI,
   modello (con distinzione tra configurato e confermato), esito ed errori.
3. Solo dopo due passate complete e valide vengono prodotti i disaccordi per
   un terzo annotatore indipendente. I disaccordi originali restano conservati.
4. Una quota esaurita, un errore di autenticazione o un rifiuto del provider
   arresta nuove chiamate; un errore di formato consente una correzione limitata.
5. La riconciliazione finale richiede la copertura di tutti i 50 lotti e nessuna
   contesa aperta. Non genera il build E19 a partire da annotazioni parziali.

Esecuzione (ripetibile con gli stessi parametri per riprendere):

```bash
.venv/bin/python training/silver/annotate_codex.py \
  --dir local-data/silver-methods/v2026-09-27 --workers 2 --chunk-size 25
.venv/bin/python training/silver/annotate_codex.py \
  --dir local-data/silver-methods/v2026-09-27 --status
```

Un file `workflow-codex/STOP` nella cartella dei dati ferma nuove chiamate;
quelle in corso possono ancora salvare il risultato. Per riprendere, rimuovere
quel solo file e rilanciare. Il lock impedisce due runner simultanei.
Input o linee guida modificati richiedono una nuova cartella di produzione.

Verifiche della ripresa: test offline di checkpoint, indipendenza delle passate,
copertura, corruzione, errori del provider e adjudication; controllo dei primi
output reali prima di affidare la raccolta completa al runner.

Primo lotto Codex verificato il 28 settembre: 25 passaggi in entrambe le
passate, zero errori formali dopo la correzione del riconoscimento numerico di
`twice`/`thrice` nel validatore. Le risposte originali sono state conservate e
rivalidate, senza nuova generazione. Accordo medio F1 prima dell'adjudication:
unita 0,9827 (24 passaggi confrontabili), conteggi 1,0000 (22), relazioni
1,0000 (23), quantita 0,9372 (25). Quindici task in disaccordo su 13 passaggi
passano all'adjudicator. Sono misure di accordo tra annotatori, non una stima
dell'accuratezza rispetto a una revisione umana.

Passi successivi alla produzione completa: attribuzione e campione per revisione
umana, copia verificata sul volume dati, build E19 in una cartella separata,
verifica che `valid.jsonl` resti identico a E18, impronta di tokenizzazione e
preparazione locale della lane. Il gate e i punti di ratifica restano quelli
descritti sotto.

## 4. Integrazione nel build

`build_fast_extract.py --silver <cartella>`:

- **Senza `--silver`** il build e identico byte per byte a quello di E18,
  verificato.
- **Con `--silver`:**
  - un generatore casuale separato;
  - il silver di training passa lo stesso controllo di contaminazione;
  - le altre fonti perdono gli esempi che toccano il dev o il test silver;
  - `valid.jsonl` resta quello di E18, quindi le curve di loss sono confrontabili;
  - il dev silver entra nei file di selezione;
  - il test silver resta separato, a uso unico.
- **Tetti:** tutto il disponibile, con la stessa quota del 25% di target vuoti
  delle altre fonti.

Per il confronto, E18 ed E19 si valutano sugli stessi file di sviluppo, cioe
quelli del build E19.

## 5. Governance

- **Decisione del proprietario** del 27 settembre, registrata sul volume dati:
  `RATIFICA-20260927.md` sezione 5, determinazione **D6** da ratificare.
- **Cloud:** `DUR-20260928-COLAB-E19` estende il record di E18 alla lane E19,
  con la tabella di attribuzione per articolo (`attribution.py`), richiesta da
  CC BY.
- **Punti aperti per la ratifica:**
  - compatibilita dei termini d'uso del modello insegnante con l'uso delle
    annotazioni per il training;
  - revisione umana di un campione.

## 6. Linee guida v1.3 e silver mirato (29 settembre)

Obiettivo: etichette piu coerenti sul primo silver e dati reali per i costrutti
che mancavano. Tutto il lavoro di annotazione e fatto da Claude (Opus 5.5) in
contesti isolati, uno per passata; nessuna revisione umana in questo giro.

### 6.1 Uniformazione del primo silver

La revisione di qualita del 29 settembre ha mostrato ambiguita ricorrenti. Le
linee guida v1.3 le risolvono (`GUIDELINES.md`, sezioni 3.1, 3.2, 4.1, 5.1, 6) e
parte delle regole e applicata dal codice sull'annotazione finale
(`silver_methods.normalize_final`, `reconcile.py --normalize`). Il finale E19 in
v1.2 e conservato a parte nella cartella di lavoro (`e19-v1.2/`).

| Regola | Modifiche sul primo silver |
|---|---|
| "HeLa cells": il nome della linea, non una seconda unita Cell | 167 occorrenze |
| Unita usata come modificatore di un nome non unita ("cell viability", "tumor volume", "litter size") | 105 |
| Parametri di un passo senza entita (durata, temperatura, velocita di centrifuga; le eta restano) | 575 quantita |
| Contenimento detto da "per" o dalla barra fra due unita ("cells/well") | 60 relazioni aggiunte |
| Nome di unita a due sostantivi con il tipo della testa ("tissue sections") | 17 |
| Parola di organismo davanti a un'unita ("mouse brains", "patient samples") | 11 |

Ogni regola e stata controllata a campione prima di applicarla. Le prime
versioni prendevano per teste parole come "based" o fondevano plurali ("cells
PBMCs"): sono state ristrette finche i campioni non hanno piu mostrato errori
sistematici. Restano rari casi dubbi nelle relazioni da "per" (circa uno su
venti nel campione), per esempio "medulla per animal" dentro un elenco.

### 6.2 Fase del ciclo di vita dei conteggi

Ogni conteggio ha ora una fase (`stage`): pianificato, allocato, trattato,
osservato, escluso, analizzato, oppure vuota se il passaggio non la dice.
Il vocabolario e quello chiuso del registro canonico
(`CountLifecyclePhase`). Nel contratto dell'estrattore la fase e chiesta solo
dagli esempi che la annotano (`TaskSpec.count_stages`), quindi P0 e B4 restano
invariati.

Sul primo silver la fase e annotata senza toccare i conteggi
(`stage_orders.py`), con un'impronta dei conteggi finali in ogni risposta:

| Passo | Esito |
|---|---|
| Due passate indipendenti, 18 parti per passata | 627 passaggi con conteggi, 1 932 conteggi; accordo per conteggio 94,75% |
| Adjudication dei disaccordi | 63 passaggi |
| Revisione di coerenza dopo due chiarimenti ("analysed" come misura oppure come analisi statistica; lavorazione del campione contro trattamento) | 151 passaggi con fasi analizzato o trattato, 61 cambiati |
| Seconda revisione sul campionamento (unita da cui si prelevano campioni) | 50 passaggi, 15 cambiati |
| Passaggi senza conteggi | risposta ovvia (`[]`) scritta dal codice |

Distribuzione finale: vuota 757, osservato 713, allocato 175, trattato 137,
analizzato 120, escluso 18, pianificato 12. Le fasi rare vengono dal silver
mirato.

### 6.3 Silver mirato (v2026-09-30)

Raccolta con il profilo `targeted` di `harvest_methods.py`: 15 strati sui
costrutti rari (gabbie come unita, cucciolate e madri, coorti, repliche
tecniche e biologiche, pool, lotti, esclusioni, abbandoni, dimensione del
campione, allocazione, n analizzati, piastre, donatori, covate di zebrafish,
aliquote). Stessa ammissione fail-closed CC BY/CC0; gli articoli del primo
silver sono esclusi (`--exclude-version`). Europe PMC ha risposto a lungo con
errori 503: la raccolta e stata divisa in tre esecuzioni parallele e poi unita,
con il tetto per rivista applicato per esecuzione.

Selezione (`select_passages.py --profile targeted`): prima i passaggi con piu
costrutti rari, poi negativi "difficili" (numeri che sembrano conteggi ma non
lo sono: gruppi, ripetizioni, eta, dosi, rapporti).

| | |
|---|---|
| Articoli ammessi | 477 (73 rifiutati) |
| Passaggi scelti | 650 in 26 lotti: 520 ricchi, 130 negativi difficili |
| Split per articolo | 519 train, 73 validation, 58 test |
| Passaggi con il costrutto (possono averne piu d'uno) | gabbie 112, esclusioni 106, analizzati 134, allocazione 95, pool 78, cucciolate e madri 66, repliche tecniche 66, biologiche 69, aliquote 49, lotti 45, coorti 43, dimensione del campione 34 |

Nel primo silver i conteggi di gabbie erano 3, di coorti 1, di lotti 2.

Annotazione: due passate indipendenti per lotto con tutti i compiti e la fase
(`check_batch.py --stages`), poi adjudication dei disaccordi
(`reconcile.py --only-batch`). Istruzioni in `ANNOTATOR.md` e `ADJUDICATOR.md`
nella cartella di lavoro. Nel build il silver mirato e una fonte propria
(`silver_targeted`), con tetti e file di sviluppo suoi.

Esito (30 settembre):

| | |
|---|---|
| Passaggi finali | 636 (14 bloccati dal classificatore di sicurezza: mai aggirato, tolti con `dmanage.py drop`) |
| Accordo prima dell'adjudication (F1 medio per passaggio) | unita 0,967; conteggi 0,954; relazioni 0,940; quantita 0,937 |
| Compiti in adjudication | 484 in 341 passaggi (quantita 220, unita 118, relazioni 87, conteggi 59); contese aperte 0 |
| Compiti in skip | conteggi 77 (per lo piu repliche di cui il passaggio non dice l'unita), relazioni 9, unita 5 |
| Uniformazione v1.3 | 29 quantita (parametri di un passo), 4 unita |
| Conteggi | 1 314: vuota 533, osservato 307, allocato 155, analizzato 115, trattato 86, escluso 77, pianificato 41 |
| Unita dei conteggi rare | gabbie 41, cucciolate 33, lotti 27, madri 22, pool 19, coorti 14 |

Le passate lunghe si interrompevano dopo 5-12 passaggi: le riprese usano
`ANNOTATOR_CONTINUE.md`, al massimo 8 passaggi per agente, sempre sullo stesso
file della passata. Le segnalazioni ricorrenti degli annotatori (parole di
legame come "consisting of", "to a cage", "for each"; "between" ed "exactly"
negli span delle quantita; entita delle quantita "n = X"; unita "day N";
contenitori che sono strumenti) sono raccolte come candidati per le linee
guida v1.4, non applicati durante l'annotazione.

## 7. Linee guida v1.4 e terzo giro mirato (30 settembre)

Il proprietario ha chiesto di portare al massimo tutto il dataset annotato e
annotabile, senza revisione umana. Le convenzioni della v1.4 sono scelte
dichiarate, non verita del dominio: l'obiettivo e la coerenza, e l'astensione
esplicita (unita `""`) al posto dei salti dove il passaggio non dice il tipo.

### 7.1 Linee guida v1.4

Candidati raccolti durante il silver mirato (sezione 6.3), decisi in blocco:

- conteggi: unita `""` se il passaggio non dice che cosa e contato o e fuori
  inventario; medie e mediane con dispersione o decimali non sono conteggi;
  "an average of N" intero e APPROXIMATE;
- relazioni: parole di legame nuove ("to a/each", "consisting of",
  "containing" e "comprising" fra unita, "belonging to", "each" finale,
  "for/in each" come "per", unita assegnate o trasferite a un contenitore,
  "converted into", "removed from" diviso fra materiale e organismi); dati non
  sono materiale; strumenti mai contenitori;
- quantita: "between" fuori dallo span, "exactly" qualificatore, unita = cio che
  segue il numero, nessun trattino iniziale, "old" nelle eta, `n = X` senza
  entita;
- unita: possessivi come modificatori, dataset e "campioni" preparati in
  laboratorio non sono unita;
- fasi: "included in each group" allocato, zootecnia di routine vuota, "used
  for" un intervento trattato.

Le regole meccaniche entrano nell'uniformazione `silver-normalize/1.4`; le
altre richiedono di rileggere il passaggio e passano da `v14_orders.py`.

### 7.2 Revisione v1.4 dei due silver

Ordini mirati per tipo, due revisori indipendenti, adjudication dei
disaccordi. Il secondo giro sulle relazioni (`relations2`) ricontrolla i
legami chiariti a revisione avviata; la seconda lettura avviene solo dove la
prima cambia il valore gia deciso, e una conferma vale come accordo.

| Tipo | Ordini | Accordo | Adjudicati | Cambiati |
|---|---|---|---|---|
| conteggi (task prima saltato) | 218 | 168 | 45 | tutti nuovi (5 ancora in skip) |
| relazioni | 256 | 229 | 25 | 98 |
| unita | 56 | 52 | 4 | 34 |
| fasi | 32 | 26 | 6 | 11 |
| relazioni, secondo giro | 203 | 123 conferme + 62 accordi | 15 | 76 |

Passaggi bloccati dal classificatore di sicurezza in una delle letture: 7
(mai aggirato; il valore resta quello deciso prima). Dopo la riconciliazione
v1.4: primo silver 1 250 passaggi, silver mirato 636, 0 contese aperte, 0
errori di validazione.

### 7.3 Terzo giro mirato (v2026-10-01)

Profilo `targeted2`: 15 strati sui costrutti ancora scarsi dopo i due silver
(organoidi, colture primarie, passaggi cellulari, pannelli di linee, corse di
sequenziamento, coorti e abbandoni umani, dimensione pianificata, pool, lotti
di processamento, oggetti e piastre per unita, esclusioni in vitro, espianti,
scongelamenti). Articoli dei due silver esclusi. Nel build e una fonte propria
(`silver_targeted2`).

| | |
|---|---|
| Articoli ammessi | 480 (81 rifiutati) |
| Passaggi scelti | 400 in 40 lotti da 10: 350 ricchi, 50 negativi difficili |
| Split per articolo | 329 train, 41 validation, 30 test |
| Passaggi con il costrutto | piastre 142, pool 63, esclusioni 54, oggetti 53, corse e librerie 53, linee 45, coorti 35, lotti 33, organoidi 27, espianti 25, scongelamenti 21, passaggi 13, dimensione pianificata 13, colture primarie 8 |

Annotazione direttamente in v1.4: due passate per lotto e adjudication, lotti
da 10 per non interrompere gli agenti.

Risultato (30 settembre):

| | |
|---|---|
| Passaggi finali | 393 (7 bloccati dal classificatore di sicurezza e tolti con `dmanage.py drop`) |
| Accordo prima dell'adjudication (F1) | unita 0,960; conteggi 0,933; relazioni 0,914; quantita 0,947 |
| Adjudication | conteggi 57, quantita 139, relazioni 69, unita 86; saltati relazioni 5, unita 4; 0 contese aperte |
| Conteggi | 999, tutti con fase: vuota 418, osservato 270, escluso 120, analizzato 105, trattato 37, allocato 32, pianificato 17; unita `""` 150 |
| Unita dei conteggi | donatori 373, campioni 60, animali 52, pozzetti 46, colture 41, espianti 34, piastre 32, pool 29, lotti 28, aliquote 25, librerie 20, organoidi 12 |
| Relazioni | `nested_in` 390, `derived_from` 232 |
| Esempi nel build | 1 237 di training (`silver_targeted2`), dev 150, test 120 |

Casi ricorrenti che le linee guida lasciano aperti, decisi in modo uniforme
dagli adjudicator e candidati a una v1.5 (non applicata: nessuna etichetta
cambia retroattivamente):

- colonie microbiche: l'inventario elenca "colonies" fra gli oggetti, la v1.4
  da unita `""` alle colonie di un isolato; si e seguita la v1.4;
- corsie di sequenziamento: parte dello strumento, non conteggi;
- "samples" preparati in laboratorio (RNA, librerie, pool di proteine): non
  `PrimarySample`, conteggio con unita `""`;
- colture neuronali non dette primarie: `CellCulture`;
- "per" in densita e flussi ("cells per mL", "1 L per minute"): la regola
  toglie il "per X" e perde la concentrazione;
- comparatori non in elenco ("or more", "no later than", "almost", "over");
- verbi di legame non in elenco ("differentiated into", "reverse transcribed
  into", "combined into pools"): per lo piu `derived_from` per analogia con
  "converted into";
- parti di piante (foglie, nodi, germogli) e "twofold" (il controllo lo
  rifiuta come quantita).

### 7.3.1 Chiarimenti v1.5 e giro di coerenza

Alcuni casi del terzo giro sono stati decisi in modo diverso fra lotti (per
esempio corsie di sequenziamento tolte da due adjudication e rimaste come
conteggio dove i due annotatori concordavano). La v1.5 delle linee guida fissa
le decisioni prevalenti degli adjudicator, senza cambiare lo schema:

- corsie di sequenziamento e flow cell: parti dello strumento, non unita ne
  conteggi;
- colonie: Object solo per colonie di cellule in coltura contate o valutate;
  quelle di un isolato microbico non sono unita (conteggio con unita `""`);
- nome descrittivo accanto a una linea nominata ("normal human astrocytes
  (NHA)", "the MG-63 cell line"): la menzione e solo il nome;
- "reverse transcribed / fragmented / digested / dissociated / differentiated
  into": `derived_from`, come "converted into";
- "or more", "or fewer", "or less" dopo il numero: comparatori, nella quantita
  ma non nell'unita (regola meccanica, `silver-normalize/1.5`).

`training/silver/consistency_candidates.py` trova in tutti gli split dei tre
silver i passaggi toccati; `v14_orders.py` ne fa ordini `consistency-*` con la
seconda lettura condizionata. I giri entrano in `review-v15-1-*`, dopo i giri
v1.4 (`reconcile.py` applica i giri in ordine di nome; l'audit del modello
entra in `review-v15-2-*`).

| | Ordini | Cambiati | Confermati | Adjudication | Illeggibili |
|---|---|---|---|---|---|
| primo silver | 35 | 31 | 3 | 2 | 1 |
| silver mirato | 6 | 4 | 2 | 1 | 0 |
| terzo giro | 21 | 14 | 6 | 1 | 1 |

Dopo la riconciliazione: 0 contese aperte e 0 errori di validazione nei tre
silver; nessuna unita comincia piu con "or more".

La regola `count-unit` dello stesso script confronta l'unita di ogni conteggio
con il tipo che il task delle unita da alla forma contata: 8 incoerenze
(per esempio "62 slices" conteggio di sezioni ma forma tipizzata Image), che
entrano nel giro dell'audit.

### 7.4 Audit del rumore guidato dal modello

`noise_audit.py` fa rispondere l'adapter `e20-base` sugli esempi di training
del silver e ordina per F1 contro l'etichetta; i candidati sotto soglia
passano da una revisione doppia (`v14_orders.py`, tipi `audit-*`, seconda
lettura solo se la prima cambia l'etichetta). Nessuna correzione automatica.

Risultato (2 ottobre). Adapter `e20-base` scelto sul dev (checkpoint finale),
esempi di training del primo silver e del silver mirato (quelli su cui
l'adapter e stato allenato), soglia F1 0,5:

| Task | Esempi | F1 medio | Candidati |
|---|---|---|---|
| conteggi | 1 507 | 0,884 | 131 |
| relazioni | 1 491 | 0,834 | 176 |
| unita | 1 493 | 0,929 | 37 |

Con le 9 incoerenze conteggio/unita della regola `count-unit` (tutti gli
split, terzo giro compreso) sono 352 ordini `audit-*`, giro `review-v15-2-*`:

| | Ordini | Confermati | Cambiati | di cui adjudication | Illeggibili |
|---|---|---|---|---|---|
| relazioni | 176 | 137 | 34 | 12 | 3 |
| conteggi | 139 | 129 | 9 | 2 | 1 |
| unita | 37 | 24 | 12 | 0 | 1 |

Il modello aveva quasi sempre torto sui conteggi e sulle unita (tipi inventati
o fuori inventario, quantita di materiale contate come conteggi): le etichette
reggono. Sulle relazioni ha trovato lacune vere: contenimento con "per" e "for
each" mancante, verbi di trasformazione, contenitori fisici (criotubi, camere
di coltura), forme a due nomi ("tissue blocks", "Primary cultures"). Dopo la
riconciliazione: 0 contese aperte, 0 errori di validazione nei tre silver.

