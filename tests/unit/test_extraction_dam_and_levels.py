"""Unita di applicazione materna e precisione dei livelli dei fattori.

Frasi sintetiche: ogni forma linguistica ha un controcaso. Il trattamento dato
alle madri ("dams received", "pregnant females were treated", "offspring of
exposed mothers") ha come unita di applicazione la madre, anche quando la frase
parla della prole; i livelli sono nomi di sostanze, non dosi, articoli,
reagenti di colorazione o apparati comportamentali.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ntruth.extract.facts import ExtractionResult
from ntruth.extract.lexicon import maternal_type
from ntruth.extract.text_extract import extract_from_document
from ntruth.ingest.project import Project
from ntruth.parsers.registry import build_document_ir
from ntruth.schemas.graph import NodeType


def _extract(tmp_path: Path, methods: str) -> ExtractionResult:
    source = tmp_path / "methods.md"
    source.write_text(f"# Methods\n\n{methods}\n", encoding="utf-8")
    project = Project.create(tmp_path / "workspace")
    project.add(source)
    return extract_from_document(build_document_ir(project))


def _applications(result: ExtractionResult) -> set[NodeType | None]:
    return {fact.application_level for fact in result.factors if fact.name == "treatment"}


def _levels(result: ExtractionResult) -> list[str]:
    return [level for fact in result.factors if fact.name == "treatment" for level in fact.levels]


# --- modificatori materni ---------------------------------------------------


@pytest.mark.parametrize(
    ("phrase", "node_type", "expected"),
    [
        ("pregnant rats", NodeType.ANIMAL, NodeType.DAM),
        ("timed-pregnant mice", NodeType.ANIMAL, NodeType.DAM),
        ("time-mated C57BL/6J mice", NodeType.ANIMAL, NodeType.DAM),
        ("lactating females", None, NodeType.DAM),
        ("pregnant females", None, NodeType.DAM),
        ("nursing pups", NodeType.ANIMAL, NodeType.ANIMAL),
        ("offspring of pregnant rats", NodeType.ANIMAL, NodeType.ANIMAL),
        ("female rats", NodeType.ANIMAL, NodeType.ANIMAL),
        ("females", None, None),
        ("pregnant HUVEC cultures", NodeType.CELL_CULTURE, NodeType.CELL_CULTURE),
    ],
)
def test_maternal_modifiers_make_the_mother_a_dam(
    phrase: str, node_type: NodeType | None, expected: NodeType | None
) -> None:
    assert maternal_type(phrase, node_type) is expected


@pytest.mark.parametrize(
    ("sentence", "count"),
    [
        ("Twenty pregnant Wistar rats were used.", 20),
        ("Twelve time-mated C57BL/6J mice were obtained.", 12),
        ("Ten lactating females were used.", 10),
    ],
)
def test_counted_pregnant_animals_are_dams(tmp_path: Path, sentence: str, count: int) -> None:
    entities = {
        (entity.node_type, entity.count) for entity in _extract(tmp_path, sentence).entities
    }
    assert (NodeType.DAM, count) in entities


def test_counted_pups_and_plain_females_stay_animals(tmp_path: Path) -> None:
    result = _extract(tmp_path, "Sixteen nursing pups and thirty female rats were weighed.")
    assert NodeType.DAM not in {entity.node_type for entity in result.entities}


# --- unita di applicazione materna -------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "Pregnant dams received bisphenol A (50 mg/kg/day) or vehicle from gestational day 6.",
        "Dams were orally exposed to BPA or vehicle throughout gestation and lactation.",
        "Time-mated dams were randomly assigned to receive BPA or corn oil.",
        "Pregnant rats were administered valproic acid or saline on gestational day 12.",
        "Pregnant females were treated with BPA or vehicle.",
        "Lactating dams were gavaged daily with BPA or corn oil.",
        "BPA or vehicle was given to the pregnant dams by gavage.",
        "Female offspring born to dams treated with vehicle or BPA were used.",
        "Offspring of exposed mothers were tested in the open field.",
        "Litters from vehicle-treated dams were culled to eight pups.",
    ],
)
def test_treatment_given_to_mothers_is_applied_to_the_dam(tmp_path: Path, sentence: str) -> None:
    assert _applications(_extract(tmp_path, sentence)) == {NodeType.DAM}


def test_levels_and_maternal_origin_in_separate_sentences_meet_in_the_dam(tmp_path: Path) -> None:
    result = _extract(
        tmp_path,
        "BPA (50 mg/kg/day) or vehicle was administered by gavage from gestational day 6. "
        "Offspring born to treated dams were tested at postnatal day 60.",
    )
    assert _applications(result) == {None, NodeType.DAM}
    assert _levels(result) == ["BPA", "vehicle"]


@pytest.mark.parametrize(
    "sentence",
    [
        "Non-treated dams served as controls.",
        "Offspring of non-exposed mothers were used as controls.",
        "Pups were reared by the dams until weaning.",
        "Developmental exposure was not examined.",
        "Perinatal treatment with these agents was not studied.",
    ],
)
def test_untreated_or_rearing_mothers_are_not_an_application(tmp_path: Path, sentence: str) -> None:
    assert NodeType.DAM not in _applications(_extract(tmp_path, sentence))


@pytest.mark.parametrize(
    "sentence",
    [
        "Offspring of exposed mothers were injected with LPS or saline.",
        "Progeny of BPA-exposed dams were treated with LPS or saline.",
        "Pups from treated dams were injected with LPS or saline.",
        "Neonates were injected with LPS or saline on postnatal day 3.",
    ],
)
def test_offspring_treated_directly_are_the_application(tmp_path: Path, sentence: str) -> None:
    # La madre nominata dopo "of"/"from" non riceve questo intervento.
    assert _applications(_extract(tmp_path, sentence)) == {NodeType.ANIMAL}


def test_housing_per_cage_does_not_make_the_cage_the_application(tmp_path: Path) -> None:
    result = _extract(tmp_path, "Mice were housed five per cage and given BPA or vehicle daily.")
    assert NodeType.CAGE not in _applications(result)


@pytest.mark.parametrize(
    ("sentence", "application"),
    [
        ("Mice were treated with drug or vehicle.", NodeType.ANIMAL),
        ("Rats received an intraperitoneal injection of LPS or saline.", NodeType.ANIMAL),
        ("Cells were treated with forskolin or DMSO.", NodeType.CELL),
        ("BPA or vehicle was given in the drinking water of each cage.", NodeType.CAGE),
        ("The drug was administered in the drinking water of each cage.", NodeType.CAGE),
        # livelli generici scartati, unita di applicazione conservata
        ("The rats were treated with a single dose on day 3.", NodeType.ANIMAL),
        ("Cells were treated with the indicated concentrations for 24 h.", NodeType.CELL),
    ],
)
def test_non_maternal_applications_are_unchanged(
    tmp_path: Path, sentence: str, application: NodeType
) -> None:
    assert _applications(_extract(tmp_path, sentence)) == {application}


# --- precisione dei livelli ----------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "levels"),
    [
        # nomi di piu parole e sigle maiuscole ("A", "E") dopo il nome
        ("Dams received bisphenol A or vehicle.", ["bisphenol A", "vehicle"]),
        ("Cells were exposed to trichostatin A or DMSO for 24 h.", ["trichostatin A", "DMSO"]),
        ("Rats were fed vitamin E or a control diet.", ["vitamin E", "control"]),
        # avverbi fra verbo e preposizione, dosi prima del nome, dose fra parentesi
        ("Rats were treated daily with valproic acid or saline.", ["valproic acid", "saline"]),
        (
            "Mice were injected intraperitoneally with 5 mg/kg LPS or an equal volume of saline.",
            ["LPS", "saline"],
        ),
        (
            "Dams were exposed to dexamethasone (0.1 mg/kg) or saline on gestational days 14-21.",
            ["dexamethasone", "saline"],
        ),
        ("Rats were exposed to 10 ppm ozone or filtered air for 4 h.", ["ozone", "filtered air"]),
        # sigle con trattino e via puntata dopo il nome
        ("Rats were treated with 3-NP or vehicle for five days.", ["3-NP", "vehicle"]),
        ("Mice were treated with LPS i.p. or saline.", ["LPS", "saline"]),
        ("The rats were treated with both lipoic acid and l-dopa.", ["lipoic acid", "l-dopa"]),
        # il gene, non il participio del vettore
        (
            "An adenoviral vector encoding eGFP (n = 20) or BDNF (n = 20) was injected.",
            ["eGFP", "BDNF"],
        ),
        # anticorpo terapeutico con controllo isotipico
        (
            "Animals were treated with Nogo-A monoclonal antibody or control IgG.",
            ["Nogo-A monoclonal antibody", "control"],
        ),
    ],
)
def test_levels_are_the_named_substances(tmp_path: Path, sentence: str, levels: list[str]) -> None:
    assert _levels(_extract(tmp_path, sentence)) == levels


@pytest.mark.parametrize(
    "sentence",
    [
        # colorazioni, blot e trattamenti del materiale
        "Sections were incubated with primary antibody (1:500) or blocking serum overnight.",
        "Sections were incubated with goat anti-rabbit IgG or PBS for 1 h.",
        "Sections were treated with proteinase K or PBS before hybridization.",
        # apparati e condizioni di stabulazione dopo "exposed to"
        "Mice were exposed to the open field or the elevated plus maze for 5 min.",
        "Animals were exposed to a 12 h light/dark cycle or constant darkness.",
        # fornitore prima dell'alternativa
        "Peptide X synthesized by Example Peptides (Boston, MA) or vehicle was injected.",
    ],
)
def test_procedures_apparatus_and_suppliers_are_not_levels(tmp_path: Path, sentence: str) -> None:
    levels = {level.casefold() for level in _levels(_extract(tmp_path, sentence))}
    assert not levels & {
        "primary antibody",
        "blocking serum",
        "goat anti-rabbit igg",
        "proteinase k",
        "open field",
        "elevated plus maze",
        "light/dark cycle",
        "example peptides",
        "peptides",
    }


def test_generic_substance_nouns_need_a_control_or_a_singular_subject(tmp_path: Path) -> None:
    assert _levels(_extract(tmp_path, "Mice received either drug or vehicle.")) == [
        "drug",
        "vehicle",
    ]
    assert _levels(_extract(tmp_path, "The drug was administered in the drinking water.")) == [
        "drug"
    ]
    assert _levels(_extract(tmp_path, "Drugs were administered in the drinking water.")) == []
