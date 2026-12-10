"""Classificazione deterministica delle sezioni (PRD FR-008).

Il ruolo della sezione decide che cosa viene estratto. La classificazione e
basata su pattern espliciti: quando nessun pattern corrisponde il ruolo resta
`other` con confidenza dichiarata, non viene indovinato.
"""

from __future__ import annotations

import re

from ntruth.schemas.document import SectionRole

#: Pattern ordinati: il primo che corrisponde vince. Italiano e inglese sono
#: entrambi supportati, ma il layer linguistico resta separato da quello
#: scientifico (PRD NFR-15).
_HEADING_PATTERNS: list[tuple[SectionRole, re.Pattern[str]]] = [
    (
        SectionRole.STATISTICS,
        re.compile(
            r"^(statistic(s|al)([\s\-]*(analysis|analyses|methods|procedures?|evaluation))?|"
            r"data\s+(analys[ie]s|evaluation)|analysis\s+of\s+data|"
            r"analisi\s+(statistic\w+|dei\s+dati)|metodi\s+statistici|"
            r"quantification\s+and\s+statistical\s+analysis)\b",
            re.IGNORECASE,
        ),
    ),
    (
        # "Animals and Methods", "Research design and methods": Metodi, non campioni.
        SectionRole.METHODS,
        re.compile(r"^(\w+\s+){1,3}(and|&)\s+methods?$", re.IGNORECASE),
    ),
    (
        SectionRole.FIGURE_LEGEND,
        re.compile(
            r"^(supplement(ary|al)\s+)?(fig(ure|\.)?)\s*\.?\s*(s?[0-9]+|[ivxlc]+)\b|"
            r"^(figure\s+legends?|legend[ae]?\s+(delle\s+)?figur\w+|didascali\w+)\b",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.TABLE_CAPTION,
        re.compile(
            r"^(supplement(ary|al)\s+)?tab(le|ella)\s*\.?\s*(s?[0-9]+|[ivxlc]+)\b|^table\s+captions?\b",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.EXCLUSION,
        re.compile(
            r"^(exclusion|inclusion\s+and\s+exclusion|excluded\s+\w+|"
            r"criteri\s+di\s+(esclusione|inclusione))\b",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.SAMPLE_DESCRIPTION,
        re.compile(
            r"^(sample\s+(description|sheet|preparation|collection)|samples?|specimens?|"
            r"cell\s+(culture|lines?)|primary\s+(cultures?|cells?)|animals?(\s+and\s+housing)?|"
            r"subjects|participants|experimental\s+(design|model|animals)|"
            r"colture\s+cellulari|animali|campion\w+|disegno\s+sperimentale)\b",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.METHODS,
        re.compile(
            r"^(materials?\s*(and|&)\s*(experimental\s+)?methods?|"
            r"methods?(\s*(and|&)\s*materials?)?|"
            r"(\w+\s+){0,3}(and|&)\s+methods?$|methodology|materials?$|"
            r"(online|additional|general|experimental)\s+methods|"
            r"experimental(\s+(procedures?|section))?$|"
            r"experimental\s+(procedures?|section)|star\s*[*+\N{BLACK STAR}\N{WHITE STAR}]?\s*methods|protocol[so]?|"
            r"metodi|materiali\s+e\s+metodi|procedure\s+sperimentali)\b",
            re.IGNORECASE,
        ),
    ),
    (
        # Parti dei sommari strutturati che non sono sezioni dell'articolo
        # ("BACKGROUND AND PURPOSE", "KEY RESULTS" del British J Pharmacol).
        SectionRole.ABSTRACT,
        re.compile(
            r"^(abstract|summary|riassunto|sommario)\b|"
            r"^(background\s+and\s+(purpose|aims?)|experimental\s+approach|key\s+results|"
            r"conclusions?\s+and\s+implications|objectives?|aims?|purpose)$",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.INTRODUCTION,
        re.compile(r"^(introduction|background|introduzione)\b", re.IGNORECASE),
    ),
    (
        # Solo il titolo della sezione: "Results of EVAC embolization" e una
        # sottosezione dei Metodi.
        SectionRole.RESULTS,
        re.compile(
            r"^(results?|risultati)(\s*(and|&|e)\s*(discussion|conclusions?|discussione))?$",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.DISCUSSION,
        re.compile(
            r"^((general\s+)?discussion|conclusions?|concluding\s+remarks|discussione|"
            r"conclusioni)\b",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.REFERENCES,
        re.compile(
            r"^(references?(\s+(and|&)\s+notes)?|reference\s+list|bibliography|bibliografia|"
            r"literature(\s+cited)?|cited\s+literature|works\s+cited)$",
            re.IGNORECASE,
        ),
    ),
    (
        SectionRole.SUPPLEMENT,
        re.compile(
            r"^(supplement(ary|al)?(\s+(methods?|information|material))?|"
            r"supporting\s+information|materiale\s+supplementare|appendi(x|ce))\b",
            re.IGNORECASE,
        ),
    ),
]

#: Sottosezioni di Methods che restano Methods anche se il titolo e specifico.
_METHODS_HINTS = re.compile(
    r"(immunofluorescen|microscop|imaging|transfection|treatment|drug|western|"
    r"quantification|image\s+analysis|acquisition|staining|colorazione|trattament)",
    re.IGNORECASE,
)

_EXPERIMENT_HEADING = re.compile(
    r"^(?:experiment(?:\s+block)?|study|esperimento|studio)\s*"
    r"(?:#|n[.o°]*\s*)?(?:[a-z]|[ivxlcdm]+|[a-z0-9_.-]*\d[a-z0-9_.-]*)\s*$",
    re.IGNORECASE,
)

_MAX_HEADING_CHARS = 120


#: Parti finali dell'articolo: chiudono la sezione precedente e non ne ereditano
#: il ruolo (ringraziamenti dopo Metodi non sono Metodi).
_BACK_MATTER = re.compile(
    r"^(acknowledge?ments?|ringraziamenti|funding(\s+(sources?|information|statement))?|"
    r"financial\s+(support|disclosure)|grants?|author(s'?|'s)?\s+contributions?|"
    r"contributions?|competing\s+(financial\s+)?interests?|"
    r"(declaration|conflicts?|disclosure)s?\s+(of|on)\s+(competing\s+)?interests?|"
    r"conflicts?\s+of\s+interest\s+statement|data\s+(and\s+(materials?|code)\s+)?"
    r"availability(\s+statement)?|availability\s+of\s+data(\s+and\s+materials?)?|"
    r"abbreviations|key\s*words?|article\s+info(rmation)?|highlights|graphical\s+abstract|"
    r"footnotes?|notes|corresponding\s+author|author\s+information|orcid|"
    r"significance(\s+statement)?$|importance$)\b",
    re.IGNORECASE,
)

#: Numerazione iniziale ("2.", "2.1.", "II.", "B.") e punteggiatura finale.
_LEADING_NUMBER = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*\.?|[IVXLC]+\.|[A-H]\.)\s*\|?\s+|\|\s*|\d+(?:\.\d+)*\s*\|\s*)"
)
_LEADING_SYMBOLS = re.compile(r"^[^\w(\[\s]+\s*")
_SPACED_LETTERS = re.compile(r"^(?:\w ){2,}\w$")
_SMALL_CAPS_SPLIT = re.compile(r"\b([A-Z]) (?=[A-Z]{2,}\b)")


def normalize_heading(title: str) -> str:
    """Titolo senza marcatori Markdown, numerazione e lettere spaziate.

    "2.1. Animals" diventa "Animals", "a b s t r a c t" diventa "abstract":
    impaginazioni comuni nei PDF (Elsevier spazia le lettere dei titoli).
    """

    text = title.strip().strip("#").strip()
    # Simboli decorativi prima del titolo ("\N{BLACK SQUARE} METHODS" delle riviste ACS).
    text = _LEADING_SYMBOLS.sub("", text)
    text = _LEADING_NUMBER.sub("", text).strip()
    words = re.split(r"\s{2,}", text)
    if any(_SPACED_LETTERS.match(word) for word in words):
        text = " ".join(
            word.replace(" ", "") if _SPACED_LETTERS.match(word) else word for word in words
        )
    # Maiuscoletto spezzato dall'estrazione: "M ATERIALS AND M ETHODS".
    text = _SMALL_CAPS_SPLIT.sub(r"\1", text)
    return text.rstrip(" .:").strip()


def classify_heading(title: str) -> tuple[SectionRole, float, str]:
    """Ruolo, confidenza e origine della decisione."""
    text = normalize_heading(title)
    if not text:
        return SectionRole.OTHER, 0.0, "empty_heading"
    for role, pattern in _HEADING_PATTERNS:
        if pattern.search(text):
            return role, 0.95, "heading_match"
    if _BACK_MATTER.search(text):
        return SectionRole.OTHER, 0.95, "back_matter_heading"
    if _METHODS_HINTS.search(text):
        return SectionRole.METHODS, 0.6, "methods_hint"
    return SectionRole.OTHER, 0.3, "no_match"


def looks_like_heading(line: str) -> bool:
    """Euristica per testo piatto: riga corta, senza punto finale, che apre una sezione."""
    text = line.strip()
    if not text or len(text) > _MAX_HEADING_CHARS:
        return False
    if text.startswith("#"):
        return True
    if text.endswith((".", ";", ",")) and not re.match(r"^(fig|tab)", text, re.IGNORECASE):
        return False
    role, confidence, origin = classify_heading(text)
    if (role is not SectionRole.OTHER and confidence >= 0.6) or origin == "back_matter_heading":
        return True
    if _EXPERIMENT_HEADING.match(text):
        return True
    # Titoli numerati tipo "2.1 Cell culture"
    return bool(re.match(r"^\d+(\.\d+)*\s+\S", text)) and len(text.split()) <= 12


def heading_level(line: str) -> int:
    text = line.strip()
    if text.startswith("#"):
        return min(len(text) - len(text.lstrip("#")), 6)
    numbered = re.match(r"^(\d+(?:\.\d+)*)\s+", text)
    if numbered:
        return numbered.group(1).count(".") + 1
    return 1
