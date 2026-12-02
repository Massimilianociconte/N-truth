"""Ausilio ARRIVE 2.0 Essential 10 su testi sintetici: trovato, poco chiaro, non trovato.

Mai un giudizio di conformita: lo stato scientifico resta ``not_performed``.
"""

from __future__ import annotations

from pathlib import Path

from ntruth.forensics.arrive import check_arrive
from ntruth.forensics.reading import parse_document

PM = "\N{PLUS-MINUS SIGN}"


def _write(path: Path, text: str) -> Path:
    target = path / "synthetic.md"
    target.write_text(text, encoding="utf-8")
    return target


FULL = f"""# Synthetic study

## Introduction

Earlier work randomly assigned rats to diets and blinded the observers.

## Methods

### Animals

Forty male C57BL/6J mice (8 weeks old, 22-25 g) were obtained from a commercial supplier.
Mice were assigned randomly to a control group or a treated group using a random number
table. The investigator who scored the outcomes was blinded to group allocation.
The primary outcome was body weight at day 28.

### Statistical analysis

Data are mean {PM} SEM. Groups were compared with an unpaired t-test. The sample size
was determined by a power calculation (80% power, alpha 0.05). Two animals were excluded
because of illness.

## Results

Body weight was higher in treated mice.

The study was reported following the ARRIVE guidelines.
"""


def test_items_found_with_quotes_and_location(tmp_path: Path) -> None:
    report = check_arrive(parse_document(_write(tmp_path, FULL)))
    status = {item.key: item.status for item in report.items}
    assert len(report.items) == 10
    for key in ("randomisation", "blinding", "statistical_methods", "experimental_animals"):
        assert status[key] == "FOUND", key
    randomisation = next(item for item in report.items if item.key == "randomisation")
    assert "method" in randomisation.aspects_found
    [quote, *_] = randomisation.quotes
    assert quote.section == "Animals"
    assert quote.section_role == "sample_description"
    assert status["experimental_procedures"] == "NOT_FOUND"


def test_report_is_an_aid_not_a_verdict(tmp_path: Path) -> None:
    report = check_arrive(parse_document(_write(tmp_path, FULL)))
    payload = report.to_dict()
    assert payload["scientific_validation_status"] == "not_performed"
    assert payload["compliance_verdict"] is None
    assert payload["crosswalk_status"] == "under_scientific_review:SRR-V8-021"
    assert "e3000410" in payload["reference"]
    assert "SRR-V8-021" in report.disclaimer_en
    assert sum(report.counts().values()) == 10


def test_conformity_statement_proves_nothing(tmp_path: Path) -> None:
    text = (
        "# Study\n\n## Methods\n\n### Statistical analysis\n\n"
        "The study followed the ARRIVE guidelines, including randomisation and blinding.\n"
    )
    report = check_arrive(parse_document(_write(tmp_path, text)))
    status = {item.key: item.status for item in report.items}
    assert status["randomisation"] == "NOT_FOUND"
    assert status["blinding"] == "NOT_FOUND"
    assert len(report.conformity_statements) == 1


def test_random_effects_and_random_fields_are_not_randomisation(tmp_path: Path) -> None:
    text = (
        "# Study\n\n## Introduction\n\n"
        "Earlier work randomly assigned rats to diets.\n\n"
        "## Methods\n\n### Statistical analysis\n\n"
        "A linear mixed model with random effects for litter was fitted. Five fields per "
        "section were randomly selected for counting.\n"
    )
    report = check_arrive(parse_document(_write(tmp_path, text)))
    randomisation = next(item for item in report.items if item.key == "randomisation")
    # La frase dell'Introduzione non conta: la ricerca e per sezione.
    assert randomisation.status == "NOT_FOUND"
