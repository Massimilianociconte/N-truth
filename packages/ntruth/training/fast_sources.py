"""Adattatori delle fonti pubbliche e sintetiche verso gli esempi dell'estrattore rapido.

Ogni adattatore legge il formato nativo, produce ``FastExample`` con menzioni
copiate dal testo e scarta (contando) cio che non si puo rappresentare in modo
fedele. Nessun adattatore inventa etichette: dove la fonte non annota un campo,
lo schema nel prompt non lo chiede.

Fonti e task:

========================  ===========================================  ==========================
Fonte                     Task                                         Licenza / determinazione
========================  ===========================================  ==========================
SourceData v2.0.3         entita biomediche e ruoli (C/M)              D1 + LSC-SOURCEDATA-20260825
MeasEval                  quantita, unita, entita e proprieta          D2 (locale ausiliario)
WLP / WNUT-2020           passi (non tipizzati), quantita, materiali    MIT
X-WLP                     passi tipizzati in ordine di esecuzione,     MIT
                          prodotti, relazioni located_in / part_of
P0 sintetico 1.1.0        unita sperimentali, conteggi, relazioni      interno
SciRIFF (sotto-task)      istruzioni native di estrazione ed evidenza  ODC-By + licenza per task
========================  ===========================================  ==========================
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import string
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ntruth.parser_ai.contract import ALLOCATABLE_NODE_TYPES
from ntruth.training.fast_extract import (
    FastExample,
    FastTask,
    TaskSpec,
    locate,
    mention_in_text,
    mentions_of,
    normalize_mention,
)
from ntruth.training.span_tags import get_entities

# ---------------------------------------------------------------------------
# Utilita comuni
# ---------------------------------------------------------------------------


def stable_id(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Righe JSONL separate solo da ``\\n``: ``splitlines`` spezzerebbe anche su
    separatori Unicode (U+2028, U+0085) che compaiono dentro i testi."""

    with path.open(encoding="utf-8") as reader:
        return [json.loads(line) for line in reader if line.strip()]


def read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def visible_files(folder: Path, pattern: str) -> list[Path]:
    """File del pattern, esclusi i file AppleDouble ``._*`` creati da macOS su exFAT."""

    return sorted(path for path in folder.glob(pattern) if not path.name.startswith("._"))


@dataclass(frozen=True, slots=True)
class Window:
    start: int
    end: int
    text: str


def line_windows(text: str, *, max_lines: int, max_chars: int) -> list[Window]:
    """Finestre di righe consecutive (una frase per riga nei protocolli)."""

    lines: list[tuple[int, int]] = []
    offset = 0
    for line in text.split("\n"):
        if line.strip():
            lines.append((offset, offset + len(line)))
        offset += len(line) + 1
    windows: list[Window] = []
    current: list[tuple[int, int]] = []
    for span in lines:
        size = span[1] - (current[0][0] if current else span[0])
        if current and (len(current) >= max_lines or size > max_chars):
            windows.append(
                Window(current[0][0], current[-1][1], text[current[0][0] : current[-1][1]])
            )
            current = []
        current.append(span)
    if current:
        windows.append(Window(current[0][0], current[-1][1], text[current[0][0] : current[-1][1]]))
    return windows


#: Lettere che un'annotazione puo perdere ai bordi di una parola ("cell pelle", "ysate").
SPAN_WORD_REPAIR = 2


def _same_word(left: str, right: str) -> bool:
    """Due caratteri della stessa parola: lettere o cifre di fila ("10mM" sono due parole)."""

    return (left.isalpha() and right.isalpha()) or (left.isdigit() and right.isdigit())


def cuts_word(text: str, start: int, end: int) -> bool:
    """Lo span (gia senza spazi ai bordi) comincia o finisce dentro una parola."""

    if start >= end:
        return True
    return (start > 0 and _same_word(text[start - 1], text[start])) or (
        end < len(text) and _same_word(text[end - 1], text[end])
    )


def tidy_span(
    text: str, start: int, end: int, *, repair: int = SPAN_WORD_REPAIR
) -> tuple[int, int]:
    """Span senza spazi ai bordi, allargato alla parola intera se mancano poche lettere.

    Le annotazioni WLP (e X-WLP, che le eredita) a volte includono lo spazio dopo
    la parola o perdono la prima o l'ultima lettera. Si allarga solo per lettere
    (mai cifre: "10mM" resta due parole) e solo fino a ``repair`` lettere per lato;
    oltre, lo span resta com'e.
    """

    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start == end:
        return start, end
    left = start
    while left > 0 and text[left - 1].isalpha() and text[left].isalpha():
        if start - left == repair:
            left = start
            break
        left -= 1
    right = end
    while right < len(text) and text[right].isalpha() and text[right - 1].isalpha():
        if right - end == repair:
            right = end
            break
        right += 1
    return left, right


def mention_cuts_words(mention: str, text: str) -> bool:
    """La menzione compare nel testo solo come pezzo di parola ("ube" in "tube")."""

    parts = mention.split()
    if not parts:
        return False
    pattern = re.compile(r"\s+".join(re.escape(part) for part in parts), re.IGNORECASE)
    found = False
    for match in pattern.finditer(text):
        found = True
        if not cuts_word(text, match.start(), match.end()):
            return False
    return found


def gold_integrity(examples: Iterable[FastExample]) -> dict[str, dict[str, int]]:
    """Menzioni gold per fonte e task: totale, assenti dal passaggio, pezzi di parola.

    Controllo del build: una fonte con molte menzioni spezzate ha un convertitore
    sbagliato (come gli offset X-WLP prima di ``xwlp_node_spans``), non un modello debole.
    """

    rows: dict[str, dict[str, int]] = defaultdict(
        lambda: {"mentions": 0, "not_in_text": 0, "cut_words": 0}
    )
    for example in examples:
        if example.spec.task is FastTask.GENERAL:
            continue
        row = rows[f"{example.source}/{example.spec.task.value}"]
        for value in mentions_of(example.spec.task, example.target):
            row["mentions"] += 1
            if not mention_in_text(value, example.text):
                row["not_in_text"] += 1
            elif mention_cuts_words(value, example.text):
                row["cut_words"] += 1
    return dict(sorted(rows.items()))


# ---------------------------------------------------------------------------
# SourceData: detokenizzazione reversibile
# ---------------------------------------------------------------------------

_NO_SPACE_BEFORE = {".", ",", ";", ":", "!", "?", ")", "]", "}", "%"}
_NO_SPACE_AFTER = {"(", "[", "{"}
_JOINERS = {"-", "/", "\u2013", "\u2014"}


def detokenize(tokens: Sequence[str]) -> tuple[str, list[tuple[int, int]]]:
    """Testo naturale dai token SourceData e span di carattere di ogni token.

    Regole locali: niente spazio prima della punteggiatura di chiusura, dopo le
    parentesi aperte, e attorno a trattini e barre tra due token alfanumerici
    ("384 - well" -> "384-well"). Ogni menzione resta una sottostringa esatta.
    """

    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    cursor = 0
    for index, token in enumerate(tokens):
        if index > 0:
            prev = tokens[index - 1]
            nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
            glue = (
                token in _NO_SPACE_BEFORE
                or prev in _NO_SPACE_AFTER
                or token == "'"
                or prev == "'"
                or (token in _JOINERS and prev[-1:].isalnum() and nxt[:1].isalnum())
                or (
                    prev in _JOINERS
                    and index >= 2
                    and tokens[index - 2][-1:].isalnum()
                    and token[:1].isalnum()
                )
            )
            if not glue:
                parts.append(" ")
                cursor += 1
        spans.append((cursor, cursor + len(token)))
        parts.append(token)
        cursor += len(token)
    return "".join(parts), spans


def sourcedata_items(
    tokens: Sequence[str],
    entity_tags: Sequence[str],
    role_tags: Sequence[str],
    spans: Sequence[tuple[int, int]],
    text: str,
) -> list[list[str]]:
    entities = {(s, e): t for t, s, e in get_entities(entity_tags)}
    roles = {(s, e): t for t, s, e in get_entities(role_tags)}
    codes = {"CONTROLLED_VAR": "C", "MEASURED_VAR": "M"}
    items = []
    for start, end in sorted(entities):
        mention = text[spans[start][0] : spans[end][1]]
        items.append([mention, entities[(start, end)], codes.get(roles.get((start, end), ""), "")])
    return items


def mentions_to_token_tags(
    items: Sequence[Sequence[str]], text: str, spans: Sequence[tuple[int, int]]
) -> tuple[list[str], list[str]]:
    """Menzioni previste -> BIO sui token originali, per la metrica seqeval della lane."""

    entity_tags = ["O"] * len(spans)
    role_tags = ["O"] * len(spans)
    starts = {start: index for index, (start, _) in enumerate(spans)}
    ends = {end: index for index, (_, end) in enumerate(spans)}
    used = [False] * len(spans)
    cursor = 0
    names = {"C": "CONTROLLED_VAR", "M": "MEASURED_VAR"}
    for item in items:
        if not item or not isinstance(item[0], str) or not item[0].strip():
            continue
        found = None
        for origin in (cursor, 0):
            position = origin
            while True:
                index = text.find(item[0], position)
                if index < 0:
                    break
                first, last = starts.get(index), ends.get(index + len(item[0]))
                if first is not None and last is not None and not any(used[first : last + 1]):
                    found = (first, last)
                    break
                position = index + 1
            if found:
                break
        if found is None:
            continue
        first, last = found
        type_ = item[1] if len(item) > 1 else ""
        role = names.get(item[2] if len(item) > 2 else "", "")
        for offset, index in enumerate(range(first, last + 1)):
            prefix = "B-" if offset == 0 else "I-"
            if type_:
                entity_tags[index] = prefix + str(type_)
            if role:
                role_tags[index] = prefix + role
            used[index] = True
        cursor = spans[last][1]
    return entity_tags, role_tags


SOURCEDATA_TYPES = (
    "SMALL_MOLECULE",
    "GENEPROD",
    "SUBCELLULAR",
    "CELL_LINE",
    "CELL_TYPE",
    "TISSUE",
    "ORGANISM",
    "DISEASE",
    "EXP_ASSAY",
)
SOURCEDATA_SPEC = TaskSpec(FastTask.ENTITIES, entity_types=SOURCEDATA_TYPES, with_roles=True)


def _as_list(value: Any) -> list[Any]:
    return ast.literal_eval(value) if isinstance(value, str) else list(value)


def sourcedata_examples(export_dir: Path, split: str, *, licence: str) -> Iterator[FastExample]:
    """Legge l'export legato alla chiusura (campi in radice, gruppo = DOI)."""

    with (export_dir / f"{split}.jsonl").open(encoding="utf-8") as reader:
        for line in reader:
            row = json.loads(line)
            tokens = _as_list(row["tokens"])
            text, spans = detokenize(tokens)
            items = sourcedata_items(
                tokens, _as_list(row["entity_labels"]), _as_list(row["role_labels"]), spans, text
            )
            yield FastExample(
                example_id=f"sourcedata:{row['id']}",
                source="sourcedata",
                split=split,
                group_id=str(row.get("leakage_group") or row["id"]),
                text=text,
                spec=SOURCEDATA_SPEC,
                target=items,
                licence=licence,
                metadata={"record_id": row["id"]},
            )


# ---------------------------------------------------------------------------
# MeasEval
# ---------------------------------------------------------------------------

MEASEVAL_SPEC = TaskSpec(FastTask.QUANTITIES, quantity_scope="all")


def measeval_examples(processed_dir: Path, split: str) -> Iterator[FastExample]:
    with (processed_dir / split / "records.jsonl").open(encoding="utf-8") as reader:
        for line in reader:
            row = json.loads(line)
            payload = row["payload"]
            text = payload["text"]
            spans = {s["span_id"]: s for s in _as_list(payload["spans"])}
            relations = _as_list(payload["relations"])
            has_quantity = {
                r["target_span_id"]: r["source_span_id"]
                for r in relations
                if r["relation_type"] == "HasQuantity"
            }
            has_property = {
                r["target_span_id"]: r["source_span_id"]
                for r in relations
                if r["relation_type"] == "HasProperty"
            }
            items = []
            for span in sorted(
                (s for s in spans.values() if s["label"] == "Quantity"), key=lambda s: s["start"]
            ):
                entity = prop = ""
                owner = spans.get(has_quantity.get(span["span_id"], ""))
                if owner is not None and owner["label"] == "MeasuredProperty":
                    prop = owner["text"]
                    entity_span = spans.get(has_property.get(owner["span_id"], ""))
                    entity = entity_span["text"] if entity_span else ""
                elif owner is not None and owner["label"] == "MeasuredEntity":
                    entity = owner["text"]
                unit = (span.get("source_metadata") or {}).get("attributes", {}).get("unit", "")
                items.append(
                    {
                        "quantity": span["text"],
                        "unit": unit if unit and unit in span["text"] else "",
                        "entity": entity,
                        "property": prop,
                    }
                )
            yield FastExample(
                example_id=f"measeval:{row['record_id']}",
                source="measeval",
                split=split,
                group_id=str(row["split"].get("group_id") or row["record_id"]),
                text=text,
                spec=MEASEVAL_SPEC,
                target=items,
                licence="MeasEval CC-BY texts; D2 local auxiliary",
                metadata={"record_id": row["record_id"]},
            )


# ---------------------------------------------------------------------------
# WLP (brat standoff)
# ---------------------------------------------------------------------------

WLP_ENTITY_MAP = {
    "Reagent": "REAGENT",
    "Location": "CONTAINER",
    "Device": "DEVICE",
    "Method": "METHOD",
    "Seal": "SEAL",
}
WLP_QUANTITY_TYPES = {"Amount", "Concentration", "Size", "pH", "Numerical", "Generic-Measure"}
WLP_EVENT_FIELDS = ("objects", "using", "site", "settings", "products")
WLP_EVENT_SPEC = TaskSpec(FastTask.EVENTS, event_fields=WLP_EVENT_FIELDS, event_typed=False)
WLP_ENTITY_SPEC = TaskSpec(
    FastTask.ENTITIES, entity_types=("REAGENT", "CONTAINER", "DEVICE", "METHOD", "SEAL")
)
WLP_QUANTITY_SPEC = TaskSpec(FastTask.QUANTITIES, quantity_scope="material_amounts")
_UNIT_RE = re.compile(r"^\s*[~≈<>]?\s*[\d.,]+(?:\s*[-\u2013]\s*[\d.,]+)?\s*(?P<unit>\S.*)?$")


@dataclass
class BratDoc:
    text: str
    spans: dict[str, tuple[str, int, int, str]]  # id -> (tipo, start, end, testo)
    events: dict[str, dict[str, Any]]  # E -> {"trigger": T, "args": [(ruolo, id)]}
    relations: list[tuple[str, str, str]]  # (tipo, arg1, arg2)


def parse_brat(text: str, ann: str) -> BratDoc:
    spans: dict[str, tuple[str, int, int, str]] = {}
    events: dict[str, dict[str, Any]] = {}
    relations: list[tuple[str, str, str]] = []
    for line in ann.split("\n"):
        if not line.strip():
            continue
        fields = line.split("\t")
        ident = fields[0]
        if ident.startswith("T") and len(fields) >= 2:
            head = fields[1].split(" ")
            if ";" in fields[1]:
                continue  # span discontinuo: non rappresentabile come menzione unica
            type_ = head[0]
            start, end = tidy_span(text, int(head[1]), int(head[2]))
            spans[ident] = (type_, start, end, text[start:end])
        elif ident.startswith("E") and len(fields) >= 2:
            parts = fields[1].split()
            trigger = parts[0].split(":", 1)[1]
            args = []
            for part in parts[1:]:
                role, target = part.split(":", 1)
                args.append((re.sub(r"\d+$", "", role), target))
            events[ident] = {"trigger": trigger, "args": args}
        elif ident.startswith("R") and len(fields) >= 2:
            parts = fields[1].split()
            rel = parts[0]
            arg1 = parts[1].split(":", 1)[1]
            arg2 = parts[2].split(":", 1)[1]
            relations.append((rel, arg1, arg2))
    return BratDoc(text=text, spans=spans, events=events, relations=relations)


def _span_text(doc: BratDoc, ident: str) -> str | None:
    if ident.startswith("E"):
        ident = doc.events.get(ident, {}).get("trigger", "")
    span = doc.spans.get(ident)
    return span[3] if span else None


def _in_window(doc: BratDoc, ident: str, window: Window) -> bool:
    if ident.startswith("E"):
        ident = doc.events.get(ident, {}).get("trigger", "")
    span = doc.spans.get(ident)
    return span is not None and window.start <= span[1] and span[2] <= window.end


def wlp_examples(
    root: Path, split_dir: str, split: str, protocols: set[str] | None = None, *, max_lines: int = 8
) -> Iterator[FastExample]:
    folder = root / split_dir / "Standoff_Format"
    for txt in visible_files(folder, "*.txt"):
        protocol = txt.stem
        if protocols is not None and protocol not in protocols:
            continue
        ann = txt.with_suffix(".ann")
        if not ann.is_file():
            continue
        text = read_text_file(txt)
        doc = parse_brat(text, read_text_file(ann))
        triggers = {event["trigger"] for event in doc.events.values()}
        settings = defaultdict(list)
        measures = []
        for rel, arg1, arg2 in doc.relations:
            if rel == "Setting":
                settings[arg1].append(arg2)
            elif rel == "Measure":
                measures.append((arg1, arg2))
        for number, window in enumerate(line_windows(text, max_lines=max_lines, max_chars=1800)):
            local = window.text

            def inside(ident: str, w: Window = window, d: BratDoc = doc) -> bool:
                return _in_window(d, ident, w)

            # Passi, nell'ordine del testo (WLP non registra l'ordine di esecuzione).
            events = []
            for ident, event in sorted(
                doc.events.items(), key=lambda kv: doc.spans.get(kv[1]["trigger"], ("", 10**9))[1]
            ):
                if not inside(event["trigger"]):
                    continue
                item: dict[str, Any] = {"action": _span_text(doc, event["trigger"]) or ""}
                bucket: dict[str, Any] = {
                    "objects": [],
                    "using": [],
                    "site": "",
                    "settings": [],
                    "products": [],
                }
                for role, target in event["args"]:
                    value = _span_text(doc, target)
                    if not value or not inside(target):
                        continue
                    if role == "Acts-on":
                        bucket["objects"].append(value)
                    elif role == "Using":
                        bucket["using"].append(value)
                    elif role == "Site" and not bucket["site"]:
                        bucket["site"] = value
                    elif role == "Product":
                        bucket["products"].append(value)
                for target in settings.get(ident, []):
                    value = _span_text(doc, target)
                    if value and inside(target):
                        bucket["settings"].append(value)
                item.update(bucket)
                events.append(item)
            # Materiali.
            entities = [
                [span[3], WLP_ENTITY_MAP[span[0]]]
                for span in sorted(doc.spans.values(), key=lambda s: s[1])
                if span[0] in WLP_ENTITY_MAP and window.start <= span[1] and span[2] <= window.end
            ]
            # Quantita di materiali legate da Measure.
            quantities = []
            for entity_id, quantity_id in sorted(
                measures, key=lambda pair: doc.spans.get(pair[1], ("", 10**9))[1]
            ):
                qspan = doc.spans.get(quantity_id)
                entity = _span_text(doc, entity_id)
                if not qspan or qspan[0] not in WLP_QUANTITY_TYPES or not inside(quantity_id):
                    continue
                unit_match = _UNIT_RE.match(qspan[3])
                unit = (unit_match.group("unit") or "") if unit_match else ""
                quantities.append(
                    {
                        "quantity": qspan[3],
                        "unit": unit.strip(),
                        "entity": entity if entity and inside(entity_id) else "",
                        "property": "",
                    }
                )
            if not events and not entities:
                continue
            # Supervisione completa soltanto: la parte WNUT-2020 annota solo le entita,
            # e un'azione senza evento e una lacuna, non un passo senza argomenti.
            actions = [
                ident
                for ident, span in doc.spans.items()
                if span[0] == "Action" and window.start <= span[1] and span[2] <= window.end
            ]
            events_complete = bool(doc.events) and all(a in triggers for a in actions)
            tasks: list[tuple[str, TaskSpec, list[Any]]] = [("entities", WLP_ENTITY_SPEC, entities)]
            if events_complete:
                tasks.append(("events", WLP_EVENT_SPEC, events))
            if doc.relations:
                tasks.append(("quantities", WLP_QUANTITY_SPEC, quantities))
            group = f"wlp:{protocol}"
            base = {"protocol": protocol, "window": number}
            for task_name, spec, target in tasks:
                yield FastExample(
                    example_id=f"wlp:{protocol}:{number}:{task_name}",
                    source="wlp",
                    split=split,
                    group_id=group,
                    text=local,
                    spec=spec,
                    target=target,
                    licence="MIT (WLP annotations); protocols.io texts",
                    metadata=base,
                )


# ---------------------------------------------------------------------------
# X-WLP (process execution graph)
# ---------------------------------------------------------------------------

XWLP_OP_TYPES = {
    "transfer_op": "transfer",
    "spin_op": "spin",
    "temp_treat_op": "temperature",
    "mix_op": "mix",
    "wash_op": "wash",
    "measure_op": "measure",
    "remove_op": "remove",
    "create_op": "create",
    "destroy_op": "destroy",
    "convert_op": "convert",
    "seal_op": "seal",
    "time_op": "wait",
    "default_op": "other",
}
# X-WLP elenca i prodotti tra gli input dello stesso passo: il campo non e separabile.
XWLP_EVENT_FIELDS = ("objects", "settings")
XWLP_EVENT_SPEC = TaskSpec(FastTask.EVENTS, event_fields=XWLP_EVENT_FIELDS, event_typed=True)
XWLP_RELATION_SPEC = TaskSpec(FastTask.RELATIONS, relation_types=("located_in", "part_of"))


def _clamp(start: int, end: int, text: str) -> tuple[int, int]:
    return min(max(start, 0), len(text)), min(max(end, 0), len(text))


#: Finestra intorno all'offset in caratteri: lo scarto viene dagli spazi in piu del
#: testo originale, quindi l'offset sta quasi sempre dopo la menzione.
XWLP_NAME_WINDOW = (40, 8)


def _name_near(text: str, name: str, offset: int) -> tuple[int, int] | None:
    """L'unica occorrenza intera del nome fra 40 caratteri prima e 8 dopo l'offset."""

    before, after = XWLP_NAME_WINDOW
    pattern = re.compile(r"\s+".join(re.escape(part) for part in name.split()), re.IGNORECASE)
    hits = [
        (m.start(), m.end())
        for m in pattern.finditer(text)
        if offset - before <= m.start() <= offset + after
        and not cuts_word(text, m.start(), m.end())
    ]
    return hits[0] if len(hits) == 1 else None


def xwlp_node_spans(
    sentences: Sequence[str], nodes: Mapping[str, Mapping[str, Any]]
) -> tuple[str, dict[str, tuple[int, int]], set[str]]:
    """Testo del protocollo X-WLP e span dei nodi, ancorati alle parole.

    Gli offset in caratteri del grafo (``spans``) contano gli spazi del protocollo
    WLP originale, ma le frasi hanno gli spazi normalizzati: dopo una riga con
    spazi in piu gli span scivolano in avanti ("eagent I " per "Reagent I"). Le
    parole no: ``word_spans`` da (frase, indice della parola separata da spazi).
    Si usa lo span delle parole quando contiene il ``display_name`` del nodo, poi
    l'offset in caratteri se coincide con il ``display_name``, poi l'unica
    occorrenza del nome vicina all'offset (``_name_near``); altrimenti il nodo e
    disallineato (terzo valore).
    """

    text = "\n".join(sentences)
    words: list[list[tuple[int, int]]] = []
    offset = 0
    for sentence in sentences:
        words.append(
            [(offset + m.start(), offset + m.end()) for m in re.finditer(r"\S+", sentence)]
        )
        offset += len(sentence) + 1
    spans: dict[str, tuple[int, int]] = {}
    misaligned: set[str] = set()
    for node_id, data in nodes.items():
        if not data.get("spans"):
            continue
        name = str(data.get("display_name") or "")
        found: tuple[int, int] | None = None
        try:
            covered = [words[i][j] for i, j in data.get("word_spans") or []]
        except (IndexError, TypeError, ValueError):
            covered = []
        if covered and name:
            first, last = covered[0][0], covered[-1][1]
            local = locate(name, text[first:last])
            if local is not None:
                found = (first + local[0], first + local[1])
        if found is None:
            start, end = tidy_span(
                text, *_clamp(int(data["spans"][0]), int(data["spans"][1]), text), repair=0
            )
            # Senza nome si accetta l'offset che non taglia parole.
            same = normalize_mention(text[start:end]) == normalize_mention(name)
            if same if name else not cuts_word(text, start, end):
                found = (start, end)
        if found is None and name:
            found = _name_near(text, name, int(data["spans"][0]))
        if found is None:
            misaligned.add(node_id)
            found = (int(data["spans"][0]), int(data["spans"][1]))
        spans[node_id] = found
    return text, spans, misaligned


def xwlp_examples(
    data_dir: Path,
    protocol_split: Mapping[str, str],
    *,
    max_lines: int = 8,
    stats: dict[str, int] | None = None,
) -> Iterator[FastExample]:
    """Passi tipizzati e relazioni di X-WLP, una finestra di righe per esempio.

    Gli span vengono da ``xwlp_node_spans``; una finestra che usa un nodo
    disallineato esce dal build, contata in ``stats``, invece di insegnare
    menzioni spezzate.
    """

    counts = stats if stats is not None else {}

    def bump(key: str, n: int = 1) -> None:
        counts[key] = counts.get(key, 0) + n

    for folder in sorted(
        p for p in data_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
    ):
        index = folder.name
        split = protocol_split.get(f"protocol_{index}")
        if split is None:
            continue
        peg_path = folder / f"proto_{index}.peg"
        if not peg_path.is_file():
            continue
        graph = json.loads(read_text_file(peg_path))
        nodes = {n["id"]: n["data"] for n in graph["nodes"]}
        text, spans, misaligned = xwlp_node_spans(graph["graph"]["sentences"], nodes)
        bump("protocols")
        bump("spans", len(spans))
        bump("spans_misaligned", len(misaligned))

        for number, window in enumerate(line_windows(text, max_lines=max_lines, max_chars=1800)):
            used: set[str] = set()

            def inside(
                node_id: str,
                w: Window = window,
                spans: Mapping[str, tuple[int, int]] = spans,
                text: str = text,
            ) -> str | None:
                span = spans.get(node_id)
                if span is None or not (w.start <= span[0] and span[1] <= w.end):
                    return None
                return text[span[0] : span[1]]

            def take(
                node_id: str,
                used: set[str] = used,
                spans: Mapping[str, tuple[int, int]] = spans,
                text: str = text,
            ) -> str:
                used.add(node_id)
                return text[spans[node_id][0] : spans[node_id][1]]

            operations = [
                (node_id, d)
                for node_id, d in nodes.items()
                if d.get("parent_type") == "op" and inside(node_id)
            ]
            events = []
            for node_id, data in sorted(
                operations, key=lambda item: (item[1].get("step", 0), item[1]["spans"][0])
            ):
                inputs = data.get("inputs") or {}
                objects, settings = [], []
                for slot, target in inputs.items():
                    if not isinstance(target, str) or not inside(target):
                        continue
                    if "setting" in slot:
                        settings.append(take(target))
                    elif "usage" not in slot and "modifier" not in slot:
                        objects.append(take(target))
                events.append(
                    {
                        "action": take(node_id),
                        "type": XWLP_OP_TYPES.get(data.get("type", ""), "other"),
                        "objects": objects,
                        "settings": settings,
                    }
                )
            relations = []
            for data in sorted(nodes.values(), key=lambda d: d.get("step", 0)):
                if data.get("type") not in {"located_at", "part_of"}:
                    continue
                inputs = data.get("inputs") or {}
                source, target = inputs.get("a", ""), inputs.get("b", "")
                if inside(source) and inside(target):
                    kind = "located_in" if data["type"] == "located_at" else "part_of"
                    relations.append([kind, take(source), take(target)])
            if not events:
                continue
            if used & misaligned:
                bump("windows_dropped_misaligned")
                continue
            bump("windows")
            base = {"protocol": f"protocol_{index}", "window": number}
            for task_name, spec, target_value in (
                ("events", XWLP_EVENT_SPEC, events),
                ("relations", XWLP_RELATION_SPEC, relations),
            ):
                yield FastExample(
                    example_id=f"xwlp:{index}:{number}:{task_name}",
                    source="xwlp",
                    split=split,
                    group_id=f"wlp:protocol_{index}",
                    text=window.text,
                    spec=spec,
                    target=target_value,
                    licence="MIT (X-WLP annotations); protocols.io texts",
                    metadata=base,
                )


# ---------------------------------------------------------------------------
# P0 sintetico: parser dei template
# ---------------------------------------------------------------------------


def _template_regex(template: str) -> re.Pattern[str]:
    slots = {
        "entity": r"(?P<entity>[A-Za-z][\w\- ]*?)",
        "unit": r"(?P<unit>[A-Za-z][\w\- ]*?)",
        "src": r"(?P<src>[A-Za-z][\w\- ]*?)",
        "tgt": r"(?P<tgt>[A-Za-z][\w\- ]*?)",
        "src_sing": r"(?P<src>[A-Za-z][\w\- ]*?)",
        "tgt_sing": r"(?P<tgt>[A-Za-z][\w\- ]*?)",
        "n": r"(?P<n>\d+)",
        "lo": r"(?P<lo>\d+)",
        "hi": r"(?P<hi>\d+)",
        "name": r"(?P<name>.+?)",
        "levels": r"(?P<levels>.+?)",
        "endpoint": r"(?P<endpoint>.+?)",
    }
    pattern = ""
    seen: set[str] = set()
    for literal, slot, _, _ in string.Formatter().parse(template):
        pattern += re.escape(literal)
        if slot:
            group = slots[slot]
            name = re.search(r"\?P<(\w+)>", group)
            assert name is not None
            if name.group(1) in seen:
                group = rf"(?P={name.group(1)})"
            seen.add(name.group(1))
            pattern += group
    return re.compile(f"^{pattern}$")


def _p0_templates() -> list[tuple[str, re.Pattern[str]]]:
    from ntruth.training import p0_synthetic as p0

    table: list[tuple[str, Sequence[str]]] = [
        ("distractor", p0._DISTRACTOR),
        ("count_exact", p0._COUNT_EXACT),
        ("count_approx", p0._COUNT_APPROX),
        ("count_range", p0._COUNT_RANGE),
        ("count_nr", p0._COUNT_NR),
        ("entity", ("{entity} were obtained from the study material.",)),
        ("nested_in", p0._REL_NESTED),
        ("derived_from", p0._REL_DERIVED),
        ("factor", p0._FACTOR),
        ("endpoint", p0._ENDPOINT),
        ("entity", tuple(t for t in (*p0._ACTIVE, *p0._PASSIVE) if "study material" not in t)),
    ]
    return [
        (kind, _template_regex(template)) for kind, templates in table for template in templates
    ]


_SENTENCE_SPLIT = re.compile(r"(?<=\.)\s+(?=[A-Za-z0-9])")


def parse_p0_text(text: str) -> list[dict[str, Any]]:
    """Frasi del testo P0 con il template riconosciuto e gli slot; ``unknown`` se nessuno."""

    templates = _p0_templates()
    out = []
    for sentence in _SENTENCE_SPLIT.split(text.strip()):
        for kind, regex in templates:
            match = regex.match(sentence)
            if match:
                out.append({"kind": kind, "sentence": sentence, **match.groupdict()})
                break
        else:
            out.append({"kind": "unknown", "sentence": sentence})
    return out


def _singular(label: str) -> str:
    if label.endswith("ies"):
        return label[:-3] + "y"
    if label.endswith("s") and not label.endswith("ss"):
        return label[:-1]
    return label


#: Inventario canonico delle unita: i tipi di nodo allocabili dell'ontologia N-Truth,
#: lo stesso che il software passa in inferenza (P0, B4 e dati futuri).
UNIT_TYPES = tuple(sorted(node_type.value for node_type in ALLOCATABLE_NODE_TYPES))
UNIT_SPEC = TaskSpec(FastTask.ENTITIES, entity_types=UNIT_TYPES)
P0_RELATION_SPEC = TaskSpec(FastTask.RELATIONS, relation_types=("nested_in", "derived_from"))
P0_COUNT_SPEC = TaskSpec(FastTask.COUNTS)


def _type_words(node_type: str) -> str:
    words = re.sub(r"(?<!^)(?=[A-Z])", " ", node_type).lower()
    return words if words.endswith("s") else f"{words}s"


def p0_label_types(records: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Etichetta di entita -> tipo di nodo, dai target P0 che le dichiarano."""

    mapping: dict[str, str] = {}
    for record in records:
        target = record["target"]
        for entity in target.get("entities", []) or []:
            mapping.setdefault(entity["label"], entity["node_type"])
            mapping.setdefault(_singular(entity["label"]), entity["node_type"])
    for node_type in set(mapping.values()):
        # Il generatore 1.1.0 nomina il tipo stesso quando manca l'entita contata.
        mapping.setdefault(_type_words(node_type), node_type)
    return mapping


def p0_examples(records: Sequence[Mapping[str, Any]]) -> tuple[list[FastExample], dict[str, int]]:
    """Converte P0 1.1.0 in esempi a citazione: unita, conteggi, relazioni.

    Ogni testo P0 e prodotto da template noti: il parser ricostruisce citazioni e
    menzioni esatte; un testo con una frase non riconosciuta viene scartato
    (contato). L'inventario dei tipi e lo stesso per tutti gli esempi: un elenco
    dei soli tipi presenti suggerirebbe la risposta.
    """

    label_types = {k: v for k, v in p0_label_types(records).items() if v in UNIT_TYPES}
    stats = {"texts": 0, "unparsed_texts": 0, "unknown_labels": 0}
    examples: list[FastExample] = []
    seen_texts: set[str] = set()
    for record in records:
        text = record["source_text"]
        if text in seen_texts:
            continue
        seen_texts.add(text)
        stats["texts"] += 1
        parsed = parse_p0_text(text)
        if any(item["kind"] == "unknown" for item in parsed):
            stats["unparsed_texts"] += 1
            continue
        labels: set[str] = set()
        counts, relations = [], []
        for item in parsed:
            kind = item["kind"]
            for key in ("entity", "unit", "src", "tgt"):
                label = item.get(key)
                if label and label in label_types:
                    labels.add(label)
            if kind.startswith("count"):
                unit = label_types.get(item["unit"])
                if unit is None:
                    stats["unknown_labels"] += 1
                    continue
                entry: dict[str, Any] = {
                    "quote": item["sentence"],
                    "n": int(item["n"]) if item.get("n") else None,
                    "low": int(item["lo"]) if item.get("lo") else None,
                    "high": int(item["hi"]) if item.get("hi") else None,
                    "quantifier": {
                        "count_exact": "EXACT",
                        "count_approx": "APPROXIMATE",
                        "count_range": "RANGE",
                        "count_nr": "NOT_REPORTED",
                    }[kind],
                    "unit": unit,
                }
                counts.append(entry)
            elif kind in {"nested_in", "derived_from"}:
                relations.append([kind, item["src"], item["tgt"]])
        # Ogni occorrenza nel testo, in ordine; le etichette piu lunghe vincono.
        taken: list[tuple[int, int]] = []
        occurrences: list[tuple[int, str]] = []
        for label in sorted(labels, key=len, reverse=True):
            for match in re.finditer(rf"(?<![\w-]){re.escape(label)}(?![\w-])", text):
                if any(start < match.end() and match.start() < end for start, end in taken):
                    continue
                taken.append((match.start(), match.end()))
                occurrences.append((match.start(), label))
        entities = [[label, label_types[label]] for _, label in sorted(occurrences)]
        base = {"record_id": record["record_id"], "graph_hash": record.get("graph_hash")}
        for task_name, spec, target in (
            ("units", UNIT_SPEC, entities),
            ("counts", P0_COUNT_SPEC, counts),
            ("relations", P0_RELATION_SPEC, relations),
        ):
            examples.append(
                FastExample(
                    example_id=f"p0:{stable_id(text)}:{task_name}",
                    source="p0_synthetic",
                    split=record["split"],
                    group_id=f"p0:{record['family_id']}",
                    text=text,
                    spec=spec,
                    target=target,
                    licence="internal synthetic (SYN-G0, unanchored)",
                    metadata=base,
                )
            )
    return examples, stats


# ---------------------------------------------------------------------------
# B4 (solo sviluppo: guida la selezione, mai il training)
# ---------------------------------------------------------------------------


def b4_examples(cases_path: Path, unit_types: Sequence[str] = UNIT_TYPES) -> Iterator[FastExample]:
    """Casi B4 DEVELOPMENT nei task dell'estrattore: unita, conteggi, relazioni.

    Il gold B4 elenca ogni entita una volta: le entita si confrontano come insieme
    (``metadata.set_scoring``), non per occorrenza.
    """

    inventory = tuple(sorted(set(unit_types)))
    for case in read_jsonl(cases_path):
        if case.get("split") == "demo":
            continue
        gold = case["gold"]
        text = case["source_text"]
        spans = {span["evidence_id"]: span["text"] for span in gold.get("evidence_spans", [])}
        nodes = {node["node_id"]: node for node in gold.get("candidate_nodes", [])}
        entities = [
            [node["label"], node["node_type"]["value"]]
            for node in gold.get("candidate_nodes", [])
            if node["node_type"]["value"] in inventory
        ]
        counts = []
        for count in gold.get("counts", []):
            unit = (count.get("unit_type") or {}).get("value")
            quote = " ".join(spans.get(i, "") for i in count.get("evidence_ids", [])).strip()
            if not unit or not quote:
                continue
            counts.append(
                {
                    "quote": quote,
                    "n": count.get("value"),
                    "low": count.get("lower_bound"),
                    "high": count.get("upper_bound"),
                    "quantifier": count.get("quantifier"),
                    "unit": unit,
                }
            )
        relations = [
            [
                edge["relation_type"]["value"]
                if isinstance(edge["relation_type"], dict)
                else edge["relation_type"],
                nodes[edge["source_id"]]["label"],
                nodes[edge["target_id"]]["label"],
            ]
            for edge in gold.get("candidate_edges", [])
            if edge["source_id"] in nodes and edge["target_id"] in nodes
        ]
        relations = [r for r in relations if r[0] in {"nested_in", "derived_from"}]
        for task_name, spec, target, metadata in (
            (
                "units",
                TaskSpec(FastTask.ENTITIES, entity_types=inventory),
                entities,
                {"set_scoring": True},
            ),
            ("counts", P0_COUNT_SPEC, counts, {}),
            ("relations", P0_RELATION_SPEC, relations, {}),
        ):
            yield FastExample(
                example_id=f"b4:{case['case_id']}:{task_name}",
                source="b4",
                split="validation",
                group_id=f"b4:{case['case_id']}",
                text=text,
                spec=spec,
                target=target,
                licence="internal development suite (B4, 39 cases)",
                metadata={"case_id": case["case_id"], "kind": case.get("kind"), **metadata},
            )


# ---------------------------------------------------------------------------
# SciRIFF
# ---------------------------------------------------------------------------

#: Sotto-task ammessi: licenza chiara nella card e formato estrattivo o di evidenza.
SCIRIFF_TASKS: dict[str, str] = {
    "annotated_materials_syntheses_events": "MIT",
    "evidence_inference": "MIT",
    "qasper_extractive_qa": "CC BY",
    "anat_em_ner": "CC BY",
    "genia_ner": "CC BY",
    "linnaeus_ner": "CC BY",
    "ddi_ner": "CC BY",
    "chia_ner": "CC BY",
    "medmentions_ner": "CC0",
    "ncbi_ner": "CC0",
    "nlmgene_ner": "CC0",
    "nlmchem_ner": "CC0",
    "pubmedqa_qa": "MIT",
    "bioasq_factoid_qa": "CC BY",
    "bioasq_list_qa": "CC BY",
}


def sciriff_examples(rows: Sequence[Mapping[str, Any]], split: str) -> Iterator[FastExample]:
    for row in rows:
        task = str(row["_instance_id"]).rsplit(":", 2)[0]
        licence = SCIRIFF_TASKS.get(task)
        if licence is None:
            continue
        spec = TaskSpec(FastTask.GENERAL, instruction=str(row["input"]))
        yield FastExample(
            example_id=f"sciriff:{row['_instance_id']}",
            source="sciriff",
            split=split,
            group_id=f"sciriff:{row['_instance_id']}",
            text="",
            spec=spec,
            target=str(row["output"]),
            licence=f"ODC-By (SciRIFF) + {licence} ({task})",
            metadata={"task": task},
        )
