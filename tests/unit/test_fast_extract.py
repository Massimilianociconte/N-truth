"""Estrattore rapido: prompt condiviso, parsing, metriche e adattatori delle fonti."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ntruth.training.fast_extract import (
    COUNT_STAGES,
    SYSTEM_PROMPT,
    FastTask,
    TaskScore,
    TaskSpec,
    build_messages,
    composite_score,
    kendall_tau,
    locate,
    mention_in_text,
    parse_output,
    score_example,
    spec_from_dict,
    task_instruction,
)
from ntruth.training.fast_sources import (
    UNIT_TYPES,
    b4_examples,
    detokenize,
    gold_integrity,
    measeval_examples,
    mention_cuts_words,
    mentions_to_token_tags,
    p0_examples,
    parse_brat,
    parse_p0_text,
    sourcedata_items,
    tidy_span,
    wlp_examples,
    xwlp_examples,
)
from ntruth.training.span_tags import span_report

ENTITY_SPEC = TaskSpec(FastTask.ENTITIES, entity_types=("GENEPROD", "CELL_LINE"))


def test_passage_comes_before_the_task_so_tasks_share_a_prefix() -> None:
    text = "HeLa cells expressed p53."
    first = build_messages(text, ENTITY_SPEC)
    second = build_messages(text, TaskSpec(FastTask.COUNTS))
    assert first[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert first[1]["content"].startswith(f"<passage>\n{text}\n</passage>")
    common = len(f"<passage>\n{text}\n</passage>\n\nTask: ")
    assert first[1]["content"][:common] == second[1]["content"][:common]
    assert task_instruction(ENTITY_SPEC) == task_instruction(ENTITY_SPEC)
    general = TaskSpec(FastTask.GENERAL, instruction="Extract all chemicals.")
    assert build_messages("", general)[1]["content"] == "Extract all chemicals."


def test_unit_inventory_is_the_ontology_not_the_answer() -> None:
    spec = TaskSpec(FastTask.ENTITIES, entity_types=UNIT_TYPES)
    instruction = task_instruction(spec)
    assert "Animal" in instruction and "Well" in instruction and "Cage" in instruction
    assert len(UNIT_TYPES) > 20


def test_parse_output_takes_the_first_json_value() -> None:
    assert parse_output('Here: [["p53", "GENEPROD"]] done') == [["p53", "GENEPROD"]]
    assert parse_output('{"a": 1} trailing') == {"a": 1}
    assert parse_output("no json") is None
    assert parse_output("[unclosed") is None


def test_locate_and_mention_checks_normalize_spaces_and_case() -> None:
    text = "Cells were   plated in 96-well plates."
    assert mention_in_text("96-well  PLATES", text)
    assert locate("96-well plates", text) == (23, 37)
    assert not mention_in_text("384-well plates", text)


def test_entity_scoring_counts_occurrences_and_flags_invented_mentions() -> None:
    score = TaskScore()
    text = "p53 and HeLa; p53 again."
    gold = [["p53", "GENEPROD"], ["HeLa", "CELL_LINE"], ["p53", "GENEPROD"]]
    raw = json.dumps([["p53", "GENEPROD"], ["HeLa", "CELL_LINE"], ["MDM2", "GENEPROD"]])
    score_example(score, ENTITY_SPEC, text, gold, raw)
    report = score.as_dict()
    assert report["main"]["precision"] == pytest.approx(2 / 3)
    assert report["main"]["recall"] == pytest.approx(2 / 3)
    assert report["unsupported_mention_rate"] == pytest.approx(1 / 3)
    set_score = TaskScore()
    score_example(set_score, ENTITY_SPEC, text, gold, raw, set_scoring=True)
    assert set_score.main.gold == 2


def test_event_order_is_measured_on_matched_actions() -> None:
    spec = TaskSpec(FastTask.EVENTS, event_fields=("objects",))
    gold = [
        {"action": "Add", "objects": ["buffer"]},
        {"action": "Mix", "objects": []},
        {"action": "Spin", "objects": ["tube"]},
    ]
    reversed_order = list(reversed(gold))
    score = TaskScore()
    score_example(score, spec, "Add buffer. Mix. Spin tube.", gold, json.dumps(reversed_order))
    report = score.as_dict()
    assert report["main"]["f1"] == 1.0
    assert report["event_order_tau"] == -1.0
    assert report["detail"]["objects"]["f1"] == 1.0
    assert kendall_tau([0, 1, 2]) == 1.0


def test_counts_compare_value_quantifier_and_unit() -> None:
    gold = [
        {
            "quote": "n = 8 wells",
            "n": 8,
            "low": None,
            "high": None,
            "quantifier": "EXACT",
            "unit": "Well",
        }
    ]
    wrong_unit = [{**gold[0], "unit": "Plate"}]
    score = TaskScore()
    score_example(score, TaskSpec(FastTask.COUNTS), "n = 8 wells", gold, json.dumps(wrong_unit))
    report = score.as_dict()
    assert report["main"]["f1"] == 0.0
    assert report["detail"]["value_and_quantifier"]["f1"] == 1.0


def test_count_stages_extend_the_prompt_and_score_without_changing_e18_specs() -> None:
    plain = TaskSpec(FastTask.COUNTS)
    staged = TaskSpec(FastTask.COUNTS, count_stages=True)
    # Senza fase il record resta quello di E18 (nessuna chiave nuova).
    assert "count_stages" not in plain.to_dict()
    assert spec_from_dict(staged.to_dict()) == staged
    assert "stage" not in task_instruction(plain)
    instruction = task_instruction(staged)
    for stage in COUNT_STAGES:
        assert f"- {stage}:" in instruction
    gold = [
        {
            "quote": "n = 8 mice",
            "n": 8,
            "low": None,
            "high": None,
            "quantifier": "EXACT",
            "unit": "Animal",
            "stage": "allocated",
        }
    ]
    other_stage = [{**gold[0], "stage": "analyzed"}]
    score = TaskScore()
    score_example(score, staged, "n = 8 mice", gold, json.dumps(other_stage))
    report = score.as_dict()
    assert report["main"]["f1"] == 1.0
    assert report["detail"]["with_stage"]["f1"] == 0.0


def test_composite_weights_decisive_tasks_and_folds_event_order() -> None:
    per_task = {
        "counts": {"examples": 1, "main": {"f1": 1.0}},
        "events": {"examples": 1, "main": {"f1": 1.0}, "event_order_tau": -1.0},
    }
    # counts 0.25 * 1 + events 0.20 * (1 + 0) / 2, normalizzati sui pesi presenti.
    assert composite_score(per_task) == pytest.approx((0.25 + 0.10) / 0.45)


def test_detokenize_is_natural_and_round_trips_to_the_original_tokens() -> None:
    tokens = ["n", "=", "3", "(", "384", "-", "well", "plates", ")", ";", "p53", "levels", "."]
    entity = ["O", "O", "O", "O", "O", "O", "O", "O", "O", "O", "B-GENEPROD", "O", "O"]
    role = ["O"] * 10 + ["B-MEASURED_VAR", "O", "O"]
    text, spans = detokenize(tokens)
    assert text == "n = 3 (384-well plates); p53 levels."
    items = sourcedata_items(tokens, entity, role, spans, text)
    assert items == [["p53", "GENEPROD", "M"]]
    back_entity, back_role = mentions_to_token_tags(items, text, spans)
    assert span_report([entity], [back_entity]).micro.f1 == 1.0
    assert back_role == role


def _write_brat(root: Path) -> None:
    folder = root / "train_data" / "Standoff_Format"
    folder.mkdir(parents=True)
    text = "Add 250 ul buffer to the tube.\nCentrifuge for 5 min.\nMix gently."
    (folder / "protocol_1.txt").write_text(text)
    ann = [
        "T1\tAction 0 3\tAdd",
        "T2\tAmount 4 10\t250 ul",
        "T3\tReagent 11 17\tbuffer",
        "T4\tLocation 25 29\ttube",
        "T5\tAction 31 41\tCentrifuge",
        "T6\tTime 46 51\t5 min",
        "T7\tAction 53 56\tMix",
        "E1\tAction:T1 Acts-on:T3 Site:T4",
        "E2\tAction:T5 ",
        "R1\tMeasure Arg1:T3 Arg2:T2",
        "R2\tSetting Arg1:E2 Arg2:T6",
    ]
    (folder / "protocol_1.ann").write_text("\n".join(ann) + "\n")


def test_wlp_events_quantities_and_the_complete_supervision_rule(tmp_path: Path) -> None:
    _write_brat(tmp_path)
    examples = list(wlp_examples(tmp_path, "train_data", "train", max_lines=8))
    tasks = {example.spec.task: example for example in examples}
    # "Mix" e annotata come azione senza evento: niente task passi in questa finestra.
    assert FastTask.EVENTS not in tasks
    assert tasks[FastTask.QUANTITIES].target == [
        {"quantity": "250 ul", "unit": "ul", "entity": "buffer", "property": ""}
    ]
    assert [e[1] for e in tasks[FastTask.ENTITIES].target] == ["REAGENT", "CONTAINER"]
    two_lines = list(wlp_examples(tmp_path, "train_data", "train", max_lines=2))
    events = next(e for e in two_lines if e.spec.task is FastTask.EVENTS)
    assert events.target[0]["objects"] == ["buffer"] and events.target[0]["site"] == "tube"
    assert events.target[1]["settings"] == ["5 min"]


def test_xwlp_orders_steps_by_execution_not_by_text(tmp_path: Path) -> None:
    folder = tmp_path / "7"
    folder.mkdir()
    sentences = ["Before spinning, add buffer.", "Spin the tube."]
    text = "\n".join(sentences)
    nodes = [
        {
            "id": "op_1",
            "data": {
                "name": "op_1",
                "type": "spin_op",
                "parent_type": "op",
                "spans": [16, 25],
                "inputs": {"a": "loc_1"},
                "step": 2,
            },
        },
        {
            "id": "op_2",
            "data": {
                "name": "op_2",
                "type": "transfer_op",
                "parent_type": "op",
                "spans": [17 + 10, 30],
                "inputs": {"a": "rg_1"},
                "step": 1,
            },
        },
        {
            "id": "rg_1",
            "data": {"name": "rg_1", "type": "rg", "parent_type": "obj", "spans": [21, 27]},
        },
        {
            "id": "loc_1",
            "data": {
                "name": "loc_1",
                "type": "loc",
                "parent_type": "obj",
                "spans": [text.index("tube"), text.index("tube") + 4],
            },
        },
    ]
    nodes[1]["data"]["spans"] = [text.index("add"), text.index("add") + 3]
    nodes[0]["data"]["spans"] = [text.index("Spin"), text.index("Spin") + 4]
    nodes[2]["data"]["spans"] = [text.index("buffer"), text.index("buffer") + 6]
    graph = {"graph": {"sentences": sentences}, "nodes": nodes, "links": []}
    (folder / "proto_7.peg").write_text(json.dumps(graph))
    events = next(
        e
        for e in xwlp_examples(tmp_path, {"protocol_7": "train"})
        if e.spec.task is FastTask.EVENTS
    )
    assert [(e["action"], e["type"]) for e in events.target] == [
        ("add", "transfer"),
        ("Spin", "spin"),
    ]
    assert events.target[1]["objects"] == ["tube"]


def _span(text: str, piece: str) -> tuple[int, int]:
    start = text.index(piece)
    return start, start + len(piece)


def test_tidy_span_drops_edge_spaces_and_repairs_one_or_two_lost_letters() -> None:
    text = "Resuspend the cell pellet in lysate buffer\xa0and 10mM Tetracycline."
    start, end = _span(text, "cell pelle")
    assert text[slice(*tidy_span(text, start, end))] == "cell pellet"
    start, end = _span(text, "ysate")
    assert text[slice(*tidy_span(text, start, end))] == "lysate"
    start, end = _span(text, "buffer\xa0")
    assert text[slice(*tidy_span(text, start, end))] == "buffer"
    # Oltre due lettere lo span resta com'e; cifre e lettere sono parole diverse.
    start, end = _span(text, "Tet")
    assert text[slice(*tidy_span(text, start, end))] == "Tet"
    start, end = _span(text, "mM")
    assert text[slice(*tidy_span(text, start, end))] == "mM"


def test_brat_spans_are_tidied() -> None:
    text = "Add the supernatant to the tube. "
    start, end = _span(text, "upernatant ")
    doc = parse_brat(text, f"T1\tReagent {start} {end}\tupernatant \n")
    assert doc.spans["T1"][3] == "supernatant"


def _xwlp_graph(sentences: list[str], nodes: dict[str, dict]) -> dict:
    """Grafo X-WLP minimo: un passo, un reagente, un contenitore, una relazione."""

    base = {
        "op_1": {"type": "transfer_op", "parent_type": "op", "inputs": {"a": "rg_1"}, "step": 1},
        "rg_1": {"type": "rg", "parent_type": "obj"},
        "loc_1": {"type": "loc", "parent_type": "obj"},
    }
    graph_nodes = [
        {"id": node_id, "data": {"name": node_id, **base[node_id], **nodes[node_id]}}
        for node_id in base
    ]
    graph_nodes.append(
        {
            "id": "rel_1",
            "data": {"name": "rel_1", "type": "located_at", "inputs": {"a": "rg_1", "b": "loc_1"}},
        }
    )
    return {"graph": {"sentences": sentences}, "nodes": graph_nodes, "links": []}


# Il protocollo WLP originale ha uno spazio finale nella prima riga; le frasi del
# grafo no, ma gli offset in caratteri contano quello spazio.
_ORIGINAL = "Phenol extraction. \nAdd Reagent I to the tube."
_SENTENCES = ["Phenol extraction.", "Add Reagent I to the tube."]


def test_xwlp_spans_follow_the_words_not_the_shifted_offsets(tmp_path: Path) -> None:
    nodes = {
        "op_1": {
            "spans": list(_span(_ORIGINAL, "Add")),
            "word_spans": [[1, 0]],
            "display_name": "Add",
        },
        "rg_1": {
            "spans": list(_span(_ORIGINAL, "Reagent I")),
            "word_spans": [[1, 1], [1, 2]],
            "display_name": "Reagent I",
        },
        "loc_1": {
            "spans": list(_span(_ORIGINAL, "tube")),
            "word_spans": [[1, 5]],
            "display_name": "tube",
        },
    }
    joined = "\n".join(_SENTENCES)
    assert joined[slice(*nodes["rg_1"]["spans"])] == "eagent I "
    folder = tmp_path / "7"
    folder.mkdir()
    (folder / "proto_7.peg").write_text(json.dumps(_xwlp_graph(_SENTENCES, nodes)))
    stats: dict[str, int] = {}
    examples = list(xwlp_examples(tmp_path, {"protocol_7": "train"}, stats=stats))
    events = next(e for e in examples if e.spec.task is FastTask.EVENTS)
    relations = next(e for e in examples if e.spec.task is FastTask.RELATIONS)
    assert events.target[0]["action"] == "Add" and events.target[0]["objects"] == ["Reagent I"]
    # "tube." nella frase: il nome del nodo toglie il punto.
    assert relations.target == [["located_in", "Reagent I", "tube"]]
    assert stats["spans_misaligned"] == 0 and stats["windows"] == 1


def test_xwlp_window_with_a_misaligned_node_leaves_the_build(tmp_path: Path) -> None:
    nodes = {
        "op_1": {
            "spans": list(_span(_ORIGINAL, "Add")),
            "word_spans": [[1, 0]],
            "display_name": "Add",
        },
        # Parole sbagliate, offset spostato e nome assente: il nodo non si ancora.
        "rg_1": {
            "spans": list(_span(_ORIGINAL, "Reagent I")),
            "word_spans": [[1, 3]],
            "display_name": "Reagent II",
        },
        "loc_1": {
            "spans": list(_span(_ORIGINAL, "tube")),
            "word_spans": [[1, 5]],
            "display_name": "tube",
        },
    }
    folder = tmp_path / "7"
    folder.mkdir()
    (folder / "proto_7.peg").write_text(json.dumps(_xwlp_graph(_SENTENCES, nodes)))
    stats: dict[str, int] = {}
    assert list(xwlp_examples(tmp_path, {"protocol_7": "train"}, stats=stats)) == []
    assert stats["spans_misaligned"] == 1 and stats["windows_dropped_misaligned"] == 1


def test_xwlp_node_found_by_its_name_near_the_shifted_offset() -> None:
    from ntruth.training.fast_sources import xwlp_node_spans

    # Altra segmentazione delle frasi: le parole non tornano, il nome si (una volta,
    # poco prima dell'offset spostato dagli spazi in piu dell'originale).
    nodes = {
        "rg_1": {
            "spans": list(_span(_ORIGINAL, "Reagent I")),
            "word_spans": [[0, 0]],
            "display_name": "Reagent I",
        }
    }
    text, spans, misaligned = xwlp_node_spans(_SENTENCES, nodes)
    assert text[slice(*spans["rg_1"])] == "Reagent I" and not misaligned
    # Due occorrenze nella finestra: ambiguo, il nodo resta disallineato.
    twice = ["Phenol extraction.", "Reagent I, Reagent I to the tube."]
    _, _, misaligned = xwlp_node_spans(twice, nodes)
    assert misaligned == {"rg_1"}


def test_gold_integrity_counts_mentions_that_are_pieces_of_words() -> None:
    spec = TaskSpec(FastTask.RELATIONS, relation_types=("located_in", "part_of"))
    from ntruth.training.fast_extract import FastExample

    example = FastExample(
        example_id="x:1",
        source="xwlp",
        split="dev",
        group_id="g",
        text="Add Reagent I to the tube.",
        spec=spec,
        target=[["located_in", "eagent I", "ube"], ["located_in", "Reagent I", "flask"]],
        licence="MIT",
    )
    assert mention_cuts_words("ube", example.text) and not mention_cuts_words("tube", example.text)
    assert gold_integrity([example]) == {
        "xwlp/relations": {"mentions": 4, "not_in_text": 1, "cut_words": 2}
    }


def test_measeval_links_entity_through_property(tmp_path: Path) -> None:
    text = "The mean body weight of the mice was 25 g."
    spans = [
        {
            "span_id": "T1",
            "label": "Quantity",
            "start": 37,
            "end": 41,
            "text": "25 g",
            "source_metadata": {"attributes": {"unit": "g"}},
        },
        {
            "span_id": "T2",
            "label": "MeasuredProperty",
            "start": 9,
            "end": 20,
            "text": "body weight",
        },
        {"span_id": "T3", "label": "MeasuredEntity", "start": 28, "end": 32, "text": "mice"},
    ]
    relations = [
        {"relation_type": "HasQuantity", "source_span_id": "T2", "target_span_id": "T1"},
        {"relation_type": "HasProperty", "source_span_id": "T3", "target_span_id": "T2"},
    ]
    row = {
        "record_id": "r1",
        "split": {"group_id": "doc-1"},
        "payload": {"text": text, "spans": repr(spans), "relations": repr(relations)},
    }
    (tmp_path / "train").mkdir()
    (tmp_path / "train" / "records.jsonl").write_text(json.dumps(row) + "\n")
    example = next(measeval_examples(tmp_path, "train"))
    assert example.target == [
        {"quantity": "25 g", "unit": "g", "entity": "mice", "property": "body weight"}
    ]


def test_p0_templates_parse_and_units_follow_the_text() -> None:
    parsed = parse_p0_text(
        "We used mice for the experiment. n = 9 mice. Each ROI was nested within a image."
    )
    assert [item["kind"] for item in parsed] == ["entity", "count_exact", "nested_in"]
    records = [
        {
            "record_id": "r1",
            "split": "train",
            "family_id": "fam-1",
            "source_text": "We used mice for the experiment. mice were housed in cages. n = 9 mice.",
            "target": {
                "entities": [
                    {"label": "mice", "node_type": "Animal"},
                    {"label": "cages", "node_type": "Cage"},
                ]
            },
        }
    ]
    # La frase sulle gabbie non e un template: il testo viene scartato e contato.
    examples, stats = p0_examples(records)
    assert stats["unparsed_texts"] == 1 and not examples
    records[0]["source_text"] = "We used mice for the experiment. cages were collected. n = 9 mice."
    examples, stats = p0_examples(records)
    by_task = {e.spec.task: e for e in examples}
    assert by_task[FastTask.COUNTS].target[0]["unit"] == "Animal"
    assert by_task[FastTask.ENTITIES].target == [
        ["mice", "Animal"],
        ["cages", "Cage"],
        ["mice", "Animal"],
    ]
    assert by_task[FastTask.ENTITIES].spec.entity_types == UNIT_TYPES


def test_b4_cases_become_development_examples_only(tmp_path: Path) -> None:
    case = {
        "case_id": "c1",
        "split": "eval",
        "kind": "entity_count",
        "source_text": "n = 8 wells were nested in plates.",
        "gold": {
            "evidence_spans": [{"evidence_id": "e1", "text": "n = 8 wells"}],
            "candidate_nodes": [
                {"node_id": "w", "label": "wells", "node_type": {"value": "Well"}},
                {"node_id": "p", "label": "plates", "node_type": {"value": "Plate"}},
            ],
            "counts": [
                {
                    "evidence_ids": ["e1"],
                    "value": 8,
                    "quantifier": "EXACT",
                    "unit_type": {"value": "Well"},
                }
            ],
            "candidate_edges": [
                {"source_id": "w", "target_id": "p", "relation_type": {"value": "nested_in"}}
            ],
        },
    }
    demo = {**case, "case_id": "d1", "split": "demo"}
    path = tmp_path / "cases.jsonl"
    path.write_text(json.dumps(case) + "\n" + json.dumps(demo) + "\n")
    examples = list(b4_examples(path))
    assert {e.split for e in examples} == {"validation"}
    by_task = {e.spec.task: e for e in examples}
    assert by_task[FastTask.RELATIONS].target == [["nested_in", "wells", "plates"]]
    assert by_task[FastTask.COUNTS].target[0]["unit"] == "Well"
    assert by_task[FastTask.ENTITIES].metadata["set_scoring"] is True
