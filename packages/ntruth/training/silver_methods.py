"""Silver dai Metodi reali: passaggi da JATS CC BY, validazione e riconciliazione.

Il silver porta testo reale di sezioni Metodi nei task dell'estrattore rapido che
oggi hanno solo supervisione sintetica (unita sperimentali, conteggi, relazioni
nested_in/derived_from) o poca (quantita). Le annotazioni vengono da un modello
insegnante con linee guida scritte (``training/silver/GUIDELINES.md``), due
passate indipendenti e adjudication dei disaccordi; qui c'e solo codice
deterministico:

- estrazione dei paragrafi Metodi dal JATS (niente tabelle, figure, formule);
- segnali per la selezione stratificata dei passaggi;
- validatori fail-closed: ogni stringa copiata deve stare nel passaggio, ogni
  numero di un conteggio nella sua citazione, ogni tipo nell'inventario;
- espansione delle unita a ogni occorrenza nel testo (convenzione P0);
- accordo tra passate prima dell'adjudication;
- esempi nel formato del build, con gli stessi TaskSpec di P0, B4 e MeasEval.

Il silver non e gold e non e l'ancora reale: non entra mai in un test gold e non
sblocca ``HOLD_PENDING_REAL_ANCHOR``.
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from ntruth.training.fast_extract import (
    COUNT_QUANTIFIERS,
    COUNT_STAGES,
    FastExample,
    FastTask,
    TaskSpec,
    locate,
    normalize_mention,
)
from ntruth.training.fast_sources import MEASEVAL_SPEC, P0_COUNT_SPEC, P0_RELATION_SPEC, UNIT_SPEC

SILVER_SOURCE = "silver_methods"
#: Silver mirato ai costrutti rari (v1.3): fonte distinta per tetti e sviluppo propri.
SILVER_TARGETED_SOURCE = "silver_targeted"
#: Terzo giro mirato (v1.4, costrutti ancora scarsi): fonte distinta come il primo mirato.
SILVER_TARGETED2_SOURCE = "silver_targeted2"
SILVER_TASKS = ("units", "counts", "relations", "quantities")
RELATION_TYPES = ("nested_in", "derived_from")
UNIT_TYPES = tuple(UNIT_SPEC.entity_types)

#: Stesso contratto dei dati esistenti: unita e conteggi come P0/B4, quantita come MeasEval.
TASK_SPECS: dict[str, TaskSpec] = {
    "units": UNIT_SPEC,
    "counts": P0_COUNT_SPEC,
    "relations": P0_RELATION_SPEC,
    "quantities": MEASEVAL_SPEC,
}
#: Conteggi con la fase del ciclo di vita (linee guida v1.3): stesso task, un campo in piu.
COUNT_STAGE_SPEC = TaskSpec(FastTask.COUNTS, count_stages=True)
#: Linee guida v1.4: unita "" quando il passaggio non dice che cosa conta il numero
#: (prima il task andava in skip e usciva dal training). La v1.5 chiarisce casi
#: ricorrenti senza cambiare lo schema: l'unita "" resta ammessa.
GUIDELINES_VERSION = "1.5"
COUNT_UNIT_OPTIONAL_GUIDELINES = frozenset({"1.4", "1.5"})
COUNT_V14_SPEC = TaskSpec(FastTask.COUNTS, count_stages=True, count_unit_optional=True)
_COUNT_KEYS = frozenset({"quote", "n", "low", "high", "quantifier", "unit"})

# ---------------------------------------------------------------------------
# Passaggi dal JATS
# ---------------------------------------------------------------------------

_SKIP_TAGS = {
    "table-wrap",
    "table",
    "fig",
    "disp-formula",
    "supplementary-material",
    "graphic",
    "media",
    "alternatives",
    "fn",
}
_EXCLUDED_TITLES = re.compile(
    r"ethic|data availab|code availab|availability of|software availab|funding|"
    r"author contribution|competing|conflict|acknowledg|key resources|reagents? table|"
    r"resource table|supplement|materials availab|lead contact|declaration|consent|"
    r"abbreviation|reporting summary|chemicals and reagents|antibodies$",
    re.IGNORECASE,
)
_SUP_NUMERIC = re.compile(r"^\s*[-+\N{MINUS SIGN}]?\d+(?:\.\d+)?\s*$")
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")
_WS = re.compile(r"\s+")
_SPACES = re.compile("[\N{NO-BREAK SPACE}\N{THIN SPACE}\N{NARROW NO-BREAK SPACE}]")

MIN_WORDS, MAX_WORDS = 40, 300


@dataclass(frozen=True, slots=True)
class Passage:
    passage_id: str
    pmcid: str
    section_path: tuple[str, ...]
    text: str

    @property
    def words(self) -> int:
        return len(self.text.split())


def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _text(element: ET.Element) -> str:
    """Testo del paragrafo senza tabelle, figure e formule a blocco."""

    parts: list[str] = [element.text or ""]
    for child in element:
        tag = _local(child.tag)
        if tag not in _SKIP_TAGS:
            inner = _text(child)
            # Esponenti numerici: "10<sup>4</sup>" diventa "10^4", non il numero 104.
            if tag == "sup" and _SUP_NUMERIC.match(inner) and "".join(parts)[-1:].isdigit():
                inner = "^" + inner
            parts.append(inner)
        parts.append(child.tail or "")
    return "".join(parts)


def _clean(text: str) -> str:
    text = _SPACES.sub(" ", text)
    return _WS.sub(" ", text).strip()


def _title(sec: ET.Element) -> str:
    title = next((c for c in sec if _local(c.tag) == "title"), None)
    return _clean("".join(title.itertext())) if title is not None else ""


def _split_long(text: str) -> list[str]:
    """Paragrafi lunghi in blocchi di frasi intere entro ``MAX_WORDS``."""

    if len(text.split()) <= MAX_WORDS:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        if current and len(" ".join([*current, sentence]).split()) > MAX_WORDS:
            chunks.append(" ".join(current))
            current = []
        current.append(sentence)
    if current:
        chunks.append(" ".join(current))
    return [c for c in chunks if len(c.split()) <= MAX_WORDS * 1.3]


_METHODS_TITLE = re.compile(
    r"^\s*(?:\d+[.\s]*)?(?:materials? and methods|methods|methods and materials|"
    r"experimental procedures|materials and experimental methods|star\s*\W?\s*methods|"
    r"experimental section|methodology|online methods)\b",
    re.IGNORECASE,
)


def methods_sections(root: ET.Element) -> list[ET.Element]:
    """Sezioni Metodi di primo livello del corpo (``sec-type`` o titolo).

    Stessa regola dell'ammissione in ``training/silver/harvest_methods.py``.
    """

    body = next((e for e in root.iter() if _local(e.tag) == "body"), None)
    if body is None:
        return []
    found: list[ET.Element] = []
    inside: set[int] = set()
    for sec in body.iter():
        if _local(sec.tag) != "sec" or id(sec) in inside:
            continue
        sec_type = (sec.attrib.get("sec-type") or "").lower()
        if "method" in sec_type or _METHODS_TITLE.match(_title(sec)):
            found.append(sec)
            inside.update(id(node) for node in sec.iter())
    return found


def methods_passages(pmcid: str, sections: Sequence[ET.Element]) -> list[Passage]:
    """Passaggi dei Metodi: paragrafi (o loro blocchi) di 40-300 parole, in ordine."""

    out: list[Passage] = []

    def walk(sec: ET.Element, path: tuple[str, ...]) -> None:
        title = _title(sec)
        here = (*path, title) if title else path
        if title and _EXCLUDED_TITLES.search(title):
            return
        pending: list[str] = []
        for child in sec:
            tag = _local(child.tag)
            if tag == "p":
                paragraph = _clean(_text(child))
                if not paragraph:
                    continue
                pending.append(paragraph)
                joined = " ".join(pending)
                if len(joined.split()) >= MIN_WORDS:
                    for chunk in _split_long(joined):
                        if len(chunk.split()) >= MIN_WORDS:
                            out.append(_passage(pmcid, here, chunk))
                    pending = []
            elif tag == "sec":
                pending = []
                walk(child, here)

    for sec in sections:
        walk(sec, ())
    return out


def _passage(pmcid: str, path: tuple[str, ...], text: str) -> Passage:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return Passage(f"{pmcid}:{digest}", pmcid, path, text)


# ---------------------------------------------------------------------------
# Segnali per la selezione
# ---------------------------------------------------------------------------

_NUMBER = (
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|"
    r"twenty|thirty|forty|fifty|sixty|hundred)"
)
_UNIT_NOUNS = (
    r"(?:mice|mouse|rats?|animals?|pups?|litters?|dams?|cages?|patients?|donors?|"
    r"participants?|subjects?|volunteers?|individuals?|wells?|plates?|dishes?|flasks?|"
    r"coverslips?|fields?|images?|sections?|slices?|cells|neurons|organoids?|spheroids?|"
    r"explants?|samples?|specimens?|biopsies|replicates?|experiments?|embryos?|larvae|fish|"
    r"flies|worms|libraries|runs?|batches|aliquots?|cultures?|ROIs?|regions?|slides?|"
    r"nuclei|colonies|clones?|lines|tumou?rs|eyes|hemispheres|hearts|brains|pools?)"
)
COUNT_PATTERNS = (
    re.compile(r"\bn\s*[=≥≤>]\s*\d", re.IGNORECASE),
    re.compile(rf"\b{_NUMBER}\s+(?:[\w/-]+\s+){{0,3}}?{_UNIT_NOUNS}\b", re.IGNORECASE),
    re.compile(r"\b(?:duplicates?|triplicates?|quadruplicates?)\b", re.IGNORECASE),
)
RELATION_PATTERNS = (
    re.compile(
        r"\bper (?:cage|well|dish|plate|coverslip|animal|mouse|rat|litter|dam|donor|patient|"
        r"section|slice|field|image|embryo|fish|sample|culture|slide)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:from each|in each|obtained from|isolated from|derived from|collected from|"
        r"harvested from|dissected from|pooled|housed|seeded (?:in|into|onto)|"
        r"plated (?:in|into|onto)|cut from|prepared from|extracted from)\b",
        re.IGNORECASE,
    ),
)
QUANTITY_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:[µμu]?[lLgmM]|mol|h|min|s|°C|%|rpm|[x\N{MULTIPLICATION SIGN}] ?g|mg/kg|[nµμmc]m|kDa|bp)\b"
)


def signals(text: str) -> dict[str, int]:
    return {
        "counts": sum(len(p.findall(text)) for p in COUNT_PATTERNS),
        "relations": sum(len(p.findall(text)) for p in RELATION_PATTERNS),
        "quantities": len(QUANTITY_PATTERN.findall(text)),
    }


def signal_score(sig: Mapping[str, int]) -> float:
    return (
        2.0 * min(sig["counts"], 6)
        + 2.0 * min(sig["relations"], 4)
        + 0.3 * min(sig["quantities"], 8)
    )


# ---------------------------------------------------------------------------
# Validazione delle annotazioni (fail-closed)
# ---------------------------------------------------------------------------

#: Caratteri quasi identici che un annotatore puo scambiare copiando. La mappa e uno
#: a uno, quindi gli offset restano validi: il confronto avviene sul testo "piegato",
#: il valore salvato e sempre la forma esatta del passaggio.
_CONFUSABLES = str.maketrans(
    {
        "\N{MICRO SIGN}": "\N{GREEK SMALL LETTER MU}",
        "\N{MINUS SIGN}": "-",
        "\N{EN DASH}": "-",
        "\N{HYPHEN}": "-",
        "\N{NON-BREAKING HYPHEN}": "-",
        "\N{MULTIPLICATION SIGN}": "x",
        "\N{RIGHT SINGLE QUOTATION MARK}": "'",
        "\N{LEFT SINGLE QUOTATION MARK}": "'",
        "\N{PRIME}": "'",
        "\N{LEFT DOUBLE QUOTATION MARK}": '"',
        "\N{RIGHT DOUBLE QUOTATION MARK}": '"',
        "\N{NO-BREAK SPACE}": " ",
        "\N{THIN SPACE}": " ",
        "\N{NARROW NO-BREAK SPACE}": " ",
    }
)


_WS_RUN = re.compile(r"\s+")


def _fold(value: str) -> str:
    return value.translate(_CONFUSABLES)


def _find(mention: str, text: str, start: int = 0) -> tuple[int, int] | None:
    """Offset della menzione nel testo, tollerando i caratteri quasi identici."""

    return locate(_fold(mention.strip()), _fold(text), start)


def _in_text(mention: str, text: str) -> bool:
    return bool(mention.strip()) and _find(mention, text) is not None


def _spans_of(mention: str, text: str) -> list[tuple[int, int]]:
    """Tutte le occorrenze (maiuscole e caratteri quasi identici tollerati)."""

    out: list[tuple[int, int]] = []
    start = 0
    while (span := _find(mention, text, start)) is not None:
        out.append(span)
        start = span[0] + 1
    return out


def _best_span(
    mention: str,
    text: str,
    *,
    start: int = 0,
    near: int | None = None,
    within: tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    """L'occorrenza giusta di una stringa copiata dal passaggio.

    Il confronto tollera maiuscole e caratteri quasi identici, ma fra le
    occorrenze vince quella a parola intera e con le stesse maiuscole: prima la
    prima trovata ovunque trasformava "μm" in "μM", "ms" in "MS" e prendeva "TE"
    dentro un'altra parola. Poi conta la posizione: dentro ``within`` (l'unita
    dentro la sua quantita), vicino a ``near`` (entita e proprieta vicino alla
    quantita), oppure la prima da ``start`` in avanti (ordine del testo).
    """

    spans = _spans_of(mention, text)
    if not spans:
        return None
    wanted = _WS_RUN.sub(" ", _fold(mention.strip()))

    def rank(span: tuple[int, int]) -> tuple[int, ...]:
        found = _WS_RUN.sub(" ", _fold(text[span[0] : span[1]]))
        before = text[span[0] - 1] if span[0] > 0 else " "
        after = text[span[1]] if span[1] < len(text) else " "
        bounded = not (
            (wanted[:1].isalnum() and before.isalnum())
            or (wanted[-1:].isalnum() and after.isalnum())
        )
        if within is not None:
            place = 0 if within[0] <= span[0] and span[1] <= within[1] else 1
            position = abs(span[0] - within[0])
        elif near is not None:
            place, position = 0, abs(span[0] - near)
        else:
            place, position = (0 if span[0] >= start else 1), span[0]
        return (place, int(not bounded), int(found != wanted), position)

    return min(spans, key=rank)


_NUMBER_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "thousand": 1000,
    "single": 1,
    "duplicate": 2,
    "duplicates": 2,
    "duplicated": 2,
    "twice": 2,
    "thrice": 3,
    "triplicate": 3,
    "triplicates": 3,
    "triplicated": 3,
    "quadruplicate": 4,
    "quadruplicates": 4,
    "quadruplicated": 4,
    "pair": 2,
    "pairs": 2,
    "dozen": 12,
    "both": 2,
}


def numbers_in(quote: str) -> set[int]:
    """Numeri interi espressi nella citazione, in cifre o in parole (anche "twenty-four")."""

    found = {int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", quote) if x.replace(",", "")}
    # Migliaia separate da uno spazio ("81 561", anche sottile o non separabile).
    # Anche i prefissi: in "2 885 293T cells" il numero e 2 885, seguito dalla linea 293T.
    for group in re.findall(r"\b\d{1,3}(?:[ \u00a0\u2009\u202f]\d{3})+\b", quote):
        parts = re.split(r"\D", group)
        for end in range(2, len(parts) + 1):
            found.add(int("".join(parts[:end])))
    words = re.findall(r"[a-z]+", quote.lower())
    for index, word in enumerate(words):
        if word in _NUMBER_WORDS:
            value = _NUMBER_WORDS[word]
            found.add(value)
            if value >= 20 and index + 1 < len(words) and words[index + 1] in _NUMBER_WORDS:
                found.add(value + _NUMBER_WORDS[words[index + 1]])
    # Composti con centinaia e migliaia ("one hundred and twenty", "two thousand").
    index = 0
    while index < len(words):
        if words[index] not in _NUMBER_WORDS:
            index += 1
            continue
        total = current = 0
        while index < len(words):
            word = words[index]
            joined = word == "and" and index + 1 < len(words) and words[index + 1] in _NUMBER_WORDS
            if word not in _NUMBER_WORDS and not joined:
                break
            if word != "and":
                value = _NUMBER_WORDS[word]
                if value == 100:
                    current = (current or 1) * 100
                elif value == 1000:
                    total, current = total + (current or 1) * 1000, 0
                else:
                    current += value
                found.add(total + current)
            index += 1
    return found


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)

    def fail(self, message: str) -> None:
        self.errors.append(message)

    @property
    def ok(self) -> bool:
        return not self.errors


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ValueError(f"non intero: {value!r}")


def validate_units(text: str, units: Any, report: ValidationReport) -> list[list[str]]:
    """Menzioni distinte di unita con tipo; tornano espanse a ogni occorrenza, in ordine.

    Un elemento e ``[forma, TIPO]`` oppure ``[forma, TIPO, [frasi escluse]]``: le frasi
    escluse contengono la forma ma non indicano un'unita ("plate reader" per "plate"),
    e le occorrenze al loro interno non vengono espanse.
    """

    return [[text[s:e], t] for s, e, t in validate_unit_spans(text, units, report)]


def validate_unit_spans(
    text: str, units: Any, report: ValidationReport
) -> list[tuple[int, int, str]]:
    """Come ``validate_units``, ma con gli offset di ogni occorrenza."""

    if not isinstance(units, list):
        report.fail("units: non e una lista")
        return []
    types: dict[str, str] = {}
    excepts: dict[str, list[str]] = {}
    for item in units:
        shape_ok = (
            isinstance(item, list)
            and len(item) in (2, 3)
            and isinstance(item[0], str)
            and isinstance(item[1], str)
            and (
                len(item) == 2
                or (isinstance(item[2], list) and all(isinstance(x, str) for x in item[2]))
            )
        )
        if not shape_ok:
            report.fail(f"units: elemento malformato {item!r}")
            continue
        mention, unit_type = item[0].strip(), item[1]
        if unit_type not in UNIT_TYPES:
            report.fail(f"units: tipo fuori inventario {unit_type!r}")
            continue
        if not _in_text(mention, text):
            report.fail(f"units: menzione assente dal testo {mention!r}")
            continue
        key = _fold(normalize_mention(mention))
        if types.get(key, unit_type) != unit_type:
            report.fail(f"units: stessa menzione con due tipi {mention!r}")
        types[key] = unit_type
        for phrase in item[2] if len(item) == 3 else []:
            if key not in _fold(normalize_mention(phrase)) or not _in_text(phrase, text):
                report.fail(f"units: frase esclusa {phrase!r} assente o senza {mention!r}")
                continue
            excepts.setdefault(key, []).append(phrase)
    return unit_spans(text, types, excepts)


def _spans(pattern_text: str, folded: str) -> list[tuple[int, int]]:
    pattern = r"\s+".join(re.escape(part) for part in _fold(pattern_text).split())
    return [
        (m.start(), m.end())
        for m in re.finditer(rf"(?<![\w-]){pattern}(?![\w-])", folded, re.IGNORECASE)
    ]


def expand_units(
    text: str, types: Mapping[str, str], excepts: Mapping[str, Sequence[str]] | None = None
) -> list[list[str]]:
    """Ogni occorrenza delle menzioni, in ordine di testo; le piu lunghe vincono (come P0)."""

    return [[text[s:e], t] for s, e, t in unit_spans(text, types, excepts)]


def unit_spans(
    text: str, types: Mapping[str, str], excepts: Mapping[str, Sequence[str]] | None = None
) -> list[tuple[int, int, str]]:
    """Offset e tipo di ogni occorrenza, in ordine di testo (vedi ``expand_units``)."""

    folded = _fold(text)
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, int, str]] = []
    for key in sorted(types, key=len, reverse=True):
        blocked = [
            span for phrase in (excepts or {}).get(key, ()) for span in _spans(phrase, folded)
        ]
        for start, end in _spans(key, folded):
            if any(s <= start and end <= e for s, e in blocked):
                continue
            if any(s < end and start < e for s, e in taken):
                continue
            taken.append((start, end))
            found.append((start, end, types[key]))
    return sorted(found)


def validate_counts(text: str, counts: Any, report: ValidationReport) -> list[dict[str, Any]]:
    if not isinstance(counts, list):
        report.fail("counts: non e una lista")
        return []
    out: list[tuple[int, dict[str, Any]]] = []
    cursor = 0
    # La fase (v1.3) c'e in tutti i conteggi del passaggio o in nessuno.
    staged = bool(counts) and all(isinstance(c, dict) and "stage" in c for c in counts)
    keys = _COUNT_KEYS | {"stage"} if staged else _COUNT_KEYS
    for item in counts:
        if not isinstance(item, dict) or set(item) != keys:
            report.fail(f"counts: chiavi errate {item!r}")
            continue
        if staged and item["stage"] not in ("", *COUNT_STAGES):
            report.fail(f"counts: fase ignota {item['stage']!r}")
            continue
        quote = str(item["quote"])
        span = _best_span(quote, text, start=cursor)
        if span is None:
            report.fail(f"counts: citazione assente dal testo {quote!r}")
            continue
        try:
            n, low, high = (_int_or_none(item[k]) for k in ("n", "low", "high"))
        except ValueError as exc:
            report.fail(f"counts: {exc}")
            continue
        quantifier, unit = item["quantifier"], item["unit"]
        if quantifier not in COUNT_QUANTIFIERS:
            report.fail(f"counts: quantificatore ignoto {quantifier!r}")
            continue
        # v1.4: "" dice che il passaggio non indica che cosa e contato (solo con la fase).
        if unit not in UNIT_TYPES and not (staged and unit == ""):
            report.fail(f"counts: unita fuori inventario {unit!r}")
            continue
        shape_ok = {
            "EXACT": n is not None and low is None and high is None,
            "APPROXIMATE": n is not None and low is None and high is None,
            "LOWER_BOUND": n is not None and low is None and high is None,
            "UPPER_BOUND": n is not None and low is None and high is None,
            "RANGE": n is None and low is not None and high is not None and low < high,
            "NOT_REPORTED": n is None and low is None and high is None,
        }[quantifier]
        if not shape_ok:
            report.fail(f"counts: campi incoerenti con {quantifier} {item!r}")
            continue
        stated = numbers_in(quote)
        for value in (n, low, high):
            if value is not None and value not in stated:
                report.fail(f"counts: {value} non compare nella citazione {quote!r}")
                break
        else:
            # Oltre l'inizio del precedente: due valori identici di seguito sono due
            # occorrenze, non la stessa ancorata due volte.
            cursor = span[0] + 1
            entry = {
                "quote": text[span[0] : span[1]],
                "n": n,
                "low": low,
                "high": high,
                "quantifier": quantifier,
                "unit": unit,
            }
            if staged:
                entry["stage"] = item["stage"]
            out.append((span[0], entry))
    return [entry for _, entry in sorted(out, key=lambda pair: pair[0])]


def validate_relations(text: str, relations: Any, report: ValidationReport) -> list[list[str]]:
    if not isinstance(relations, list):
        report.fail("relations: non e una lista")
        return []
    out: list[list[str]] = []
    for item in relations:
        if not (
            isinstance(item, list) and len(item) == 3 and all(isinstance(x, str) for x in item)
        ):
            report.fail(f"relations: elemento malformato {item!r}")
            continue
        relation, source, target = item
        if relation not in RELATION_TYPES:
            report.fail(f"relations: tipo ignoto {relation!r}")
            continue
        if normalize_mention(source) == normalize_mention(target):
            report.fail(f"relations: sorgente uguale al bersaglio {item!r}")
            continue
        missing = [m for m in (source, target) if not _in_text(m, text)]
        if missing:
            report.fail(f"relations: menzioni assenti dal testo {missing!r}")
            continue
        out.append([relation, _surface(source, text), _surface(target, text)])
    return out


def validate_quantities(
    text: str, quantities: Any, report: ValidationReport
) -> list[dict[str, str]]:
    if not isinstance(quantities, list):
        report.fail("quantities: non e una lista")
        return []
    out: list[tuple[int, dict[str, str]]] = []
    cursor = 0
    for item in quantities:
        if not isinstance(item, dict) or set(item) != {"quantity", "unit", "entity", "property"}:
            report.fail(f"quantities: chiavi errate {item!r}")
            continue
        values = {k: str(item[k] or "").strip() for k in ("quantity", "unit", "entity", "property")}
        quantity = values["quantity"]
        if not quantity or not (re.search(r"\d", quantity) or numbers_in(quantity)):
            report.fail(f"quantities: quantita senza numero {quantity!r}")
            continue
        if values["unit"] and _fold(normalize_mention(values["unit"])) not in _fold(
            normalize_mention(quantity)
        ):
            report.fail(f"quantities: unita fuori dalla quantita {item!r}")
            continue
        missing = [v for v in values.values() if v and not _in_text(v, text)]
        if missing:
            report.fail(f"quantities: stringhe assenti dal testo {missing!r}")
            continue
        span = _best_span(quantity, text, start=cursor)
        assert span is not None
        cursor = span[0] + 1
        values["quantity"] = text[span[0] : span[1]]
        surfaced = dict(values)
        if values["unit"]:
            surfaced["unit"] = _surface(values["unit"], text, within=span)
        for key in ("entity", "property"):
            if values[key]:
                surfaced[key] = _surface(values[key], text, near=span[0])
        out.append((span[0], surfaced))
    # In ordine di testo; a parita di inizio resta l'ordine dell'annotatore.
    return [entry for _, entry in sorted(out, key=lambda pair: pair[0])]


def _surface(
    mention: str,
    text: str,
    *,
    near: int | None = None,
    within: tuple[int, int] | None = None,
) -> str:
    """La forma esatta nel testo (maiuscole e spazi del passaggio)."""

    span = _best_span(mention, text, near=near, within=within)
    return text[span[0] : span[1]] if span else mention


def validate_annotation(
    text: str, annotation: Mapping[str, Any], *, require_all: bool = True
) -> tuple[dict[str, Any], ValidationReport]:
    """Normalizza un'annotazione per passaggio; ogni errore invalida il task che lo contiene.

    Una passata di annotazione deve dare ogni task (o saltarlo): un task mancante e un
    errore, non una lista vuota. L'adjudication (``require_all=False``) da solo i task
    contesi: quelli assenti restano semplicemente fuori.
    """

    report = ValidationReport()
    skip = annotation.get("skip") or {}
    if not isinstance(skip, dict) or any(k not in SILVER_TASKS for k in skip):
        report.fail(f"skip malformato {skip!r}")
        skip = {}
    out: dict[str, Any] = {}
    validators = {
        "units": validate_units,
        "counts": validate_counts,
        "relations": validate_relations,
        "quantities": validate_quantities,
    }
    for task, validator in validators.items():
        if task in skip:
            continue
        if task not in annotation:
            if require_all:
                report.fail(f"{task}: task mancante (annotarlo o metterlo in skip)")
            continue
        task_report = ValidationReport()
        value = validator(text, annotation[task], task_report)
        if task_report.ok:
            out[task] = value
        report.errors += task_report.errors
    return out, report


# ---------------------------------------------------------------------------
# Uniformazione v1.3 e v1.4
# ---------------------------------------------------------------------------

NORMALIZATION_VERSION = "silver-normalize/1.5"

#: Nomi che fanno da testa quando seguono una forma di unita: la forma e allora un
#: modificatore ("cell viability", "animal group", "plate reader", "mouse line") e non
#: un'unita (regola della testa, linee guida v1.3 sezione 3). Elenco chiuso, preso dai
#: contesti reali del primo silver; i nomi di unita sono gestiti a parte.
MODIFIER_HEADS = frozenset(
    {
        "adhesion", "age", "ages", "area", "areas", "behavior", "behaviour",
        "bodies", "body", "care", "center", "centre", "chow", "colony", "committee",
        "core", "count", "counting", "counts", "cycle", "death", "debris", "density",
        "densities", "diameter", "diet", "experiment", "experimental", "experimentation",
        "experiments", "extract", "extracts", "facilities", "facility", "fate", "genotype",
        "genotypes", "group", "groups", "growth", "guide", "guidelines", "handling", "house",
        "housing", "husbandry", "identity", "index", "length", "line", "lines", "lysate",
        "lysates", "marker", "markers", "media", "medium", "membrane", "membranes",
        "migration", "model", "models", "morphology", "number", "numbers", "pellet",
        "pellets", "phenotype", "phenotypes", "preparation", "preparations", "procedure",
        "procedures", "proliferation", "protocol", "protocols", "reader", "readers",
        "research", "room", "rooms", "sex", "shape", "size", "sizes", "sorting", "source",
        "strain", "strains", "studies", "study", "surface", "survival", "suspension",
        "suspensions", "thickness", "type", "types", "viability", "volume", "volumes",
        "weight", "weights", "welfare", "work",
    }
)  # fmt: skip

_ADJACENT = re.compile(r"[ \t]{1,2}")
_EACH_BEFORE = re.compile(r"\b(?:each|every|per)\s+$", re.IGNORECASE)
#: Contenitori: "pups litters" senza virgola non fa di "pups" un modificatore.
_CONTAINER_TYPES = frozenset({"Cage", "Litter", "Cohort", "Plate", "Well", "Pool", "Batch"})
_HEAD_AFTER = re.compile(r"[ \t]+([A-Za-z]+)\b")
_PER_GAP = re.compile(r"\s*(per(?:\s+each)?|/)\s*")
_ATTACHED_BEFORE = re.compile(
    r"(?:\b(?:per|of|each)|/|\d\s*(?:[µμu]?[gl]|mg|ml|mL|µL|μL))\s+(?:the\s+|each\s+)?$"
)
#: Genitivo sassone dopo la forma ("dams' weight", "animal's cage"): v1.4, modificatore.
_POSSESSIVE_AFTER = re.compile("['\N{RIGHT SINGLE QUOTATION MARK}](?:s\\b|(?=\\s+[A-Za-z]))")


def normalize_unit_spans(
    text: str,
    spans: Sequence[tuple[int, int, str]],
    trace: list[tuple[str, int, int]] | None = None,
) -> tuple[list[tuple[int, int, str]], Counter[str]]:
    """Regole v1.3 sulle occorrenze di unita (offset nel passaggio, in ordine).

    - Due forme di unita di seguito: se la prima e un organismo (animale o donatore)
      e un modificatore ("mouse brains", "male mice", "patient samples") ed esce; "HeLa cells" resta il solo
      nome della linea; "96 well plates" perde il "well" di formato; altrimenti le
      due parole sono un nome di unita a due sostantivi ("tissue sections") con il
      tipo della testa.
    - Forma seguita da un nome di ``MODIFIER_HEADS``: e un modificatore ed esce
      (le linee cellulari restano: "HeLa cell line" nomina la linea).

    ``trace`` raccoglie (regola, inizio, fine) di ogni modifica, per la revisione.
    """

    items = list(spans)
    out: list[tuple[int, int, str]] = []
    changes: Counter[str] = Counter()

    def note(rule: str, start: int, end: int) -> None:
        changes[f"units:{rule}"] += 1
        if trace is not None:
            trace.append((rule, start, end))

    index = 0
    while index < len(items):
        start, end, kind = items[index]
        possessive = _POSSESSIVE_AFTER.match(text, end)
        if possessive and (possessive.group().endswith("s") or text[start:end].endswith("s")):
            # v1.4: il possessore modifica il nome che segue ("dams' weight").
            note("possessive_modifier", start, possessive.end())
            index += 1
            continue
        following = items[index + 1] if index + 1 < len(items) else None
        if following is not None and _ADJACENT.fullmatch(text[end : following[0]]):
            next_kind = following[2]
            if kind in {"Animal", "HumanDonor"} and next_kind not in _CONTAINER_TYPES:
                note("organism_modifier", start, end)
                index += 1
                continue
            if kind == "CellLine" and next_kind == "Cell":
                note("cell_line_name_only", following[0], following[1])
                items[index + 1] = items[index]
                index += 1
                continue
            if kind == "Well" and next_kind == "Plate":
                note("well_format", start, end)
                index += 1
                continue
            # Un plurale o un nome dopo "each" e gia una testa ("cells PBMCs", "each
            # dam milk" senza virgola): nessuna fusione.
            surface = text[start:end]
            plural = surface.endswith("s") and not surface.endswith("ss")
            if kind != "CellLine" and not plural and not _EACH_BEFORE.search(text, 0, start):
                note("two_noun_name", start, following[1])
                items[index + 1] = (start, following[1], next_kind)
                index += 1
                continue
        head = _HEAD_AFTER.match(text, end)
        if kind != "CellLine" and head and head.group(1).lower() in MODIFIER_HEADS:
            note("modifier_of_non_unit", start, head.end())
            index += 1
            continue
        out.append((start, end, kind))
        index += 1
    return out, changes


def containment_relations(text: str, spans: Sequence[tuple[int, int, str]]) -> list[list[str]]:
    """``nested_in`` detti da "per" o dalla barra tra due unita ("cells/well", "mice per cage").

    La barra tra due plurali o tra due unita dello stesso tipo e un elenco
    ("males/females", "images/neurons"), non un contenimento. Il contenuto non
    deve essere a sua volta retto da "per", "of" o "each" ("images per animal per
    region", "cells of each donor per well": il "per" si attacca alla testa prima),
    ne essere una quantita di materiale ("20 mg liver/well" e un collocamento).
    """

    out: list[list[str]] = []
    for (s1, e1, k1), (s2, e2, k2) in pairwise(spans):
        gap = _PER_GAP.fullmatch(text[e1:s2])
        if gap is None or _ATTACHED_BEFORE.search(text, 0, s1):
            continue
        inner, outer = text[s1:e1], text[s2:e2]
        if normalize_mention(inner) == normalize_mention(outer):
            continue
        if gap.group(1) == "/" and (k1 == k2 or outer.lower().endswith("s")):
            continue
        out.append(["nested_in", inner, outer])
    return out


_TIME_UNIT = re.compile(
    r"(?:s|sec|secs|seconds?|min|mins|minutes?|h|hr|hrs|hours?|d|days?|wk|wks|weeks?|"
    r"months?)\.?",
    re.IGNORECASE,
)
_TEMPERATURE_UNIT = re.compile(r"°\s*[CF]|\N{DEGREE CELSIUS}")
_SPEED_UNIT = re.compile(r"rpm|r/min|[x\N{MULTIPLICATION SIGN}]\s*g", re.IGNORECASE)
_AGE_AFTER = re.compile(
    r"[\s-]*(?:old|of age|postnatal|of gestation|(?:post|after)[\s-]?fertili[sz]ation)\b",
    re.IGNORECASE,
)
_AGE_BEFORE = re.compile(r"\b(?:aged?|age of|age)\s*[(:]?\s*(?:between\s+)?$", re.IGNORECASE)


#: v1.4: notazione di conteggio "n = 6" (il conteggio porta gia che cosa conta).
_N_NOTATION = re.compile(r"\s*[nN]\s*[=:]")
#: v1.4: "between" non fa parte dell'intervallo ("between 6 and 8 weeks").
_BETWEEN = re.compile(r"between\s+", re.IGNORECASE)
_HYPHENS = "-\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{EN DASH}"
_FIRST_NUMBER = re.compile(
    r"\d|\b(?:" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")\b", re.IGNORECASE
)
#: v1.4: eta con "old" subito dopo la quantita ("8 weeks old"): "old" e dentro.
_AGE_UNIT_END = re.compile(r"(?:days?|weeks?|months?|years?)$", re.IGNORECASE)
_OLD_AFTER = re.compile(r"[ \t]old\b")
#: v1.5: comparatore dopo il numero ("three or more nuclei"): nella quantita, non nell'unita.
_COMPARATOR_AFTER = re.compile(r"or\s+(?:more|fewer|less)\b\s*", re.IGNORECASE)


def normalize_quantities(
    text: str, quantities: Sequence[Mapping[str, str]]
) -> tuple[list[dict[str, str]], Counter[str]]:
    """Regole deterministiche sulle quantita.

    v1.3: parametri di un passo (durata, temperatura, velocita di centrifuga) con
    entita vuota: appartengono al passo, non al materiale (sezione 6). Restano le
    eta ("8 weeks old", "aged 12 weeks") e le quantita con una proprieta nominata
    ("water temperature 21 °C").

    v1.4 (sezione 6):
    - "n = 6" senza entita ne proprieta;
    - "between" fuori dall'intervallo;
    - l'unita non comincia con un trattino ("8-week-old" da ``week-old``);
    - l'unita e cio che segue il numero: le parole prima ("day 3", "PND 21",
      "passage 5", ingrandimenti scritti prima del numero) danno unita "";
    - "old" dopo un'eta resta nella quantita ("8 weeks old").

    v1.5: "or more", "or fewer", "or less" dopo il numero sono comparatori: restano
    nella quantita ma non nell'unita ("three or more nuclei" da ``nuclei``).
    """

    out: list[dict[str, str]] = []
    changes: Counter[str] = Counter()
    cursor = 0
    for item in quantities:
        entry = dict(item)
        between = _BETWEEN.match(entry["quantity"])
        if between and _FIRST_NUMBER.search(entry["quantity"], between.end()):
            entry["quantity"] = entry["quantity"][between.end() :]
            changes["quantities:between_outside"] += 1
        span = _best_span(entry["quantity"], text, start=cursor)
        if span is not None:
            cursor = span[0] + 1
        if _N_NOTATION.match(entry["quantity"]) and (entry["entity"] or entry["property"]):
            entry["entity"] = entry["property"] = ""
            changes["quantities:n_notation"] += 1
        stripped = entry["unit"].lstrip(_HYPHENS).strip()
        if stripped != entry["unit"].strip():
            entry["unit"] = stripped
            changes["quantities:unit_hyphen"] += 1
        comparator = _COMPARATOR_AFTER.match(entry["unit"].strip())
        if comparator is not None:
            entry["unit"] = entry["unit"].strip()[comparator.end() :]
            changes["quantities:comparator_after_number"] += 1
        number = _FIRST_NUMBER.search(entry["quantity"])
        if (
            entry["unit"]
            and number is not None
            and _fold(entry["unit"]) not in _fold(entry["quantity"][number.end() :])
        ):
            entry["unit"] = ""
            changes["quantities:unit_before_number"] += 1
        if (
            span is not None
            and entry["unit"]
            and _AGE_UNIT_END.search(entry["quantity"])
            and _fold(entry["quantity"]).endswith(_fold(entry["unit"]))
        ):
            old = _OLD_AFTER.match(text, span[1])
            if old is not None:
                entry["quantity"] = text[span[0] : old.end()]
                entry["unit"] = entry["unit"] + text[span[1] : old.end()]
                changes["quantities:age_old"] += 1
        unit = entry["unit"].strip()
        if entry["entity"] and not entry["property"] and unit:
            age = span is not None and (
                _AGE_AFTER.match(text, span[1]) is not None
                or _AGE_BEFORE.search(text, 0, span[0]) is not None
            )
            kind = (
                "time"
                if _TIME_UNIT.fullmatch(unit) and not age
                else "temperature"
                if _TEMPERATURE_UNIT.search(unit)
                else "speed"
                if _SPEED_UNIT.fullmatch(unit)
                else None
            )
            if kind is not None:
                entry["entity"] = ""
                changes[f"quantities:step_parameter_{kind}"] += 1
        out.append(entry)
    return out, changes


_DECIMAL = re.compile(r"(?<![\d.])(\d+)\.\d+")


def mean_not_count(count: Mapping[str, Any]) -> bool:
    """v1.4: una media con dispersione o con decimali e una misura, non un conteggio.

    "53.8 ± 3.6 nuclei per mouse" esce; "an average of 9 fields" (intero) resta come
    conteggio APPROXIMATE; "nine 96.96 IFCs" resta (il 9 e detto a parte).
    """

    quote = str(count.get("quote", ""))
    if "\N{PLUS-MINUS SIGN}" in quote:
        return True
    n = count.get("n")
    if n is None:
        return False
    decimals = {int(m.group(1)) for m in _DECIMAL.finditer(quote)}
    plain = numbers_in(_DECIMAL.sub(" ", quote))
    return n in decimals and n not in plain


def normalize_counts(
    counts: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], Counter[str]]:
    kept = [dict(c) for c in counts if not mean_not_count(c)]
    changes: Counter[str] = Counter()
    if len(kept) != len(counts):
        changes["counts:mean_not_count"] += len(counts) - len(kept)
    return kept, changes


def counts_fingerprint(counts: Sequence[Mapping[str, Any]]) -> str:
    """Impronta dei conteggi senza la fase: le fasi annotate a parte valgono solo per quelli."""

    core = [{k: v for k, v in c.items() if k != "stage"} for c in counts]
    return hashlib.sha256(
        json.dumps(core, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]


def normalize_final(
    text: str, record: Mapping[str, Any], raw_units: Any = None
) -> tuple[dict[str, Any], Counter[str]]:
    """Uniformazione v1.3 di un'annotazione finale gia validata.

    ``raw_units`` e la lista delle forme distinte (con le frasi escluse) da cui
    vengono le unita finali: servono gli offset di ogni occorrenza. Senza forme le
    unita e il contenimento restano come sono.
    """

    out = dict(record)
    changes: Counter[str] = Counter()
    spans: list[tuple[int, int, str]] | None = None
    if raw_units is not None and "units" in record:
        report = ValidationReport()
        found = validate_unit_spans(text, raw_units, report)
        if report.ok and [[text[s:e], t] for s, e, t in found] == list(map(list, record["units"])):
            spans, unit_changes = normalize_unit_spans(text, found)
            out["units"] = [[text[s:e], t] for s, e, t in spans]
            changes += unit_changes
    if spans is not None and "relations" in record:
        present = {
            (r, normalize_mention(a), normalize_mention(b)) for r, a, b in record["relations"]
        }
        added = []
        for relation in containment_relations(text, spans):
            key = (relation[0], normalize_mention(relation[1]), normalize_mention(relation[2]))
            if key not in present:
                present.add(key)
                added.append(relation)
        if added:
            out["relations"] = [*record["relations"], *added]
            changes["relations:per_containment"] += len(added)
    if "quantities" in record:
        out["quantities"], quantity_changes = normalize_quantities(text, record["quantities"])
        changes += quantity_changes
    if record.get("counts"):
        out["counts"], count_changes = normalize_counts(record["counts"])
        changes += count_changes
    return out, changes


# ---------------------------------------------------------------------------
# Accordo tra passate e riconciliazione
# ---------------------------------------------------------------------------


def comparable(task: str, value: Sequence[Any]) -> Counter[tuple[str, ...]]:
    """Forma normalizzata per confrontare due annotazioni dello stesso task."""

    if task == "units":
        return Counter((normalize_mention(m), t) for m, t in value)
    if task == "counts":
        return Counter(
            tuple(str(c.get(k, "")) for k in ("n", "low", "high", "quantifier", "unit", "stage"))
            for c in value
        )
    if task == "relations":
        return Counter((r, normalize_mention(s), normalize_mention(t)) for r, s, t in value)
    return Counter(
        (
            normalize_mention(q["quantity"]),
            normalize_mention(q["unit"]),
            normalize_mention(q["entity"]),
        )
        for q in value
    )


def agreement(task: str, first: Sequence[Any], second: Sequence[Any]) -> dict[str, float]:
    a, b = comparable(task, first), comparable(task, second)
    common = sum((a & b).values())
    total_a, total_b = sum(a.values()), sum(b.values())
    if not total_a and not total_b:
        return {"f1": 1.0, "exact": 1.0}
    f1 = 2 * common / (total_a + total_b)
    return {"f1": f1, "exact": float(a == b)}


def reconcile(
    first: Mapping[str, Any], second: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, list[Any]]]:
    """Task concordi (identici dopo normalizzazione) e task da sottoporre ad adjudication."""

    agreed: dict[str, Any] = {}
    disputed: dict[str, list[Any]] = {}
    for task in SILVER_TASKS:
        if task not in first or task not in second:
            continue  # un task saltato o invalido in una passata non entra
        if comparable(task, first[task]) == comparable(task, second[task]):
            agreed[task] = first[task]
        else:
            disputed[task] = [first[task], second[task]]
    return agreed, disputed


# ---------------------------------------------------------------------------
# Esempi per il build
# ---------------------------------------------------------------------------


#: Ordine delle chiavi come nell'esempio del prompt (e in P0, B4, MeasEval): i file
#: intermedi possono averle ordinate alfabeticamente, il target no.
_KEY_ORDER = {
    "counts": ("quote", "n", "low", "high", "quantifier", "unit"),
    "quantities": ("quantity", "unit", "entity", "property"),
}


def canonical_target(task: str, value: Sequence[Any]) -> list[Any]:
    keys = _KEY_ORDER.get(task)
    if keys is None:
        return [list(item) for item in value]
    if task == "counts" and value and all("stage" in item for item in value):
        keys = (*keys, "stage")
    return [{key: item[key] for key in keys} for item in value]


def task_spec(
    task: str, value: Sequence[Any], *, staged: bool = False, v14: bool = False
) -> TaskSpec:
    """Il contratto dell'esempio: i conteggi con la fase chiedono anche la fase.

    ``staged`` vale per un passaggio annotato con la fase anche quando non ha
    conteggi: il target vuoto insegna il ``[]`` anche con il prompt della fase.
    ``v14`` (annotazione finale sotto le linee guida v1.4) ammette l'unita "".
    """

    stage_spec = COUNT_V14_SPEC if v14 else COUNT_STAGE_SPEC
    if task == "counts" and value and all("stage" in item for item in value):
        return stage_spec
    if task == "counts" and staged and not value:
        return stage_spec
    return TASK_SPECS[task]


def silver_examples(
    passages: Iterable[Mapping[str, Any]],
    final: Mapping[str, Mapping[str, Any]],
    source: str = SILVER_SOURCE,
) -> list[FastExample]:
    """Esempi dell'estrattore dai passaggi con annotazione finale (concorde o adjudicata).

    I gruppi di leakage restano ``silver_methods:<doi>`` per ogni fonte silver: uno
    stesso articolo non puo stare in due split, qualunque raccolta lo porti.
    """

    examples: list[FastExample] = []
    for passage in passages:
        annotation = final.get(passage["passage_id"])
        if not annotation:
            continue
        text = passage["text"]
        for task in SILVER_TASKS:
            if task not in annotation:
                continue
            examples.append(
                FastExample(
                    example_id=f"{source}:{passage['passage_id']}:{task}",
                    source=source,
                    split=passage["split"],
                    group_id=f"{SILVER_SOURCE}:{passage['leakage_group']}",
                    text=text,
                    spec=task_spec(
                        task,
                        annotation[task],
                        staged=bool(annotation.get("_count_stages")),
                        v14=annotation.get("_guidelines") in COUNT_UNIT_OPTIONAL_GUIDELINES,
                    ),
                    target=canonical_target(task, annotation[task]),
                    licence=f"{passage['licence']} (text, per-article attribution); "
                    "silver annotation by teacher model",
                    metadata={
                        "pmcid": passage["pmcid"],
                        "stratum": passage["stratum"],
                        "resolution": annotation.get("_resolution", {}).get(task, "agreed"),
                    },
                )
            )
    return examples


def task_family(task: str) -> FastTask:
    return TASK_SPECS[task].task
