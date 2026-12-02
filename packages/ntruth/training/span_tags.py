"""Etichette BIO a livello di parola, liste di entita generative e metrica span.

Serve a confrontare alla pari un modello generativo (che restituisce una lista
di entita) con un classificatore di token (che restituisce etichette BIO per
parola) sullo stesso test: le entita generate vengono riallineate alle parole e
valutate con la stessa metrica micro-F1 della lane ausiliaria, che usa
``seqeval`` in modalita predefinita (chunking in stile conlleval).

Formato generativo compatto, una riga JSON::

    [["PK", "GENEPROD", "C"], ["prion loads", "EXP_ASSAY", ""]]

testo esatto della menzione (parole separate da spazio), tipo di entita (o
stringa vuota se lo span ha solo un ruolo), ruolo ``C`` (controllato), ``M``
(misurato) o stringa vuota. Le menzioni seguono l'ordine del testo.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

ROLE_CODES = {"CONTROLLED_VAR": "C", "MEASURED_VAR": "M"}
ROLE_NAMES = {code: name for name, code in ROLE_CODES.items()}

Span = tuple[str, int, int]  # (tipo, prima parola, ultima parola inclusa)


def _end_of_chunk(prev_tag: str, tag: str, prev_type: str, type_: str) -> bool:
    if prev_tag in {"E", "S"}:
        return True
    if prev_tag in {"B", "I"} and tag in {"B", "S", "O"}:
        return True
    return prev_tag not in {"O", "."} and prev_type != type_


def _start_of_chunk(prev_tag: str, tag: str, prev_type: str, type_: str) -> bool:
    if tag in {"B", "S"}:
        return True
    if prev_tag in {"E", "S", "O"} and tag in {"E", "I"}:
        return True
    return tag not in {"O", "."} and prev_type != type_


def get_entities(tags: Sequence[str]) -> list[Span]:
    """Span di una sequenza BIO con la semantica predefinita di ``seqeval``.

    Un ``I-`` senza ``B-`` apre un nuovo span e un cambio di tipo lo chiude,
    come in conlleval. Gli offset sono indici di parola, fine inclusa.
    """
    prev_tag, prev_type, begin = "O", "", 0
    chunks: list[Span] = []
    for index, chunk in enumerate([*tags, "O"]):
        tag = chunk[0]
        type_ = chunk[1:].split("-", maxsplit=1)[-1] or "_"
        if _end_of_chunk(prev_tag, tag, prev_type, type_):
            chunks.append((prev_type, begin, index - 1))
        if _start_of_chunk(prev_tag, tag, prev_type, type_):
            begin = index
        prev_tag, prev_type = tag, type_
    return chunks


@dataclass(frozen=True, slots=True)
class TypeScore:
    precision: float
    recall: float
    f1: float
    support: int


@dataclass(frozen=True, slots=True)
class SpanReport:
    micro: TypeScore
    macro_f1: float
    per_type: dict[str, TypeScore]
    predicted: int


def _score(correct: int, predicted: int, gold: int) -> TypeScore:
    precision = correct / predicted if predicted else 0.0
    recall = correct / gold if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return TypeScore(precision=precision, recall=recall, f1=f1, support=gold)


def span_report(gold: Sequence[Sequence[str]], predicted: Sequence[Sequence[str]]) -> SpanReport:
    """Micro-F1 per span esatti, identico a ``seqeval.metrics.f1_score`` predefinito."""
    if len(gold) != len(predicted):
        raise ValueError("gold e predizioni hanno un numero diverso di sequenze")
    gold_spans: set[tuple[int, str, int, int]] = set()
    pred_spans: set[tuple[int, str, int, int]] = set()
    for row, (gold_tags, pred_tags) in enumerate(zip(gold, predicted, strict=True)):
        if len(gold_tags) != len(pred_tags):
            raise ValueError(f"sequenza {row}: lunghezze diverse")
        gold_spans.update((row, *span) for span in get_entities(gold_tags))
        pred_spans.update((row, *span) for span in get_entities(pred_tags))
    correct = gold_spans & pred_spans
    by_type_gold = Counter(span[1] for span in gold_spans)
    by_type_pred = Counter(span[1] for span in pred_spans)
    by_type_ok = Counter(span[1] for span in correct)
    per_type = {
        type_: _score(by_type_ok[type_], by_type_pred[type_], by_type_gold[type_])
        for type_ in sorted(by_type_gold | by_type_pred)
    }
    gold_types = [score for type_, score in per_type.items() if by_type_gold[type_]]
    macro = sum(score.f1 for score in gold_types) / len(gold_types) if gold_types else 0.0
    return SpanReport(
        micro=_score(len(correct), len(pred_spans), len(gold_spans)),
        macro_f1=macro,
        per_type=per_type,
        predicted=len(pred_spans),
    )


def tags_to_items(
    words: Sequence[str], entity_tags: Sequence[str], role_tags: Sequence[str]
) -> list[list[str]]:
    """Etichette gold -> lista generativa ordinata ``[testo, tipo, ruolo]``."""
    entities = {(start, end): type_ for type_, start, end in get_entities(entity_tags)}
    roles = {(start, end): type_ for type_, start, end in get_entities(role_tags)}
    items = []
    for start, end in sorted(entities.keys() | roles.keys()):
        role = roles.get((start, end), "")
        items.append(
            [
                " ".join(words[start : end + 1]),
                entities.get((start, end), ""),
                ROLE_CODES.get(role, ""),
            ]
        )
    return items


_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)


def parse_items(raw: str) -> list[list[str]] | None:
    """Estrae la lista generata; ``None`` se l'output non e una lista valida."""
    match = _ARRAY_RE.search(raw)
    if match is None:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(value, list):
        return None
    items: list[list[str]] = []
    for entry in value:
        if not isinstance(entry, list) or not entry or not isinstance(entry[0], str):
            continue
        fields = [str(field) if field is not None else "" for field in entry[:3]]
        items.append(fields + [""] * (3 - len(fields)))
    return items


@dataclass(frozen=True, slots=True)
class Alignment:
    entity_tags: list[str]
    role_tags: list[str]
    unaligned: int  # menzioni generate che non compaiono nel testo
    overlapping: int  # menzioni che cadono su parole gia assegnate


def _find(words: Sequence[str], needle: Sequence[str], start: int, used: list[bool]) -> int:
    width = len(needle)
    for index in range(start, len(words) - width + 1):
        if list(words[index : index + width]) == list(needle) and not any(
            used[index : index + width]
        ):
            return index
    return -1


def items_to_tags(words: Sequence[str], items: Sequence[Sequence[str]]) -> Alignment:
    """Riallinea la lista generata alle parole, rispettando l'ordine del testo.

    Ogni menzione si cerca dopo la precedente; se non c'e, in qualunque punto
    libero. Una menzione assente dal testo non produce etichette (conta come
    falso negativo per il gold e viene contata in ``unaligned``).
    """
    entity_tags = ["O"] * len(words)
    role_tags = ["O"] * len(words)
    used = [False] * len(words)
    cursor, unaligned, overlapping = 0, 0, 0
    for text, type_, role in items:
        needle = text.split()
        if not needle:
            unaligned += 1
            continue
        start = _find(words, needle, cursor, used)
        if start < 0:
            start = _find(words, needle, 0, used)
        if start < 0:
            if any(
                list(words[i : i + len(needle)]) == needle
                for i in range(len(words) - len(needle) + 1)
            ):
                overlapping += 1
            else:
                unaligned += 1
            continue
        end = start + len(needle)
        role_name = ROLE_NAMES.get(role, "")
        for offset, index in enumerate(range(start, end)):
            prefix = "B-" if offset == 0 else "I-"
            if type_:
                entity_tags[index] = prefix + type_
            if role_name:
                role_tags[index] = prefix + role_name
            used[index] = True
        cursor = end
    return Alignment(entity_tags, role_tags, unaligned, overlapping)
