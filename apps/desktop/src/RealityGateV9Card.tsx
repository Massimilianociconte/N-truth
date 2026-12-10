/** Inspect the canonical backend composition and its v9 flag values. */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Shield } from "lucide-react";
import {
  isRealityGateV9FlagSatisfied,
  realityGateV9,
  type RealityGateV9Composition,
} from "./realityGateV9";
import { TechToken } from "./plainLanguage";

// ADR-0018: neutral wording and a neutral icon whatever the state; the typed
// state stays visible next to its plain label (ADR-0020).
const GATE_STATE_LABEL: Record<string, { it: string; en: string }> = {
  HOLD: { it: "In pausa: requisiti non ancora soddisfatti", en: "On hold: requirements not yet met" },
  READY_FOR_SCIENTIFIC_REVIEW: { it: "Pronto per la revisione scientifica", en: "Ready for scientific review" },
};

export interface RealityGateV9CardProps {
  language: "it" | "en";
  apiOnline: boolean;
}

export function RealityGateV9Card({ language, apiOnline }: RealityGateV9CardProps) {
  const it = language === "it";
  const headingId = useId();
  const [composition, setComposition] = useState<RealityGateV9Composition | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const activeRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    setComposition(null);
    setError(null);
    setLoading(false);
    return () => {
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [apiOnline]);

  const load = useCallback(async () => {
    if (!apiOnline || activeRequest.current) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setComposition(null);
    setLoading(true);
    setError(null);
    try {
      const result = await realityGateV9(controller.signal);
      if (activeRequest.current === controller) setComposition(result);
    } catch (exc) {
      if (activeRequest.current === controller) {
        setError(exc instanceof Error ? exc.message : String(exc));
      }
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setLoading(false);
      }
    }
  }, [apiOnline]);

  // Hide data immediately on the offline render, before effect cleanup.
  const current = apiOnline ? composition : null;
  const flags = current?.v9_evidence_ledger.predicate_assessments ?? [];
  const satisfied = flags.filter(isRealityGateV9FlagSatisfied).length;

  return (
    <section className="v9-gate-card" aria-labelledby={headingId} aria-busy={loading && apiOnline}>
      <h2 id={headingId} className="v9-gate-title">
        <Shield size={18} aria-hidden="true" />
        {it ? "Requisiti prima di addestrare il modello" : "Requirements before training the model"}
      </h2>
      <div aria-live="polite">
        {current ? (
          <p className="v9-gate-state">
            {GATE_STATE_LABEL[current.effective_state] && (
              <strong>{it ? GATE_STATE_LABEL[current.effective_state].it : GATE_STATE_LABEL[current.effective_state].en}</strong>
            )}{" "}
            <TechToken>{current.effective_state}</TechToken>{" · "}
            {it ? `${satisfied}/${flags.length} requisiti soddisfatti` : `${satisfied}/${flags.length} requirements met`}
          </p>
        ) : (
          <p className="v9-gate-note">
            {!apiOnline
              ? it ? "Il motore locale non è raggiungibile, quindi lo stato non è disponibile. Riprova quando è di nuovo attivo." : "The local engine is not reachable, so the status is unavailable. Try again once it is running."
              : error
                ? it ? `Stato non disponibile: ${error}` : `Status unavailable: ${error}`
                : loading
                  ? it ? "Verifica in corso…" : "Checking…"
                  : it ? "Elenco dei 23 requisiti che il progetto deve soddisfare prima di addestrare il modello. Non ancora caricato." : "The 23 requirements the project must meet before the model is trained. Not loaded yet."}
          </p>
        )}
      </div>
      {current && (
        <>
          <p className="v9-gate-note">
            {it ? "Questo controllo da solo non autorizza l’addestramento del modello. Lo stato tiene conto anche dei requisiti fissati nella versione precedente." : "This check alone does not authorise training the model. The status also takes into account the requirements fixed in the previous version."}
          </p>
          <details className="tech-details">
            <summary>{it ? `Vedi i ${flags.length} requisiti e i dettagli tecnici` : `See all ${flags.length} requirements and technical details`}</summary>
            <p className="v9-gate-meta" style={{ overflowWrap: "anywhere" }}>
              Reality Gate v9 · PRD v9 §0.8<br />{current.composition_id}<br />{current.content_checksum}
            </p>
            <ul>
              {flags.map(flag => (
                <li key={flag.name} aria-label={flag.name} style={{ overflowWrap: "anywhere" }}>
                  <code>{flag.name}</code>{" · "}<strong>{flag.value.knowledge_state}</strong>
                  <p>
                    <span>{it ? "Valore" : "Value"}: {flag.value.value === null ? it ? "non disponibile" : "unavailable" : String(flag.value.value)}</span>
                    {" · "}<span>{it ? "Atteso" : "Expected"}: {String(flag.expected_value)}</span>
                    {" · "}<span>{isRealityGateV9FlagSatisfied(flag) ? it ? "Soddisfatto" : "Satisfied" : it ? "Non soddisfatto" : "Not satisfied"}</span>
                  </p>
                  {flag.value.knowledge_state === "CONFLICTING" && <p>{it ? "Alternative" : "Alternatives"}: {flag.value.conflicting_values.map(String).join(", ")}</p>}
                  {flag.value.rationale && <p>{flag.value.rationale}</p>}
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
      <button type="button" className="button secondary" onClick={load} disabled={!apiOnline || loading}>
        {loading && apiOnline
          ? it ? "Verifica in corso…" : "Checking…"
          : current ? it ? "Ricarica" : "Reload"
            : it ? "Controlla i requisiti" : "Check requirements"}
      </button>
    </section>
  );
}
