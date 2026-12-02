"""Estrazione su formulazioni reali dei Metodi preclinici.

I casi riproducono forme frequenti misurate su 725 sezioni Metodi annotate
(PreClinIE, docs/pdf-layout.md per il metodo): conteggi con aggettivi, ceppi,
eta e numeri in lettere, n tra parentesi dopo il gruppo, randomizzazione e
cecita nelle loro varianti, allocazione in gruppi elencati. Ogni caso positivo ha
un controcaso che non deve produrre il fatto.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ntruth.extract.facts import ExtractionResult
from ntruth.extract.lexicon import BLINDING_HINTS, lookup_entity
from ntruth.extract.numbers import parse_number
from ntruth.extract.text_extract import _randomized_allocation, extract_from_document
from ntruth.ingest.project import Project
from ntruth.parsers.registry import build_document_ir
from ntruth.schemas.graph import NodeType


def _extract(tmp_path: Path, methods: str) -> ExtractionResult:
    source = tmp_path / "methods.md"
    source.write_text(f"# Methods\n\n{methods}\n", encoding="utf-8")
    project = Project.create(tmp_path / "workspace")
    project.add(source)
    return extract_from_document(build_document_ir(project))


def _counts(result: ExtractionResult) -> set[tuple[NodeType, int | None]]:
    return {(entity.node_type, entity.count) for entity in result.entities}


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("In all, 118 adult Sprague Dawley rats were used.", (NodeType.ANIMAL, 118)),
        ("Eighteen female white New Zealand rabbits were used.", (NodeType.ANIMAL, 18)),
        ("Twenty-four adult Wistar male rats were used.", (NodeType.ANIMAL, 24)),
        ("One hundred five male Sprague-Dawley rats were used.", (NodeType.ANIMAL, 105)),
        ("A total of 140 male, pathogen-free Lewis rats were used.", (NodeType.ANIMAL, 140)),
        ("A total of 41 male 8 week old mice were purchased.", (NodeType.ANIMAL, 41)),
        ("The study included 297 C57BL/6J mice aged two months.", (NodeType.ANIMAL, 297)),
        ("Two mature female (3 and 4 kg) cynomolgus macaques were used.", (NodeType.ANIMAL, 2)),
        ("Sixteen pigs were anaesthetised.", (NodeType.ANIMAL, 16)),
        ("Sixty-two 6-week-old female ICR mice were prepared.", (NodeType.ANIMAL, 62)),
        ("In total 48 3-4 months old C57BL/6J mice were used.", (NodeType.ANIMAL, 48)),
        ("Twenty pregnant dams were divided into two groups.", (NodeType.DAM, 20)),
    ],
)
def test_counts_through_adjectives_strains_and_ages(
    tmp_path: Path, sentence: str, expected: tuple[NodeType, int]
) -> None:
    assert expected in _counts(_extract(tmp_path, sentence))


@pytest.mark.parametrize(
    "sentence",
    [
        "Sections were incubated with 1:500 goat anti-rabbit IgG.",
        "At postnatal day 21 pups were weaned.",
        "Signals were read on Flp-In-293 cells.",
        "Aliquots of 1x10 7 cells/ml were prepared.",
        "For the maximum 21 points, the rat had to walk continuously.",
        "Pups were weighed 5 days old and again at weaning.",
        "Ten minutes later, mice were placed in the arena.",
    ],
)
def test_numbers_that_are_not_counts(tmp_path: Path, sentence: str) -> None:
    counts = {count for _, count in _counts(_extract(tmp_path, sentence))}
    assert not counts & {500, 21, 293, 7, 5, 10}


def test_n_in_parentheses_binds_to_the_group_before_it(tmp_path: Path) -> None:
    result = _extract(
        tmp_path,
        "Dams were divided into two groups: control dams (receiving only vehicle, "
        "corn oil; n=10) and treated dams (receiving BPA; n=10). Male Sprague-Dawley "
        "rats (n = 69) were obtained.",
    )
    bound = {(fact.node_type, fact.value, fact.group_hint) for fact in result.n_facts}
    assert (NodeType.DAM, 10, "control") in bound
    assert (NodeType.DAM, 10, "treated") in bound
    assert (NodeType.ANIMAL, 69, None) in bound


def test_group_division_gives_levels_allocation_and_randomization(tmp_path: Path) -> None:
    result = _extract(
        tmp_path,
        "Rats were randomly divided into four groups: sham, vehicle, low dose and high dose.",
    )
    factor = next(item for item in result.factors if item.levels)
    assert factor.levels == ("sham", "vehicle", "low dose", "high dose")
    assert factor.allocation_level is NodeType.ANIMAL
    assert factor.randomized is True
    assert any(process.kind == "randomization" for process in result.processes)


def test_application_to_the_dams_is_the_application_level(tmp_path: Path) -> None:
    result = _extract(
        tmp_path, "The daily treatment or the vehicle was given orally to the dams, with a pipette."
    )
    factor = next(item for item in result.factors if item.application_level is not None)
    assert factor.application_level is NodeType.DAM
    assert "vehicle" in factor.levels
    assert "daily treatment" not in factor.levels


@pytest.mark.parametrize(
    ("sentence", "randomized"),
    [
        ("Mice were randomly assigned to the uninjured Control group.", True),
        ("Animals were divided randomly into 5 groups.", True),
        ("120 rats were classified into 5 parts randomly.", True),
        ("Spinal cord-injured rats were randomized to treatment groups.", True),
        ("Rats were randomly selected to receive the same 4 treatments.", True),
        ("We established four experimental groups in a randomized fashion.", True),
        ("The rats in each group were randomly selected and anaesthetized.", False),
        ("The pool was randomly divided into quadrants.", False),
        ("Rats were allocated to treatment groups in a quasi-random fashion.", False),
        ("Animals were not randomized to the groups.", False),
        ("A model with random effects for litter was fitted to the groups.", False),
    ],
)
def test_randomization_is_about_allocation(sentence: str, randomized: bool) -> None:
    assert _randomized_allocation(sentence) is randomized


@pytest.mark.parametrize(
    ("sentence", "blinded"),
    [
        ("Images were analyzed by an observer blind to the treatment group.", True),
        ("The BBB score was assessed blindly by the same observer.", True),
        ("Behavioral testing was performed in a double-blind manner.", True),
        ("Tests were done by a person unaware of the treatment protocol.", True),
        ("The study was observer-blinded.", True),
        ("The optic disc forms the blind spot of the retina.", False),
    ],
)
def test_blinding_variants(sentence: str, blinded: bool) -> None:
    assert bool(BLINDING_HINTS.search(sentence)) is blinded


def test_negated_blinding_is_not_reported_as_blinding(tmp_path: Path) -> None:
    result = _extract(
        tmp_path, "Blinding of animal groups for behavior was not performed because of staffing."
    )
    assert all(process.kind != "blinding" for process in result.processes)


@pytest.mark.parametrize(
    "term",
    ["rabbits", "piglets", "macaques", "zebrafish", "larvae", "guinea pigs", "calves", "cani"],
)
def test_species_beyond_rodents_are_animals(term: str) -> None:
    assert lookup_entity(term) is NodeType.ANIMAL


@pytest.mark.parametrize(
    ("words", "value"),
    [("Sixty", 60), ("twenty-four", 24), ("Seventy two", 72), ("two hundred and five", 205)],
)
def test_number_words(words: str, value: int) -> None:
    assert parse_number(words) == value
