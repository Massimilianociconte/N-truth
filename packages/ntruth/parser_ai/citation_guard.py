"""Guardrail delle citazioni per l'output del modello AI (solo candidati).

Ogni fatto candidato deve poggiare su almeno una citazione letterale del testo
sorgente, e quella citazione deve sostenere i valori dichiarati.

Un modello da 1-3B parametri non conta i caratteri in modo affidabile: gli
offset che produce sono spesso sbagliati anche quando la citazione e corretta.
Per questo il modello fornisce solo la citazione (``text``; ``start``/``end`` e
``section_id`` sono accettati come indizi) e il guardrail:

1. ritrova la citazione nel testo in modo deterministico e ne calcola gli offset
   (nessuna corrispondenza approssimata: sono tollerati solo spazi, trattini di
   impaginazione PDF, legature, virgolette tipografiche e maiuscole);
2. rifiuta citazioni troppo corte per identificare un'affermazione, spezzate con
   ellissi, ambigue (piu occorrenze senza indizio che le distingua) o prese da
   Introduzione, Discussione e Bibliografia, dove il testo descrive altri studi;
3. verifica il supporto: ogni numero, livello del fattore, tipo di unita, nome di
   endpoint o testo grezzo dichiarato deve comparire nelle frasi citate. Una
   citazione vera che non contiene il valore ("citation laundering") non basta;
4. rifiuta a cascata i candidati che dipendono da un candidato rifiutato e
   declassa la copertura degli artefatti coinvolti.

Il guardrail non ripara mai un fatto: lo accetta com'e o lo rifiuta con un motivo
tracciabile. Non stabilisce la verita scientifica del fatto: garantisce solo che
ogni affermazione del modello sia ancorata a una frase verificabile del testo.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ntruth.extract.lexicon import lookup_entity
from ntruth.mvt_a.stage_schema import MvtAStageOutput, StageCompletionStatus
from ntruth.parser_ai.adapter import ParserAIAdapter, run_parser_adapter
from ntruth.parser_ai.contract import ParserAIInput, ParserCandidateOutput
from ntruth.schemas.document import SectionRole
from ntruth.schemas.graph import NodeType

__all__ = [
    "DEFAULT_CITATION_POLICY",
    "CitationGuardResult",
    "CitationPolicy",
    "CitationRejection",
    "QuoteAnchor",
    "RejectionReason",
    "guard_candidate_output",
    "locate_quote",
    "numbers_in",
    "run_guarded_parser_adapter",
]


class RejectionReason(StrEnum):
    """Motivo per cui una citazione o un candidato non e accettato."""

    UNKNOWN_FILE = "unknown_file"
    EMPTY_QUOTE = "empty_quote"
    QUOTE_TOO_SHORT = "quote_too_short"
    QUOTE_TOO_LONG = "quote_too_long"
    QUOTE_NOT_CONTIGUOUS = "quote_not_contiguous"
    QUOTE_NOT_FOUND = "quote_not_found"
    QUOTE_AMBIGUOUS = "quote_ambiguous"
    OUTSIDE_STUDY_SECTIONS = "outside_study_sections"
    CITES_OTHER_WORK = "cites_other_work_without_reliable_sections"
    UNKNOWN_EVIDENCE = "unknown_evidence_id"
    UNANCHORED_EVIDENCE = "evidence_not_anchored"
    VALUE_NOT_IN_QUOTE = "value_not_in_quote"
    RAW_TEXT_NOT_IN_QUOTE = "raw_text_not_in_quote"
    LEVEL_NOT_IN_QUOTE = "level_not_in_quote"
    UNIT_NOT_IN_QUOTE = "unit_not_in_quote"
    NAME_NOT_IN_QUOTE = "name_not_in_quote"
    DEPENDS_ON_REJECTED = "depends_on_rejected_candidate"


class MatchTier(StrEnum):
    """Quanto la citazione ha dovuto essere normalizzata per essere ritrovata."""

    EXACT = "exact"
    NORMALIZED = "normalized"
    HYPHEN_INSENSITIVE = "hyphen_insensitive"


#: Sezioni in cui il testo descrive il lavoro di altri o l'interpretazione, non il
#: disegno dello studio: "female CD-1 mice fed 10 ug/kg BPA [35]" in Discussione
#: e il disegno di un altro studio.
_FOREIGN_SECTIONS = frozenset(
    {SectionRole.INTRODUCTION, SectionRole.DISCUSSION, SectionRole.REFERENCES}
)
#: Richiami bibliografici dentro la citazione: segnalati, perche la frase puo
#: riportare il disegno di un altro lavoro anche nei Metodi.
_CITATION_MARKER = re.compile(
    r"\bet\s+al\b|\[\s*\d+(?:\s*[,\u2013-]\s*\d+)*\s*\]|"
    r"\(\s*[A-Z][A-Za-z'\u2019-]+(?:\s+(?:et\s+al\.?|&\s*[A-Z][A-Za-z'\u2019-]+))?,?\s+(?:19|20)\d{2}",
)
_ELLIPSIS = re.compile(r"\.\s*\.\s*\.|\u2026|\[\s*\.\.\.\s*\]")


@dataclass(frozen=True, slots=True)
class CitationPolicy:
    """Soglie del guardrail; i default privilegiano la precisione."""

    min_words: int = 4
    min_chars: int = 20
    max_chars: int = 1200
    #: Distanza massima tra l'offset suggerito dal modello e un'occorrenza perche
    #: l'indizio basti a disambiguare una citazione ripetuta.
    hint_window: int = 400
    reject_foreign_sections: bool = True
    #: Una sezione che copre piu di questa quota del documento non distingue
    #: Metodi e Discussione (tipico del testo estratto da PDF a due colonne).
    unreliable_section_share: float = 0.8


DEFAULT_CITATION_POLICY = CitationPolicy()


@dataclass(frozen=True, slots=True)
class QuoteLocation:
    """Occorrenza unica della citazione nel testo originale."""

    start: int
    end: int
    tier: MatchTier


@dataclass(frozen=True, slots=True)
class QuoteFailure:
    """Citazione non accettabile e motivo."""

    reason: RejectionReason
    detail: str


@dataclass(frozen=True, slots=True)
class QuoteAnchor:
    """Citazione ritrovata: offset calcolati dal guardrail, mai dal modello."""

    evidence_id: str
    file_id: str
    start: int
    end: int
    text: str
    tier: MatchTier
    section_id: str | None
    section_role: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CitationRejection:
    """Citazione o candidato rifiutato, con il motivo e il dettaglio leggibile."""

    kind: str
    item_id: str
    reason: RejectionReason
    detail: str


@dataclass(frozen=True, slots=True)
class CitationGuardResult:
    """Esito del guardrail: output accettato (se ricostruibile) e tracciato completo."""

    output: ParserCandidateOutput | None
    anchors: tuple[QuoteAnchor, ...]
    rejections: tuple[CitationRejection, ...]
    accepted_candidates: int
    submitted_candidates: int
    fatal_error: str | None = None
    warnings: tuple[str, ...] = field(default=())

    @property
    def passed_without_rejections(self) -> bool:
        return self.output is not None and not self.rejections

    def summary(self) -> dict[str, Any]:
        reasons: dict[str, int] = {}
        for rejection in self.rejections:
            reasons[rejection.reason.value] = reasons.get(rejection.reason.value, 0) + 1
        tiers: dict[str, int] = {}
        for anchor in self.anchors:
            tiers[anchor.tier.value] = tiers.get(anchor.tier.value, 0) + 1
        return {
            "submitted_candidates": self.submitted_candidates,
            "accepted_candidates": self.accepted_candidates,
            "rejections_by_reason": dict(sorted(reasons.items())),
            "anchors_by_tier": dict(sorted(tiers.items())),
            "fatal_error": self.fatal_error,
        }


# ------------------------------------------------------------ normalizzazione

_DASH_CHARS = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"
_TRANSLATE = str.maketrans(
    {
        **dict.fromkeys(_DASH_CHARS, "-"),
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u2032\u00b4`", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u2033", '"'),
    }
)
_DROPPED = frozenset("\u00ad\u200b\u200c\u200d\ufeff")


def _normalize(text: str, *, hyphen_insensitive: bool) -> tuple[str, list[int]]:
    """Testo normalizzato e, per ogni carattere, l'indice nel testo originale."""

    chars: list[str] = []
    index: list[int] = []
    previous_space = True
    for position, char in enumerate(text):
        if char in _DROPPED:
            continue
        piece = unicodedata.normalize("NFKC", char).translate(_TRANSLATE).casefold()
        for item in piece:
            if item.isspace():
                if previous_space:
                    continue
                chars.append(" ")
                index.append(position)
                previous_space = True
            else:
                chars.append(item)
                index.append(position)
                previous_space = False
    if chars and chars[-1] == " ":
        chars.pop()
        index.pop()
    if not hyphen_insensitive:
        return "".join(chars), index
    # "ges-tational", "ges- tational" e "gestational" coincidono: i trattini di
    # sillabazione delle colonne PDF non cambiano il contenuto della frase.
    kept_chars: list[str] = []
    kept_index: list[int] = []
    skip_space = False
    for char, position in zip(chars, index, strict=True):
        if char == "-":
            skip_space = True
            continue
        if char == " " and skip_space:
            skip_space = False
            continue
        skip_space = False
        kept_chars.append(char)
        kept_index.append(position)
    return "".join(kept_chars), kept_index


@dataclass(slots=True)
class _NormalizedSource:
    text: str
    normalized: tuple[str, list[int]] | None = None
    hyphenless: tuple[str, list[int]] | None = None

    def view(self, tier: MatchTier) -> tuple[str, list[int]]:
        if tier is MatchTier.NORMALIZED:
            if self.normalized is None:
                self.normalized = _normalize(self.text, hyphen_insensitive=False)
            return self.normalized
        if self.hyphenless is None:
            self.hyphenless = _normalize(self.text, hyphen_insensitive=True)
        return self.hyphenless


def _occurrences(haystack: str, needle: str) -> list[int]:
    found: list[int] = []
    start = haystack.find(needle)
    while start != -1:
        found.append(start)
        start = haystack.find(needle, start + 1)
    return found


def locate_quote(
    source_text: str,
    quote: str,
    *,
    policy: CitationPolicy = DEFAULT_CITATION_POLICY,
    within: tuple[int, int] | None = None,
    start_hint: int | None = None,
    _cache: _NormalizedSource | None = None,
) -> QuoteLocation | QuoteFailure:
    """Posizione della citazione nel testo, oppure il motivo del rifiuto.

    ``within`` limita la ricerca a un intervallo (la sezione indicata dal
    modello); ``start_hint`` sceglie l'occorrenza piu vicina all'offset proposto
    quando la citazione compare piu volte, solo se entro ``policy.hint_window``.
    """

    stripped = quote.strip()
    if not stripped:
        return QuoteFailure(RejectionReason.EMPTY_QUOTE, "citazione vuota")
    if _ELLIPSIS.search(stripped):
        return QuoteFailure(
            RejectionReason.QUOTE_NOT_CONTIGUOUS,
            "la citazione contiene un'ellissi: deve essere un tratto contiguo del testo",
        )
    if len(stripped) > policy.max_chars:
        return QuoteFailure(
            RejectionReason.QUOTE_TOO_LONG, f"{len(stripped)} caratteri > {policy.max_chars}"
        )
    words = re.findall(r"\w+", stripped)
    if len(words) < policy.min_words or len(stripped) < policy.min_chars:
        return QuoteFailure(
            RejectionReason.QUOTE_TOO_SHORT,
            f"{len(words)} parole, {len(stripped)} caratteri: troppo poco per identificare "
            "un'affermazione",
        )

    cache = _cache or _NormalizedSource(source_text)
    candidates: list[tuple[int, int, MatchTier]] = []
    exact = _occurrences(source_text, stripped)
    if exact:
        candidates = [(start, start + len(stripped), MatchTier.EXACT) for start in exact]
    else:
        for tier in (MatchTier.NORMALIZED, MatchTier.HYPHEN_INSENSITIVE):
            haystack, index = cache.view(tier)
            needle, _ = _normalize(
                stripped, hyphen_insensitive=tier is MatchTier.HYPHEN_INSENSITIVE
            )
            if not needle:
                continue
            hits = _occurrences(haystack, needle)
            if hits:
                candidates = [(index[hit], index[hit + len(needle) - 1] + 1, tier) for hit in hits]
                break
    if within is not None:
        candidates = [item for item in candidates if within[0] <= item[0] and item[1] <= within[1]]
    if not candidates:
        return QuoteFailure(
            RejectionReason.QUOTE_NOT_FOUND,
            "la citazione non compare nel testo sorgente, nemmeno dopo la normalizzazione",
        )
    if len(candidates) > 1 and start_hint is not None:
        nearest = min(candidates, key=lambda item: abs(item[0] - start_hint))
        if abs(nearest[0] - start_hint) <= policy.hint_window:
            candidates = [nearest]
    if len(candidates) > 1:
        return QuoteFailure(
            RejectionReason.QUOTE_AMBIGUOUS,
            f"la citazione compare {len(candidates)} volte: serve una frase piu lunga o "
            "un indizio di posizione",
        )
    start, end, tier = candidates[0]
    return QuoteLocation(start, end, tier)


# ------------------------------------------------------------------ numeri

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5,
    "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11, "dodici": 12,
    "tredici": 13, "quattordici": 14, "quindici": 15, "sedici": 16, "diciassette": 17,
    "diciotto": 18, "diciannove": 19,
}  # fmt: skip
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "venti": 20, "trenta": 30, "quaranta": 40, "cinquanta": 50,
    "sessanta": 60, "settanta": 70, "ottanta": 80, "novanta": 90,
}  # fmt: skip
_DIGITS = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_WORD_NUMBER = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:[\s-]*(?P<unit>{'|'.join(_UNITS)}))?|"
    rf"(?P<alone>{'|'.join(_UNITS)}))\b(?!\s+to\b)",
    re.IGNORECASE,
)


def numbers_in(text: str) -> set[float]:
    """Numeri espliciti di un testo: cifre (anche "1,000", "0,891") e numeri in lettere.

    Una virgola puo essere separatore delle migliaia o decimale: vengono tenute
    entrambe le letture, perche il controllo chiede solo che il valore compaia.
    """

    values: set[float] = set()
    for match in _DIGITS.finditer(text):
        token = match.group(0)
        plain = token.replace(",", "")
        for candidate in {plain, token.replace(",", "."), token.replace(".", "").replace(",", ".")}:
            try:
                values.add(float(candidate))
            except ValueError:
                continue
    for match in _WORD_NUMBER.finditer(text):
        if match.group("alone"):
            values.add(float(_UNITS[match.group("alone").lower()]))
            continue
        tens = _TENS[match.group("tens").lower()]
        unit = match.group("unit")
        values.add(float(tens + (_UNITS[unit.lower()] if unit else 0)))
    return values


def _value_supported(value: float, supported: set[float]) -> bool:
    return any(abs(value - item) <= 1e-9 * max(1.0, abs(value)) for item in supported)


# --------------------------------------------------------- ancore lessicali

_WORD = re.compile(r"[a-zà-ÿ]+(?:[-'][a-zà-ÿ]+)*", re.IGNORECASE)
_STOPWORDS = frozenset(
    {"the", "and", "with", "from", "that", "this", "were", "was", "per", "for", "each", "della",
     "delle", "degli", "nella", "sono", "stato", "stati", "time", "total", "mean"}
)  # fmt: skip


def _node_types_in(text: str) -> set[NodeType]:
    tokens = [token.lower() for token in _WORD.findall(text)]
    found: set[NodeType] = set()
    for size in (3, 2, 1):
        for start in range(0, max(0, len(tokens) - size + 1)):
            node_type = lookup_entity(" ".join(tokens[start : start + size]))
            if node_type is not None:
                found.add(node_type)
    return found


def _contains(haystack: str, needle: str) -> bool:
    """La citazione contiene il valore come parola intera (tollerando la sillabazione).

    "BPA" e contenuto in "BPA-treated dams", ma un livello di una lettera non e
    contenuto in ogni frase che ha quella lettera dentro una parola.
    """

    needle_text, _ = _normalize(needle, hyphen_insensitive=False)
    haystack_text, _ = _normalize(haystack, hyphen_insensitive=False)
    if not needle_text:
        return False
    if re.search(rf"(?<!\w){re.escape(needle_text)}(?!\w)", haystack_text):
        return True
    if len(needle_text) < 5:
        return False
    # "gestational" contro "ges-tational" delle colonne PDF.
    hyphenless_needle, _ = _normalize(needle, hyphen_insensitive=True)
    hyphenless_haystack, _ = _normalize(haystack, hyphen_insensitive=True)
    return hyphenless_needle in hyphenless_haystack


def _content_words(name: str) -> list[str]:
    return [
        word.lower()
        for word in _WORD.findall(name)
        if len(word) >= 4 and word.lower() not in _STOPWORDS
    ]


# ----------------------------------------------------------------- guardrail

_CANDIDATE_LISTS = (
    ("experiment_blocks", "block_id"),
    ("block_boundaries", "block_id"),
    ("candidate_nodes", "node_id"),
    ("candidate_edges", "edge_id"),
    ("factors", "factor_id"),
    ("endpoints", "endpoint_id"),
    ("contrasts", "contrast_id"),
    ("candidate_estimands", "estimand_id"),
    ("candidate_counts", "count_id"),
    ("candidate_events", "event_id"),
    ("candidate_graphs", "graph_id"),
    ("alternatives", "alternative_id"),
)
#: Liste i cui elementi dichiarano un proprio identificativo come candidato.
_REFERENCE_FIELDS: dict[str, tuple[str, ...]] = {
    "candidate_edges": ("source_id", "target_id"),
    "contrasts": ("factor_ids", "endpoint_ids"),
    "candidate_estimands": ("factor_ids", "endpoint_id", "contrast_id"),
    "candidate_events": ("participant_candidate_ids",),
    "candidate_graphs": ("candidate_node_ids", "candidate_edge_ids", "candidate_event_ids"),
    "alternatives": ("candidate_node_ids", "candidate_edge_ids"),
}


def _section_of(
    request: ParserAIInput, file_id: str, start: int, policy: CitationPolicy
) -> tuple[str | None, SectionRole | None, bool]:
    """Sezione della citazione, suo ruolo e se la segmentazione e affidabile."""

    for document in request.documents:
        if document.file_id != file_id:
            continue
        length = max(1, len(document.text))
        for section in document.sections:
            if section.start <= start < section.end:
                reliable = (section.end - section.start) / length <= policy.unreliable_section_share
                try:
                    return section.section_id, SectionRole(section.role), reliable
                except ValueError:
                    return section.section_id, None, False
    return None, None, False


def _section_bounds(
    request: ParserAIInput, file_id: str, section_id: str
) -> tuple[int, int] | None:
    for document in request.documents:
        if document.file_id == file_id:
            for section in document.sections:
                if section.section_id == section_id:
                    return section.start, section.end
    return None


def _anchor_evidence(
    request: ParserAIInput,
    spans: Sequence[Mapping[str, Any]],
    policy: CitationPolicy,
) -> tuple[dict[str, dict[str, Any]], list[QuoteAnchor], list[CitationRejection]]:
    texts = {document.file_id: document.text for document in request.documents}
    texts.update({artifact.file_id: artifact.text for artifact in request.statistical_code})
    caches = {file_id: _NormalizedSource(text) for file_id, text in texts.items()}
    tables = {table.table_id for table in request.tables}
    anchored: dict[str, dict[str, Any]] = {}
    anchors: list[QuoteAnchor] = []
    rejections: list[CitationRejection] = []
    for raw in spans:
        span = dict(raw)
        evidence_id = str(span.get("evidence_id", ""))
        file_id = str(span.get("file_id", ""))
        # Le celle di tabella hanno gia un localizzatore verificabile dal contratto.
        if span.get("table_id") is not None and span.get("table_id") in tables:
            anchored[evidence_id] = span
            continue
        if file_id not in texts:
            rejections.append(
                CitationRejection(
                    "evidence", evidence_id, RejectionReason.UNKNOWN_FILE, f"file {file_id!r}"
                )
            )
            continue
        quote = str(span.get("text") or span.get("quote") or "")
        section_id = span.get("section_id")
        within = (
            _section_bounds(request, file_id, str(section_id)) if section_id is not None else None
        )
        hint = span.get("start")
        located = locate_quote(
            texts[file_id],
            quote,
            policy=policy,
            within=within,
            start_hint=hint if isinstance(hint, int) else None,
            _cache=caches[file_id],
        )
        if (
            within is not None
            and isinstance(located, QuoteFailure)
            and located.reason is RejectionReason.QUOTE_NOT_FOUND
        ):
            # La sezione indicata dal modello puo essere sbagliata: si cerca nel
            # documento intero, senza perdere il controllo di ambiguita.
            located = locate_quote(
                texts[file_id],
                quote,
                policy=policy,
                start_hint=hint if isinstance(hint, int) else None,
                _cache=caches[file_id],
            )
        if isinstance(located, QuoteFailure):
            rejections.append(
                CitationRejection("evidence", evidence_id, located.reason, located.detail)
            )
            continue
        start, end, tier = located.start, located.end, located.tier
        found_section, role, reliable = _section_of(request, file_id, start, policy)
        text = texts[file_id][start:end]
        warnings: list[str] = []
        if role is None:
            warnings.append("section_unknown")
        elif not reliable:
            warnings.append("section_segmentation_unreliable")
        if _CITATION_MARKER.search(text):
            if not reliable:
                # Senza sezioni affidabili una frase che rimanda ad altri lavori
                # puo essere il disegno di un altro studio letto in Discussione.
                rejections.append(
                    CitationRejection(
                        "evidence",
                        evidence_id,
                        RejectionReason.CITES_OTHER_WORK,
                        "la citazione rimanda ad altri lavori e la segmentazione non distingue "
                        "Metodi da Introduzione o Discussione",
                    )
                )
                continue
            warnings.append("quote_cites_other_work")
        if policy.reject_foreign_sections and role in _FOREIGN_SECTIONS:
            rejections.append(
                CitationRejection(
                    "evidence",
                    evidence_id,
                    RejectionReason.OUTSIDE_STUDY_SECTIONS,
                    f"citazione dalla sezione {role.value if role else '?'}: puo descrivere "
                    "un altro studio o un'interpretazione",
                )
            )
            continue
        span.update(start=start, end=end, text=text)
        if found_section is not None:
            span["section_id"] = found_section
        span.pop("quote", None)
        anchored[evidence_id] = span
        anchors.append(
            QuoteAnchor(
                evidence_id=evidence_id,
                file_id=file_id,
                start=start,
                end=end,
                text=text,
                tier=tier,
                section_id=found_section,
                section_role=role.value if role else None,
                warnings=tuple(warnings),
            )
        )
    return anchored, anchors, rejections


def _support_problem(
    kind: str, item: Mapping[str, Any], quotes: str
) -> tuple[RejectionReason, str] | None:
    """Primo valore dichiarato che le citazioni non sostengono, se esiste."""

    if kind == "candidate_counts":
        raw_text = str(item.get("raw_text") or "")
        if raw_text and not _contains(quotes, raw_text):
            return RejectionReason.RAW_TEXT_NOT_IN_QUOTE, f"raw_text {raw_text!r} non citato"
        value = item.get("candidate_value")
        declared = (
            {float(value)} if isinstance(value, int | float) else numbers_in(str(value or ""))
        )
        supported = numbers_in(quotes)
        missing = [number for number in declared if not _value_supported(number, supported)]
        if missing:
            return (
                RejectionReason.VALUE_NOT_IN_QUOTE,
                f"valore {missing[0]:g} assente dalle citazioni",
            )
        return None
    if kind == "factors":
        for level in item.get("levels") or ():
            if not _contains(quotes, str(level)):
                return RejectionReason.LEVEL_NOT_IN_QUOTE, f"livello {level!r} non citato"
        types_in_quotes = _node_types_in(quotes)
        for field_name in ("allocation_level", "application_level"):
            problem = _unit_problem(item.get(field_name), quotes, types_in_quotes, field_name)
            if problem is not None:
                return problem
        return None
    if kind == "contrasts":
        for level in item.get("compared_levels") or ():
            if not _contains(quotes, str(level)):
                return RejectionReason.LEVEL_NOT_IN_QUOTE, f"livello {level!r} non citato"
        return None
    if kind == "candidate_nodes":
        label = str(item.get("label") or "")
        if label and _contains(quotes, label):
            return None
        return _unit_problem(item.get("node_type"), quotes, _node_types_in(quotes), "node_type")
    if kind == "endpoints":
        words = _content_words(str(item.get("name") or ""))
        if words and not any(_contains(quotes, word) for word in words):
            return RejectionReason.NAME_NOT_IN_QUOTE, f"endpoint {item.get('name')!r} non citato"
        return None
    return None


def _unit_problem(
    level: Any, quotes: str, types_in_quotes: set[NodeType], field_name: str
) -> tuple[RejectionReason, str] | None:
    if not isinstance(level, Mapping):
        return None
    value = level.get("value")
    if value == "OTHER":
        original = str(level.get("original_text") or "")
        if original and _contains(quotes, original):
            return None
        return RejectionReason.UNIT_NOT_IN_QUOTE, f"{field_name} {original!r} non citato"
    try:
        node_type = NodeType(str(value))
    except ValueError:
        return RejectionReason.UNIT_NOT_IN_QUOTE, f"{field_name} {value!r} non riconosciuto"
    if node_type in types_in_quotes:
        return None
    return (
        RejectionReason.UNIT_NOT_IN_QUOTE,
        f"{field_name} {node_type.value}: nessun termine di questo tipo nelle citazioni",
    )


def _references(kind: str, item: Mapping[str, Any]) -> set[str]:
    found: set[str] = set()
    for field_name in _REFERENCE_FIELDS.get(kind, ()):
        value = item.get(field_name)
        if isinstance(value, str):
            found.add(value)
        elif isinstance(value, Iterable):
            found.update(str(entry) for entry in value)
    return found


def _as_payload(raw: Mapping[str, Any] | ParserCandidateOutput) -> dict[str, Any]:
    if isinstance(raw, ParserCandidateOutput):
        return raw.model_dump(mode="json")
    return {key: value for key, value in raw.items()}


def guard_candidate_output(
    request: ParserAIInput,
    raw: Mapping[str, Any] | ParserCandidateOutput,
    *,
    policy: CitationPolicy = DEFAULT_CITATION_POLICY,
) -> CitationGuardResult:
    """Ancora le citazioni, verifica il supporto e ricostruisce l'output accettato.

    ``raw`` e l'output del modello prima della validazione: gli span di evidenza
    possono avere offset mancanti o sbagliati (sono indizi) e la citazione in
    ``text`` o ``quote``. Il risultato contiene un ``ParserCandidateOutput``
    valido per il contratto v8 con i soli candidati sostenuti.
    """

    payload = _as_payload(raw)
    spans = [span for span in payload.get("evidence_spans") or () if isinstance(span, Mapping)]
    anchored, anchors, rejections = _anchor_evidence(request, spans, policy)
    quote_of = {evidence_id: str(span.get("text", "")) for evidence_id, span in anchored.items()}
    known_evidence = {str(span.get("evidence_id", "")) for span in spans}

    rejected_ids: set[str] = set()
    evidence_of: dict[str, list[str]] = {}
    items_by_kind: dict[str, list[Mapping[str, Any]]] = {}
    submitted = 0
    for kind, id_field in _CANDIDATE_LISTS:
        items = [item for item in payload.get(kind) or () if isinstance(item, Mapping)]
        items_by_kind[kind] = items
        for item in items:
            submitted += 1
            item_id = str(item.get(id_field, ""))
            evidence_ids = [str(entry) for entry in item.get("evidence_ids") or ()]
            evidence_of[item_id] = evidence_ids
            unknown = [entry for entry in evidence_ids if entry not in known_evidence]
            unanchored = [entry for entry in evidence_ids if entry not in anchored]
            if not evidence_ids or unknown:
                rejections.append(
                    CitationRejection(
                        kind,
                        item_id,
                        RejectionReason.UNKNOWN_EVIDENCE,
                        f"evidence_ids sconosciuti o assenti: {unknown or '[]'}",
                    )
                )
                rejected_ids.add(item_id)
                continue
            if unanchored:
                rejections.append(
                    CitationRejection(
                        kind,
                        item_id,
                        RejectionReason.UNANCHORED_EVIDENCE,
                        f"citazioni non verificate: {unanchored}",
                    )
                )
                rejected_ids.add(item_id)
                continue
            quotes = "\n".join(quote_of[entry] for entry in evidence_ids)
            problem = _support_problem(kind, item, quotes)
            if problem is not None:
                rejections.append(CitationRejection(kind, item_id, problem[0], problem[1]))
                rejected_ids.add(item_id)

    # Cascata: un contrasto su un fattore rifiutato non e piu ancorato a nulla.
    changed = True
    while changed:
        changed = False
        for kind, id_field in _CANDIDATE_LISTS:
            for item in items_by_kind[kind]:
                item_id = str(item.get(id_field, ""))
                if item_id in rejected_ids:
                    continue
                blocked = _references(kind, item) & rejected_ids
                if kind != "experiment_blocks" and str(item.get("block_id", "")) in rejected_ids:
                    blocked.add(str(item.get("block_id")))
                if blocked:
                    rejections.append(
                        CitationRejection(
                            kind,
                            item_id,
                            RejectionReason.DEPENDS_ON_REJECTED,
                            f"dipende da candidati rifiutati: {sorted(blocked)}",
                        )
                    )
                    rejected_ids.add(item_id)
                    changed = True

    accepted_payload = dict(payload)
    accepted = 0
    for kind, id_field in _CANDIDATE_LISTS:
        kept = [
            item for item in items_by_kind[kind] if str(item.get(id_field, "")) not in rejected_ids
        ]
        accepted += len(kept)
        accepted_payload[kind] = kept
    used = {
        str(entry)
        for kind, _ in _CANDIDATE_LISTS
        for item in accepted_payload[kind]
        for entry in item.get("evidence_ids") or ()
    }
    accepted_payload["evidence_spans"] = [
        span for evidence_id, span in anchored.items() if evidence_id in used
    ]
    questions = []
    for question in payload.get("clarification_questions") or ():
        if not isinstance(question, Mapping):
            continue
        blocked = {str(entry) for entry in question.get("resolves_candidate_ids") or ()}
        blocked = (blocked | {str(question.get("block_id", ""))}) & rejected_ids
        if blocked:
            rejections.append(
                CitationRejection(
                    "clarification_questions",
                    str(question.get("question_id", "")),
                    RejectionReason.DEPENDS_ON_REJECTED,
                    f"dipende da candidati rifiutati: {sorted(blocked)}",
                )
            )
            continue
        questions.append(question)
    accepted_payload["clarification_questions"] = questions
    missing_predicates = []
    for predicate in payload.get("missing_predicates") or ():
        if isinstance(predicate, Mapping) and str(predicate.get("block_id", "")) in rejected_ids:
            continue
        missing_predicates.append(predicate)
    accepted_payload["missing_predicates"] = missing_predicates
    file_of = {str(span.get("evidence_id", "")): str(span.get("file_id", "")) for span in spans}
    affected = {
        file_of[item.item_id]
        for item in rejections
        if item.kind == "evidence" and item.item_id in file_of
    } | {
        file_of[evidence_id]
        for item_id in rejected_ids
        for evidence_id in evidence_of.get(item_id, ())
        if evidence_id in file_of
    }
    accepted_payload["coverage"] = _downgraded_coverage(
        payload.get("coverage"), len(rejections), affected
    )

    try:
        output = ParserCandidateOutput.model_validate(accepted_payload)
    except (TypeError, ValueError) as exc:
        return CitationGuardResult(
            output=None,
            anchors=tuple(anchors),
            rejections=tuple(rejections),
            accepted_candidates=0,
            submitted_candidates=submitted,
            fatal_error=f"output accettato non valido per il contratto v8: {exc}",
        )
    return CitationGuardResult(
        output=output,
        anchors=tuple(anchors),
        rejections=tuple(rejections),
        accepted_candidates=accepted,
        submitted_candidates=submitted,
        warnings=tuple(
            f"{anchor.evidence_id}:{warning}" for anchor in anchors for warning in anchor.warnings
        ),
    )


def _downgraded_coverage(coverage: Any, rejected: int, affected: set[str]) -> Any:
    """Gli artefatti con citazioni o candidati rifiutati non restano "completi"."""

    if not rejected or not affected or not isinstance(coverage, Mapping):
        return coverage
    previously_covered = list(coverage.get("covered_artifact_ids") or ())
    covered = [entry for entry in previously_covered if entry not in affected]
    missing = list(
        dict.fromkeys(
            [
                *(coverage.get("missing_artifact_ids") or ()),
                *(entry for entry in previously_covered if entry in affected),
            ]
        )
    )
    if not missing:
        return coverage
    status = StageCompletionStatus.PARTIAL if covered else StageCompletionStatus.FAILED
    return {
        "status": status.value,
        "covered_artifact_ids": covered,
        "missing_artifact_ids": missing,
        "rationale": (
            f"{coverage.get('rationale', '')} Guardrail citazioni: {rejected} citazioni o "
            "candidati rifiutati; gli artefatti coinvolti non sono coperti per intero."
        ).strip(),
    }


def run_guarded_parser_adapter(
    adapter: ParserAIAdapter | Callable[[ParserAIInput], Any],
    request: ParserAIInput,
    *,
    policy: CitationPolicy = DEFAULT_CITATION_POLICY,
) -> tuple[MvtAStageOutput, CitationGuardResult]:
    """Esegue il backend AI attraverso il guardrail e poi la verifica strutturale v8.

    Il backend puo restituire un dizionario grezzo (citazioni senza offset
    affidabili) o un ``ParserCandidateOutput``. Nessun candidato raggiunge lo
    stage se non supera il guardrail.
    """

    parse = adapter.parse if hasattr(adapter, "parse") else adapter
    raw = parse(request)
    guarded = guard_candidate_output(request, raw, policy=policy)
    name = str(getattr(adapter, "name", "guarded-parser"))
    version = str(getattr(adapter, "version", "0"))

    class _Guarded:
        def __init__(self) -> None:
            self.name = name
            self.version = version

        def parse(self, _request: ParserAIInput) -> ParserCandidateOutput:
            if guarded.output is None:
                raise ValueError(guarded.fatal_error or "guardrail citazioni: nessun output valido")
            return guarded.output

    return run_parser_adapter(_Guarded(), request), guarded
