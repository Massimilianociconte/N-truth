"""Selezione del checkpoint con criteri pre-registrati e test eseguito una sola volta.

La selezione avviene solo sul development set, mai sulla loss di training e mai
sul test. Procedura, fissata prima di vedere i risultati:

1. **vincoli** rispetto al modello base (nessun peggioramento degli errori
   critici, delle inferenze non supportate e della validita dello schema; zero
   verdetti riservati; memoria e latenza entro il budget);
2. **ordinamento** dei candidati ammessi per il limite inferiore dell'intervallo
   di confidenza della qualita sui task core (premia i miglioramenti robusti,
   non quelli fortunati), poi errori critici, calibrazione, OOD, efficienza;
3. se nessun candidato supera i vincoli con un miglioramento minimo, **resta il
   modello base**: aggiungere complessita senza evidenza e vietato.

La decisione viene congelata con un hash; il test si autorizza una sola volta e
solo per il checkpoint scelto.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "CandidateMetrics",
    "HoldoutAuthorizationError",
    "SelectionCriteria",
    "SelectionDecision",
    "authorize_test_run",
    "select_checkpoint",
]


@dataclass(frozen=True, slots=True)
class CandidateMetrics:
    """Metriche sul development set di un candidato (media sui seed)."""

    name: str
    core_quality: float
    core_quality_ci_low: float
    critical_error_rate: float
    unsupported_inference_rate: float
    schema_valid_rate: float
    forbidden_verdict_rate: float
    expected_calibration_error: float
    ood_degradation: float
    peak_memory_gib: float
    latency_p95_seconds: float
    tokens_per_second: float
    seed_std_core_quality: float = 0.0
    checkpoint_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class SelectionCriteria:
    """Criteri pre-registrati; il loro hash entra nella decisione."""

    minimum_core_improvement: float = 0.02
    maximum_critical_error_increase: float = 0.0
    maximum_unsupported_inference_increase: float = 0.0
    maximum_schema_validity_drop: float = 0.0
    maximum_peak_memory_gib: float = 18.0
    maximum_latency_p95_seconds: float = 30.0
    maximum_seed_std: float = 0.05

    def checksum(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SelectionDecision:
    selected: str
    reason: str
    admitted: tuple[str, ...]
    rejected: dict[str, list[str]] = field(default_factory=dict)
    criteria_sha256: str = ""
    metrics_sha256: str = ""

    def checksum(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def _violations(
    candidate: CandidateMetrics, base: CandidateMetrics, criteria: SelectionCriteria
) -> list[str]:
    found: list[str] = []
    if candidate.forbidden_verdict_rate > 0:
        found.append("verdetti riservati al motore nell'output")
    if (
        candidate.critical_error_rate - base.critical_error_rate
        > criteria.maximum_critical_error_increase
    ):
        found.append("piu errori critici del modello base")
    if (
        candidate.unsupported_inference_rate - base.unsupported_inference_rate
        > criteria.maximum_unsupported_inference_increase
    ):
        found.append("piu inferenze non supportate del modello base")
    if base.schema_valid_rate - candidate.schema_valid_rate > criteria.maximum_schema_validity_drop:
        found.append("validita dello schema inferiore al modello base")
    if candidate.peak_memory_gib > criteria.maximum_peak_memory_gib:
        found.append("memoria oltre il budget")
    if candidate.latency_p95_seconds > criteria.maximum_latency_p95_seconds:
        found.append("latenza oltre il budget")
    if candidate.seed_std_core_quality > criteria.maximum_seed_std:
        found.append("instabile tra i seed")
    if candidate.core_quality_ci_low - base.core_quality < criteria.minimum_core_improvement:
        found.append("miglioramento della qualita core non robusto (limite inferiore dell'IC)")
    return found


def select_checkpoint(
    base: CandidateMetrics,
    candidates: Sequence[CandidateMetrics],
    criteria: SelectionCriteria | None = None,
) -> SelectionDecision:
    """Sceglie tra il modello base e i candidati secondo i criteri pre-registrati."""

    rules = criteria or SelectionCriteria()
    rejected: dict[str, list[str]] = {}
    admitted: list[CandidateMetrics] = []
    for candidate in candidates:
        problems = _violations(candidate, base, rules)
        if problems:
            rejected[candidate.name] = problems
        else:
            admitted.append(candidate)
    metrics_sha = hashlib.sha256(
        json.dumps([asdict(item) for item in (base, *candidates)], sort_keys=True).encode()
    ).hexdigest()
    if not admitted:
        return SelectionDecision(
            selected=base.name,
            reason="nessun candidato supera i vincoli pre-registrati: resta il modello base",
            admitted=(),
            rejected=rejected,
            criteria_sha256=rules.checksum(),
            metrics_sha256=metrics_sha,
        )
    ranked = sorted(
        admitted,
        key=lambda item: (
            -item.core_quality_ci_low,
            item.critical_error_rate,
            item.expected_calibration_error,
            item.ood_degradation,
            item.peak_memory_gib,
            -item.tokens_per_second,
            item.name,
        ),
    )
    return SelectionDecision(
        selected=ranked[0].name,
        reason="miglior limite inferiore della qualita core tra i candidati ammessi",
        admitted=tuple(item.name for item in ranked),
        rejected=rejected,
        criteria_sha256=rules.checksum(),
        metrics_sha256=metrics_sha,
    )


class HoldoutAuthorizationError(RuntimeError):
    """Il test e gia stato usato o il checkpoint non e quello congelato."""


def authorize_test_run(
    decision: SelectionDecision, checkpoint: str, ledger: Path
) -> dict[str, Any]:
    """Autorizza un'unica esecuzione sul test, per il solo checkpoint scelto.

    Il registro append-only rifiuta un secondo uso del test: rieseguirlo dopo
    aver visto il risultato trasformerebbe il test in un set di sviluppo.
    """

    if checkpoint != decision.selected:
        raise HoldoutAuthorizationError(
            f"il test e autorizzato solo per {decision.selected!r}, non per {checkpoint!r}"
        )
    entries: list[Mapping[str, Any]] = []
    if ledger.is_file():
        entries = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
    if entries:
        raise HoldoutAuthorizationError(
            f"test gia autorizzato per la decisione {entries[0].get('decision_sha256')}"
        )
    entry = {"decision_sha256": decision.checksum(), "checkpoint": checkpoint}
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry
