"""Silver dai Metodi: estrazione JATS, validatori fail-closed, accordo e riconciliazione.

Tutti i testi sono inventati per il test.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from ntruth.training.fast_extract import FastTask
from ntruth.training.silver_methods import (
    UNIT_TYPES,
    agreement,
    containment_relations,
    counts_fingerprint,
    expand_units,
    methods_passages,
    methods_sections,
    normalize_final,
    normalize_quantities,
    normalize_unit_spans,
    numbers_in,
    reconcile,
    signals,
    silver_examples,
    unit_spans,
    validate_annotation,
)

TEXT = (
    "Twelve mice were housed four per cage. Brains were collected from the mice and "
    "30-um sections were cut. At least 100 cells per section were counted in 5 fields. "
    "Lysates (250 uL) were centrifuged at 3000 x g for 10 min."
)

JATS = f"""<article article-type="research-article"><body>
<sec><title>Introduction</title><p>{"Background words here. " * 20}</p></sec>
<sec sec-type="materials|methods"><title>Materials and methods</title>
  <sec><title>Animals</title><p>{TEXT} Cells were seeded at 2 x 10<sup>4</sup> per well
  <xref ref-type="bibr">[3]</xref>.<table-wrap><table><tr><td>999 rows</td></tr></table></table-wrap></p></sec>
  <sec><title>Ethics statement</title><p>{"Approved by the committee number 12. " * 10}</p></sec>
</sec></body></article>"""


def test_methods_passages_keep_text_and_drop_tables_and_ethics() -> None:
    root = ET.fromstring(JATS)
    passages = methods_passages("PMC1", methods_sections(root))
    assert len(passages) == 1
    passage = passages[0]
    assert passage.section_path == ("Materials and methods", "Animals")
    assert "999 rows" not in passage.text
    assert "2 x 10^4 per well [3]." in passage.text
    assert passage.passage_id.startswith("PMC1:")


def test_signals_see_counts_relations_and_quantities() -> None:
    sig = signals(TEXT)
    assert sig["counts"] >= 3 and sig["relations"] >= 2 and sig["quantities"] >= 2


def test_numbers_in_reads_digits_words_and_compounds() -> None:
    assert numbers_in("twenty-four mice") >= {20, 4, 24}
    assert numbers_in("in triplicate") == {3}
    assert numbers_in("n = 1,200 cells") == {1200}


def test_numbers_in_reads_space_grouped_thousands_and_their_prefixes() -> None:
    assert 81561 in numbers_in("81 561 cells")
    # "2 885 293T cells": 2 885 cells of the 293T line.
    assert {2885, 2885293} <= numbers_in("2 885 293 T cells")


def test_numbers_in_reads_compound_number_words() -> None:
    assert 120 in numbers_in("One hundred and twenty male rats")
    assert 2500 in numbers_in("two thousand five hundred cells")
    assert numbers_in("samples were triplicated") == {3}


def test_numbers_in_recognises_repeated_experiment_counts() -> None:
    assert numbers_in("experiments repeated twice") == {2}
    assert numbers_in("experiments repeated thrice") == {3}


def test_units_are_expanded_to_every_occurrence_in_text_order() -> None:
    units = expand_units(TEXT, {"mice": "Animal", "cage": "Cage", "sections": "Section_"})
    assert units == [
        ["mice", "Animal"],
        ["cage", "Cage"],
        ["mice", "Animal"],
        ["sections", "Section_"],
    ]


def test_valid_annotation_is_normalised_and_ordered() -> None:
    annotation = {
        "units": [["mice", "Animal"], ["cage", "Cage"]],
        "counts": [
            {
                "quote": "At least 100 cells",
                "n": 100,
                "low": None,
                "high": None,
                "quantifier": "LOWER_BOUND",
                "unit": "Cell",
            },
            {
                "quote": "Twelve mice",
                "n": 12,
                "low": None,
                "high": None,
                "quantifier": "EXACT",
                "unit": "Animal",
            },
        ],
        "relations": [["nested_in", "mice", "cage"], ["derived_from", "Brains", "mice"]],
        "quantities": [
            {"quantity": "250 uL", "unit": "uL", "entity": "Lysates", "property": ""},
            {"quantity": "30-um", "unit": "um", "entity": "sections", "property": ""},
        ],
        "skip": {},
    }
    value, report = validate_annotation(TEXT, annotation)
    assert report.ok, report.errors
    assert [c["n"] for c in value["counts"]] == [12, 100]
    assert [q["quantity"] for q in value["quantities"]] == ["30-um", "250 uL"]
    assert value["units"][0] == ["mice", "Animal"]


def test_validators_fail_closed_per_task() -> None:
    annotation = {
        "units": [["rabbits", "Animal"]],  # non nel testo
        "counts": [
            {
                "quote": "Twelve mice",
                "n": 13,  # numero non nella citazione
                "low": None,
                "high": None,
                "quantifier": "EXACT",
                "unit": "Animal",
            }
        ],
        "relations": [["contains", "cage", "mice"]],  # tipo non ammesso
        "quantities": [{"quantity": "10 min", "unit": "h", "entity": "", "property": ""}],
        "skip": {},
    }
    value, report = validate_annotation(TEXT, annotation)
    assert value == {}
    assert len(report.errors) == 4


def test_skip_removes_the_task_and_range_shape_is_enforced() -> None:
    bad_range = {
        "quote": "four per cage",
        "n": 4,
        "low": 3,
        "high": 5,
        "quantifier": "RANGE",
        "unit": "Animal",
    }
    value, report = validate_annotation(
        TEXT, {"units": [], "counts": [bad_range], "skip": {"relations": "unclear"}}
    )
    assert "relations" not in value and "counts" not in value
    assert value == {"units": []}  # quantities manca: errore, non lista vuota
    assert any("quantities: task mancante" in e for e in report.errors)
    partial, partial_report = validate_annotation(
        TEXT, {"relations": [["nested_in", "mice", "cage"]]}, require_all=False
    )
    assert partial_report.ok and set(partial) == {"relations"}


def test_unit_inventory_is_the_canonical_one() -> None:
    assert {"Animal", "Well", "HumanDonor", "Section_"} <= set(UNIT_TYPES)


def test_agreement_and_reconciliation() -> None:
    a = {"relations": [["nested_in", "mice", "cage"]], "units": [["mice", "Animal"]]}
    b = {"relations": [["nested_in", "Mice", "cage"]], "units": [["mice", "Cell"]]}
    assert agreement("relations", a["relations"], b["relations"])["exact"] == 1.0
    agreed, disputed = reconcile(a, b)
    assert agreed == {"relations": a["relations"]}
    assert set(disputed) == {"units"}


def test_silver_examples_use_existing_task_specs() -> None:
    passage = {
        "passage_id": "PMC1:abc",
        "pmcid": "PMC1",
        "text": TEXT,
        "split": "train",
        "leakage_group": "10.1/x",
        "licence": "CC BY 4.0",
        "stratum": "rodent_housing",
    }
    count = {"unit": "Animal", "quantifier": "EXACT", "n": 12, "low": None, "high": None}
    final = {
        "PMC1:abc": {
            "units": [["mice", "Animal"]],
            "counts": [{**count, "quote": "Twelve mice"}],
            "relations": [],
            "_resolution": {},
        }
    }
    examples = silver_examples([passage], final)
    assert [e.spec.task for e in examples] == [
        FastTask.ENTITIES,
        FastTask.COUNTS,
        FastTask.RELATIONS,
    ]
    assert examples[0].spec.entity_types == UNIT_TYPES
    assert examples[0].group_id == "silver_methods:10.1/x"
    # Chiavi nell'ordine del prompt, come P0 e B4, qualunque sia l'ordine nel file.
    assert examples[1].messages()[-1]["content"].startswith('[{"quote": "Twelve mice", "n": 12')
    assert examples[2].messages()[-1]["content"] == "[]"


def test_units_can_exclude_phrases_where_the_form_is_not_a_unit() -> None:
    text = "Plates were read on a plate reader. Each plate held 96 wells."
    value, report = validate_annotation(
        text,
        {
            "units": [["plate", "Plate", ["plate reader"]], ["Plates", "Plate"], ["wells", "Well"]],
            "counts": [],
            "relations": [],
            "quantities": [],
        },
    )
    assert report.ok, report.errors
    assert value["units"] == [["Plates", "Plate"], ["plate", "Plate"], ["wells", "Well"]]
    _, bad = validate_annotation(
        text,
        {
            "units": [["plate", "Plate", ["microscope"]]],
            "counts": [],
            "relations": [],
            "quantities": [],
        },
    )
    assert any("frase esclusa" in e for e in bad.errors)


def test_quantity_fields_keep_their_own_case_and_nearest_occurrence() -> None:
    # "μm" e "μM" nello stesso passaggio: l'unita resta quella della quantita,
    # l'entita e quella piu vicina e a parola intera ("TE", non "te" in "tested").
    text = (
        "Buffer at 10 μM was tested. Sections (40 μm) were cut in TE buffer; "
        "stimuli lasted 5 ms before MS analysis."
    )
    row = {
        "passage_id": "PMC1:a",
        "units": [],
        "counts": [],
        "relations": [],
        "skip": {},
        "quantities": [
            {"quantity": "10 μM", "unit": "μM", "entity": "Buffer", "property": ""},
            {"quantity": "40 μm", "unit": "μm", "entity": "te", "property": ""},
            {"quantity": "5 ms", "unit": "ms", "entity": "", "property": ""},
        ],
    }
    value, report = validate_annotation(text, row)
    assert report.ok, report.errors
    assert [(q["quantity"], q["unit"], q["entity"]) for q in value["quantities"]] == [
        ("10 μM", "μM", "Buffer"),
        ("40 μm", "μm", "TE"),
        ("5 ms", "ms", ""),
    ]


# ---------------------------------------------------------------------------
# Linee guida v1.3: fase dei conteggi e uniformazione
# ---------------------------------------------------------------------------


def _staged(quote: str, n: int, unit: str, stage: str) -> dict[str, object]:
    return {
        "quote": quote,
        "n": n,
        "low": None,
        "high": None,
        "quantifier": "EXACT",
        "unit": unit,
        "stage": stage,
    }


def test_counts_accept_a_stage_on_every_count_or_none() -> None:
    staged = [_staged("Twelve mice", 12, "Animal", "allocated")]
    value, report = validate_annotation(TEXT, {"counts": staged}, require_all=False)
    assert report.ok and value["counts"][0]["stage"] == "allocated"
    mixed = [
        *staged,
        {k: v for k, v in _staged("four per cage", 4, "Animal", "").items() if k != "stage"},
    ]
    _, report = validate_annotation(TEXT, {"counts": mixed}, require_all=False)
    assert not report.ok
    wrong = [_staged("Twelve mice", 12, "Animal", "enrolled")]
    _, report = validate_annotation(TEXT, {"counts": wrong}, require_all=False)
    assert any("fase ignota" in e for e in report.errors)


def test_stage_disagreement_is_a_dispute_and_fingerprint_ignores_stage() -> None:
    a = {"counts": [_staged("Twelve mice", 12, "Animal", "allocated")]}
    b = {"counts": [_staged("Twelve mice", 12, "Animal", "")]}
    _, disputed = reconcile(a, b)
    assert "counts" in disputed
    assert counts_fingerprint(a["counts"]) == counts_fingerprint(b["counts"])


def test_staged_counts_use_the_stage_prompt_even_when_empty() -> None:
    passage = {
        "passage_id": "PMC9:x",
        "pmcid": "PMC9",
        "text": TEXT,
        "split": "train",
        "leakage_group": "doi",
        "licence": "CC BY 4.0",
        "stratum": "s",
    }
    staged = {"counts": [_staged("Twelve mice", 12, "Animal", "treated")]}
    empty = {"counts": [], "_count_stages": True}
    plain = {"counts": []}
    for final, expected in ((staged, True), (empty, True), (plain, False)):
        (example,) = silver_examples([passage], {"PMC9:x": final})
        assert example.spec.count_stages is expected
    (example,) = silver_examples([passage], {"PMC9:x": staged})
    assert list(example.target[0]) == ["quote", "n", "low", "high", "quantifier", "unit", "stage"]


NORM_TEXT = (
    "Mouse brains were cut into tissue sections. HeLa cells were seeded at 5000 "
    "cells/well in 96 well plates. Cell viability was read on a plate reader. "
    "Cells were incubated for 24 h at 37 °C in the medium. Mice aged 8 weeks were used."
)


def test_unit_normalisation_applies_the_head_noun_rule() -> None:
    types = {
        "mouse": "Animal",
        "brains": "Tissue",
        "tissue": "Tissue",
        "sections": "Section_",
        "hela": "CellLine",
        "cells": "Cell",
        "cell": "Cell",
        "well": "Well",
        "plates": "Plate",
        "mice": "Animal",
    }
    spans = unit_spans(NORM_TEXT, types, {"cells": [], "well": []})
    trace: list[tuple[str, int, int]] = []
    kept, changes = normalize_unit_spans(NORM_TEXT, spans, trace)
    surfaces = [NORM_TEXT[s:e] for s, e, _ in kept]
    assert "Mouse" not in surfaces and "brains" in surfaces
    assert "tissue sections" in surfaces
    assert ("tissue sections", "Section_") in [(NORM_TEXT[s:e], t) for s, e, t in kept]
    assert "HeLa" in surfaces and surfaces.count("cells") == 1  # "HeLa cells" nomina la linea
    assert "plates" in surfaces
    assert "Cell" not in surfaces  # "Cell viability"
    assert changes["units:organism_modifier"] == 1
    assert changes["units:cell_line_name_only"] == 1
    assert changes["units:well_format"] == 1
    assert changes["units:two_noun_name"] == 1
    assert changes["units:modifier_of_non_unit"] == 1
    assert len(trace) == sum(changes.values())


def test_plural_or_each_blocks_two_noun_merge_and_containers_block_organism_rule() -> None:
    text = "From each dam milk was obtained. Growth of pups litters was followed."
    spans = unit_spans(
        text, {"dam": "Dam", "milk": "PrimarySample", "pups": "Animal", "litters": "Litter"}
    )
    kept, changes = normalize_unit_spans(text, spans)
    assert [text[s:e] for s, e, _ in kept] == ["dam", "milk", "pups", "litters"]
    assert not changes


def test_containment_from_per_and_slash() -> None:
    text = (
        "Mice were housed four mice per cage; 5000 cells/well were seeded. "
        "Males/females and images per animal per region; 20 mg liver/well."
    )
    types = {
        "mice": "Animal",
        "cage": "Cage",
        "cells": "Cell",
        "well": "Well",
        "males": "Animal",
        "females": "Animal",
        "images": "Image",
        "animal": "Animal",
        "region": "Tissue",
        "liver": "Tissue",
    }
    relations = containment_relations(text, unit_spans(text, types))
    assert relations == [
        ["nested_in", "mice", "cage"],
        ["nested_in", "cells", "well"],
        ["nested_in", "images", "animal"],
    ]


def test_step_parameters_lose_the_entity_but_ages_keep_it() -> None:
    quantities = [
        {"quantity": "24 h", "unit": "h", "entity": "Cells", "property": ""},
        {"quantity": "37 °C", "unit": "°C", "entity": "Cells", "property": ""},
        {"quantity": "8 weeks", "unit": "weeks", "entity": "Mice", "property": ""},
    ]
    out, changes = normalize_quantities(NORM_TEXT, quantities)
    assert [q["entity"] for q in out] == ["", "", "Mice"]
    assert changes == {
        "quantities:step_parameter_time": 1,
        "quantities:step_parameter_temperature": 1,
    }


def test_normalize_final_needs_matching_raw_units() -> None:
    raw = [["mice", "Animal"], ["cage", "Cage"]]
    text = "Mice were housed four mice per cage."
    record = {
        "units": [["Mice", "Animal"], ["mice", "Animal"], ["cage", "Cage"]],
        "relations": [],
    }
    out, changes = normalize_final(text, record, raw)
    assert out["relations"] == [["nested_in", "mice", "cage"]]
    assert changes["relations:per_containment"] == 1
    # Forme che non riproducono le unita finali: unita e relazioni restano come sono.
    out, changes = normalize_final(text, record, [["rats", "Animal"]])
    assert out == record and not changes


def test_repeated_identical_quantities_anchor_to_successive_occurrences() -> None:
    text = "Sections were stained 1:200, then washed, then stained again 1:200 for 2 h."
    quantities = [
        {"quantity": "1:200", "unit": "", "entity": "", "property": ""},
        {"quantity": "1:200", "unit": "", "entity": "", "property": ""},
        {"quantity": "2 h", "unit": "h", "entity": "", "property": ""},
    ]
    value, report = validate_annotation(text, {"quantities": quantities}, require_all=False)
    assert report.ok
    assert [q["quantity"] for q in value["quantities"]] == ["1:200", "1:200", "2 h"]


def test_v14_quantity_rules() -> None:
    text = (
        "Rats (n = 6) aged between 6 and 8 weeks were used; 10 dams were 12 weeks old. "
        "Samples were diluted 10-fold on day 3 and imaged at \N{MULTIPLICATION SIGN}400."
    )
    quantities = [
        {"quantity": "n = 6", "unit": "", "entity": "Rats", "property": ""},
        {"quantity": "between 6 and 8 weeks", "unit": "weeks", "entity": "Rats", "property": ""},
        {"quantity": "10 dams", "unit": "dams", "entity": "", "property": ""},
        {"quantity": "12 weeks", "unit": "weeks", "entity": "dams", "property": ""},
        {"quantity": "10-fold", "unit": "-fold", "entity": "Samples", "property": ""},
        {"quantity": "day 3", "unit": "day", "entity": "", "property": ""},
        {
            "quantity": "\N{MULTIPLICATION SIGN}400",
            "unit": "\N{MULTIPLICATION SIGN}",
            "entity": "",
            "property": "magnification",
        },
    ]
    out, changes = normalize_quantities(text, quantities)
    assert [(q["quantity"], q["unit"], q["entity"]) for q in out] == [
        ("n = 6", "", ""),
        ("6 and 8 weeks", "weeks", "Rats"),
        ("10 dams", "dams", ""),
        ("12 weeks old", "weeks old", "dams"),
        ("10-fold", "fold", "Samples"),
        ("day 3", "", ""),
        ("\N{MULTIPLICATION SIGN}400", "", ""),
    ]
    assert changes == {
        "quantities:n_notation": 1,
        "quantities:between_outside": 1,
        "quantities:age_old": 1,
        "quantities:unit_hyphen": 1,
        "quantities:unit_before_number": 2,
    }
    # Quantita gia uniformate: nessuna modifica.
    again, changes = normalize_quantities(text, out)
    assert again == out and not changes


def test_v15_comparator_after_the_number_is_not_the_unit() -> None:
    text = "Cells with three or more nuclei and 5% or more debris; 3 or more wells."
    quantities = [
        {
            "quantity": "three or more nuclei",
            "unit": "or more nuclei",
            "entity": "",
            "property": "",
        },
        {"quantity": "5% or more", "unit": "%", "entity": "", "property": ""},
        {"quantity": "3 or more", "unit": "or more", "entity": "", "property": ""},
    ]
    out, changes = normalize_quantities(text, quantities)
    assert [(q["quantity"], q["unit"]) for q in out] == [
        ("three or more nuclei", "nuclei"),
        ("5% or more", "%"),
        ("3 or more", ""),
    ]
    assert changes == {"quantities:comparator_after_number": 2}
    again, changes = normalize_quantities(text, out)
    assert again == out and not changes


def test_v14_possessive_unit_occurrence_is_a_modifier() -> None:
    text = "The dams' weight was recorded. Each dam was housed with the male's litter."
    types = {"dams": "Dam", "dam": "Dam", "male": "Animal", "litter": "Litter"}
    spans = unit_spans(text, types)
    out, changes = normalize_unit_spans(text, spans)
    assert [text[s:e] for s, e, _ in out] == ["dam", "litter"]
    assert changes == {"units:possessive_modifier": 2}
    # Un apostrofo di chiusura dopo un plurale non e un possessivo.
    quoted = "The animals were labelled 'controls'."
    spans = unit_spans(quoted, {"animals": "Animal", "controls": "Animal"})
    out, changes = normalize_unit_spans(quoted, spans)
    assert len(out) == 2 and not changes


def test_v14_counts_accept_an_empty_unit_only_with_stages() -> None:
    count = _staged("in triplicate", 3, "", "")
    count["quote"] = "At least 100 cells"
    count.update(n=100, quantifier="LOWER_BOUND")
    value, report = validate_annotation(TEXT, {"counts": [count]}, require_all=False)
    assert report.ok and value["counts"][0]["unit"] == ""
    unstaged = {k: v for k, v in count.items() if k != "stage"}
    _, report = validate_annotation(TEXT, {"counts": [unstaged]}, require_all=False)
    assert any("fuori inventario" in e for e in report.errors)


def test_v14_records_use_the_abstaining_count_prompt() -> None:
    from ntruth.training.constrained import Array, Enum, Object, schema_for
    from ntruth.training.fast_extract import spec_from_dict, task_instruction
    from ntruth.training.silver_methods import COUNT_STAGE_SPEC, COUNT_V14_SPEC

    passage = {
        "passage_id": "PMC9:x",
        "pmcid": "PMC9",
        "text": TEXT,
        "split": "train",
        "leakage_group": "doi",
        "licence": "CC BY 4.0",
        "stratum": "s",
    }
    counts = [_staged("Twelve mice", 12, "Animal", "treated")]
    (v13,) = silver_examples([passage], {"PMC9:x": {"counts": counts}})
    (v14,) = silver_examples([passage], {"PMC9:x": {"counts": counts, "_guidelines": "1.4"}})
    (v15,) = silver_examples([passage], {"PMC9:x": {"counts": counts, "_guidelines": "1.5"}})
    (empty,) = silver_examples(
        [passage], {"PMC9:x": {"counts": [], "_count_stages": True, "_guidelines": "1.4"}}
    )
    assert v13.spec == COUNT_STAGE_SPEC
    assert v14.spec == v15.spec == empty.spec == COUNT_V14_SPEC
    clause = "does not say what is counted"
    assert clause not in task_instruction(COUNT_STAGE_SPEC)
    assert clause in task_instruction(COUNT_V14_SPEC)
    assert spec_from_dict(COUNT_V14_SPEC.to_dict()) == COUNT_V14_SPEC
    assert "count_unit_optional" not in COUNT_STAGE_SPEC.to_dict()
    for spec, allowed in ((COUNT_V14_SPEC, True), (COUNT_STAGE_SPEC, False)):
        schema = schema_for(spec, UNIT_TYPES)
        assert isinstance(schema, Array) and isinstance(schema.item, Object)
        unit_schema = dict(schema.item.fields)["unit"]
        assert isinstance(unit_schema, Enum) and ("" in unit_schema.values) is allowed


def test_v14_means_with_spread_or_decimals_are_not_counts() -> None:
    from ntruth.training.silver_methods import normalize_counts

    counts = [
        _staged("53.8 \N{PLUS-MINUS SIGN} 3.6 nuclei per mouse", 53, "Object", ""),
        _staged("an average of 12.4 cells", 12, "Cell", ""),
        _staged("an average of 9 fields", 9, "Field", ""),
        _staged("nine 96.96 chips", 9, "", ""),
    ]
    kept, changes = normalize_counts(counts)
    assert [c["quote"] for c in kept] == ["an average of 9 fields", "nine 96.96 chips"]
    assert changes == {"counts:mean_not_count": 2}
