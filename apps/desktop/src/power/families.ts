/** Tabella delle famiglie di test: nomi semplici e campi richiesti.
 *
 * Rispecchia il motore locale (packages/ntruth/power):
 * - layout e direzionalità: modes.py `_ADAPTERS` (uses_groups / is_directional);
 * - campi di disegno obbligatori: simple.py `_REQUIRED_DESIGN`;
 * - scala dell'effetto: planner `_EFFECT_SCALE`.
 * Se il motore cambia, il server resta la fonte: blocca con missing_design.
 */

import type { AnalysisMode, EffectSizeKind, EffectSource, PowerFamily } from "../toolsApi";

export type Layout = "SINGLE" | "TWO_GROUP" | "K_GROUP" | "TOTAL";
export type EffectScale = "d" | "dz" | "f" | "f2" | "w" | "p_diff" | "g" | "or" | "rr" | "r" | "hr";

export type DesignField =
  | "p_baseline"
  | "n_groups_k"
  | "n_tested_q"
  | "n_covariates"
  | "n_measurements_m"
  | "rm_correlation"
  | "n_predictors_p"
  | "chi2_df"
  | "p_discordant"
  | "base_rate"
  | "exposure"
  | "event_probability";

export type FamilyInfo = {
  id: PowerFamily;
  it: string;
  en: string;
  group: "means" | "proportions" | "association" | "survival";
  layout: Layout;
  directional: boolean;
  scale: EffectScale;
  design: DesignField[];
};

export const FAMILIES: FamilyInfo[] = [
  { id: "T_TWO_SAMPLE", it: "Confronto tra due gruppi indipendenti (t)", en: "Comparison of two independent groups (t)", group: "means", layout: "TWO_GROUP", directional: true, scale: "d", design: [] },
  { id: "T_PAIRED", it: "Prima e dopo sugli stessi soggetti (t appaiato)", en: "Before and after on the same subjects (paired t)", group: "means", layout: "SINGLE", directional: true, scale: "dz", design: [] },
  { id: "T_ONE_SAMPLE", it: "Un gruppo contro un valore di riferimento (t)", en: "One group against a reference value (t)", group: "means", layout: "SINGLE", directional: true, scale: "d", design: [] },
  { id: "WILCOXON_MANN_WHITNEY", it: "Due gruppi indipendenti, test sui ranghi (Mann-Whitney)", en: "Two independent groups, rank test (Mann-Whitney)", group: "means", layout: "TWO_GROUP", directional: true, scale: "d", design: [] },
  { id: "WILCOXON_SIGNED_RANK", it: "Prima e dopo, test sui ranghi (Wilcoxon)", en: "Before and after, rank test (Wilcoxon)", group: "means", layout: "SINGLE", directional: true, scale: "dz", design: [] },
  { id: "ANOVA_ONEWAY", it: "Confronto tra più gruppi (ANOVA a una via)", en: "Comparison of several groups (one-way ANOVA)", group: "means", layout: "K_GROUP", directional: false, scale: "f", design: ["n_groups_k"] },
  { id: "ANOVA_FACTORIAL", it: "Più fattori insieme (ANOVA fattoriale)", en: "Several factors together (factorial ANOVA)", group: "means", layout: "TOTAL", directional: false, scale: "f", design: ["n_groups_k", "n_tested_q"] },
  { id: "ANCOVA", it: "Più gruppi con covariate (ANCOVA)", en: "Several groups with covariates (ANCOVA)", group: "means", layout: "K_GROUP", directional: false, scale: "f", design: ["n_groups_k", "n_covariates"] },
  { id: "RM_ANOVA_WITHIN", it: "ANOVA a misure ripetute: cambiamento nel tempo", en: "Repeated-measures ANOVA: change over time", group: "means", layout: "K_GROUP", directional: false, scale: "f", design: ["n_measurements_m", "rm_correlation"] },
  { id: "RM_ANOVA_BETWEEN", it: "ANOVA a misure ripetute: differenza tra gruppi", en: "Repeated-measures ANOVA: difference between groups", group: "means", layout: "K_GROUP", directional: false, scale: "f", design: ["n_groups_k", "n_measurements_m", "rm_correlation"] },
  { id: "RM_ANOVA_INTERACTION", it: "ANOVA a misure ripetute: gruppo × tempo", en: "Repeated-measures ANOVA: group × time", group: "means", layout: "K_GROUP", directional: false, scale: "f", design: ["n_groups_k", "n_measurements_m", "rm_correlation"] },
  { id: "Z_TWO_PROPORTIONS", it: "Confronto tra due percentuali (z)", en: "Comparison of two percentages (z)", group: "proportions", layout: "TWO_GROUP", directional: true, scale: "p_diff", design: ["p_baseline"] },
  { id: "FISHER_OR_TWO_PROPORTIONS", it: "Confronto tra due percentuali, test esatto (Fisher)", en: "Comparison of two percentages, exact test (Fisher)", group: "proportions", layout: "TWO_GROUP", directional: true, scale: "p_diff", design: ["p_baseline"] },
  { id: "BINOMIAL_EXACT", it: "Una percentuale contro un valore di riferimento (binomiale)", en: "One percentage against a reference value (binomial)", group: "proportions", layout: "TOTAL", directional: true, scale: "g", design: ["p_baseline"] },
  { id: "MCNEMAR", it: "Percentuali prima e dopo sugli stessi soggetti (McNemar)", en: "Percentages before and after on the same subjects (McNemar)", group: "proportions", layout: "TOTAL", directional: false, scale: "or", design: ["p_discordant"] },
  { id: "CHI2_CONTINGENCY", it: "Tabella di frequenze tra gruppi (chi quadro)", en: "Frequency table across groups (chi-square)", group: "proportions", layout: "TOTAL", directional: false, scale: "w", design: ["chi2_df"] },
  { id: "CHI2_GOF", it: "Frequenze contro una distribuzione attesa (chi quadro)", en: "Frequencies against an expected distribution (chi-square)", group: "proportions", layout: "TOTAL", directional: false, scale: "w", design: ["chi2_df"] },
  { id: "POISSON_RATE", it: "Confronto tra tassi di conteggio (Poisson)", en: "Comparison of count rates (Poisson)", group: "proportions", layout: "TWO_GROUP", directional: true, scale: "rr", design: ["base_rate", "exposure"] },
  { id: "CORRELATION", it: "Correlazione", en: "Correlation", group: "association", layout: "TOTAL", directional: true, scale: "r", design: [] },
  { id: "REGRESSION_OMNIBUS", it: "Regressione multipla: modello intero", en: "Multiple regression: whole model", group: "association", layout: "TOTAL", directional: false, scale: "f2", design: ["n_predictors_p"] },
  { id: "REGRESSION_INCREASE", it: "Regressione multipla: contributo di alcuni predittori", en: "Multiple regression: contribution of some predictors", group: "association", layout: "TOTAL", directional: false, scale: "f2", design: ["n_predictors_p", "n_tested_q"] },
  { id: "LOGISTIC_WALD", it: "Regressione logistica (esito sì/no)", en: "Logistic regression (yes/no outcome)", group: "association", layout: "TOTAL", directional: true, scale: "or", design: ["p_baseline"] },
  { id: "LOGRANK", it: "Sopravvivenza (log-rank)", en: "Survival (log-rank)", group: "survival", layout: "TWO_GROUP", directional: true, scale: "hr", design: ["event_probability"] },
];

export const FAMILY_BY_ID = Object.fromEntries(FAMILIES.map((item) => [item.id, item])) as Record<PowerFamily, FamilyInfo>;

export const FAMILY_GROUPS: Array<{ key: FamilyInfo["group"]; it: string; en: string }> = [
  { key: "means", it: "Medie (misure continue)", en: "Means (continuous measures)" },
  { key: "proportions", it: "Percentuali e conteggi", en: "Percentages and counts" },
  { key: "association", it: "Correlazione e regressione", en: "Correlation and regression" },
  { key: "survival", it: "Tempo all'evento", en: "Time to event" },
];

export const SCALE_LABEL: Record<EffectScale, { it: string; en: string }> = {
  d: { it: "d di Cohen (differenza tra medie in deviazioni standard)", en: "Cohen's d (mean difference in standard deviations)" },
  dz: { it: "dz (differenza media appaiata in deviazioni standard)", en: "dz (mean paired difference in standard deviations)" },
  f: { it: "f di Cohen (dispersione delle medie dei gruppi)", en: "Cohen's f (spread of the group means)" },
  f2: { it: "f² di Cohen (varianza spiegata dai predittori)", en: "Cohen's f² (variance explained by the predictors)" },
  w: { it: "w di Cohen (scostamento delle frequenze)", en: "Cohen's w (departure of the frequencies)" },
  p_diff: { it: "differenza tra le due proporzioni (es. 0,2)", en: "difference between the two proportions (e.g. 0.2)" },
  g: { it: "differenza dalla proporzione di riferimento", en: "difference from the reference proportion" },
  or: { it: "odds ratio", en: "odds ratio" },
  rr: { it: "rapporto tra i tassi", en: "rate ratio" },
  r: { it: "correlazione attesa (r)", en: "expected correlation (r)" },
  hr: { it: "hazard ratio", en: "hazard ratio" },
};

/** Valori convenzionali di Cohen (piccolo / medio / grande), solo dove esistono. */
export const COHEN_VALUES: Partial<Record<EffectScale, [number, number, number]>> = {
  d: [0.2, 0.5, 0.8],
  dz: [0.2, 0.5, 0.8],
  f: [0.1, 0.25, 0.4],
  f2: [0.02, 0.15, 0.35],
  w: [0.1, 0.3, 0.5],
  r: [0.1, 0.3, 0.5],
};

export const DESIGN_FIELD_LABEL: Record<DesignField, { it: string; en: string; integer: boolean }> = {
  p_baseline: { it: "Proporzione attesa nel gruppo di controllo (0–1)", en: "Expected proportion in the control group (0–1)", integer: false },
  n_groups_k: { it: "Numero di gruppi", en: "Number of groups", integer: true },
  n_tested_q: { it: "Parametri dell'effetto testato (gradi di libertà)", en: "Parameters of the tested effect (degrees of freedom)", integer: true },
  n_covariates: { it: "Numero di covariate", en: "Number of covariates", integer: true },
  n_measurements_m: { it: "Numero di misurazioni ripetute", en: "Number of repeated measurements", integer: true },
  rm_correlation: { it: "Correlazione tra le misure ripetute (−1…1)", en: "Correlation between repeated measures (−1…1)", integer: false },
  n_predictors_p: { it: "Numero di predittori nel modello", en: "Number of predictors in the model", integer: true },
  chi2_df: { it: "Gradi di libertà del chi quadro", en: "Chi-square degrees of freedom", integer: true },
  p_discordant: { it: "Proporzione di coppie discordanti (0–1)", en: "Proportion of discordant pairs (0–1)", integer: false },
  base_rate: { it: "Tasso di eventi nel gruppo di controllo", en: "Event rate in the control group", integer: false },
  exposure: { it: "Tempo di osservazione per unità", en: "Observation time per unit", integer: false },
  event_probability: { it: "Probabilità di osservare l'evento (0–1)", en: "Probability of observing the event (0–1)", integer: false },
};

export const MODE_LABEL: Record<AnalysisMode, { it: string; en: string }> = {
  A_PRIORI: { it: "Quante unità servono (N)", en: "How many units are needed (N)" },
  SENSITIVITY: { it: "Effetto minimo rilevabile con N dato (sensibilità)", en: "Smallest detectable effect with a given N (sensitivity)" },
  POST_HOC: { it: "Potenza con N dato (post hoc)", en: "Power with a given N (post hoc)" },
  COMPROMISE: { it: "Compromesso tra alfa e beta con N dato", en: "Compromise between alpha and beta with a given N" },
};

export const SOURCE_LABEL: Record<EffectSource, { it: string; en: string }> = {
  DECLARED_SESOI: { it: "Effetto minimo di interesse dichiarato (SESOI)", en: "Declared smallest effect of interest (SESOI)" },
  PILOT: { it: "Studio pilota", en: "Pilot study" },
  LITERATURE: { it: "Letteratura", en: "Literature" },
  COHEN_CONVENTION: { it: "Convenzione di Cohen (piccolo/medio/grande)", en: "Cohen convention (small/medium/large)" },
};

/** Convertitori offerti dal pannello "Aiutami a stimare l'effetto", per scala. */
export const HELPER_KINDS: Array<{ kind: EffectSizeKind; scales: EffectScale[]; it: string; en: string }> = [
  { kind: "d_from_means", scales: ["d"], it: "Da medie, SD e n di due gruppi", en: "From means, SD and n of two groups" },
  { kind: "d_from_t", scales: ["d"], it: "Da un t pubblicato e le n dei gruppi", en: "From a published t and the group n" },
  { kind: "dz_from_paired_t", scales: ["dz"], it: "Da un t appaiato pubblicato e n", en: "From a published paired t and n" },
  { kind: "pilot_conservative_d", scales: ["d", "dz"], it: "Da un pilota, con SD prudente", en: "From a pilot, with a conservative SD" },
  { kind: "f_from_means", scales: ["f"], it: "f dalle medie dei gruppi", en: "f from the group means" },
  { kind: "w_from_proportions", scales: ["w"], it: "w dalle proporzioni attese", en: "w from the expected proportions" },
  { kind: "f2_from_r2", scales: ["f2"], it: "f² da R²", en: "f² from R²" },
];

/** Famiglie per cui il piano in vivo può ricevere il calcolo come PowerPlanInput. */
export const LINKABLE_SCALES: EffectScale[] = ["d", "dz", "f", "f2", "w"];

export const REPEATED_FAMILIES: PowerFamily[] = [
  "T_PAIRED",
  "MCNEMAR",
  "WILCOXON_SIGNED_RANK",
  "RM_ANOVA_WITHIN",
  "RM_ANOVA_BETWEEN",
  "RM_ANOVA_INTERACTION",
];
