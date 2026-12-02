"""Il filtro degli output decisivi non deve nascondere gli avvertimenti.

Fuori da DETERMINATE un alert che dichiara un'unita sperimentale o un n
indipendente va omesso. Un avvertimento che nega l'indipendenza senza nominare
valori ("il tempo non aumenta n indipendente") deve restare visibile: prima
veniva nascosto per la sola presenza delle parole, togliendo all'utente proprio
il segnale di pseudoreplicazione. La decisione non deve dipendere dalla lingua.
"""

from __future__ import annotations

import string

import pytest

from ntruth.rules.loader import load_ruleset
from ntruth.schemas.core import Provenance, ProvenanceKind, Severity
from ntruth.schemas.experiment import Alert
from ntruth.verifier.output_policy import _alert_discloses_decisive_output


class _Unknown(dict[str, str]):
    """Rendering con i valori di ripiego usati dal motore quando mancano i fatti."""

    def __missing__(self, key: str) -> str:
        return "non determinato"


def _alert(rule_id: str, message: str) -> Alert:
    return Alert(
        id=f"alr-{rule_id}",
        rule_id=rule_id,
        ruleset_version="test",
        severity=Severity.MEDIUM,
        message=message,
        missing_information=("fixture della politica di output",),
        provenance=Provenance(origin=ProvenanceKind.RULE, rule_id=rule_id),
    )


def _rendered(template: str, **values: str) -> str:
    return string.Formatter().vformat(template, (), _Unknown(values))


@pytest.mark.parametrize("rule", load_ruleset().rules, ids=lambda rule: rule.rule_id)
def test_withholding_decision_does_not_depend_on_language(rule) -> None:
    values = {"n_declared": "120", "n_observational": "120", "n_application_units": "6"}
    italian = _alert(rule.rule_id, _rendered(rule.message_it, **values))
    english = _alert(rule.rule_id, _rendered(rule.message_en, **values))
    assert _alert_discloses_decisive_output(italian) == _alert_discloses_decisive_output(english)


@pytest.mark.parametrize("rule_id", ["GEN-004", "ANI-004", "GEN-011", "GEN-012", "GEN-014"])
def test_cautionary_alerts_stay_public(rule_id: str) -> None:
    rule = next(item for item in load_ruleset().rules if item.rule_id == rule_id)
    for template in (rule.message_it, rule.message_en):
        message = _rendered(template, n_declared="120", n_application_units="6")
        assert not _alert_discloses_decisive_output(_alert(rule_id, message)), message


@pytest.mark.parametrize(
    "message",
    [
        "Well is the experimental unit; independent n = 7.",
        "Well e l'unita sperimentale; n indipendente = 7.",
        "Template locale: experimental_unit=Well; n_independent=7.",
        "Le cellule dello stesso animale non sono n indipendente.",
        # I due punti introducono il valore: non separano le proposizioni.
        "Unita sperimentale: Animal",
        "n indipendente: 6",
        "Experimental unit: the litter; check the allocation.",
        # Un conteggio in lettere e comunque un valore unico.
        "n indipendente pari a sei.",
        "Independent n is twelve.",
    ],
)
def test_messages_naming_a_value_are_still_withheld(message: str) -> None:
    assert _alert_discloses_decisive_output(_alert("LOC-001", message))


@pytest.mark.parametrize(
    "message",
    [
        "Due to shared treatment, independent n cannot be determined.",
        "Serve una unita sperimentale dichiarata prima di contare n indipendente.",
        "One cannot infer the experimental unit from the observation count.",
    ],
)
def test_homographs_of_numbers_do_not_withhold_warnings(message: str) -> None:
    assert not _alert_discloses_decisive_output(_alert("LOC-002", message))
