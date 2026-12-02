"""Curve di potenza per i grafici: (N, potenza) ed (effetto, potenza).

Griglie deterministiche e limitate (al massimo ``MAX_CURVE_POINTS`` punti),
calcolate con le stesse funzioni della modalita post hoc. Per l'asse N il
valore e per gruppo nelle famiglie con gruppi (due gruppi: n1, con
n2 = ceil(ratio * n1); k gruppi: n per gruppo) e totale nelle altre.
"""

from __future__ import annotations

import math
from enum import StrEnum

from pydantic import Field

from ntruth.power.errors import PowerBlockedError, PowerComputationError
from ntruth.power.modes import PowerDesign, power_at, resolve_sizes, uses_groups
from ntruth.power.schema import PowerFamily, Tail
from ntruth.schemas.core import FrozenModel

#: Punti massimi per curva: limita tempo di calcolo e dimensione della risposta.
MAX_CURVE_POINTS = 200


class CurveAxis(StrEnum):
    """Variabile sull'asse x."""

    SAMPLE_SIZE = "SAMPLE_SIZE"
    EFFECT = "EFFECT"


class CurvePoint(FrozenModel):
    """Un punto della curva; ``power`` None se il punto e fuori dominio."""

    x: float
    n_total: int = Field(gt=0)
    n_per_group: tuple[int, ...] = ()
    effect: float
    power: float | None = Field(default=None, ge=0, le=1)


class PowerCurve(FrozenModel):
    """Serie di punti per un grafico; candidato HANDOFF_ONLY."""

    family: PowerFamily
    axis: CurveAxis
    x_label: str
    tail: Tail
    alpha: float = Field(gt=0, lt=1)
    points: tuple[CurvePoint, ...]
    target_power: float | None = Field(default=None, gt=0, lt=1)
    strategy: str = Field(default="HANDOFF_ONLY")
    scientific_validation_status: str = Field(default="not_performed")


def integer_grid(start: int, stop: int, points: int) -> tuple[int, ...]:
    """Interi equispaziati in [start, stop], senza duplicati, al piu ``points``."""

    if start < 1 or stop < start:
        raise PowerComputationError("griglia N: serve 1 <= start <= stop")
    if not 2 <= points <= MAX_CURVE_POINTS:
        raise PowerComputationError(f"points deve stare in [2, {MAX_CURVE_POINTS}]")
    if stop - start + 1 <= points:
        return tuple(range(start, stop + 1))
    step = (stop - start) / (points - 1)
    values = sorted({start + round(i * step) for i in range(points)})
    return tuple(values)


def float_grid(start: float, stop: float, points: int) -> tuple[float, ...]:
    """Valori equispaziati in [start, stop] (estremi inclusi)."""

    if not (math.isfinite(start) and math.isfinite(stop)) or not 0 < start < stop:
        raise PowerComputationError("griglia effetto: serve 0 < start < stop")
    if not 2 <= points <= MAX_CURVE_POINTS:
        raise PowerComputationError(f"points deve stare in [2, {MAX_CURVE_POINTS}]")
    step = (stop - start) / (points - 1)
    return tuple(start + i * step for i in range(points))


def _sizes_for(family: PowerFamily, n: int) -> tuple[int | None, tuple[int, ...] | None]:
    if uses_groups(family):
        return None, (n,)
    return n, None


def _power_or_none(
    family: PowerFamily,
    design: PowerDesign,
    effect: float,
    alpha: float,
    tail: Tail,
    n_total: int | None,
    n_per_group: tuple[int, ...] | None,
) -> tuple[float | None, tuple[int, ...], int]:
    """Potenza del punto; None se il punto e fuori dal dominio della famiglia."""

    per_group, total = resolve_sizes(family, design, n_total=n_total, n_per_group=n_per_group)
    try:
        result = power_at(
            family,
            design,
            effect=effect,
            alpha=alpha,
            tail=tail,
            n_total=n_total,
            n_per_group=n_per_group,
        )
    except PowerComputationError:
        return None, per_group, total
    except PowerBlockedError as exc:
        if exc.code != "null_effect":
            raise
        return None, per_group, total
    return result.power, per_group, total


def power_curve_by_n(
    family: PowerFamily,
    design: PowerDesign,
    *,
    effect: float,
    alpha: float,
    tail: Tail = Tail.TWO_SIDED,
    n_start: int,
    n_stop: int,
    points: int = 25,
    target_power: float | None = None,
) -> PowerCurve:
    """Potenza al variare di N (per gruppo nelle famiglie con gruppi)."""

    grid = integer_grid(n_start, n_stop, points)
    out: list[CurvePoint] = []
    for n in grid:
        total_n, per_group_n = _sizes_for(family, n)
        power, per_group, total = _power_or_none(
            family, design, effect, alpha, tail, total_n, per_group_n
        )
        out.append(
            CurvePoint(x=float(n), n_total=total, n_per_group=per_group, effect=effect, power=power)
        )
    return PowerCurve(
        family=family,
        axis=CurveAxis.SAMPLE_SIZE,
        x_label="n_per_group" if uses_groups(family) else "n_total",
        tail=tail,
        alpha=alpha,
        points=tuple(out),
        target_power=target_power,
    )


def power_curve_by_effect(
    family: PowerFamily,
    design: PowerDesign,
    *,
    alpha: float,
    tail: Tail = Tail.TWO_SIDED,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
    effect_start: float,
    effect_stop: float,
    points: int = 25,
    target_power: float | None = None,
) -> PowerCurve:
    """Potenza al variare dell'effetto (sulla scala della famiglia) a N fissato."""

    grid = float_grid(effect_start, effect_stop, points)
    out: list[CurvePoint] = []
    for effect in grid:
        power, per_group, total = _power_or_none(
            family, design, effect, alpha, tail, n_total, n_per_group
        )
        out.append(
            CurvePoint(x=effect, n_total=total, n_per_group=per_group, effect=effect, power=power)
        )
    return PowerCurve(
        family=family,
        axis=CurveAxis.EFFECT,
        x_label="effect",
        tail=tail,
        alpha=alpha,
        points=tuple(out),
        target_power=target_power,
    )


__all__ = [
    "MAX_CURVE_POINTS",
    "CurveAxis",
    "CurvePoint",
    "PowerCurve",
    "float_grid",
    "integer_grid",
    "power_curve_by_effect",
    "power_curve_by_n",
]
