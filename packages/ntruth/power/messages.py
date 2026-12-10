"""Testi per l'utente in italiano e inglese: blocchi dei gate, convenzioni, avvisi.

Ogni messaggio mostrato a chi usa l'interfaccia semplice, la CLI o l'API esiste
in entrambe le lingue. I codici di blocco coincidono con quelli di
``PowerBlockedError``: un codice sconosciuto ricade su un messaggio generico che
non espone dettagli interni.
"""

from __future__ import annotations

from pydantic import Field

from ntruth.schemas.core import FrozenModel


class BilingualText(FrozenModel):
    """Testo per l'utente in italiano (``it``) e inglese (``en``)."""

    it: str = Field(min_length=1, max_length=4000)
    en: str = Field(min_length=1, max_length=4000)

    def get(self, language: str) -> str:
        """Testo nella lingua richiesta ("it" o "en"; default italiano)."""

        return self.en if language == "en" else self.it


def _t(it: str, en: str) -> BilingualText:
    return BilingualText(it=it, en=en)


#: Messaggi in linguaggio semplice per ogni codice di blocco.
BLOCKED_MESSAGES: dict[str, BilingualText] = {
    "eu_gate_denied": _t(
        "Il calcolo non viene emesso: il trattamento non risulta assegnato in modo "
        "indipendente a ciascuna unità indicata, quindi queste unità non sono unità "
        "sperimentali indipendenti. Conta le unità a cui il trattamento viene davvero "
        "assegnato (per esempio gabbie, nidiate, colture) oppure chiedi a un biostatistico "
        "un piano con simulazione gerarchica.",
        "No result: the treatment is not assigned independently to each of the units you "
        "named, so they are not independent experimental units. Count the units the "
        "treatment is actually assigned to (for example cages, litters, cultures) or ask a "
        "biostatistician for a plan based on hierarchical simulation.",
    ),
    "endpoint_mismatch": _t(
        "Il tipo di misura (continua, binaria, conteggio, tempo all'evento) non è compatibile "
        "con la famiglia di calcolo scelta. Scegli la famiglia adatta al tuo esito.",
        "The outcome type (continuous, binary, count, time to event) does not fit the chosen "
        "calculation family. Choose the family that matches your outcome.",
    ),
    "sesoi_mismatch": _t(
        "L'effetto dichiarato non è sulla scala richiesta da questa famiglia (per esempio d "
        "per i t test, f per le ANOVA). Esprimi l'effetto sulla scala corretta, anche con "
        "gli strumenti di conversione degli effect size.",
        "The declared effect is not on the scale this family needs (for example d for t "
        "tests, f for ANOVAs). Express the effect on the right scale, if needed with the "
        "effect-size conversion tools.",
    ),
    "applicability_blocked": _t(
        "La struttura del disegno (livelli annidati senza correlazione intra-cluster "
        "dichiarata) non permette una formula chiusa. Dichiara l'ICC o chiedi un piano con "
        "simulazione.",
        "The design structure (nested levels without a declared intra-cluster correlation) "
        "does not allow a closed formula. Declare the ICC or ask for a simulation-based plan.",
    ),
    "simulation_required": _t(
        "Con misure ripetute questa famiglia non ha una formula chiusa valida: serve un "
        "piano con simulazione gerarchica, oppure una famiglia per misure ripetute.",
        "With repeated measures this family has no valid closed formula: a hierarchical "
        "simulation plan is needed, or a repeated-measures family.",
    ),
    "missing_effect": _t(
        "Manca l'effetto da pianificare o un parametro che lo definisce (per esempio la "
        "proporzione di riferimento). Indicalo e riprova.",
        "The effect to plan for, or a parameter that defines it (for example the baseline "
        "proportion), is missing. Provide it and try again.",
    ),
    "missing_design": _t(
        "Manca un dato del disegno richiesto da questa famiglia (per esempio il numero di "
        "gruppi, di misure o di covariate).",
        "A design input required by this family is missing (for example the number of "
        "groups, measurements or covariates).",
    ),
    "missing_sample_size": _t(
        "Per questa modalità serve il numero di unità disponibili (per gruppo o totale).",
        "This mode needs the number of available units (per group or in total).",
    ),
    "missing_target_power": _t(
        "Per questa modalità serve la potenza desiderata (per esempio 0.8).",
        "This mode needs the desired power (for example 0.8).",
    ),
    "missing_q_ratio": _t(
        "La modalità di compromesso richiede il rapporto q = beta/alpha (per esempio 1 o 4).",
        "Compromise mode needs the ratio q = beta/alpha (for example 1 or 4).",
    ),
    "computation_failed": _t(
        "Il calcolo non è riuscito con questi valori (fuori dal dominio numerico "
        "supportato). Controlla che effetto, alpha e numerosità siano plausibili.",
        "The calculation failed for these values (outside the supported numerical range). "
        "Check that effect, alpha and sample size are plausible.",
    ),
    "unknown_family": _t(
        "Famiglia di calcolo non riconosciuta.",
        "Calculation family not recognised.",
    ),
    "null_effect": _t(
        "L'effetto indicato è nullo (le due condizioni coincidono): non c'è nulla da pianificare.",
        "The effect is null (both conditions are identical): there is nothing to plan for.",
    ),
    "sensitivity_out_of_range": _t(
        "Una riga della tabella di sensibilità esce dal dominio valido ed è stata omessa.",
        "A sensitivity row falls outside the valid range and was left out.",
    ),
    "family_not_simulated_v1": _t(
        "La simulazione gerarchica non copre ancora questa famiglia.",
        "Hierarchical simulation does not cover this family yet.",
    ),
    "tail_not_supported": _t(
        "Questa famiglia ammette solo il test bilaterale o non direzionale (per esempio F, "
        "chi quadrato, McNemar): togli l'opzione unilaterale.",
        "This family only supports a two-sided or non-directional test (for example F, "
        "chi-square, McNemar): remove the one-sided option.",
    ),
    "compromise_not_supported": _t(
        "La modalità di compromesso non è significativa per i test esatti a regione critica "
        "discreta (binomiale esatto).",
        "Compromise mode is not meaningful for exact tests with a discrete critical region "
        "(exact binomial).",
    ),
    "not_attainable": _t(
        "Con questi dati la potenza richiesta non è raggiungibile nel dominio supportato.",
        "With these inputs the requested power cannot be reached within the supported range.",
    ),
    "invalid_input": _t(
        "Alcuni valori non sono validi. Controlla gli intervalli ammessi e riprova.",
        "Some values are not valid. Check the allowed ranges and try again.",
    ),
    "missing_rationale": _t(
        "Manca la motivazione dell'effetto: con fonte SESOI dichiarata, pilota o letteratura "
        "va indicato da dove viene il valore (per esempio lo studio, la soglia biologica o il "
        "pilota usato). Senza motivazione il calcolo non viene emesso.",
        "The rationale for the effect is missing: with a declared SESOI, pilot or literature "
        "source you must state where the value comes from (for example the study, the "
        "biological threshold or the pilot used). Without a rationale no result is produced.",
    ),
}

_GENERIC_BLOCK = _t(
    "Il calcolo non è stato emesso. Controlla gli input o chiedi supporto a un biostatistico.",
    "No result was produced. Check the inputs or ask a biostatistician for support.",
)


def blocked_message(code: str) -> BilingualText:
    """Messaggio semplice per un codice di blocco; generico se il codice e ignoto."""

    return BLOCKED_MESSAGES.get(code, _GENERIC_BLOCK)


# ---------------- Avvisi ricorrenti ----------------

COHEN_WEAK = _t(
    "Effetto da convenzione di Cohen (piccolo/medio/grande): è un'assunzione debole, non "
    "un'informazione sul tuo sistema. Sostituiscila con l'effetto minimo di interesse "
    "biologico appena possibile.",
    "Effect from Cohen's conventions (small/medium/large): a weak assumption, not "
    "information about your system. Replace it with the smallest effect of biological "
    "interest as soon as possible.",
)
INFLATED_SOURCE = _t(
    "Gli effetti di studi pilota e della letteratura pubblicata sono in media sovrastimati "
    "(bias di pubblicazione, campioni piccoli): pianificare su di essi tende a sottostimare "
    "N. Considera l'opzione conservativa (limite superiore della SD o limite inferiore "
    "dell'intervallo di d).",
    "Effects from pilot studies and the published literature are inflated on average "
    "(publication bias, small samples): planning on them tends to underestimate N. Consider "
    "the conservative option (upper limit of the SD or lower limit of the d interval).",
)
MISSING_RATIONALE = _t(
    "Non è stata indicata la motivazione dell'effetto: va documentata prima di presentare "
    "il calcolo a un comitato.",
    "No rationale for the effect was given: document it before submitting the calculation "
    "to a committee.",
)
POST_HOC_OBSERVED = _t(
    "La potenza post hoc calcolata con l'effetto osservato negli stessi dati è una funzione "
    "del p-value e non aggiunge informazione: usala solo con un effetto dichiarato a priori.",
    "Post hoc power computed from the effect observed in the same data is a function of the "
    "p-value and adds no information: use it only with an effect declared in advance.",
)
N_IS_ANALYSABLE = _t(
    "Il numero di unità indicato è trattato come numero di unità analizzabili; il numero da "
    "arruolare tiene conto del dropout dichiarato.",
    "The number of units given is treated as the number of analysable units; the number to "
    "enrol accounts for the declared dropout.",
)
COMPROMISE_IGNORES_MULTIPLICITY = _t(
    "Nella modalità di compromesso alpha è calcolato, non fissato: la correzione per "
    "molteplicità non viene applicata.",
    "In compromise mode alpha is computed, not fixed: no multiplicity correction is applied.",
)
HANDOFF_ONLY = _t(
    "Risultato da confermare con un biostatistico: N-Truth non raccomanda test statistici "
    "e la validità scientifica non è stata verificata.",
    "Candidate result (HANDOFF_ONLY): no statistical test is recommended and scientific "
    "validity is not verified; to be confirmed with a biostatistician.",
)


# ---------------- Convenzioni per famiglia ----------------

CONVENTIONS: dict[str, BilingualText] = {
    "CORRELATION_EXACT": _t(
        "Correlazione nel modello normale bivariato, distribuzione esatta di r; con rho0 "
        "diverso da 0 valori critici a code uguali (alpha/2 per coda nel bilaterale).",
        "Correlation in the bivariate normal model, exact distribution of r; with rho0 "
        "different from 0, equal-tailed critical values (alpha/2 per tail when two-sided).",
    ),
    "CORRELATION_FISHER_Z": _t(
        "Correlazione con l'approssimazione z di Fisher (senza correzione di bias), "
        "deviazione standard 1/sqrt(N-3).",
        "Correlation with Fisher's z approximation (no bias correction), standard deviation "
        "1/sqrt(N-3).",
    ),
    "ANCOVA": _t(
        "ANCOVA a effetti fissi: lambda = f^2 N, df1 = k - 1 (o df del contrasto), "
        "df2 = N - k - covariate; f sulla SD residua dopo l'aggiustamento per le covariate; "
        "gruppi bilanciati. Potenza condizionata alle covariate: con covariate casuali, pochi "
        "animali e più covariate la potenza reale del test F è un po' più bassa.",
        "Fixed-effects ANCOVA: lambda = f^2 N, df1 = k - 1 (or contrast df), "
        "df2 = N - k - covariates; f on the residual SD after covariate adjustment; balanced "
        "groups. Power is conditional on the covariates: with random covariates, few animals "
        "and several covariates the real power of the F test is somewhat lower.",
    ),
    "RM_ANOVA": _t(
        "ANOVA a misure ripetute nella convenzione di default di G*Power 3.1 ('as in GPower "
        "3.0'): f sulla SD delle singole misure, simmetria composta con correlazione rho, "
        "correzione epsilon su lambda e df di within e interazione; between: "
        "lambda = f^2 N m / (1 + (m-1) rho); within e interazione: "
        "lambda = f^2 N m eps / (1 - rho). Con le opzioni 'as in SPSS' o 'as in Cohen 1988' "
        "lo stesso f porta a N diversi: dichiara la convenzione usata. Con epsilon < 1 la "
        "formula può essere ottimistica rispetto al test con correzione di Greenhouse-Geisser "
        "stimata dai dati.",
        "Repeated-measures ANOVA in the G*Power 3.1 default convention ('as in GPower 3.0'): "
        "f on the SD of single measurements, compound symmetry with correlation rho, epsilon "
        "correction on lambda and df of within and interaction effects; between: "
        "lambda = f^2 N m / (1 + (m-1) rho); within and interaction: "
        "lambda = f^2 N m eps / (1 - rho). With the 'as in SPSS' or 'as in Cohen 1988' "
        "options the same f gives a different N: state the convention used. With epsilon < 1 "
        "the formula can be optimistic compared with the test using the Greenhouse-Geisser "
        "correction estimated from the data.",
    ),
    "RANK_ARE": _t(
        "Test di rango con il metodo A.R.E.: con N unità ha la potenza del t test con "
        "ARE x N unità (normale 3/pi, logistica pi^2/9, Laplace 3/2, minimo 0.864). "
        "Approssimazione asintotica: con distribuzioni a code pesanti (es. Laplace) e pochi "
        "animali può essere ottimistica; il minimo 0.864 è la scelta prudente.",
        "Rank test with the A.R.E. method: with N units it has the power of the t test with "
        "ARE x N units (normal 3/pi, logistic pi^2/9, Laplace 3/2, minimum 0.864). "
        "Asymptotic approximation: with heavy-tailed distributions (e.g. Laplace) and few "
        "animals it can be optimistic; the minimum 0.864 is the cautious choice.",
    ),
    "LOGRANK": _t(
        "Log-rank con la formula di Schoenfeld: conta gli eventi; N = eventi / probabilità "
        "di evento dichiarata; rischi proporzionali, approssimazione per grandi campioni.",
        "Log-rank with Schoenfeld's formula: it counts events; N = events / declared event "
        "probability; proportional hazards, large-sample approximation.",
    ),
    "NORMAL_APPROXIMATION": _t(
        "Approssimazione normale per grandi campioni: con N piccoli verificare con un "
        "metodo esatto.",
        "Large-sample normal approximation: with small N check with an exact method.",
    ),
    "EXACT_BINOMIAL": _t(
        "Test binomiale esatto: la potenza non è monotona in N (andamento a dente di sega); "
        "alpha effettiva riportata.",
        "Exact binomial test: power is not monotone in N (sawtooth pattern); actual alpha "
        "reported.",
    ),
}


__all__ = [
    "BLOCKED_MESSAGES",
    "COHEN_WEAK",
    "COMPROMISE_IGNORES_MULTIPLICITY",
    "CONVENTIONS",
    "HANDOFF_ONLY",
    "INFLATED_SOURCE",
    "MISSING_RATIONALE",
    "N_IS_ANALYSABLE",
    "POST_HOC_OBSERVED",
    "BilingualText",
    "blocked_message",
]
