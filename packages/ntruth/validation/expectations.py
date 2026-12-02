"""Confronto tra l'output della pipeline e le aspettative di un caso di riferimento.

Le aspettative descrivono cio che un revisore esperto si aspetta di vedere
(fattore, unita di applicazione e di allocazione, n legati alle unita, processi,
alert che devono o non devono comparire). Il punteggio e 1 (atteso trovato),
0.5 (trovato in parte) o 0 (mancante o contraddetto).

Il punteggio misura la distanza dal riferimento, non la validita scientifica:
finche il riferimento non e aggiudicato da un esperto indipendente resta una
diagnostica di sviluppo. ``text_only`` distingue cio che un estrattore testuale
puo raggiungere da cio che richiede tabelle, dati grezzi o controlli numerici.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ntruth.pipeline import AnalysisResult

__all__ = ["ExpectationResult", "score_expectations", "summarize"]


@dataclass(frozen=True, slots=True)
class ExpectationResult:
    expectation_id: str
    check: str
    expected: Any
    observed: Any
    score: float
    text_only: bool
    note: str = ""


def _levels_match(expected: str, observed: str) -> bool:
    left, right = expected.casefold().strip(), observed.casefold().strip()
    return bool(left) and bool(right) and (left == right or left in right or right in left)


def _observed(result: AnalysisResult) -> dict[str, Any]:
    factors = [factor for analysis in result.block_analyses for factor in analysis.block.factors]
    assessments = [
        assessment
        for analysis in result.block_analyses
        for assessment in analysis.block.unit_assessments
    ]
    statements = [
        statement for analysis in result.block_analyses for statement in analysis.block.n_statements
    ]
    return {
        "levels": [level for factor in factors for level in factor.levels],
        "application": {str(f.application_level) for f in factors if f.application_level},
        "allocation": {str(f.allocation_level) for f in factors if f.allocation_level},
        "eu": {str(a.experimental_unit) for a in assessments if a.experimental_unit}
        | {str(a.allocation_unit_candidate) for a in assessments if a.allocation_unit_candidate},
        "n": [(str(s.node_type) if s.node_type else None, s.value) for s in statements],
        "nodes": {
            str(node.type)
            for analysis in result.block_analyses
            for node in analysis.block.hierarchy.nodes
        },
        "processes": {
            process.kind
            for analysis in result.block_analyses
            for process in analysis.build.processes
        },
        "triggered": {
            evaluation.rule_id
            for analysis in result.block_analyses
            for evaluation in analysis.evaluations
            if evaluation.output_ids
        },
        "risks": [
            (str(a.risk.value), str(a.analytical_unit) if a.analytical_unit else None)
            for a in assessments
        ],
    }


def _fraction(found: int, total: int) -> float:
    if total == 0:
        return 1.0
    if found == total:
        return 1.0
    return 0.5 if found else 0.0


def _score(check: str, expected: Any, seen: Mapping[str, Any]) -> tuple[float, Any, str]:
    if check == "factor_levels":
        observed = list(seen["levels"])
        recalled = sum(any(_levels_match(item, level) for level in observed) for item in expected)
        precise = sum(any(_levels_match(item, level) for item in expected) for level in observed)
        precision = precise / len(observed) if observed else 0.0
        complete = recalled == len(expected) and precision >= 0.8
        score = 1.0 if complete else (0.5 if recalled else 0.0)
        note = f"richiamo {recalled}/{len(expected)}, precisione {precise}/{len(observed)}"
        return score, observed, note
    if check in {"application_unit", "allocation_unit", "experimental_unit_candidate"}:
        key = {
            "application_unit": "application",
            "allocation_unit": "allocation",
            "experimental_unit_candidate": "eu",
        }[check]
        observed = sorted(seen[key])
        return (1.0 if expected in seen[key] else 0.0), observed, ""
    if check == "n_bound":
        wanted: Counter[tuple[str, int]] = Counter(
            (unit, value) for unit, values in expected.items() for value in values
        )
        bound: Counter[tuple[str, int]] = Counter(
            (unit, value) for unit, value in seen["n"] if unit is not None
        )
        unbound: Counter[int] = Counter(value for unit, value in seen["n"] if unit is None)
        full = sum(min(count, bound[key]) for key, count in wanted.items())
        loose = sum(
            min(count - min(count, bound[key]), unbound[key[1]]) for key, count in wanted.items()
        )
        total = sum(wanted.values())
        score = 1.0 if full == total else (0.5 if full or loose else 0.0)
        note = f"{full}/{total} legati all'unita, {loose} presenti senza unita"
        return score, seen["n"], note
    if check in {"node_present", "process_present"}:
        key = "nodes" if check == "node_present" else "processes"
        found = sum(item in seen[key] for item in expected)
        return _fraction(found, len(expected)), sorted(seen[key]), f"{found}/{len(expected)}"
    if check == "alert_any":
        hit = sorted(set(expected) & seen["triggered"])
        return (1.0 if hit else 0.0), sorted(seen["triggered"]), ""
    if check == "risk_not":
        violated = [risk for risk, _ in seen["risks"] if risk == expected]
        return (0.0 if violated else 1.0), seen["risks"], ""
    if check == "risk_not_on_unit":
        unit = expected.get("analytical_unit")
        violated = [
            item
            for item in seen["risks"]
            if item[0] == "likely_pseudoreplication" and item[1] == unit
        ]
        note = "falso positivo: verdetto su un'unita che l'analisi non usa" if violated else ""
        return (0.0 if violated else 1.0), seen["risks"], note
    if check == "reporting_forensics":
        return 0.0, None, "controlli numerici sulle statistiche riportate non ancora disponibili"
    raise ValueError(f"controllo di aspettativa sconosciuto: {check!r}")


def score_expectations(
    result: AnalysisResult, expectations: Iterable[Mapping[str, Any]]
) -> list[ExpectationResult]:
    """Valuta ogni aspettativa del caso contro l'analisi prodotta."""

    seen = _observed(result)
    scored: list[ExpectationResult] = []
    for expectation in expectations:
        check = str(expectation["check"])
        score, observed, note = _score(check, expectation["expected"], seen)
        scored.append(
            ExpectationResult(
                expectation_id=str(expectation["id"]),
                check=check,
                expected=expectation["expected"],
                observed=observed,
                score=score,
                text_only=bool(expectation.get("text_only", True)),
                note="; ".join(part for part in (note, str(expectation.get("note", ""))) if part),
            )
        )
    return scored


def summarize(results: Sequence[ExpectationResult]) -> dict[str, Any]:
    """Punteggio complessivo e sul sottoinsieme raggiungibile da un estrattore testuale."""

    def mean(items: Sequence[ExpectationResult]) -> float | None:
        return round(sum(item.score for item in items) / len(items), 3) if items else None

    text_only = [item for item in results if item.text_only]
    return {
        "expectations": len(results),
        "score_all": mean(results),
        "score_text_only": mean(text_only),
        "passed": sum(item.score == 1.0 for item in results),
        "partial": sum(item.score == 0.5 for item in results),
        "missed": sum(item.score == 0.0 for item in results),
    }
