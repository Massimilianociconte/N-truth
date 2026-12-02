"""Sonde a coppie minime per i confini decisionali del parser (Stadio B).

Ogni famiglia e una coppia di formulazioni quasi identiche con un'etichetta
decisiva diversa: il modello deve distinguere la differenza, non riconoscere lo
stile. Le sonde nascono come set diagnostico (hard negative, regressione); dopo
la calibrazione della factory su testo reale possono diventare dati di SFT.

Le etichette sono **proposte candidate** del parser (ruolo del fattore, unita di
applicazione, stato di un campo), mai verdetti del motore: nessuna sonda chiede
un'unita sperimentale finale o un giudizio di pseudoreplicazione.
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Iterator
from dataclasses import dataclass

__all__ = ["CONTRAST_FAMILIES", "ContrastProbe", "generate_probes"]


@dataclass(frozen=True, slots=True)
class _Family:
    name: str
    decisive_field: str
    side_a: str
    expected_a: str
    side_b: str
    expected_b: str


#: Formulazioni con slot {n}, {k}, {drug}, {unit}, {units}; lato A e lato B.
CONTRAST_FAMILIES: tuple[_Family, ...] = (
    _Family(
        "assigned_vs_intrinsic",
        "factor_role",
        "{n} mice were randomly assigned to receive {drug} or vehicle.",
        "ASSIGNED_INTERVENTION",
        "{n} wild-type and {n} knockout mice were compared.",
        "INTRINSIC_ATTRIBUTE",
    ),
    _Family(
        "assignment_before_vs_after_split",
        "application_unit_candidate",
        "Each culture was treated with {drug} or vehicle and then split into {k} wells.",
        "CellCulture",
        "Each culture was split into {k} wells, and the wells were treated with {drug} or vehicle.",
        "Well",
    ),
    _Family(
        "not_reported_vs_absent_explicit",
        "blinding_status",
        "Outcomes were scored by two investigators in {n} {units}.",
        "NOT_REPORTED",
        "Outcomes were scored by two investigators who were not blinded to treatment, in {n} {units}.",
        "ABSENT_EXPLICIT",
    ),
    _Family(
        "unknown_vs_conflicting",
        "group_size_status",
        "{drug} or vehicle was given to each {unit}; group sizes are not stated.",
        "NOT_REPORTED",
        "The abstract reports {n} {units} per group, while the Methods report {k} {units} per group.",
        "CONFLICTING",
    ),
    _Family(
        "application_vs_assignment_unit",
        "application_unit_candidate",
        "Cages were randomly assigned to {drug} or vehicle, given by gavage to every mouse in the cage.",
        "Animal",
        "Mice were randomly assigned to {drug} or vehicle, added to the drinking water of each cage.",
        "Cage",
    ),
    _Family(
        "measurement_vs_unit_count",
        "count_kind",
        "We measured {k} cells in each of {n} mice.",
        "MEASUREMENT_COUNT",
        "We used {n} mice and recorded one value per mouse.",
        "UNIT_COUNT",
    ),
    _Family(
        "planned_vs_executed",
        "count_lifecycle",
        "We planned to include {n} {units} per group.",
        "PLANNED",
        "{n} {units} per group were included in the analysis.",
        "ANALYZED",
    ),
    _Family(
        "same_source_vs_independent",
        "source_independence_evidence",
        "Samples 1 to {n} were obtained from the same donor.",
        "SHARED_SOURCE",
        "Samples 1 to {n} were obtained from {n} different donors.",
        "DISTINCT_SOURCES",
    ),
    _Family(
        "source_diversity_vs_assignment_replication",
        "application_unit_candidate",
        "Cells from {k} donors were pooled and the pool was treated with {drug} in {n} wells.",
        "Well",
        "Cells from each of {k} donors were treated separately with {drug}.",
        "HumanDonor",
    ),
)

_SLOTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "n": (("6",), ("8",), ("twelve",)),
    "k": (("3",), ("4",)),
    "drug": (("metformin",), ("compound X",)),
    # Singolare e plurale variano insieme.
    "unit": (("mouse", "mice"), ("rat", "rats")),
}


@dataclass(frozen=True, slots=True)
class ContrastProbe:
    probe_id: str
    family: str
    side: str
    text: str
    decisive_field: str
    expected: str
    template_family_id: str
    pair_id: str


def _fill(template: str, values: dict[str, str]) -> str:
    text = template.format(**values)
    return text[0].upper() + text[1:]


def generate_probes() -> Iterator[ContrastProbe]:
    """Sonde deterministiche e uniche: 9 famiglie, due lati, variazioni di slot.

    Ogni testo compare in una sola coppia: sonde ripetute gonfierebbero la
    valutazione (pseudo-replicazione).
    """

    keys = tuple(_SLOTS)
    for family in CONTRAST_FAMILIES:
        used: set[str] = set()
        for combination in itertools.product(*(_SLOTS[key] for key in keys)):
            chosen = dict(zip(keys, combination, strict=True))
            values = {
                "n": chosen["n"][0],
                "k": chosen["k"][0],
                "drug": chosen["drug"][0],
                "unit": chosen["unit"][0],
                "units": chosen["unit"][1],
            }
            text_a, text_b = _fill(family.side_a, values), _fill(family.side_b, values)
            # Ogni testo compare in una sola coppia: un lato ripetuto (per esempio
            # un lato che non usa lo slot del farmaco) sarebbe una sonda contata due volte.
            if text_a in used or text_b in used or text_a == text_b:
                continue
            used.update((text_a, text_b))
            pair_hash = hashlib.sha256(f"{family.name}|{text_a}|{text_b}".encode()).hexdigest()[:12]
            for side, text, expected in (
                ("A", text_a, family.expected_a),
                ("B", text_b, family.expected_b),
            ):
                yield ContrastProbe(
                    probe_id=f"{family.name}-{pair_hash}-{side}",
                    family=family.name,
                    side=side,
                    text=text,
                    decisive_field=family.decisive_field,
                    expected=expected,
                    template_family_id=f"contrast:{family.name}",
                    pair_id=f"{family.name}-{pair_hash}",
                )
