# ADR-0020 — Lingua dell'interfaccia e linguaggio semplice

**Status:** PROVISIONAL, in attesa di valutazione di usabilità
**Date:** 2026-12-02
**Scope:** desktop `apps/desktop/`; complementa ADR-0018 senza sostituirlo

## Context

Il pubblico primario della desktop app sono ricercatori wet-lab (ADR-0018). Fino
a questa decisione l'interfaccia partiva sempre in italiano, indipendentemente
dal browser, e il testo visibile esponeva gergo di sviluppo e token interni come
etichette principali: nomi di contratto ("PRD v8 · guided builder · canonical
lane atomica", "PREVIEW/CONFIRM"), stati tipati grezzi
(`CONDITIONALLY_DETERMINATE`, `AUTHOR_ASSERTION`, `HANDOFF_ONLY`,
`NOT_STARTED`, `HOLD`), identificatori (`client_preview`, `experiment_block_id`)
e nomi di profilo ("CORE PROFILE V0.1-D · PROSPECTIVE-FIRST"). Per chi non ha
scritto il codice queste etichette non dicono cosa fare né cosa significa lo
stato, e rischiano di essere lette come giudizi.

ADR-0018 §3 vincola gli stati a valori tipati espliciti con caveat testuali:
i valori tipati non possono essere eliminati né riscritti, perché sono
verificabili, citabili e confrontabili con l'API.

## Decision

1. **Lingua iniziale.** All'avvio l'interfaccia sceglie la lingua in quest'ordine:
   1. la preferenza salvata dall'utente, se valida (`it` o `en`);
   2. altrimenti `it` se `navigator.language` inizia con "it" (senza distinzione
      di maiuscole), altrimenti `en`.
2. **Persistenza.** La preferenza vive solo in `localStorage` di questa macchina,
   chiave `ntruth.ui_language.v1`, con la stessa convenzione del checkpoint
   (namespace `ntruth.*`, ogni accesso in try/catch, mai un errore bloccante).
   Solo il pulsante IT/EN scrive la preferenza. Quando un report caricato impone
   la propria lingua, l'interfaccia la segue per quella sessione senza salvarla.
   `document.documentElement.lang` segue sempre la lingua corrente.
3. **Rilevamento iniettabile.** La scelta è una funzione pura
   (`detectInitialLanguage({stored, navigatorLanguage})`); lettura e scrittura
   della preferenza accettano uno storage alternativo. La suite di test fissa il
   browser a `it-IT` nel setup condiviso; i test di rilevamento sovrascrivono
   `navigator.language` caso per caso.
4. **Regola del linguaggio semplice.** Ogni stato, campo o artefatto mostra
   prima un'etichetta in parole semplici per un ricercatore wet-lab; il valore
   tipato esatto resta visibile accanto come testo secondario monospace, oppure
   dentro una sezione chiusa "Dettagli tecnici / Technical details" quando si
   tratta di ID, checksum, versioni o nomi di contratto. Il valore tipato non
   viene mai rimosso, tradotto o rinominato.
5. **Messaggi che restano sempre in chiaro.** Restano visibili in parole
   semplici, mai solo come token: "N-Truth non consiglia test statistici"
   (`HANDOFF_ONLY`), "Validazione scientifica non iniziata" (`NOT_STARTED`),
   "ricavare unità sperimentale e n non equivale ad approvare il disegno"
   (determinabilità ≠ approvazione).
6. **Neutralità invariata.** Le etichette semplici descrivono lo stato senza
   giudicarlo e senza colori semaforici o icone celebrative (ADR-0018 §3). Le
   etichette sintetiche non diventano target del parser né decidono
   determinability o adequacy.
7. **Eccezioni tecniche deliberate.** Restano tecnici i nomi delle colonne del
   sample sheet e le chiavi dei file esportati (sono il formato del file), i
   valori delle opzioni inviati all'API e i messaggi d'errore dell'API, che
   compaiono nei dettagli tecnici.

## Evidence

Nessuna evidenza di usabilità ancora raccolta: la decisione si basa sul
pubblico dichiarato in ADR-0018 e sulla revisione del testo esistente. La
correttezza tecnica è coperta dalla suite desktop (rilevamento, persistenza,
toggle, `lang` del documento, coppia etichetta semplice + valore tipato).

## Consequences

- Chi apre l'app da un browser non italiano la trova in inglese; la suite resta
  deterministica perché il setup fissa `it-IT`.
- Ogni nuova superficie UI deve fornire etichetta semplice IT/EN e valore tipato.
  La mappa condivisa è `apps/desktop/src/plainLanguage.tsx`.
- Le etichette semplici sono testo di interfaccia, non vocabolario scientifico:
  possono cambiare con i risultati di usabilità senza toccare contratti o API.
- La futura sezione "Potenza / Power" segue la stessa regola dal primo rilascio.

## Alternatives considered

- **Solo italiano, come prima:** rifiutato; esclude utenti non italiani e lega
  l'avvio a una scelta fissa.
- **Seguire sempre il browser senza memoria:** rifiutato; ignora la scelta
  esplicita dell'utente a ogni riavvio.
- **Sostituire i token con etichette semplici:** rifiutato; viola ADR-0018 §3 e
  rende impossibile confrontare la UI con l'API e con i report.
- **Libreria i18n esterna:** rimandata; due lingue e nessuna dipendenza nuova
  non la giustificano ora.

## Review trigger

Revisione alla prima valutazione di usabilità strutturata (§23.8, la stessa di
ADR-0018): le etichette semplici e l'ordine "etichetta prima, valore tipato
dopo" restano PROVISIONAL finché quella valutazione non li conferma. Una
terza lingua o una libreria i18n richiede un nuovo ADR.
