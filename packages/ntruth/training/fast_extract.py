"""Estrattore rapido del Train A: contratto dei task, prompt condiviso, parsing e metriche.

L'estrattore rapido non costruisce il grafo tipizzato: legge un passaggio e
restituisce, per un task alla volta, menzioni copiate dal testo (entita,
conteggi, quantita, passi procedurali in ordine, relazioni esplicite). Offset,
tipi del grafo, unita sperimentali finali e verdetti restano al codice
deterministico e al motore.

Scelte di progetto:

- **Citazione, non offset.** Il modello copia le menzioni; gli offset li calcola
  il codice (``locate``). Gli LLM sbagliano l'aritmetica dei caratteri, e il
  formato P0 con ``start``/``end`` ne era la prima fonte di errore.
- **Schema nel prompt.** Ogni esempio dichiara i tipi e i campi richiesti. Le
  fonti annotano insiemi diversi (SourceData non annota i contenitori, WLP non
  tipizza le azioni): con lo schema nel prompt ogni fonte addestra solo cio che
  annota davvero, senza insegnare falsi negativi.
- **Testo prima del task.** Il messaggio utente comincia con il passaggio e
  finisce con l'istruzione, cosi piu task sullo stesso testo condividono il
  prefisso e la cache KV (inferenza rapida).
- **JSON compatto.** Array brevi al posto di oggetti prolissi dove possibile:
  meno token generati, meno latenza.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ntruth.schemas.count_registry import CountLifecyclePhase

FAST_EXTRACT_VERSION = "ntruth-fast-extract/1.0.0"

SYSTEM_PROMPT = (
    "You are the N-Truth fast extractor. You read one passage from a scientific paper "
    "or a laboratory protocol and extract only what the passage states. Copy every "
    "mention exactly as it is written in the passage. Never infer, never add facts, "
    "never judge the study or its design. Answer with JSON only."
)


class FastTask(StrEnum):
    ENTITIES = "entities"
    COUNTS = "counts"
    QUANTITIES = "quantities"
    EVENTS = "events"
    RELATIONS = "relations"
    GENERAL = "general"  # istruzioni native di altri dataset (SciRIFF), gia in prompt


#: Tipi di entita con definizione breve, per famiglia di fonte.
ENTITY_TYPES: dict[str, str] = {
    # Entita biomediche (SourceData).
    "SMALL_MOLECULE": "chemical compounds and drugs",
    "GENEPROD": "genes and gene products such as proteins and RNAs",
    "SUBCELLULAR": "subcellular components such as organelles and compartments",
    "CELL_LINE": "named cell lines",
    "CELL_TYPE": "cell types",
    "TISSUE": "tissues and organs",
    "ORGANISM": "organisms and species",
    "DISEASE": "diseases",
    "EXP_ASSAY": "experimental assays and measurement methods",
    # Materiali di laboratorio (WLP).
    "REAGENT": "substances, solutions and biological material being handled",
    "CONTAINER": "containers and places that hold material, such as tubes, wells and plates",
    "DEVICE": "instruments and machines",
    "METHOD": "named techniques or procedures",
    "SEAL": "lids, caps and seals",
}

#: Tipi di unita sperimentale e di campionamento (ontologia N-Truth dei nodi).
UNIT_TYPE_HINT = (
    "the experimental or sampling unit that is counted, as a node type "
    "(for example Animal, Cage, Well, Plate, Batch, Aliquot, HumanDonor, Field, ROI)"
)

UNIT_TYPE_DEFAULT = "experimental or sampling units of this type"

COUNT_QUANTIFIERS = ("EXACT", "APPROXIMATE", "RANGE", "LOWER_BOUND", "UPPER_BOUND", "NOT_REPORTED")

#: Fase del ciclo di vita di un conteggio (vocabolario chiuso del registro canonico),
#: chiesta solo dagli esempi che la annotano (``TaskSpec.count_stages``); "" quando il
#: passaggio non dice a quale fase appartiene il numero.
COUNT_STAGES = tuple(phase.value for phase in CountLifecyclePhase)
COUNT_STAGE_HELP = {
    "planned": "the number the study planned or calculated before the experiment",
    "allocated": "units assigned or randomized to groups",
    "treated": "units that received a treatment or procedure",
    "observed": "units in which the outcome was measured or that completed the study",
    "excluded": "units excluded, lost, dead or removed",
    "analyzed": "units included in the analysis",
}

EVENT_TYPES: dict[str, str] = {
    "transfer": "adding or moving material into a container",
    "spin": "centrifugation",
    "temperature": "heating, cooling or incubating at a temperature",
    "mix": "mixing, vortexing, pipetting up and down",
    "wash": "washing or rinsing",
    "measure": "measuring, imaging, reading",
    "remove": "removing or collecting part of a mixture",
    "create": "preparing or making a new material",
    "destroy": "discarding",
    "convert": "reactions that turn one material into another",
    "seal": "closing or sealing",
    "wait": "waiting for a time",
    "other": "any other step",
}

RELATION_TYPES: dict[str, str] = {
    "nested_in": "a unit is contained in a larger unit (wells in plates, cells in animals)",
    "derived_from": "a material or sample is obtained from another one",
    "located_in": "a material is placed in a container or place",
    "part_of": "an object is a part of another object",
}

QUANTITY_SCOPES = {
    "all": "every measured quantity (numbers with or without a unit)",
    "material_amounts": "amounts and concentrations of materials",
}


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """Che cosa chiede un esempio: e l'unica fonte del testo del task."""

    task: FastTask
    entity_types: tuple[str, ...] = ()
    with_roles: bool = False
    event_fields: tuple[str, ...] = ()
    event_typed: bool = False
    relation_types: tuple[str, ...] = ()
    quantity_scope: str = "all"
    instruction: str = ""  # solo per GENERAL
    count_stages: bool = False  # conteggi con la fase del ciclo di vita (silver v1.3)
    # Unita "" quando il passaggio non dice che cosa conta il numero (silver v1.4):
    # il modello si astiene sul tipo invece di indovinarlo.
    count_unit_optional: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "task": self.task.value,
            "entity_types": list(self.entity_types),
            "with_roles": self.with_roles,
            "event_fields": list(self.event_fields),
            "event_typed": self.event_typed,
            "relation_types": list(self.relation_types),
            "quantity_scope": self.quantity_scope,
        }
        # Solo se chiesta: senza fase i record restano identici byte per byte a E18.
        if self.count_stages:
            payload["count_stages"] = True
        if self.count_unit_optional:
            payload["count_unit_optional"] = True
        return payload


EVENT_FIELD_HELP = {
    "objects": "what the action acts on",
    "using": "devices or methods it uses",
    "site": "the container or place where it happens",
    "settings": "conditions such as time, temperature or speed",
    "products": "new materials it produces",
}


def task_instruction(spec: TaskSpec) -> str:
    """Testo del task, deterministico: lo stesso in training e in inferenza."""

    if spec.task is FastTask.ENTITIES:
        lines = ["Task: list every mention of the following types, in text order."]
        lines += [
            f"- {name}: {ENTITY_TYPES.get(name, UNIT_TYPE_DEFAULT)}" for name in spec.entity_types
        ]
        if spec.with_roles:
            lines.append(
                "For GENEPROD and SMALL_MOLECULE also give the experimental role: C if the "
                "experimenter controls or perturbs it, M if it is measured, empty otherwise."
            )
            lines.append(
                "Output: a JSON array of [mention, TYPE, role] triples, [] if none. "
                'Example: [["p53", "GENEPROD", "M"], ["HeLa", "CELL_LINE", ""]]'
            )
        else:
            lines.append(
                "Output: a JSON array of [mention, TYPE] pairs, [] if none. "
                'Example: [["HeLa", "CELL_LINE"]]'
            )
        return "\n".join(lines)
    if spec.task is FastTask.COUNTS:
        if spec.count_stages:
            unit_help = UNIT_TYPE_HINT
            if spec.count_unit_optional:
                unit_help += (
                    ', or "" if the passage does not say what is counted or it is none of '
                    "these types"
                )
            return "\n".join(
                [
                    "Task: list every count of units, samples or observations stated in the "
                    "passage, in text order, including counts that are said to be not reported.",
                    "For each give: quote (the words stating the count, copied), n (the number or "
                    "null), low and high (for ranges, else null), quantifier (one of "
                    + ", ".join(COUNT_QUANTIFIERS)
                    + f"), unit ({unit_help}), stage (the lifecycle stage the passage "
                    "states for these units, one of:",
                    *(f"- {name}: {COUNT_STAGE_HELP[name]}" for name in COUNT_STAGES),
                    'or "" if the passage does not say).',
                    'Output: a JSON array of objects, [] if none. Example: [{"quote": '
                    '"n = 8 mice per group", "n": 8, "low": null, "high": null, "quantifier": '
                    '"EXACT", "unit": "Animal", "stage": "allocated"}]',
                ]
            )
        return "\n".join(
            [
                "Task: list every count of units, samples or observations stated in the passage, "
                "in text order, including counts that are said to be not reported.",
                "For each give: quote (the words stating the count, copied), n (the number or "
                "null), low and high (for ranges, else null), quantifier (one of "
                + ", ".join(COUNT_QUANTIFIERS)
                + f"), unit ({UNIT_TYPE_HINT}).",
                'Output: a JSON array of objects, [] if none. Example: [{"quote": "n = 8 wells", '
                '"n": 8, "low": null, "high": null, "quantifier": "EXACT", "unit": "Well"}]',
            ]
        )
    if spec.task is FastTask.QUANTITIES:
        return "\n".join(
            [
                f"Task: list {QUANTITY_SCOPES[spec.quantity_scope]} in the passage, in text order.",
                "For each give: quantity (copied), unit (copied, empty if none), entity (what is "
                "measured, copied, empty if not stated), property (the measured property, "
                "copied, empty if not stated).",
                'Output: a JSON array of objects, [] if none. Example: [{"quantity": "250 ul", '
                '"unit": "ul", "entity": "lysis buffer", "property": ""}]',
            ]
        )
    if spec.task is FastTask.EVENTS:
        lines = [
            "Task: list the procedural steps in the order in which they are performed "
            "(not necessarily the order of the sentences).",
            "For each step give: action (the verb, copied)",
        ]
        if spec.event_typed:
            lines[-1] += ", type (one of: " + ", ".join(EVENT_TYPES) + ")"
        for name in spec.event_fields:
            lines[-1] += f", {name} ({EVENT_FIELD_HELP[name]})"
        lines[-1] += (
            '. Copy every mention; use [] when a list is empty and "" when a text is missing.'
        )
        keys = ["action", *(["type"] if spec.event_typed else []), *spec.event_fields]
        example = {
            key: ([] if key in {"objects", "using", "settings", "products"} else "") for key in keys
        }
        example["action"] = "Centrifuge"
        lines.append(
            "Output: a JSON array of objects with keys "
            + ", ".join(keys)
            + ", [] if none. Example: "
            + json.dumps([example])
        )
        return "\n".join(lines)
    if spec.task is FastTask.RELATIONS:
        lines = [
            "Task: list the relations that the passage states explicitly between two mentions."
        ]
        lines += [f"- {name}: {RELATION_TYPES[name]}" for name in spec.relation_types]
        lines.append(
            "Output: a JSON array of [relation, source, target] triples with source and target "
            'copied from the passage, [] if none. Example: [["nested_in", "wells", "plates"]]'
        )
        return "\n".join(lines)
    return spec.instruction


def build_messages(text: str, spec: TaskSpec) -> list[dict[str, str]]:
    """Prompt condiviso da training e inferenza: passaggio prima, task dopo."""

    if spec.task is FastTask.GENERAL:
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": spec.instruction},
        ]
    user = f"<passage>\n{text}\n</passage>\n\n{task_instruction(spec)}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def serialize_target(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


@dataclass(frozen=True, slots=True)
class FastExample:
    """Un esempio di training o valutazione, indipendente dalla fonte."""

    example_id: str
    source: str
    split: str
    group_id: str
    text: str
    spec: TaskSpec
    target: Any
    licence: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def messages(self) -> list[dict[str, str]]:
        answer = self.target if isinstance(self.target, str) else serialize_target(self.target)
        return [*build_messages(self.text, self.spec), {"role": "assistant", "content": answer}]

    def to_record(self) -> dict[str, Any]:
        return {
            "example_id": self.example_id,
            "source": self.source,
            "split": self.split,
            "group_id": self.group_id,
            "licence": self.licence,
            "spec": self.spec.to_dict(),
            "instruction": self.spec.instruction if self.spec.task is FastTask.GENERAL else "",
            "text": self.text,
            "target": self.target,
            "metadata": dict(self.metadata),
        }


def spec_from_dict(payload: Mapping[str, Any], instruction: str = "") -> TaskSpec:
    return TaskSpec(
        task=FastTask(payload["task"]),
        entity_types=tuple(payload.get("entity_types", ())),
        with_roles=bool(payload.get("with_roles", False)),
        event_fields=tuple(payload.get("event_fields", ())),
        event_typed=bool(payload.get("event_typed", False)),
        relation_types=tuple(payload.get("relation_types", ())),
        quantity_scope=str(payload.get("quantity_scope", "all")),
        instruction=instruction,
        count_stages=bool(payload.get("count_stages", False)),
        count_unit_optional=bool(payload.get("count_unit_optional", False)),
    )


# ---------------------------------------------------------------------------
# Verifica delle menzioni
# ---------------------------------------------------------------------------

_WS = re.compile(r"\s+")


def normalize_mention(value: str) -> str:
    return _WS.sub(" ", value).strip().casefold()


def mention_in_text(mention: str, text: str) -> bool:
    needle = normalize_mention(mention)
    return bool(needle) and needle in normalize_mention(text)


def locate(mention: str, text: str, start: int = 0) -> tuple[int, int] | None:
    """Offset della menzione a partire da ``start`` (spazi normalizzati); None se assente."""

    pattern = r"\s+".join(re.escape(part) for part in mention.split())
    if not pattern:
        return None
    match = re.compile(pattern, re.IGNORECASE).search(text, start)
    return (match.start(), match.end()) if match else None


def mentions_of(task: FastTask, value: Any) -> list[str]:
    """Tutte le stringhe che il modello dichiara copiate dal testo."""

    out: list[str] = []
    if not isinstance(value, list):
        return out
    for item in value:
        if task is FastTask.ENTITIES and isinstance(item, list) and item:
            out.append(str(item[0]))
        elif task is FastTask.RELATIONS and isinstance(item, list) and len(item) >= 3:
            out += [str(item[1]), str(item[2])]
        elif isinstance(item, dict):
            # Nei conteggi ``unit`` e un tipo di nodo, non testo copiato.
            copied = {
                FastTask.COUNTS: ("quote",),
                FastTask.QUANTITIES: ("quantity", "unit", "entity", "property"),
                FastTask.EVENTS: ("action", "site"),
            }.get(task, ())
            for key in copied:
                if item.get(key):
                    out.append(str(item[key]))
            if task is FastTask.EVENTS:
                for key in ("objects", "using", "settings", "products"):
                    out += [str(v) for v in item.get(key) or [] if v]
    return out


# ---------------------------------------------------------------------------
# Parsing dell'output
# ---------------------------------------------------------------------------


def parse_output(raw: str) -> Any | None:
    """Primo valore JSON (array o oggetto) nella risposta; None se non c'e."""

    text = raw.strip()
    for opener in ("[", "{"):
        start = text.find(opener)
        if start < 0:
            continue
        try:
            value, _ = json.JSONDecoder().raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        return value
    return None


# ---------------------------------------------------------------------------
# Metriche
# ---------------------------------------------------------------------------


@dataclass
class PRF:
    correct: float = 0.0
    predicted: float = 0.0
    gold: float = 0.0

    def add(self, gold: Iterable[Any], predicted: Iterable[Any]) -> None:
        g, p = Counter(gold), Counter(predicted)
        self.correct += sum((g & p).values())
        self.predicted += sum(p.values())
        self.gold += sum(g.values())

    @property
    def precision(self) -> float:
        return self.correct / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        return self.correct / self.gold if self.gold else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return (
            2 * p * r / (p + r) if p + r else (1.0 if not self.gold and not self.predicted else 0.0)
        )

    def as_dict(self) -> dict[str, float]:
        return {
            "precision": self.precision,
            "recall": self.recall,
            "f1": self.f1,
            "gold": self.gold,
            "predicted": self.predicted,
        }


def _n(value: Any) -> str:
    return normalize_mention(str(value)) if value not in (None, "") else ""


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def kendall_tau(order: Sequence[int]) -> float:
    """Tau di Kendall tra le posizioni gold di azioni abbinate e il loro ordine previsto."""

    pairs = concordant = 0
    for i in range(len(order)):
        for j in range(i + 1, len(order)):
            pairs += 1
            concordant += 1 if order[i] < order[j] else -1
    return concordant / pairs if pairs else 1.0


@dataclass
class TaskScore:
    """Accumulatore per task: una sola classe, campi usati secondo il task."""

    main: PRF = field(default_factory=PRF)
    detail: dict[str, PRF] = field(default_factory=dict)
    taus: list[float] = field(default_factory=list)
    examples: int = 0
    parse_failures: int = 0
    mentions: int = 0
    unsupported_mentions: int = 0

    def part(self, name: str) -> PRF:
        return self.detail.setdefault(name, PRF())

    def as_dict(self) -> dict[str, Any]:
        return {
            "examples": self.examples,
            "json_valid_rate": 1 - self.parse_failures / self.examples if self.examples else 0.0,
            "main": self.main.as_dict(),
            "detail": {name: prf.as_dict() for name, prf in sorted(self.detail.items())},
            "event_order_tau": sum(self.taus) / len(self.taus) if self.taus else None,
            "unsupported_mention_rate": (
                self.unsupported_mentions / self.mentions if self.mentions else 0.0
            ),
        }


def score_example(
    score: TaskScore, spec: TaskSpec, text: str, gold: Any, raw: str, *, set_scoring: bool = False
) -> None:
    """Aggiorna il punteggio del task con una predizione grezza.

    ``set_scoring`` confronta insiemi invece di occorrenze (gold che elenca ogni
    entita una volta sola, come B4).
    """

    score.examples += 1
    predicted = parse_output(raw)
    if predicted is None:
        score.parse_failures += 1
        predicted = []
    said = mentions_of(spec.task, predicted)
    score.mentions += len(said)
    score.unsupported_mentions += sum(1 for m in said if not mention_in_text(m, text))
    task = spec.task
    if set_scoring and isinstance(predicted, list) and isinstance(gold, list):
        predicted = [
            list(x)
            for x in dict.fromkeys(tuple(map(_n, i)) for i in predicted if isinstance(i, list))
        ]
        gold = [
            list(x) for x in dict.fromkeys(tuple(map(_n, i)) for i in gold if isinstance(i, list))
        ]
    if task is FastTask.ENTITIES:

        def items(value: Any, width: int) -> list[tuple[str, ...]]:
            return [
                tuple(_n(x) for x in item[:width])
                for item in _list(value)
                if isinstance(item, list) and len(item) >= min(width, 2)
            ]

        score.main.add(items(gold, 2), items(predicted, 2))
        score.part("mention_only").add(
            [i[0] for i in items(gold, 1)], [i[0] for i in items(predicted, 1)]
        )
        if spec.with_roles:
            role_g = [i for i in items(gold, 3) if len(i) == 3 and i[2]]
            role_p = [i for i in items(predicted, 3) if len(i) == 3 and i[2]]
            score.part("roles").add(role_g, role_p)
    elif task is FastTask.COUNTS:

        def counts(value: Any) -> list[tuple[str, ...]]:
            return [
                (
                    _n(c.get("n")),
                    _n(c.get("low")),
                    _n(c.get("high")),
                    _n(c.get("quantifier")),
                    _n(c.get("unit")),
                )
                for c in _list(value)
                if isinstance(c, dict)
            ]

        score.main.add(counts(gold), counts(predicted))
        score.part("value_and_quantifier").add(
            [c[:4] for c in counts(gold)], [c[:4] for c in counts(predicted)]
        )
        if spec.count_stages:

            def staged(value: Any) -> list[tuple[str, ...]]:
                return [
                    (*key, _n(c.get("stage")))
                    for key, c in zip(
                        counts(value), (c for c in _list(value) if isinstance(c, dict)), strict=True
                    )
                ]

            score.part("with_stage").add(staged(gold), staged(predicted))
    elif task is FastTask.QUANTITIES:

        def qty(value: Any, keys: tuple[str, ...]) -> list[tuple[str, ...]]:
            return [tuple(_n(q.get(k)) for k in keys) for q in _list(value) if isinstance(q, dict)]

        score.main.add(qty(gold, ("quantity",)), qty(predicted, ("quantity",)))
        score.part("with_entity").add(
            qty(gold, ("quantity", "entity")), qty(predicted, ("quantity", "entity"))
        )
        score.part("with_unit").add(
            qty(gold, ("quantity", "unit")), qty(predicted, ("quantity", "unit"))
        )
    elif task is FastTask.EVENTS:
        gold_events = [e for e in _list(gold) if isinstance(e, dict)]
        pred_events = [e for e in _list(predicted) if isinstance(e, dict)]
        score.main.add(
            [_n(e.get("action")) for e in gold_events], [_n(e.get("action")) for e in pred_events]
        )
        # Abbinamento in ordine di occorrenza: la k-esima "Add" prevista alla k-esima gold.
        slots: dict[str, list[int]] = {}
        for index, event in enumerate(gold_events):
            slots.setdefault(_n(event.get("action")), []).append(index)
        matched: list[tuple[int, dict[str, Any]]] = []
        for event in pred_events:
            queue = slots.get(_n(event.get("action")))
            if queue:
                matched.append((queue.pop(0), event))
        if len(matched) >= 2:
            score.taus.append(kendall_tau([g for g, _ in matched]))
        for key in ("objects", "using", "settings", "products"):
            if key not in spec.event_fields:
                continue
            g_args = [(i, _n(v)) for i, e in enumerate(gold_events) for v in _list(e.get(key))]
            p_args = [(g, _n(v)) for g, e in matched for v in _list(e.get(key))]
            score.part(key).add(g_args, p_args)
        if "site" in spec.event_fields:
            score.part("site").add(
                [(i, _n(e.get("site"))) for i, e in enumerate(gold_events) if e.get("site")],
                [(g, _n(e.get("site"))) for g, e in matched if e.get("site")],
            )
        if spec.event_typed:
            score.part("type").add(
                [(i, _n(e.get("type"))) for i, e in enumerate(gold_events)],
                [(g, _n(e.get("type"))) for g, e in matched],
            )
    elif task is FastTask.RELATIONS:

        def triples(value: Any) -> list[tuple[str, ...]]:
            return [
                tuple(_n(x) for x in item[:3])
                for item in _list(value)
                if isinstance(item, list) and len(item) >= 3
            ]

        score.main.add(triples(gold), triples(predicted))


#: Pesi del punteggio composito per la selezione dei checkpoint: i task piu vicini
#: alle decisioni di N-Truth (conteggi, relazioni, ordine) pesano di piu.
SELECTION_WEIGHTS = {
    FastTask.COUNTS.value: 0.25,
    FastTask.RELATIONS.value: 0.20,
    FastTask.EVENTS.value: 0.20,
    FastTask.QUANTITIES.value: 0.15,
    FastTask.ENTITIES.value: 0.20,
}


def composite_score(per_task: Mapping[str, Mapping[str, Any]]) -> float:
    """Media pesata del F1 principale; l'ordine degli eventi entra come (F1 + tau)/2."""

    total = weight_sum = 0.0
    for task, weight in SELECTION_WEIGHTS.items():
        report = per_task.get(task)
        if not report or not report.get("examples"):
            continue
        value = float(report["main"]["f1"])
        if task == FastTask.EVENTS.value and report.get("event_order_tau") is not None:
            value = (value + (float(report["event_order_tau"]) + 1) / 2) / 2
        total += weight * value
        weight_sum += weight
    return total / weight_sum if weight_sum else 0.0
