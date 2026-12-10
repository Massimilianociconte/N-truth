"""Riconoscimento di numeri e menzioni di n (PRD FR-010, FR-013).

Ogni menzione conserva testo, posizione e qualificatori. Numeri espliciti,
dedotti e tabulari restano distinti: il tipo di provenance e sempre presente
(PRD FR-013).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ntruth.schemas.experiment import CountQuantifier

NUMBER_WORDS: dict[str, int] = {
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
    "uno": 1,
    "una": 1,
    "due": 2,
    "tre": 3,
    "quattro": 4,
    "cinque": 5,
    "sei": 6,
    "sette": 7,
    "otto": 8,
    "nove": 9,
    "dieci": 10,
    "undici": 11,
    "dodici": 12,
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
    "tredici": 13,
    "quattordici": 14,
    "quindici": 15,
    "sedici": 16,
    "diciassette": 17,
    "diciotto": 18,
    "diciannove": 19,
    "venti": 20,
    "trenta": 30,
    "quaranta": 40,
    "cinquanta": 50,
    "sessanta": 60,
    "settanta": 70,
    "ottanta": 80,
    "novanta": 90,
}

_TENS_WORDS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_UNIT_WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
#: "Twenty-four rats", "Seventy two mice": decine e unita in lettere.
_COMPOUND_WORDS = rf"(?:{'|'.join(_TENS_WORDS)})[- ](?:{'|'.join(_UNIT_WORDS)})"
_COMPOUND_SPLIT = re.compile(r"[- ]")
_SMALL_WORDS = "|".join(
    sorted((w for w, v in NUMBER_WORDS.items() if v < 100), key=len, reverse=True)
)
#: "One hundred five", "Two hundred and twenty-four".
_HUNDREDS_WORDS = (
    rf"(?:{'|'.join(_UNIT_WORDS)})\s+hundred(?:\s+(?:and\s+)?(?:{_COMPOUND_WORDS}|{_SMALL_WORDS}))?"
)
_HUNDREDS = re.compile(
    rf"^(?P<h>{'|'.join(_UNIT_WORDS)})\s+hundred(?:\s+(?:and\s+)?(?P<rest>.+))?$"
)

_NUMBER_WORD_ALT = (
    _HUNDREDS_WORDS
    + "|"
    + _COMPOUND_WORDS
    + "|"
    + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
)

#: "n = 120", "N=3", "n = 5 mice", "at least n = 3"
N_EQUALS = re.compile(
    r"(?P<qualifier>\b(?:at least|almeno|minimo|up to|fino a|about|approximately|circa)\s+)?"
    r"\bn\s*(?:=|:|\sof\s|\spari a\s)\s*"
    r"(?P<value>\d{1,7}(?:[.,]\d{3})*|" + _NUMBER_WORD_ALT + r")"
    r"(?P<tail>\s*(?:-|–)\s*(?P<upper>\d{1,7}))?"
    r"(?P<entity>\s+[a-z][a-z\s\-]{0,30})?",
    re.IGNORECASE,
)

#: "three independent donors", "1,200 cells", "4 wells"
COUNT_PHRASE = re.compile(
    r"\b(?P<value>\d{1,7}(?:[.,]\d{3})*|" + _NUMBER_WORD_ALT + r")\s+"
    # Eta fra numero e nome: "Sixty-two 6-week-old female mice", "48 3-4 months old".
    r"(?P<age>\d{1,3}(?:\s*(?:-|\N{EN DASH}|to|-to)\s*\d{1,3})?\s*-?\s*"
    r"(?:weeks?|months?|days?|years?|wks?)[-\s]*old\s+)?"
    r"(?P<modifiers>(?:(?:independent|separate|distinct|different|biological|technical|"
    r"indipendenti|separate|distinte|diverse|biologiche|tecniche)\s+){0,3})"
    # La prima parola puo contenere cifre e barre (ceppi: "297 C57BL/6J mice").
    r"(?P<entity>[a-z][a-z0-9/\s\-]{1,28}?)\b",
    re.IGNORECASE,
)

#: Qualificatori di scope: "per group", "per well", "in each condition"
SCOPE_QUALIFIER = re.compile(
    r"\b(?:per|for each|in each|for every|by|nel|per ciascun\w*|per ogni)\s+"
    r"(?P<scope>group|condition|treatment|genotype|arm|timepoint|time point|endpoint|"
    r"well|plate|field|image|section|slice|roi|cell|nucleus|animal|mouse|rat|pup|donor|"
    r"subject|patient|dam|litter|cage|culture|preparation|tissue|pool|aliquot|library|"
    r"run|batch|organoid|explant|"
    r"gruppo|condizione|trattamento|genotipo|pozzetto|animale|topo|donatore|soggetto|"
    r"madre|cucciolata|gabbia|coltura|preparazione|campo|sezione|cellula|tessuto|lotto)\b",
    re.IGNORECASE,
)

TOTAL_QUALIFIER = re.compile(r"\b(in total|total|overall|complessivi|in totale)\b", re.IGNORECASE)


@dataclass(slots=True)
class NumberMention:
    """Un numero trovato nel testo, con contesto e posizione assoluta."""

    value: int | None
    raw_text: str
    entity_text: str
    start: int
    end: int
    qualifiers: tuple[str, ...] = ()
    style: str = "count_phrase"  # n_equals | count_phrase
    quantifier: CountQuantifier = CountQuantifier.EXACT
    lower_bound: int | None = None
    upper_bound: int | None = None


def parse_number(token: str) -> int | None:
    """Converte cifre con separatori o numeri scritti a parole."""
    text = token.strip().lower()
    if not text:
        return None
    if text in NUMBER_WORDS:
        return NUMBER_WORDS[text]
    hundreds = _HUNDREDS.match(" ".join(text.split()))
    if hundreds:
        rest = parse_number(hundreds.group("rest")) if hundreds.group("rest") else 0
        return None if rest is None else NUMBER_WORDS[hundreds.group("h")] * 100 + rest
    parts = _COMPOUND_SPLIT.split(text)
    if len(parts) == 2 and parts[0] in _TENS_WORDS and parts[1] in _UNIT_WORDS:
        return NUMBER_WORDS[parts[0]] + NUMBER_WORDS[parts[1]]
    cleaned = text.replace(",", "").replace(".", "").replace(" ", "")
    if cleaned.isdigit():
        try:
            return int(cleaned)
        except ValueError:  # pragma: no cover - difensivo
            return None
    return None


def find_n_mentions(text: str, offset: int = 0) -> list[NumberMention]:
    """Trova le menzioni esplicite di n (`n = ...`)."""
    mentions: list[NumberMention] = []
    for match in N_EQUALS.finditer(text):
        value = parse_number(match.group("value"))
        qualifiers: list[str] = []
        if match.group("qualifier"):
            qualifiers.append(match.group("qualifier").strip().lower())
        qualifier_text = (match.group("qualifier") or "").strip().casefold()
        quantifier = CountQuantifier.EXACT
        lower_bound: int | None = None
        upper_bound: int | None = None
        if match.group("tail"):
            quantifier = CountQuantifier.RANGE
            lower_bound = value
            upper_bound = parse_number(match.group("upper"))
            value = None
        elif qualifier_text in {"at least", "almeno", "minimo"}:
            quantifier = CountQuantifier.LOWER_BOUND
        elif qualifier_text in {"up to", "fino a"}:
            quantifier = CountQuantifier.UPPER_BOUND
        elif qualifier_text in {"about", "approximately", "circa"}:
            quantifier = CountQuantifier.APPROXIMATE
        window = text[match.start() : min(len(text), match.end() + 60)]
        qualifiers.extend(_context_qualifiers(window))
        entity = (match.group("entity") or "").strip()
        mentions.append(
            NumberMention(
                value=value,
                raw_text=match.group(0).strip(),
                entity_text=entity,
                start=offset + match.start(),
                end=offset + match.end(),
                qualifiers=tuple(dict.fromkeys(qualifiers)),
                style="n_equals",
                quantifier=quantifier,
                lower_bound=lower_bound,
                upper_bound=upper_bound,
            )
        )
    return mentions


def find_count_phrases(text: str, offset: int = 0) -> list[NumberMention]:
    """Trova conteggi in forma `<numero> <entita>`."""
    mentions: list[NumberMention] = []
    for match in COUNT_PHRASE.finditer(text):
        value = parse_number(match.group("value"))
        if value is None:
            continue
        modifiers = (match.group("modifiers") or "").strip().lower()
        entity = match.group("entity").strip()
        # Il qualificatore vale solo dentro la stessa frase: "quattro animali per
        # gabbia" e una cardinalita, "n = 8 animali. Cinque campi per pozzetto"
        # sono due affermazioni diverse.
        window = _sentence_window(text, match.start(), match.end())
        qualifiers = list(_context_qualifiers(window))
        if modifiers:
            qualifiers.extend(modifiers.split())
        mentions.append(
            NumberMention(
                value=value,
                raw_text=match.group(0).strip(),
                entity_text=entity,
                start=offset + match.start(),
                end=offset + match.end(),
                qualifiers=tuple(dict.fromkeys(qualifiers)),
                style="count_phrase",
            )
        )
    return mentions


def _sentence_window(text: str, start: int, end: int, max_chars: int = 48) -> str:
    """Finestra dopo il numero, troncata alla fine della frase."""
    tail = text[end : min(len(text), end + max_chars)]
    for terminator in (". ", "; ", ".\n", ";\n"):
        position = tail.find(terminator)
        if position != -1:
            tail = tail[:position]
    if tail.endswith("."):
        tail = tail[:-1]
    return text[start:end] + tail


def _context_qualifiers(window: str) -> list[str]:
    found: list[str] = []
    scope = SCOPE_QUALIFIER.search(window)
    if scope:
        found.append(f"per_{scope.group('scope').lower().replace(' ', '_')}")
    if TOTAL_QUALIFIER.search(window):
        found.append("total")
    return found
