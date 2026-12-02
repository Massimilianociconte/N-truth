"""Unita sperimentali o osservazioni per unita? Piano di sottocampionamento.

Consiglio classico per i disegni gerarchici (Lazic 2016, cap. sottocampionamento;
Lazic et al. 2018): le osservazioni aggiuntive sulla stessa unita riducono solo
la parte di varianza entro unita. Con intercetto casuale per unita, ICC ``rho`` e
effetto standardizzato ``d`` sulla scala delle singole osservazioni (deviazione
standard totale), la media delle ``m`` osservazioni di un'unita ha varianza
``sigma^2 (rho + (1 - rho) / m)``; l'effetto sulla scala delle medie per unita e

    d_unita(m) = d / sqrt(rho + (1 - rho) / m)

e il numero di unita per gruppo si ottiene dal t a due campioni sulle medie per
unita (esatto per disegno bilanciato; equivalente al test del fattore tra unita
nel modello misto bilanciato). Per ``m -> inf`` l'effetto tende a ``d/sqrt(rho)``:
esiste un numero minimo di unita che nessuna quantita di osservazioni puo
sostituire. Con costi per unita ``c_u`` e per osservazione ``c_o`` il costo
totale per potenza fissata e minimo vicino a ``m* = sqrt((c_u/c_o)(1-rho)/rho)``.

Diagnostica di pianificazione: non conta EU, non sceglie il test (HANDOFF_ONLY).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ntruth.power import calculator as calc
from ntruth.power.calculator import PowerComputationError
from ntruth.power.schema import SubsamplingInput, SubsamplingResult, SubsamplingRow, Tail

#: Osservazioni per unita valutate quando l'utente non ne dichiara.
DEFAULT_OBS_PER_UNIT: tuple[int, ...] = (1, 2, 3, 5, 10, 20, 50, 100)


@dataclass(frozen=True, slots=True)
class SubsamplingOption:
    """Una scelta di osservazioni per unita e le unita che richiede."""

    obs_per_unit: int
    units_per_group: int
    total_units: int
    total_observations: int
    unit_level_effect: float
    achieved_power: float
    total_cost: float | None


@dataclass(frozen=True, slots=True)
class SubsamplingPlan:
    """Tabella delle opzioni, minimo analitico di costo e pavimento di unita."""

    effect_size_d: float
    icc: float
    alpha: float
    target_power: float
    two_sided: bool
    options: tuple[SubsamplingOption, ...]
    units_floor_per_group: int | None
    cost_optimal_obs_per_unit: float | None
    cheapest: SubsamplingOption | None


def unit_level_effect(effect_size_d: float, icc: float, obs_per_unit: int) -> float:
    """Effetto standardizzato sulla scala delle medie per unita."""

    if obs_per_unit < 1:
        raise PowerComputationError("obs_per_unit deve essere >= 1")
    return effect_size_d / math.sqrt(icc + (1.0 - icc) / obs_per_unit)


def plan_subsampling(
    *,
    effect_size_d: float,
    icc: float,
    alpha: float,
    target_power: float,
    two_sided: bool = True,
    obs_per_unit_options: tuple[int, ...] = DEFAULT_OBS_PER_UNIT,
    cost_per_unit: float | None = None,
    cost_per_observation: float | None = None,
) -> SubsamplingPlan:
    """Unita per gruppo richieste per ciascun numero di osservazioni per unita."""

    if effect_size_d <= 0:
        raise PowerComputationError("effect_size_d deve essere > 0")
    if not 0.0 <= icc <= 1.0:
        raise PowerComputationError("icc deve stare in [0, 1]")
    if not obs_per_unit_options or any(m < 1 for m in obs_per_unit_options):
        raise PowerComputationError("obs_per_unit_options deve contenere interi >= 1")
    costs_given = cost_per_unit is not None or cost_per_observation is not None
    if costs_given and (
        cost_per_unit is None
        or cost_per_observation is None
        or cost_per_unit < 0
        or cost_per_observation <= 0
    ):
        raise PowerComputationError(
            "cost_per_unit (>= 0) e cost_per_observation (> 0) vanno dichiarati insieme"
        )

    options: list[SubsamplingOption] = []
    for m in sorted(set(obs_per_unit_options)):
        d_unit = unit_level_effect(effect_size_d, icc, m)
        solved = calc.solve_n_t_two_sample(d_unit, alpha, target_power, two_sided)
        k = solved.n_per_group[0]
        cost = (
            2 * k * (cost_per_unit + m * cost_per_observation)  # type: ignore[operator]
            if costs_given
            else None
        )
        options.append(
            SubsamplingOption(
                obs_per_unit=m,
                units_per_group=k,
                total_units=2 * k,
                total_observations=2 * k * m,
                unit_level_effect=d_unit,
                achieved_power=solved.achieved_power,
                total_cost=cost,
            )
        )

    floor: int | None = None
    if icc > 0.0:
        floor = calc.solve_n_t_two_sample(
            effect_size_d / math.sqrt(icc), alpha, target_power, two_sided
        ).n_per_group[0]
    optimum: float | None = None
    if costs_given and 0.0 < icc < 1.0:
        optimum = math.sqrt(
            (cost_per_unit / cost_per_observation) * (1.0 - icc) / icc  # type: ignore[operator]
        )
    cheapest = (
        min(options, key=lambda option: (option.total_cost, option.total_observations))
        if costs_given
        else None
    )
    return SubsamplingPlan(
        effect_size_d=effect_size_d,
        icc=icc,
        alpha=alpha,
        target_power=target_power,
        two_sided=two_sided,
        options=tuple(options),
        units_floor_per_group=floor,
        cost_optimal_obs_per_unit=optimum,
        cheapest=cheapest,
    )


def subsampling_plan(request: SubsamplingInput) -> SubsamplingResult:
    """Versione tipizzata per API e CLI, con i caveat del modello."""

    plan = plan_subsampling(
        effect_size_d=request.effect_size_d,
        icc=request.icc,
        alpha=request.alpha,
        target_power=request.target_power,
        two_sided=request.tail is Tail.TWO_SIDED,
        obs_per_unit_options=request.obs_per_unit_options,
        cost_per_unit=request.cost_per_unit,
        cost_per_observation=request.cost_per_observation,
    )
    caveats = [
        "Modello: intercetto casuale per unita, disegno bilanciato, analisi sulle medie per "
        "unita (equivalente al test tra unita del modello misto bilanciato).",
        "L'effetto e sulla scala delle singole osservazioni (deviazione standard totale). "
        "Se e gia espresso sulle medie per unita, usare icc = 1: le unita richieste non "
        "dipendono allora dalle osservazioni per unita.",
        "Le osservazioni aggiuntive riducono solo la varianza entro unita: le unita per "
        "gruppo non possono scendere sotto il pavimento indicato.",
    ]
    if request.icc == 0.0:
        caveats.append(
            "ICC = 0 dichiarata: nessun pavimento di unita; va giustificata, non assunta."
        )
    return SubsamplingResult(
        rows=tuple(
            SubsamplingRow(
                obs_per_unit=option.obs_per_unit,
                units_per_group=option.units_per_group,
                total_units=option.total_units,
                total_observations=option.total_observations,
                unit_level_effect=option.unit_level_effect,
                achieved_power=option.achieved_power,
                total_cost=option.total_cost,
            )
            for option in plan.options
        ),
        units_floor_per_group=plan.units_floor_per_group,
        cost_optimal_obs_per_unit=plan.cost_optimal_obs_per_unit,
        cheapest_obs_per_unit=plan.cheapest.obs_per_unit if plan.cheapest else None,
        method="UNIT_MEAN_T_TWO_SAMPLE_RANDOM_INTERCEPT",
        caveats=tuple(caveats),
    )


__all__ = [
    "DEFAULT_OBS_PER_UNIT",
    "SubsamplingOption",
    "SubsamplingPlan",
    "plan_subsampling",
    "subsampling_plan",
    "unit_level_effect",
]
