/**
 * Linguaggio semplice per l'interfaccia (ADR-0020, complementare ad ADR-0018).
 *
 * Regola: prima l'etichetta in parole semplici, poi il valore tipato esatto
 * come testo secondario monospace o dentro "Dettagli tecnici". I valori tipati
 * non vengono mai rimossi né riscritti: restano verificabili e citabili.
 */
import type { ReactNode } from "react";

import type { UiLanguage } from "./language";

export type Copy = { it: string; en: string };

export function pick(language: UiLanguage, copy: Copy): string {
  return language === "it" ? copy.it : copy.en;
}

/** Valore tipato esatto, mostrato come testo secondario (mai come etichetta principale). */
export function TechToken({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <code className="tech-token" title={label}>
      {children}
    </code>
  );
}

/** Etichetta semplice seguita dal valore tipato. */
export function PlainTyped({
  language,
  token,
  labels = TYPED_STATE_LABEL,
  className,
}: {
  language: UiLanguage;
  token: string;
  labels?: Record<string, Copy>;
  className?: string;
}) {
  const copy = labels[token];
  return (
    <span className={`plain-typed${className ? ` ${className}` : ""}`}>
      {copy && <span className="plain-typed-label">{pick(language, copy)}</span>}
      <TechToken>{token}</TechToken>
    </span>
  );
}

/** Disclosure chiusa per ID, checksum, versioni e valori interni. */
export function TechnicalDetails({
  language,
  children,
  className,
  summary,
}: {
  language: UiLanguage;
  children: ReactNode;
  className?: string;
  summary?: string;
}) {
  return (
    <details className={`tech-details${className ? ` ${className}` : ""}`}>
      <summary>{summary ?? (language === "it" ? "Dettagli tecnici" : "Technical details")}</summary>
      <div className="tech-details-body">{children}</div>
    </details>
  );
}

/**
 * Stati tipati ricorrenti: etichetta semplice per un ricercatore wet-lab.
 * Le etichette descrivono lo stato, non lo giudicano: nessuna implica
 * approvazione del disegno o certezza scientifica (ADR-0018 §3).
 */
export const TYPED_STATE_LABEL: Record<string, Copy> = {
  // Determinabilità: si possono ricavare unità sperimentale e n?
  DETERMINATE: {
    it: "Unità sperimentale e n ricavabili",
    en: "Experimental unit and n can be worked out",
  },
  CONDITIONALLY_DETERMINATE: {
    it: "Ricavabili solo se confermi un fatto",
    en: "Can be worked out only if you confirm one fact",
  },
  MULTIPLE_PLAUSIBLE_GRAPHS: {
    it: "Più strutture possibili",
    en: "More than one structure fits",
  },
  INSUFFICIENT_INFORMATION: {
    it: "Mancano informazioni",
    en: "Information is missing",
  },
  CONFLICTING_INFORMATION: {
    it: "Informazioni in contrasto",
    en: "Information conflicts",
  },
  INVALID_GRAPH: {
    it: "Dati incoerenti da correggere",
    en: "Inconsistent data to fix",
  },
  OUT_OF_SCOPE: {
    it: "Fuori da ciò che questo modello copre",
    en: "Outside what this template covers",
  },
  // Stato del prodotto
  HANDOFF_ONLY: {
    it: "N-Truth non consiglia test statistici",
    en: "N-Truth does not recommend statistical tests",
  },
  NOT_STARTED: {
    it: "Validazione scientifica non iniziata",
    en: "Scientific validation not started",
  },
  HOLD: {
    it: "In pausa",
    en: "On hold",
  },
  // Revisione e copertura
  REVIEW_REQUIRED: { it: "Da rivedere", en: "Needs review" },
  UNREVIEWED: { it: "Priorità non ancora rivista da un esperto", en: "Priority not yet reviewed by an expert" },
  NON_EXHAUSTIVE: { it: "Non copre tutti gli scenari", en: "Does not cover every scenario" },
  READY: { it: "Pronto da consegnare allo statistico", en: "Ready to hand to a statistician" },
  WITHHELD: { it: "Trattenuto: mancano condizioni", en: "Held back: conditions missing" },
  FIRED: { it: "Regola applicata", en: "Rule applied" },
  ABSTAINED: { it: "Regola non applicata: mancano condizioni", en: "Rule not applied: conditions missing" },
  // Conteggi
  NOT_REPORTED: { it: "Non riportato", en: "Not reported" },
  NOT_CALCULATED: { it: "Non calcolato", en: "Not calculated" },
  EXACT: { it: "Esatto", en: "Exact" },
  UNKNOWN: { it: "Non noto", en: "Unknown" },
  // Stato di conoscenza di un valore
  PRESENT: { it: "Presente", en: "Present" },
  ABSENT_EXPLICIT: { it: "Assente (dichiarato)", en: "Absent (stated)" },
  NOT_APPLICABLE: { it: "Non applicabile", en: "Not applicable" },
  // Adeguatezza del disegno: N-Truth non la valuta (ADR-0018 §3).
  NOT_ASSESSED: { it: "Non valutato", en: "Not assessed" },
  CONFLICTING: { it: "In contrasto", en: "Conflicting" },
  // Quantificatori dei conteggi
  APPROXIMATE: { it: "Circa", en: "Approximately" },
  LOWER_BOUND: { it: "Almeno", en: "At least" },
  UPPER_BOUND: { it: "Al massimo", en: "At most" },
  RANGE: { it: "Intervallo", en: "Range" },
};

/**
 * File generati per il wet-lab: nome semplice, il tipo resta come valore tipato.
 * Le etichette si leggono dopo "Scarica" / "Download", quindi iniziano minuscole.
 */
export const ARTIFACT_KIND_LABEL: Record<string, Copy> = {
  SAMPLE_SHEET: { it: "sample sheet da compilare", en: "sample sheet to fill in" },
  METHODS_DRAFT: { it: "bozza della sezione Metodi", en: "Methods section draft" },
  ID_CONVENTION: { it: "regole per i codici dei campioni", en: "sample ID rules" },
};

export function artifactLabel(language: UiLanguage, kind: string): string {
  const copy = ARTIFACT_KIND_LABEL[kind];
  return copy ? pick(language, copy) : kind;
}

/** Frasi fisse del motore (``ntruth.schemas.report_bundle.*_EPISTEMIC_BOUNDARY``), solo in italiano: qui la versione inglese. */
export const EPISTEMIC_BOUNDARY_EN: Record<string, string> = {
  "N-Truth ha valutato i record e le conferme disponibili; non ha osservato direttamente l'esperimento e non può recuperare deviazioni non registrate.":
    "N-Truth assessed the available records and confirmations; it did not observe the experiment directly and cannot recover deviations that were not recorded.",
  "N-Truth ha valutato un piano e le evidenze disponibili; non ha osservato l'esecuzione e non presenta fatti pianificati come fatti realizzati.":
    "N-Truth assessed a plan and the available evidence; it did not observe the execution and does not present planned facts as things that happened.",
  "N-Truth ha valutato i record di piano ed esecuzione disponibili; eventuali deviazioni non registrate restano fuori dalla conoscenza del sistema.":
    "N-Truth assessed the available plan and execution records; any deviations that were not recorded remain outside what the system knows.",
  "N-Truth ha riconciliato i record pianificati ed eseguiti forniti; la riconciliazione non prova l'assenza di eventi o deviazioni non registrati.":
    "N-Truth reconciled the planned and executed records provided; the reconciliation does not prove the absence of unrecorded events or deviations.",
};

/** ``ntruth.schemas.report_resolution.ReportResolutionState`` in parole semplici. */
export const REPORT_RESOLUTION_TEXT: Record<string, { it: string; en: string }> = {
  COMPLETE_FOR_REQUESTED_CLAIMS: { it: "Completo per le domande richieste.", en: "Complete for the questions asked." },
  PARTIAL_WITH_ACTIONABLE_GAPS: {
    it: "Parziale: mancano informazioni che puoi aggiungere.",
    en: "Partial: some information is missing and you can add it.",
  },
  MULTI_SCENARIO: { it: "Più scenari possibili: serve una tua scelta.", en: "Several scenarios are possible: a choice from you is needed." },
  CONFLICTED: { it: "Informazioni in contrasto tra loro: da chiarire.", en: "Some information conflicts: to be clarified." },
  INVALID: { it: "Non valutabile con i dati forniti.", en: "Cannot be assessed with the data provided." },
  OUT_OF_SCOPE: { it: "Fuori dall'ambito di N-Truth.", en: "Outside the scope of N-Truth." },
};
