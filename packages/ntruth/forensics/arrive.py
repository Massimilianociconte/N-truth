"""Ausilio alla rendicontazione ARRIVE 2.0 "Essential 10", MAI un giudizio di conformita.

Riferimento: Percie du Sert N et al. (2020) The ARRIVE guidelines 2.0: Updated
guidelines for reporting animal research. PLoS Biol 18(7):e3000410.

Per ognuno dei 10 item la funzione cerca nel testo, per sezioni, le frasi che
toccano gli aspetti richiesti e restituisce:

- ``FOUND``: tutti gli aspetti essenziali dell'item hanno almeno una frase;
- ``UNCLEAR``: solo alcuni aspetti, oppure solo indizi deboli;
- ``NOT_FOUND``: nessuna frase pertinente nelle sezioni cercate.

Regole conservative, documentate negli insiemi di pattern qui sotto:

- item 1-9 solo nelle sezioni dei Metodi (Metodi, statistica, campioni ed
  esclusioni, supplementi); item 10 nei Risultati, nelle didascalie e nelle
  tabelle. Introduzione, Discussione e Bibliografia non sono mai cercate;
- una frase che dichiara di seguire ARRIVE non prova nessun item;
- "random effects" o "sezioni/campi scelti a caso" non sono randomizzazione
  degli animali;
- un indizio parziale (n senza giustificazione, misure senza definizione di
  esito) e ``UNCLEAR``.

E un ausilio alla lettura, non una verifica: la corrispondenza driver -> ARRIVE
del progetto e ancora in revisione scientifica (SRR-V8-021) e ogni esito porta
``scientific_validation_status = "not_performed"``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from ntruth.extract.sentences import split_sentences
from ntruth.forensics.reading import CAPTION_ROLES, ParsedDocument, TextUnit
from ntruth.schemas.document import SectionRole

ArriveStatus = Literal["FOUND", "NOT_FOUND", "UNCLEAR"]

ARRIVE_REFERENCE = (
    "Percie du Sert N et al. (2020) The ARRIVE guidelines 2.0: Updated guidelines for "
    "reporting animal research. PLoS Biol 18(7):e3000410. doi:10.1371/journal.pbio.3000410"
)
DISCLAIMER_IT = (
    "Ausilio alla rendicontazione, non un giudizio di conformità ARRIVE: ricerca per parole "
    "chiave e sezioni, senza valutazione scientifica. La corrispondenza driver -> ARRIVE del "
    "progetto è in revisione scientifica (SRR-V8-021)."
)
DISCLAIMER_EN = (
    "Reporting aid, not an ARRIVE compliance verdict: keyword and section search with no "
    "scientific assessment. The project's driver -> ARRIVE crosswalk is under scientific "
    "review (SRR-V8-021)."
)

#: Sezioni dei Metodi (item 1-9).
METHODS_ROLES = frozenset(
    {
        SectionRole.METHODS,
        SectionRole.STATISTICS,
        SectionRole.SAMPLE_DESCRIPTION,
        SectionRole.EXCLUSION,
        SectionRole.SUPPLEMENT,
    }
)
#: Sezioni dei Risultati (item 10): testo, didascalie e tabelle.
RESULTS_ROLES = frozenset({SectionRole.RESULTS, *CAPTION_ROLES})

_MAX_QUOTES = 3
_QUOTE_CHARS = 300
_ARRIVE_STATEMENT = re.compile(r"\bARRIVE\b")
_I = re.IGNORECASE


@dataclass(frozen=True, slots=True)
class _Aspect:
    key: str
    label_it: str
    patterns: tuple[re.Pattern[str], ...]
    #: Frasi che contengono uno di questi pattern non valgono per l'aspetto.
    exclude: tuple[re.Pattern[str], ...] = ()


@dataclass(frozen=True, slots=True)
class _ItemSpec:
    number: int
    key: str
    title_it: str
    title_en: str
    required: tuple[_Aspect, ...]
    optional: tuple[_Aspect, ...] = ()
    weak: tuple[re.Pattern[str], ...] = ()
    results: bool = False


def _p(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern, _I) for pattern in patterns)


_SPECIES = r"(?:mice|mouse|rats?|hamsters?|guinea\s+pigs?|rabbits?|zebrafish|pigs?|piglets?|sheep|dogs?|primates?|macaques?|monkeys?|ferrets?|gerbils?)"

ITEMS: tuple[_ItemSpec, ...] = (
    _ItemSpec(
        1,
        "study_design",
        "Disegno dello studio",
        "Study design",
        required=(
            _Aspect(
                "groups_compared",
                "gruppi confrontati",
                _p(
                    r"\b(?:divided|assigned|allocated|split|distributed)\s+(?:in|into|to|among)\s+"
                    r"(?:\w+\s+){0,3}(?:experimental\s+)?groups?\b",
                    r"\b(?:two|three|four|five|six|\d)\s+(?:experimental\s+|treatment\s+)?groups\b",
                    r"\bexperimental\s+groups?\b",
                ),
            ),
            _Aspect(
                "control_group",
                "gruppo di controllo",
                _p(
                    r"\b(?:control|vehicle|sham|placebo)(?:[- ]treated)?\s+"
                    r"(?:groups?|animals|mice|rats|dams|subjects)\b",
                    r"\bcontrol\s+(?:condition|arm)\b",
                    r"\breceiving\s+(?:only\s+)?(?:the\s+)?vehicle\b",
                ),
            ),
        ),
        optional=(
            _Aspect(
                "experimental_unit",
                "unità sperimentale dichiarata",
                _p(r"\bexperimental\s+units?\b", r"\bunit\s+of\s+analysis\b"),
            ),
        ),
        weak=_p(r"\bgroups?\b", r"\bcontrols?\b"),
    ),
    _ItemSpec(
        2,
        "sample_size",
        "Dimensione del campione",
        "Sample size",
        required=(
            _Aspect(
                "numbers",
                "numero di unità per gruppo o totale",
                _p(
                    r"\b[nN]\s*=\s*\d+",
                    rf"\b\d+\s+(?:\w+\s+){{0,2}}{_SPECIES}\b",
                    r"\b\d+\s+(?:pregnant\s+|adult\s+|male\s+|female\s+)*(?:dams|litters|pups|animals|subjects)\b",
                    r"\b(?:a\s+)?total\s+of\s+\d+\b",
                ),
            ),
            _Aspect(
                "justification",
                "come è stato deciso (es. analisi di potenza)",
                _p(
                    r"\bpower\s+(?:analysis|calculation|analyses)\b",
                    r"\bsample\s+sizes?\s+(?:was|were)\s+(?:calculated|determined|estimated|chosen|"
                    r"based|selected|justified)\b",
                    r"\bg\s*\*\s*power\b",
                    r"\ba\s+priori\b",
                    r"\b(?:to\s+detect|to\s+achieve)\s+(?:an?\s+)?(?:effect|power|difference)\b",
                ),
            ),
        ),
    ),
    _ItemSpec(
        3,
        "inclusion_exclusion",
        "Criteri di inclusione ed esclusione",
        "Inclusion and exclusion criteria",
        required=(
            _Aspect(
                "criteria_or_exclusions",
                "criteri o esclusioni dichiarate",
                _p(
                    r"\b(?:inclusion|exclusion)\s+criteri(?:a|on)\b",
                    r"\b(?:were|was)\s+excluded\s+(?:from|because|due|if|when|as)\b",
                    r"\bno\s+(?:animals?|mice|rats|dams|litters|subjects|data(?:\s+points)?|samples?)"
                    r"\s+(?:were|was)\s+(?:excluded|removed|lost)\b",
                    r"\bexcluded\s+from\s+(?:the\s+)?(?:study|analysis|analyses)\b",
                ),
            ),
        ),
        weak=_p(r"\bexclu\w+", r"\boutliers?\b", r"\bremoved\s+from\s+(?:the\s+)?analys"),
    ),
    _ItemSpec(
        4,
        "randomisation",
        "Randomizzazione",
        "Randomisation",
        required=(
            _Aspect(
                "random_allocation",
                "allocazione casuale ai gruppi",
                _p(
                    r"\brandom(?:ly)?\s*(?:assigned|allocated|divided|distributed|split)\b",
                    r"\b(?:assigned|allocated|divided|distributed|split)\s+(?:\w+\s+){0,4}?"
                    r"(?:at\s+random|randomly)\b",
                    r"\brandomi[sz](?:ation|ed)\b",
                    r"\brandom\s+(?:allocation|assignment)\b",
                ),
                exclude=_p(
                    r"\brandom\s+(?:effects?|intercepts?|slopes?|factors?)\b",
                    r"\brandomly\s+(?:selected|chosen|picked|sampled)\s+(?:\w+\s+){0,2}"
                    r"(?:sections?|slices?|fields?|images?|cells?|regions?|areas?|frames?|"
                    r"neurons?|fibers?|fibres?)\b",
                    r"\b(?:sections?|slices?|fields?|images?|cells?|regions?|areas?|frames?|"
                    r"neurons?|fibers?|fibres?)\b(?:\s+\w+){0,4}?\s+(?:were|was)\s+"
                    r"(?:randomly|at\s+random)\s+(?:selected|chosen|picked|sampled)\b",
                ),
            ),
        ),
        optional=(
            _Aspect(
                "method",
                "metodo di randomizzazione",
                _p(
                    r"\brandom\s+number\b",
                    r"\brandomi[sz]er\b",
                    r"\b(?:block|stratified)\s+randomi[sz]ation\b",
                    r"\bcoin\s+(?:toss|flip)\b",
                ),
            ),
        ),
        weak=_p(r"\brandom\w*"),
    ),
    _ItemSpec(
        5,
        "blinding",
        "Mascheramento (blinding)",
        "Blinding",
        required=(
            _Aspect(
                "blinding",
                "chi era all'oscuro dell'allocazione",
                _p(
                    r"\bblind(?:ed)?\s+to\b",
                    r"\b(?:double|single|triple)[- ]blind\w*",
                    r"\bblinded\b",
                    r"\bunaware\s+of\s+(?:the\s+)?(?:group|treatment|genotype|condition|allocation)",
                    r"\bblind(?:ly)?\s+(?:fashion|manner|conditions?)\b",
                    r"\bmasked\s+(?:to|observers?|investigators?|experimenters?)\b",
                    r"\bcoded\s+(?:samples|slides|images|cages)\b",
                ),
            ),
        ),
        weak=_p(r"\bblind\w*", r"\bmask\w*"),
    ),
    _ItemSpec(
        6,
        "outcome_measures",
        "Misure di esito",
        "Outcome measures",
        required=(
            _Aspect(
                "defined_outcomes",
                "esiti definiti (primario/secondario)",
                _p(
                    r"\b(?:primary|secondary)\s+(?:outcomes?|endpoints?|end[- ]points?)\b",
                    r"\boutcome\s+measures?\b",
                ),
            ),
        ),
        weak=_p(
            r"\b(?:was|were)\s+(?:measured|quantified|assessed|evaluated|scored|recorded)\b",
            r"\bwe\s+(?:measured|quantified|assessed|evaluated|scored|recorded)\b",
            r"\bparameters?\b",
        ),
    ),
    _ItemSpec(
        7,
        "statistical_methods",
        "Metodi statistici",
        "Statistical methods",
        required=(
            _Aspect(
                "tests",
                "test o modelli statistici nominati",
                _p(
                    r"\bt[- ]?tests?\b",
                    r"\banova\b|\banalysis\s+of\s+variance\b",
                    r"\bmann[- ]?whitney\b|\bwilcoxon\b|\bkruskal\b|\bfriedman\b",
                    r"\bchi[- ]?squared?\b|\bfisher'?s\s+exact\b",
                    r"\b(?:mixed|linear|logistic|poisson|generali[sz]ed)\s+(?:effects?\s+)?(?:models?|regression)\b",
                    r"\bregression\b|\bcorrelation\b",
                    r"\btukey\b|\bbonferroni\b|\bholm\b|\bdunnett\b|\bsidak\b|\bdunn'?s?\b",
                ),
            ),
        ),
        optional=(
            _Aspect(
                "software",
                "software statistico",
                _p(
                    r"\bspss\b|\bgraphpad\b|\bprism\b|\bstata\b|\bsas\b|\bjmp\b|\bminitab\b|"
                    r"\bmatlab\b|\bpython\b|\bR\s+(?:software|version|\d)|\bR\s+Core\b",
                ),
            ),
            _Aspect(
                "assumptions",
                "verifica delle assunzioni",
                _p(
                    r"\bnormality\b|\bshapiro\b|\bkolmogorov\b|\blevene\b|\bhomogeneity\s+of\s+variances?\b|"
                    r"\bhomoscedastic",
                ),
            ),
        ),
        weak=_p(r"\bstatistic\w*", r"\bsignifican\w*"),
    ),
    _ItemSpec(
        8,
        "experimental_animals",
        "Animali sperimentali",
        "Experimental animals",
        required=(
            _Aspect("species", "specie", _p(rf"\b{_SPECIES}\b")),
            _Aspect(
                "strain",
                "ceppo o linea",
                _p(
                    r"\bC57\s*BL\s*/\s*\d\w*\b|\bBALB\s*/\s*c\b|\bCD-?1\b|\bICR\b|\bFVB\b|\b129\w*\b|"
                    r"\bSprague[- ]Dawley\b|\bWistar\b|\bLong[- ]Evans\b|\bSwiss\b|\bNMRI\b|"
                    r"\bDBA\s*/\s*\d\b|\bstrain\b|\btransgenic\b|\bknock[- ]?out\b|\bwild[- ]type\b",
                ),
            ),
            _Aspect("sex", "sesso", _p(r"\bmales?\b|\bfemales?\b|\bsex\b")),
            _Aspect(
                "age",
                "età o stadio di sviluppo",
                _p(
                    r"\b\d+(?:\s*[-\N{EN DASH}]\s*\d+)?[- ]?(?:weeks?|months?|days?)[- ]old\b",
                    r"\b(?:aged|age\s+of|at\s+the\s+age)\b",
                    r"\b(?:postnatal|gestational|embryonic)\s+day\b|\b(?:PND|GD|E)\s?\d+\b",
                    r"\badults?\b|\bjuveniles?\b|\bneonat\w+\b",
                ),
            ),
        ),
        optional=(
            _Aspect(
                "source",
                "provenienza",
                _p(
                    r"\bpurchased\s+from\b|\bobtained\s+from\b|\bsupplied\s+by\b|\bbred\s+(?:in|at)\b|"
                    r"\bcharles\s+river\b|\bjackson\s+laborator\w+\b|\benvigo\b|\bharlan\b|"
                    r"\bjanvier\b|\btaconic\b|\bcolony\b|\bvivarium\b",
                ),
            ),
            _Aspect(
                "weight",
                "peso",
                _p(r"\bweigh(?:ing|ed)?\s+\d", r"\b\d+(?:\s*[-\N{EN DASH}]\s*\d+)?\s*g\b"),
            ),
        ),
    ),
    _ItemSpec(
        9,
        "experimental_procedures",
        "Procedure sperimentali",
        "Experimental procedures",
        required=(
            _Aspect(
                "what",
                "che cosa è stato fatto (trattamento, dose, via)",
                _p(
                    r"\b\d+(?:[.,]\d+)?\s*(?:\N{MICRO SIGN}g|\N{GREEK SMALL LETTER MU}g|ug|mg|ng|g|ml|"
                    r"\N{MICRO SIGN}l|ul)\s*/\s*kg\b",
                    r"\b(?:administered|injected|gavage|orally|intraperitoneal\w*|subcutaneous\w*|"
                    r"intravenous\w*|infused|implanted)\b",
                    r"\b(?:surgery|anaesthe\w+|anesthe\w+|euthani[sz]\w+|perfused)\b",
                ),
            ),
            _Aspect(
                "when",
                "quando (tempi e durata)",
                _p(
                    r"\b(?:daily|weekly|once|twice)\b",
                    r"\bfor\s+(?:a\s+total\s+of\s+)?\d+\s+(?:days?|weeks?|months?|hours?|h|min)\b",
                    r"\b(?:postnatal|gestational|embryonic)\s+day\b|\b(?:PND|GD)\s?\d+\b",
                    r"\b(?:after|before)\s+(?:the\s+)?\d+\w*\s+(?:days?|weeks?)\b",
                ),
            ),
        ),
        optional=(
            _Aspect(
                "where",
                "dove (stabulazione, condizioni)",
                _p(
                    r"\bhoused\b|\bcages?\b|\blight[- /:]?dark\b|\bad\s+libitum\b|\btemperature\b",
                ),
            ),
        ),
    ),
    _ItemSpec(
        10,
        "results",
        "Risultati",
        "Results",
        required=(
            _Aspect(
                "descriptive_with_variability",
                "statistiche descrittive per gruppo con variabilità",
                _p(
                    r"\d\s*(?:\N{PLUS-MINUS SIGN}|\+/-)\s*\d",
                    r"\bmeans?\s*(?:\N{PLUS-MINUS SIGN}|\+/-|\(|,)\s*(?:s\.?d|s\.?e\.?m|sem|sd)\b",
                    r"\bmedian\s*\(?\s*(?:iqr|interquartile)",
                ),
            ),
            _Aspect(
                "effect_size_ci",
                "dimensione dell'effetto e intervallo di confidenza",
                _p(
                    r"\beffect\s+sizes?\b|\bcohen'?s\s+d\b|\bhedges'?\s*g\b|\beta\s*(?:squared|2)\b|"
                    r"\bpartial\s+\N{GREEK SMALL LETTER ETA}",
                    r"\bconfidence\s+intervals?\b|\b9[05]\s*%\s*CI\b|\bCI\s*[:=]?\s*\[?\s*-?\d",
                ),
            ),
        ),
        results=True,
    ),
)


@dataclass(frozen=True, slots=True)
class ArriveQuote:
    """Frase del documento che sostiene un aspetto, con la posizione."""

    text: str
    aspect: str
    section: str
    section_role: str
    paragraph: int
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "aspect": self.aspect,
            "section": self.section,
            "section_role": self.section_role,
            "paragraph": self.paragraph,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class ArriveItem:
    number: int
    key: str
    title_it: str
    title_en: str
    status: ArriveStatus
    aspects_found: tuple[str, ...]
    aspects_missing: tuple[str, ...]
    quotes: tuple[ArriveQuote, ...]
    note_it: str
    note_en: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "key": self.key,
            "title_it": self.title_it,
            "title_en": self.title_en,
            "status": self.status,
            "aspects_found": list(self.aspects_found),
            "aspects_missing": list(self.aspects_missing),
            "quotes": [quote.to_dict() for quote in self.quotes],
            "note_it": self.note_it,
            "note_en": self.note_en,
        }


@dataclass(frozen=True, slots=True)
class ArriveReport:
    items: tuple[ArriveItem, ...]
    conformity_statements: tuple[ArriveQuote, ...] = ()
    disclaimer_it: str = DISCLAIMER_IT
    disclaimer_en: str = DISCLAIMER_EN
    reference: str = ARRIVE_REFERENCE
    scientific_validation_status: str = "not_performed"
    crosswalk_status: str = "under_scientific_review:SRR-V8-021"
    compliance_verdict: None = None

    def counts(self) -> dict[str, int]:
        statuses = [item.status for item in self.items]
        return {status: statuses.count(status) for status in ("FOUND", "UNCLEAR", "NOT_FOUND")}

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "arrive_2_0_essential_10_reporting_aid",
            "disclaimer_it": self.disclaimer_it,
            "disclaimer_en": self.disclaimer_en,
            "reference": self.reference,
            "scientific_validation_status": self.scientific_validation_status,
            "crosswalk_status": self.crosswalk_status,
            "compliance_verdict": self.compliance_verdict,
            "counts": self.counts(),
            "items": [item.to_dict() for item in self.items],
            "conformity_statements": [quote.to_dict() for quote in self.conformity_statements],
        }


def check_arrive(document: ParsedDocument, *, table_texts: tuple[str, ...] = ()) -> ArriveReport:
    """Item ARRIVE 2.0 Essential 10 trovati, poco chiari o assenti, con le frasi."""

    methods_units = [u for u in document.units if u.section_role in METHODS_ROLES]
    results_units = [u for u in document.units if u.section_role in RESULTS_ROLES]
    methods = _sentences(methods_units)
    results = _sentences(results_units)
    results.extend(
        (text, TextUnit(-1, text, "tabella", SectionRole.TABLE_CAPTION, "caption"))
        for text in table_texts
    )
    statements = [
        _quote(sentence, unit, "arrive_statement")
        for sentence, unit in _sentences(document.units)
        if _ARRIVE_STATEMENT.search(sentence) and unit.section_role is not SectionRole.REFERENCES
    ]
    unique_statements = tuple({quote.text: quote for quote in statements}.values())
    items = tuple(_assess(spec, results if spec.results else methods) for spec in ITEMS)
    return ArriveReport(items=items, conformity_statements=unique_statements)


def _assess(spec: _ItemSpec, sentences: list[tuple[str, TextUnit]]) -> ArriveItem:
    usable = [(s, u) for s, u in sentences if not _ARRIVE_STATEMENT.search(s)]
    found: dict[str, list[ArriveQuote]] = {}
    for aspect in (*spec.required, *spec.optional):
        for sentence, unit in usable:
            if any(pattern.search(sentence) for pattern in aspect.exclude):
                continue
            if any(pattern.search(sentence) for pattern in aspect.patterns):
                found.setdefault(aspect.key, []).append(_quote(sentence, unit, aspect.key))
    excluded = [pattern for aspect in spec.required for pattern in aspect.exclude]
    weak = [
        _quote(sentence, unit, "weak_cue")
        for sentence, unit in usable
        if any(pattern.search(sentence) for pattern in spec.weak)
        and not any(pattern.search(sentence) for pattern in excluded)
    ]
    required_keys = [aspect.key for aspect in spec.required]
    present = [key for key in required_keys if key in found]
    missing = [aspect.label_it for aspect in spec.required if aspect.key not in found]
    optional_found = [aspect.key for aspect in spec.optional if aspect.key in found]
    quotes: list[ArriveQuote] = []
    for key in (*present, *optional_found):
        for quote in found[key]:
            if quote.text not in {q.text for q in quotes}:
                quotes.append(quote)
                break
    status: ArriveStatus
    if len(present) == len(required_keys):
        status = "FOUND"
        note_it = "Tutti gli aspetti essenziali hanno almeno una frase; da leggere."
        note_en = "Every essential aspect has at least one sentence; to be read."
    elif present or weak:
        status = "UNCLEAR"
        if not quotes:
            quotes.extend(weak[:1])
        note_it = "Aspetti senza frase: " + (", ".join(missing) if missing else "nessuno") + "."
        if not present:
            note_it = "Solo indizi deboli; " + note_it
        note_en = (
            f"{len(missing)} essential aspect(s) without a sentence"
            + ("; weak cues only" if not present else "")
            + "."
        )
    else:
        status = "NOT_FOUND"
        note_it = "Nessuna frase pertinente nelle sezioni cercate."
        note_en = "No relevant sentence in the searched sections."
    return ArriveItem(
        number=spec.number,
        key=spec.key,
        title_it=spec.title_it,
        title_en=spec.title_en,
        status=status,
        aspects_found=tuple(present + optional_found),
        aspects_missing=tuple(aspect.key for aspect in spec.required if aspect.key not in found),
        quotes=tuple(quotes[:_MAX_QUOTES]),
        note_it=note_it,
        note_en=note_en,
    )


def _sentences(units: list[TextUnit]) -> list[tuple[str, TextUnit]]:
    # Divisione condivisa con l'estrattore: abbreviazioni, forme societarie
    # ("S.r.l.", "Inc.") e iniziali non spezzano le citazioni.
    return [(sentence, unit) for unit in units for sentence in split_sentences(unit.text)]


def _quote(sentence: str, unit: TextUnit, aspect: str) -> ArriveQuote:
    text = sentence if len(sentence) <= _QUOTE_CHARS else sentence[: _QUOTE_CHARS - 3] + "..."
    return ArriveQuote(
        text=text,
        aspect=aspect,
        section=unit.section_title,
        section_role=unit.section_role.value,
        paragraph=unit.index,
        source=unit.source,
    )


__all__ = [
    "ARRIVE_REFERENCE",
    "DISCLAIMER_EN",
    "DISCLAIMER_IT",
    "ITEMS",
    "ArriveItem",
    "ArriveQuote",
    "ArriveReport",
    "ArriveStatus",
    "check_arrive",
]
