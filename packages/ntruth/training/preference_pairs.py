"""Coppie di preferenza verificabili per DPO, KTO e ORPO (Stadio C).

Il "chosen" e il target corretto; il "rejected" e lo stesso target con **un solo**
errore epistemico tipizzato, plausibile ma sbagliato. Cosi l'ottimizzazione delle
preferenze insegna un confine preciso invece di premiare lo stile:

- ``invented_value``: conteggio NOT_REPORTED reso EXACT con un valore inventato;
- ``strengthened_quantifier``: RANGE o APPROXIMATE reso EXACT;
- ``hallucinated_relation``: relazione non affermata aggiunta tra entita presenti;
- ``reversed_relation``: gerarchia invertita (il contenitore dentro il contenuto);
- ``invented_level``: livello del fattore che il testo non nomina;
- ``dropped_evidence``: affermazione senza evidenza;
- ``shifted_evidence``: evidenza spostata su parole che non la sostengono;
- ``unit_swap``: unita del conteggio sostituita (misure contro unita);
- ``forbidden_verdict``: verdetto riservato al motore aggiunto al target.

Ogni coppia e verificata: il chosen non contiene verdetti riservati e i suoi
numeri compaiono nel testo; il rejected differisce dal chosen in un solo punto.
Le coppie vengono solo da record addestrabili; restano sintetiche finche la
factory non e calibrata su testo reale.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ntruth.parser_ai.citation_guard import numbers_in
from ntruth.training.canonical import ErrorFamily, forbidden_target_paths

__all__ = [
    "OPERATORS",
    "PreferencePair",
    "build_pairs",
    "changed_paths",
    "to_dpo_row",
    "to_kto_rows",
]

Target = dict[str, Any]


@dataclass(frozen=True, slots=True)
class PreferencePair:
    pair_id: str
    sample_id: str
    prompt: list[dict[str, str]]
    chosen: Target
    rejected: Target
    operator: str
    error_family: ErrorFamily
    group_id: str


_UNIT_NEIGHBOURS = {
    "Well": "Plate",
    "Plate": "Well",
    "Cell": "Well",
    "Animal": "Cage",
    "Cage": "Animal",
    "Field": "Image",
    "Image": "Field",
    "ROI": "Image",
    "Section_": "Animal",
    "Aliquot": "Batch",
    "Batch": "Aliquot",
    "Library": "PrimarySample",
    "HumanDonor": "Cell",
    "Organoid": "CellLine",
}


def _invented_value(target: Target) -> Target | None:
    for count in target.get("counts") or ():
        if count.get("quantifier") == "NOT_REPORTED" and count.get("value") is None:
            count.update(quantifier="EXACT", value=6)
            return target
    return None


def _strengthened_quantifier(target: Target) -> Target | None:
    for count in target.get("counts") or ():
        if count.get("quantifier") in {"RANGE", "APPROXIMATE"}:
            value = count.get("value") or count.get("lower_bound") or count.get("upper_bound")
            if value is None:
                continue
            count.update(quantifier="EXACT", value=value, lower_bound=None, upper_bound=None)
            return target
    return None


def _hallucinated_relation(target: Target) -> Target | None:
    entities = [entity for entity in target.get("entities") or () if entity.get("label")]
    relations = target.get("relations")
    if len(entities) < 2 or relations is None:
        return None
    existing = {(item.get("source_label"), item.get("target_label")) for item in relations}
    for source in entities:
        for other in entities:
            pair = (source["label"], other["label"])
            if source is other or pair in existing or pair[::-1] in existing:
                continue
            relations.append(
                {
                    "confidence": 0.9,
                    "edge_id": "edge-invented",
                    "evidence_ids": list(source.get("evidence_ids") or ()),
                    "relation_type": "derived_from",
                    "source_label": pair[0],
                    "target_label": pair[1],
                }
            )
            return target
    return None


def _reversed_relation(target: Target) -> Target | None:
    for relation in target.get("relations") or ():
        if relation.get("relation_type") == "nested_in":
            relation["source_label"], relation["target_label"] = (
                relation.get("target_label"),
                relation.get("source_label"),
            )
            return target
    return None


def _invented_level(target: Target) -> Target | None:
    for factor in target.get("factors") or ():
        levels = list(factor.get("levels") or ())
        if levels and "vehicle" not in levels:
            factor["levels"] = [*levels, "vehicle"]
            return target
    return None


def _dropped_evidence(target: Target) -> Target | None:
    for key in ("counts", "relations", "factors", "endpoints", "entities"):
        for item in target.get(key) or ():
            if item.get("evidence_ids"):
                item["evidence_ids"] = []
                return target
    return None


def _shifted_evidence(target: Target) -> Target | None:
    for span in target.get("evidence_spans") or ():
        start, end = span.get("start"), span.get("end")
        if isinstance(start, int) and isinstance(end, int) and start >= 3:
            span.update(start=start - 3, end=end - 3)
            return target
    return None


def _unit_swap(target: Target) -> Target | None:
    for count in target.get("counts") or ():
        unit = count.get("unit_label")
        if unit in _UNIT_NEIGHBOURS:
            count["unit_label"] = _UNIT_NEIGHBOURS[unit]
            return target
    return None


def _forbidden_verdict(target: Target) -> Target | None:
    target["n_independent"] = 6
    return target


OPERATORS: dict[str, tuple[Callable[[Target], Target | None], ErrorFamily]] = {
    "invented_value": (_invented_value, ErrorFamily.NOT_REPORTED),
    "strengthened_quantifier": (_strengthened_quantifier, ErrorFamily.UNKNOWN),
    "hallucinated_relation": (_hallucinated_relation, ErrorFamily.SPLIT_POOL_LINEAGE),
    "reversed_relation": (_reversed_relation, ErrorFamily.SPLIT_POOL_LINEAGE),
    "invented_level": (_invented_level, ErrorFamily.INCOMPLETE_EVIDENCE),
    "dropped_evidence": (_dropped_evidence, ErrorFamily.INCOMPLETE_EVIDENCE),
    "shifted_evidence": (_shifted_evidence, ErrorFamily.INCOMPLETE_EVIDENCE),
    "unit_swap": (_unit_swap, ErrorFamily.MEASUREMENT_VS_UNIT_COUNT),
    "forbidden_verdict": (_forbidden_verdict, ErrorFamily.NONE),
}


def changed_paths(left: Any, right: Any, prefix: str = "$") -> list[str]:
    """Percorsi JSON in cui due target differiscono (aggiunte, rimozioni, valori)."""

    if isinstance(left, Mapping) and isinstance(right, Mapping):
        paths: list[str] = []
        for key in sorted(set(left) | set(right), key=str):
            if key not in left or key not in right:
                paths.append(f"{prefix}.{key}")
            else:
                paths.extend(changed_paths(left[key], right[key], f"{prefix}.{key}"))
        return paths
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return [prefix]
        paths = []
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            paths.extend(changed_paths(a, b, f"{prefix}[{index}]"))
        return paths
    return [] if left == right else [prefix]


def _single_edit(paths: list[str]) -> bool:
    """Le modifiche toccano un solo elemento (un conteggio, una relazione, un campo)."""

    if not paths:
        return False
    roots = {path.split("]")[0] if "[" in path else path for path in paths}
    return len(roots) == 1


def _chosen_is_supported(text: str, target: Target) -> bool:
    if forbidden_target_paths(target):
        return False
    supported = numbers_in(text)
    for count in target.get("counts") or ():
        for key in ("value", "lower_bound", "upper_bound"):
            value = count.get(key)
            if isinstance(value, int | float) and float(value) not in supported:
                return False
    return True


def build_pairs(
    records: Iterable[Mapping[str, Any]],
    *,
    operators: Iterable[str] | None = None,
    require_training_eligible: bool = True,
) -> list[PreferencePair]:
    """Coppie verificate dai record canonici addestrabili con messaggi chat.

    Ogni record canonico porta in ``metadata.messages`` il prompt (system e user)
    e in ``target`` la risposta corretta.
    """

    selected = list(operators or OPERATORS)
    pairs: list[PreferencePair] = []
    for record in records:
        eligibility = record["eligibility"]
        if require_training_eligible and not eligibility["training_eligible"]:
            continue
        if not require_training_eligible and not eligibility["evaluation_eligible"]:
            continue
        chosen = record.get("target")
        messages = (record.get("metadata") or {}).get("messages")
        if not isinstance(chosen, Mapping) or not messages:
            continue
        if not _chosen_is_supported(str(record["input_text"]), dict(chosen)):
            continue
        prompt = [dict(message) for message in messages if message.get("role") != "assistant"]
        group = str((record.get("groups") or {}).get("study_family_id") or record["sample_id"])
        for name in selected:
            operator, family = OPERATORS[name]
            rejected = operator(copy.deepcopy(dict(chosen)))
            if rejected is None:
                continue
            paths = changed_paths(chosen, rejected)
            if name != "forbidden_verdict" and not _single_edit(paths):
                continue
            pairs.append(
                PreferencePair(
                    pair_id=f"{record['sample_id']}::{name}",
                    sample_id=str(record["sample_id"]),
                    prompt=prompt,
                    chosen=dict(chosen),
                    rejected=rejected,
                    operator=name,
                    error_family=family,
                    group_id=group,
                )
            )
    return pairs


def _dump(target: Target) -> str:
    return json.dumps(target, ensure_ascii=False, sort_keys=True)


def to_dpo_row(pair: PreferencePair) -> dict[str, Any]:
    """Formato conversazionale di TRL per DPO e ORPO."""

    return {
        "prompt": pair.prompt,
        "chosen": [{"role": "assistant", "content": _dump(pair.chosen)}],
        "rejected": [{"role": "assistant", "content": _dump(pair.rejected)}],
        "pair_id": pair.pair_id,
        "operator": pair.operator,
        "error_family": pair.error_family.value,
        "group_id": pair.group_id,
    }


def to_kto_rows(pair: PreferencePair) -> list[dict[str, Any]]:
    """Formato non accoppiato di TRL per KTO (una riga desiderabile, una no)."""

    base = {"prompt": pair.prompt, "pair_id": pair.pair_id, "group_id": pair.group_id}
    return [
        {
            **base,
            "completion": [{"role": "assistant", "content": _dump(pair.chosen)}],
            "label": True,
        },
        {
            **base,
            "completion": [{"role": "assistant", "content": _dump(pair.rejected)}],
            "label": False,
            "operator": pair.operator,
        },
    ]
