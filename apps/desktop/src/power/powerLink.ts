/** Collegamento tra la schermata Potenza e il piano in vivo.
 *
 * Conserva per la sessione l'ultimo calcolo "quante unità servono" riuscito
 * e ne ricava un PowerPlanInput come fa il motore (simple.py `_plan_input`).
 * Solo per le scale d, dz, f, f², w: le altre famiglie richiedono parametri
 * (proporzioni, rapporti) che il piano in vivo non può ricostruire da qui.
 */

import type { PowerPlanInputPayload, SimplePowerRequest, SimplePowerResult } from "../toolsApi";
import { FAMILY_BY_ID, LINKABLE_SCALES, REPEATED_FAMILIES } from "./families";

const STORAGE_KEY = "ntruth.power_link.v1";

export type StoredPowerCalculation = {
  request: SimplePowerRequest;
  result: Pick<
    SimplePowerResult,
    "family" | "required_total_eu" | "required_per_group" | "required_total_with_dropout" | "request_digest" | "experimental_unit"
  >;
  savedAt: string;
};

let memory: StoredPowerCalculation | undefined;

export function saveLastPowerCalculation(value: StoredPowerCalculation) {
  memory = value;
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch {
    // Storage non disponibile: resta la copia in memoria per questa sessione.
  }
}

export function loadLastPowerCalculation(): StoredPowerCalculation | undefined {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (raw) return JSON.parse(raw) as StoredPowerCalculation;
    return undefined;
  } catch {
    return memory;
  }
}

export function clearLastPowerCalculation() {
  memory = undefined;
  try {
    sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // niente da pulire
  }
}

const SESOI_SOURCE = {
  DECLARED_SESOI: "DECLARED_SESOI",
  PILOT: "EXTERNAL_PILOT",
  LITERATURE: "PUBLISHED_ESTIMATE",
  COHEN_CONVENTION: "CONVENTIONAL_COHEN",
} as const;

const COHEN_RATIONALE =
  "Convenzione di Cohen dichiarata nell'input semplificato: assunzione di pianificazione debole, motivazione biologica non fornita.";

export function isLinkable(stored: StoredPowerCalculation | undefined): stored is StoredPowerCalculation {
  if (!stored) return false;
  const info = FAMILY_BY_ID[stored.request.family];
  return Boolean(info && LINKABLE_SCALES.includes(info.scale) && stored.request.effect);
}

/** PowerPlanInput per /v1/prospective/in-vivo/plan. L'unità contata resta quella
 * dichiarata nella schermata Potenza: se non coincide con l'unità di allocazione
 * del piano, è il motore a segnalarlo (power_unit_mismatch). */
export function powerPlanFromCalculation(stored: StoredPowerCalculation): PowerPlanInputPayload | undefined {
  if (!isLinkable(stored)) return undefined;
  const { request } = stored;
  const info = FAMILY_BY_ID[request.family];
  const digest = stored.result.request_digest;
  const effect = request.effect as number;
  const source = request.effect_source ?? "COHEN_CONVENTION";
  const contrastId = `contrast-${digest.slice(0, 12)}`;
  const endpointId = `endpoint-${digest.slice(0, 12)}`;
  const independent = request.treatment_assigned_independently;
  const countedUnit = request.experimental_unit ?? "experimental unit";
  const payload: PowerPlanInputPayload = {
    query_id: `simple-${digest.slice(0, 16)}`,
    factor_id: "treatment",
    contrast_id: contrastId,
    endpoint_id: endpointId,
    endpoint_type: info.scale === "w" ? "CATEGORICAL" : "CONTINUOUS",
    family: request.family,
    tail: request.tail ?? "TWO_SIDED",
    alpha: request.alpha ?? 0.05,
    target_power: request.power ?? 0.8,
    allocation_ratio: request.allocation_ratio ?? 1,
    factor_role: "ASSIGNED_INTERVENTION",
    contrast_type: "ASSIGNED_INTERVENTION_EFFECT",
    experimental_unit_type: countedUnit,
    sesoi: {
      source: SESOI_SOURCE[source],
      value: effect,
      effect_scale: info.scale,
      endpoint_id: endpointId,
      contrast_id: contrastId,
      rationale: request.effect_rationale ?? COHEN_RATIONALE,
    },
    dropout_rate: request.dropout ?? 0,
    multiplicity_m: request.multiplicity_m ?? 1,
    repeated_measures: REPEATED_FAMILIES.includes(request.family),
  };
  if (independent) payload.assignment_event_id = `simple-assign-${digest.slice(0, 16)}`;
  else payload.exposure_cluster = `declared-not-independent:${countedUnit}`;
  if (info.scale === "d" || info.scale === "dz") payload.cohen_d = effect;
  if (info.scale === "f") payload.cohen_f = effect;
  if (info.scale === "f2") payload.cohen_f2 = effect;
  if (info.scale === "w") payload.cohen_w = effect;
  if ((request.n_groups_k ?? 0) > 1) payload.n_groups_k = request.n_groups_k;
  if (request.n_predictors_p !== undefined) payload.n_predictors_p = request.n_predictors_p;
  if (request.n_tested_q !== undefined) payload.n_tested_q = request.n_tested_q;
  if (request.chi2_df !== undefined) payload.chi2_df = request.chi2_df;
  if (request.n_covariates !== undefined) payload.n_covariates = request.n_covariates;
  if (request.n_measurements_m !== undefined) payload.n_measurements_m = request.n_measurements_m;
  if (request.rm_correlation !== undefined) payload.rm_correlation = request.rm_correlation;
  return payload;
}
