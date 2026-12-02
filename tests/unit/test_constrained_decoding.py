"""Decodifica vincolata dell'estrattore rapido: schemi, parser incrementale, scelta del token.

Testi e vocabolari inventati per il test; nessun modello caricato.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ntruth.training.constrained import (
    Array,
    ConstrainedDecoder,
    Copy,
    DecoderFactory,
    Enum,
    IntOrNull,
    JsonPrefix,
    Object,
    Tuple,
    _byte_decoder,
    _split_utf8,
    schema_for,
    token_bytes,
)
from ntruth.training.fast_extract import FastTask, TaskSpec, serialize_target

TEXT = "Twelve mice were housed four per cage. Brains (250 µL) were collected at 4 °C."
UNITS = ("Animal", "Cage", "Tissue")


def _accepts(schema: object, text: str, output: str) -> bool:
    parser = JsonPrefix(schema, text)  # type: ignore[arg-type]
    return parser.feed(output) and parser.complete


def test_gold_shaped_outputs_are_accepted_for_every_task() -> None:
    counts = TaskSpec(FastTask.COUNTS, count_stages=True)
    target = [
        {
            "quote": "Twelve mice",
            "n": 12,
            "low": None,
            "high": None,
            "quantifier": "EXACT",
            "unit": "Animal",
            "stage": "",
        }
    ]
    assert _accepts(schema_for(counts, UNITS), TEXT, serialize_target(target))
    relations = TaskSpec(FastTask.RELATIONS, relation_types=("nested_in", "derived_from"))
    assert _accepts(schema_for(relations, UNITS), TEXT, '[["nested_in", "mice", "cage"]]')
    quantities = TaskSpec(FastTask.QUANTITIES)
    output = serialize_target(
        [{"quantity": "250 µL", "unit": "µL", "entity": "Brains", "property": ""}]
    )
    assert _accepts(schema_for(quantities, UNITS), TEXT, output)
    entities = TaskSpec(FastTask.ENTITIES, entity_types=UNITS)
    assert _accepts(schema_for(entities, UNITS), TEXT, '[["mice", "Animal"], ["cage", "Cage"]]')
    events = TaskSpec(FastTask.EVENTS, event_fields=("objects", "site"), event_typed=True)
    output = '[{"action": "collected", "type": "remove", "objects": ["Brains"], "site": ""}]'
    assert _accepts(schema_for(events, UNITS), TEXT, output)
    assert _accepts(schema_for(counts, UNITS), TEXT, "  []\n")


def test_general_task_is_not_constrained() -> None:
    assert schema_for(TaskSpec(FastTask.GENERAL, instruction="x"), UNITS) is None


@pytest.mark.parametrize(
    "output",
    [
        '[["nested_in", "rats", "cage"]]',  # menzione inventata
        '[["contains", "mice", "cage"]]',  # relazione fuori vocabolario
        '[["nested_in", "mice"]]',  # tupla corta
        '[["nested_in", "mice", "cage"],]',  # virgola finale
        '[["nested_in", "mice", "cage"]] extra',  # testo dopo il JSON
        '{"nested_in": 1}',  # forma sbagliata
    ],
)
def test_invalid_relation_outputs_are_rejected(output: str) -> None:
    schema = schema_for(TaskSpec(FastTask.RELATIONS, relation_types=("nested_in",)), UNITS)
    assert not _accepts(schema, TEXT, output)


def test_object_keys_follow_the_prompt_order_and_numbers_are_integers() -> None:
    schema = Array(Object((("quote", Copy()), ("n", IntOrNull()))))
    assert _accepts(schema, TEXT, '[{"quote": "four per cage", "n": 4}]')
    assert _accepts(schema, TEXT, '[{"quote": "four", "n": null}]')
    assert not _accepts(schema, TEXT, '[{"n": 4, "quote": "four"}]')
    assert not _accepts(schema, TEXT, '[{"quote": "four", "n": 4.5}]')
    assert not _accepts(schema, TEXT, '[{"quote": "four", "n": 04}]')


def test_copied_strings_follow_metric_normalisation() -> None:
    schema = Array(Tuple((Copy(), Enum(("Animal",)))))
    # Maiuscole e spazi multipli tollerati come in ``mention_in_text``.
    assert _accepts(schema, TEXT, '[["TWELVE   mice", "Animal"]]')
    # Gli escape JSON vengono decodificati prima del confronto.
    assert _accepts(schema, TEXT, '[["250 \\u00b5L", "Animal"]]')
    # casefold rende uguali segno micro e mu greca, come nella metrica.
    assert _accepts(schema, TEXT, '[["250 \\u03bcL", "Animal"]]')
    assert not _accepts(schema, TEXT, '[["250 mL", "Animal"]]')


def test_prefixes_are_accepted_while_incomplete() -> None:
    parser = JsonPrefix(Array(Tuple((Copy(), Enum(("Animal", "Cage"))))), TEXT)
    assert parser.feed('[["mic')
    assert not parser.complete
    assert parser.clone().feed('e", "Ca')
    assert not parser.clone().feed('e", "Do')


def test_split_utf8_keeps_partial_characters_pending() -> None:
    micro = "µ".encode()
    assert _split_utf8(b"ab" + micro[:1]) == ("ab", micro[:1])
    assert _split_utf8(micro) == ("µ", b"")
    assert _split_utf8(b"\xff") is None


def test_byte_decoder_is_the_gpt2_inverse_table() -> None:
    decoder = _byte_decoder()
    assert len(decoder) == 256
    assert decoder["Ġ"] == ord(" ") and decoder["a"] == ord("a")


def _tokenizer(tmp_path: Path, pieces: list[str]) -> Path:
    path = tmp_path / "tokenizer.json"
    vocab = {piece: index for index, piece in enumerate(pieces)}
    path.write_text(
        json.dumps(
            {
                "model": {"type": "BPE", "vocab": vocab},
                "added_tokens": [{"id": 0, "content": "</s>"}],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_decoder_picks_the_best_valid_token_and_ends_the_sequence(tmp_path: Path) -> None:
    pieces = ["</s>", "[", "]", '["', 'mice"', 'rats"', ",", 'Ġ"', 'Animal"', "]]", "Ġ"]
    table = token_bytes(_tokenizer(tmp_path, pieces), len(pieces))
    assert table[0] is None and table[7] == b' "'
    schema = Array(Tuple((Copy(), Enum(("Animal",)))))
    decoder = ConstrainedDecoder(schema, TEXT, table, [0])
    ids = {piece: index for index, piece in enumerate(pieces)}

    def run(preferences: list[str]) -> int:
        order = [ids[p] for p in preferences] + [i for i in range(len(pieces))]
        token = decoder.choose(lambda k: order[:k])
        decoder.advance(token)
        return token

    assert run(["[", "]"]) == ids["["]
    assert run(['["']) == ids['["']
    # "rats" non e nel passaggio: vince il primo candidato valido.
    assert run(['rats"', 'mice"']) == ids['mice"']
    assert decoder.forced == 1
    assert run([","]) == ids[","]
    assert run(['Ġ"']) == ids['Ġ"']
    assert run(['Animal"']) == ids['Animal"']
    assert run(["]]"]) == ids["]]"]
    assert decoder.parser.complete
    # A JSON chiuso resta solo la fine della sequenza.
    assert run(["Ġ", "["]) == 0


def test_decoder_factory_skips_general_and_counts_forced_steps(tmp_path: Path) -> None:
    pieces = ["</s>", "["]
    (tmp_path / "config.json").write_text(json.dumps({"vocab_size": 4}), encoding="utf-8")
    _tokenizer(tmp_path, pieces)
    factory = DecoderFactory(tmp_path, [0], UNITS)
    assert factory(TaskSpec(FastTask.GENERAL, instruction="x"), TEXT) is None
    assert factory(TaskSpec(FastTask.COUNTS), TEXT) is not None
    assert factory.stats() == {
        "sequences": 1,
        "forced_steps": 0,
        "sequences_with_forced_steps": 0,
    }
    assert len(factory.table) == 4 and factory.table[3] is None


def test_markdown_fence_is_optional_but_must_close() -> None:
    schema = Array(Tuple((Copy(), Enum(("Animal",)))))
    assert _accepts(schema, TEXT, '```json\n[["mice", "Animal"]]\n```')
    assert _accepts(schema, TEXT, "```\n[]\n```\n")
    parser = JsonPrefix(schema, TEXT)
    assert parser.feed('```json\n[["mice", "Animal"]]')
    assert not parser.complete  # il blocco aperto va chiuso
    assert not _accepts(schema, TEXT, "``json\n[]")
    assert not _accepts(schema, TEXT, "[] ```")
