"""Estrazione baseline da testo (PRD 13.2: baseline obbligatoria e fallback).

Precisione prima del richiamo: un falso allarme costa piu di una domanda
(PRD 25, rischio R4). Cio che non viene riconosciuto diventa informazione
mancante e produce una domanda, non un'inferenza inventata.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from typing import Protocol

from ntruth.extract.facts import (
    EndpointFact,
    EntityFact,
    ExtractionResult,
    FactorFact,
    NFact,
    ProcessFact,
    RelationFact,
    StatisticalModelFact,
    make_evidence,
)
from ntruth.extract.lexicon import (
    ALLOCATION_VERBS,
    APPLICATION_VERBS,
    ASSIGNMENT_VERBS,
    BIOLOGICAL_REPLICATE_HINTS,
    BLINDING_HINTS,
    EXCLUSION_HINTS,
    MIXED_MODEL_HINTS,
    POOLING_HINTS,
    SIMPLE_TEST_HINTS,
    TECHNICAL_REPLICATE_HINTS,
    is_ambiguous,
    lookup_entity,
    maternal_type,
)
from ntruth.extract.numbers import find_count_phrases, find_n_mentions, parse_number
from ntruth.extract.sentences import sentence_spans
from ntruth.forensics.reported_statistics import (
    ConsistencyCheck,
    ForensicsReport,
    check_text,
    compare_with_units,
)
from ntruth.schemas.core import EvidenceSpan
from ntruth.schemas.document import DocumentIR, Section, SectionRole
from ntruth.schemas.experiment import NKind
from ntruth.schemas.graph import BIOLOGICAL_SOURCE_TYPES, NodeType, RelationType, rank_of


class EvidenceFactory(Protocol):
    """Callable che localizza una porzione del paragrafo corrente."""

    def __call__(self, start: int, end: int, snippet: str | None = None) -> EvidenceSpan | None: ...


_ENT = r"[a-zA-Z][a-zA-Z \-]{1,28}?"

#: Modificatori che possono precedere il sostantivo ("three independent cultures").
#: Vanno consumati fuori dalla cattura, altrimenti il gruppo si ferma sul
#: modificatore e il termine non viene risolto.
_MODS = (
    r"(?:(?:independent|separate|distinct|different|biological|technical|primary|"
    r"indipendenti|distinte|separate|diverse|biologiche|tecniche|primarie|primaria)\s++)*"
)
_NUM = (
    r"\d{1,7}(?:[.,]\d{3})*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"uno|una|due|tre|quattro|cinque|sei|sette|otto|nove|dieci"
)

_MODIFIERS = {
    "independent",
    "separate",
    "distinct",
    "different",
    "biological",
    "technical",
    "primary",
    "the",
    "each",
    "all",
    "single",
    "individual",
    "same",
    "our",
    "these",
    "indipendenti",
    "indipendente",
    "distinte",
    "diverse",
    "biologiche",
    "tecniche",
    "primarie",
    "primaria",
    "stesso",
    "stessa",
    "ogni",
    "ciascun",
    "ciascuna",
    "tutte",
    "tutti",
    "le",
    "i",
    "gli",
    "la",
    "il",
}

PER_RELATION = re.compile(
    rf"(?:(?P<num>{_NUM})\s++)?{_MODS}(?P<child>{_ENT})\s++"
    rf"(?:(?:were|was|are|is)\s++)?"
    rf"(?:acquired|imaged|analy[sz]ed|analysed|measured|counted|collected|taken|"
    rf"seeded|plated|sampled|acquisit\w+|analizzat\w+|misurat\w+|contat\w+)?\s*+"
    rf"(?:per|for each|in each|from each|within each|da ciascun\w*|per ciascun\w*|per ogni)\s++"
    rf"{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

PLATED_RELATION = re.compile(
    rf"{_MODS}(?P<child>{_ENT})\s++(?:were|was|are|is)\s++"
    rf"(?:then\s++)?(?:plated|seeded|distributed|split|divided|aliquoted|transferred|"
    rf"piastrat\w+|seminate?|distribuit\w+|suddivis\w+)\s++"
    rf"(?:in|into|onto|across|over|among|in|su|tra)\s++"
    rf"(?:(?P<num>{_NUM})\s++)?{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

DERIVED_RELATION = re.compile(
    rf"(?:(?P<childnum>{_NUM})\s++)?{_MODS}(?P<child>{_ENT})\s++"
    rf"(?:were|was|are|is)?\s*+"
    rf"(?:derived|obtained|isolated|prepared|generated|dissociated|harvested|"
    rf"ottenut\w+|isolat\w+|preparat\w+|derivat\w+)\s++from\s++"
    rf"(?:(?P<num>{_NUM})\s++)?{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

FROM_RELATION = re.compile(
    rf"(?P<childnum>{_NUM})\s++{_MODS}(?P<child>{_ENT})\s++from\s++"
    rf"(?P<num>{_NUM})\s++{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

SAME_SOURCE_RELATION = re.compile(
    rf"{_MODS}(?P<child>{_ENT})\s++(?:from|in|within|of)\s++the\s++same\s++{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

POOL_RELATION = re.compile(
    rf"(?:(?P<childnum>{_NUM})\s++)?{_MODS}(?P<child>{_ENT})\s++(?:were|was)?\s*+"
    rf"(?:pooled|combined|merged|riunit\w+|combinat\w+)\s++"
    rf"(?:in|into|to form|to generate|per formare)\s++"
    rf"(?:(?P<num>{_NUM})\s++)?{_MODS}(?P<parent>{_ENT})\b",
    re.IGNORECASE,
)

REPEATED_MEASURE = re.compile(
    rf"(?:the\s++same\s++(?P<entity>{_ENT})\s++(?:was|were)\s++"
    rf"(?:measured|imaged|assessed|recorded|sampled|followed)\s++"
    rf"(?:at|over|across)\s++(?:(?P<num>{_NUM})\s++)?(?:time ?points?|times|days|weeks|tempi))"
    rf"|(?:(?P<num2>{_NUM})\s++(?:time ?points?|tempi)\s++(?:per|for each)\s++(?P<entity2>{_ENT}))",
    re.IGNORECASE,
)

ASSIGNMENT_EXPLICIT = re.compile(
    rf"(?:at the level of|applied at the|a livello di|al livello di)\s+(?:the\s+)?(?P<level>{_ENT})\b",
    re.IGNORECASE,
)

ASSIGNMENT_PER = re.compile(
    rf"(?:per|to each|for each|on each|su ciascun\w*|per ciascun\w*|per ogni)\s+(?P<level>{_ENT})\b",
    re.IGNORECASE,
)

ALLOCATION_SUBJECT = re.compile(
    rf"\b(?P<level>{_ENT})\s+(?:were|was|are|is)\s+(?:then\s+)?(?:randomly\s+)?"
    rf"(?:assigned|allocated|randomi[sz]ed|assegnat\w+|allocat\w+|randomizzat\w+)\b",
    re.IGNORECASE,
)

#: Avverbi e sigle di via fra l'ausiliare e il participio ("were orally exposed",
#: "were i.p. injected") o fra il participio e la preposizione ("treated daily with").
_ADVERBS = (
    r"(?:(?:\w+ly|daily|once|twice|then|also|subsequently|i\.p\.|s\.c\.|i\.v\.|p\.o\.)\s+){0,2}"
)

#: Soggetto che riceve fisicamente l'intervento: "Dams were orally exposed",
#: "Pregnant mice were injected intraperitoneally", "Rats were daily gavaged".
APPLICATION_SUBJECT = re.compile(
    rf"\b(?P<level>{_ENT})\s+(?:were|was|are|is)\s+(?:randomly\s+)?{_ADVERBS}"
    rf"(?:treated|exposed|infected|transfected|transduced|stimulated|injected|dosed|gavaged|"
    rf"infused|implanted|trattat\w+|espost\w+|infettat\w+|trasfettat\w+|stimolat\w+|"
    rf"iniettat\w+)\b",
    re.IGNORECASE,
)
#: Destinatario al passivo di "given", "administered", "fed": "Pregnant rats were
#: administered BPA". Viene dopo il veicolo condiviso ("given ... in the drinking
#: water of each cage" resta della gabbia). "BPA was given to the dams" non si
#: risolve e lascia il posto al destinatario dopo "to".
RECIPIENT_SUBJECT = re.compile(
    rf"\b(?P<level>{_ENT})\s+(?:were|was|are|is)\s+(?:randomly\s+)?{_ADVERBS}"
    rf"(?:given|administered|fed|supplemented|somministrat\w+)\b",
    re.IGNORECASE,
)
#: Soggetto attivo di "received": "Pregnant dams received BPA or vehicle".
RECEIVED_SUBJECT = re.compile(
    rf"\b(?P<level>{_ENT})\s+(?:(?:also|then|each|all|only|subsequently)\s+|\w+ly\s+)?"
    rf"(?:received|receive|ricevett\w+|hanno\s+ricevuto)\b",
    re.IGNORECASE,
)
#: Allocazione a ricevere l'intervento: "dams were randomly assigned to receive X";
#: il soggetto allocato e anche quello che lo riceve.
ASSIGNED_TO_RECEIVE = re.compile(
    rf"\b(?P<level>{_ENT})\s+(?:were|was)\s+(?:then\s+)?(?:randomly\s+)?"
    rf"(?:assigned|allocated|randomi[sz]ed|selected|chosen)\s+(?:[\w\-]+\s+){{0,4}}?to\s+"
    rf"(?:receive|be\s+(?:treated|given|exposed|injected|dosed|fed|administered|gavaged))\b",
    re.IGNORECASE,
)
#: Participio dopo il sintagma: "dams treated with BPA", "pups born to dams exposed
#: to", "mothers orally dosed with". Il livello e la testa subito prima.
PARTICIPLE_APPLICATION = re.compile(
    rf"\b(?P<head>[A-Za-z][\w\-]*)\s+{_ADVERBS}(?:treated|exposed|injected|dosed|gavaged|"
    rf"infused|supplemented|administered)\s+{_ADVERBS}(?:with|to)\b",
    re.IGNORECASE,
)
#: Participio prima del sintagma: "treated dams", "BPA-exposed mothers",
#: "offspring of exposed mothers", "litters from vehicle-treated dams".
TREATED_HEAD = re.compile(
    r"(?<![\w\-])(?!non-|un-)(?:[\w\-]+-)?(?:treated|exposed|injected|dosed|gavaged)\s+"
    r"(?P<level>[A-Za-z])",
    re.IGNORECASE,
)
#: Prole di madri trattate: "offspring of exposed mothers", "pups born to dams
#: treated with", "litters from treated dams". L'intervento e applicato alla madre
#: anche quando la frase misura la prole e non nomina i livelli.
MATERNAL_ORIGIN = re.compile(
    r"\b(?:offspring|progeny|pups?|litters?|fetus(?:es)?|foetus(?:es)?|neonates?|newborns?|"
    r"embryos?|young|cuccioli|prole|figli)\s+(?:\w+\s+){0,2}?(?:born\s+to|of|from|delivered\s+by|"
    r"nati\s+da|di|da)\s+(?:the\s+|their\s+|le\s+|delle\s+|dalle\s+)?"
    r"(?:(?<![\w\-])(?!non-|un-)(?:[\w\-]+-)?(?:treated|exposed|dosed|injected|trattat\w|"
    r"espost\w)\w*\s+"
    r"(?:\w+\s+){0,2}?(?:dams?|mothers?|females|madri)\b|(?:dams?|mothers?|females|madri)\s+"
    r"(?:\w+ly\s+)?(?:treated|exposed|dosed|injected|gavaged|that\s+received|"
    r"which\s+received|receiving|trattat\w|espost\w)\w*)",
    re.IGNORECASE,
)

#: Esposizione attraverso la madre: "maternal exposure to", "prenatally exposed",
#: "in utero exposure", "gestational treatment with", "via the dams", "through
#: lactation". Restano fuori "perinatal" e "developmental" (anche dosi dirette ai
#: cuccioli) e "by the dams" ("pups were reared by the dams").
MATERNAL_EXPOSURE = re.compile(
    r"\b(?:maternal(?:ly)?|prenatal(?:ly)?|in\s+utero|gestational(?:ly)?|"
    r"transplacental(?:ly)?)\s+(?:[\w\-]+\s+){0,2}?(?:exposure|exposed|"
    r"treatment|treated|administration|administered|dosing|dosed|supplementation|"
    r"supplemented|injection|injected)\b|"
    r"\b(?:via|through)\s+(?:the\s+)?(?:dams?|mothers?|maternal\s+(?:milk|circulation)|"
    r"lactation|breast\s+milk|placenta)\b",
    re.IGNORECASE,
)


#: Testa del livello: nome di una o piu parole ("valproic acid", "corn oil",
#: "trichostatin A", "Bisphenol A"). Le parole dopo la prima sono minuscole o sigle
#: corte e si fermano a preposizioni, congiunzioni, verbi e unita.
_LEVEL_TOKEN = r"[A-Za-z0-9][\wÀ-ſ\-/\.+]{0,24}"
_LEVEL_STOP = (
    r"(?:and|or|vs|versus|with|without|for|at|in|on|by|from|to|of|during|via|per|into|after|"
    r"before|until|as|plus|than|then|that|which|who|were|was|is|are|be|been|daily|once|twice|"
    r"alone|only|each|every|all|both|either|the|a|an|its|their|under|over|within|through|"
    r"throughout|prior|post|following|while|when|where|since|respectively|mg|ml|kg|ng|mm|nm|"
    r"mol|h|hr|hrs|min|day|days|week|weeks|months?|times|group|groups|o|e|con|per|di|da|nel|"
    r"nella|dose|doses|would|could|should|may|might|will|can|must|has|have|had|did|does|"
    r"more|less|overnight|"
    r"i\.?p|s\.?c|i\.?v|p\.?o)"
)
#: Le parole dopo la prima sono lette con le maiuscole (``(?-i:...)``) anche
#: dentro i pattern che ignorano il maiuscolo: minuscole ("acid", "oil") o sigle
#: di lettere ("A", "II", "B12"), mai numeri ("BPA 30" e una dose). La sigla
#: maiuscola viene prima delle parole vuote: in "bisphenol A" la "A" non e
#: l'articolo. Restano fuori le vie puntate ("LPS I.P.") e "OR"/"AND".
_LEVEL_PHRASE = (
    rf"(?!{_LEVEL_STOP}(?![\w\-])){_LEVEL_TOKEN}(?:\s+(?:"
    rf"(?-i:(?!(?:OR|AND|VS|I\.?P|S\.?C|I\.?V|P\.?O)(?![\w\-]))[A-Z]{{1,3}}\d{{0,2}})"
    rf"(?![\w\-]|\.\w)|"
    rf"(?!{_LEVEL_STOP}(?![\w\-]))(?![a-z]+(?:ed|ing|ly)\b)"
    rf"(?-i:[a-zà-ſ][\wÀ-ſ\-]{{1,24}})))"
    rf"{{0,2}}"
)
#: Dose prima del nome ("100 mg/kg MPSS", "0.1% DMSO", "10 µM forskolin"): il
#: livello e il nome, non il numero.
_DOSE = (
    r"(?:(?:\d+(?:[.,]\d+)?\s*(?:,|-|–|to|and|or)\s*){0,4}\d+(?:[.,]\d+)?\s*"
    r"(?:%|[µμ]\s?[a-zA-Z]{1,2}|[a-zA-Z]{1,3})(?:\s*/\s*[a-zA-Z]{1,4}){0,3}"
    r"(?:\s+(?:body\s+weight|b\.?w\.?))?\s+(?:of\s+)?)"
)
#: Forma di somministrazione prima del nome: "intraperitoneal injection of LPS",
#: "daily administration of", "a single dose of". Il livello e il nome dopo "of".
_ROUTE_OF = (
    r"(?:(?:[\w\-]+\s+|\([^()]{0,12}\)\s+){0,2}?(?:administrations?|injections?|infusions?|"
    r"treatments?|doses?|gavage|instillations?|applications?|volumes?|amounts?)\s+"
    r"(?:of|with)\s+)?"
)
#: Parentesi fra il nome e l'alternativa: "BPA (50 mg/kg/day) or vehicle".
_PAREN = r"(?:\s*\([^()]{0,60}\))?"

TREATMENT_LEVELS = re.compile(
    rf"\b(?P<verb>treated|stimulated|exposed|incubated|trattat\w+|stimolat\w+|espost\w+)\s+"
    rf"{_ADVERBS}(?:with|to|con|a)\s+(?:either\s+|both\s+)?(?:an?\s+|the\s+)?{_ROUTE_OF}{_DOSE}?"
    rf"(?P<a>{_LEVEL_PHRASE})"
    rf"(?:{_PAREN}\s*,?\s*(?:or|vs\.?|versus|o|oppure|and|e)\s+(?:an?\s+|the\s+)?{_DOSE}?"
    rf"(?P<b>{_LEVEL_PHRASE}))?",
    re.IGNORECASE,
)
#: Parole che seguono "assigned to" senza essere livelli del fattore.
_GENERIC_LEVELS = frozenset(
    {
        "a",
        "an",
        "the",
        "one",
        "two",
        "each",
        "either",
        "group",
        "groups",
        "gruppo",
        "gruppi",
        "condition",
        "conditions",
        "arm",
        "arms",
        "cohort",
        "cohorts",
        "treatment",
        "treatments",
        "receive",
        "receiving",
        # nomi generici dell'intervento: "drugs were administered", "test compound"
        "drug",
        "drugs",
        "compound",
        "compounds",
        "agent",
        "agents",
        "substance",
        "substances",
        "solution",
        "solutions",
        "reagent",
        "reagents",
        "mixture",
        "medium",
        "media",
        "inhibitor",
        "inhibitors",
        "injection",
        "injections",
        "dose",
        "doses",
        "concentration",
        "concentrations",
        "dilution",
        "dilutions",
        "volume",
        "volumes",
        "amount",
        "amounts",
        "therapy",
        "therapies",
        "vector",
        "vectors",
        "product",
        "products",
        "formulation",
        "formulations",
        "test",
        "tests",
        "farmaco",
        "farmaci",
        "composto",
        "composti",
        "trattamento",
        "trattamenti",
    }
)
#: Modificatori iniziali che non fanno parte del nome: articoli, selettori
#: ("the indicated", "different", "same"), vie e tempi di somministrazione.
_LEVEL_LEADING = frozenset(
    {
        "the",
        "a",
        "an",
        "either",
        "both",
        "each",
        "only",
        "also",
        "some",
        "any",
        "its",
        "their",
        "different",
        "various",
        "indicated",
        "corresponding",
        "appropriate",
        "respective",
        "relevant",
        "increasing",
        "decreasing",
        "equal",
        "same",
        "standard",
        "complete",
        "adequate",
        "several",
        "multiple",
        "other",
        "additional",
        "further",
        "specific",
        "selected",
        "test",
        "oral",
        "intraperitoneal",
        "subcutaneous",
        "intravenous",
        "intranasal",
        "intramuscular",
        "intracerebroventricular",
        "intragastric",
        "topical",
        "systemic",
        "chronic",
        "acute",
        "daily",
        "single",
        "repeated",
        "i.p.",
        "s.c.",
        "i.v.",
        "p.o.",
        # "vector encoding eGFP", "virus expressing GFP": il livello e il gene.
        "encoding",
        "expressing",
        "carrying",
        "containing",
    }
)
#: Nomi generici in coda al nome: "estradiol therapy" -> "estradiol".
_LEVEL_TRAILING = frozenset(
    {
        "treatment",
        "treatments",
        "therapy",
        "injection",
        "injections",
        "administration",
        "solution",
        "group",
        "groups",
        "alone",
        "vector",
        "vectors",
        # "high-fat or control diet": il livello e il tipo di dieta.
        "diet",
        "diets",
        "chow",
        "feed",
    }
)
#: Teste generiche anche dopo un modificatore: "phosphodiesterase inhibitor", "CB
#: compounds". Non "dose": "low dose" e "high dose" sono livelli.
_GENERIC_HEADS = frozenset(
    {
        "drug",
        "drugs",
        "compound",
        "compounds",
        "agent",
        "agents",
        "substance",
        "substances",
        "reagent",
        "reagents",
        "inhibitor",
        "inhibitors",
        "solution",
        "solutions",
        "mixture",
        "medium",
        "media",
        "product",
        "products",
        "formulation",
        "formulations",
        "condition",
        "conditions",
        "arm",
        "arms",
        "cohort",
        "cohorts",
        "farmaci",
        "composti",
    }
)
#: Reagenti di colorazione e di rivelazione: non sono livelli di un fattore.
_REAGENT_WORDS = frozenset(
    {
        "antiserum",
        "antisera",
        "igg",
        "primary",
        "secondary",
        "biotinylated",
        "conjugated",
        "hrp",
        "horseradish",
        "peroxidase",
        "streptavidin",
        "avidin",
        "biotin",
        "dapi",
        "hoechst",
        "fitc",
        "tritc",
        "blocking",
        "serum",
        "film",
        "x-ray",
        "ecl",
        "substrate",
        "kit",
        "tunel",
        "dab",
        "chromogen",
        "membrane",
        "membranes",
        "enzyme",
        "mix",
        "lysis",
    }
)
#: Numeri, dosi e rapporti senza nome: "0", "10", "1:500", "5 mg".
#: Il trattino non conta: "3-NP", "6-OHDA" e "5-FU" sono nomi.
_NUMERIC_LEVEL = re.compile(
    r"\d[\d.,:/–%\s]*(?:(?<=\s)|(?<=\d))(?:%|[a-zµμ]{1,3}(?:/[a-z]{1,3})*)?", re.IGNORECASE
)
#: Prima parola che non apre un nome: numeri soli ("2 implants"), unita di misura
#: rimaste da una dose spezzata ("M capsaicin", "L PI"), parole funzionali e
#: avverbi ("for 7", "with standard diet", "later", "those").
_LEVEL_BAD_START = re.compile(
    r"\d+(?:[.,]\d+)?(?:[-–]\d+(?:[.,]\d+)?)?|(?:[munpµμ]?(?:g|l|m|mol)|kg|mg|ml|mm|nm|µm|μm)"
    r"(?:/\w+)*|body|"
    r"with|without|for|to|at|in|on|by|from|of|after|before|later|earlier|then|as|those|these|"
    r"this|that|it|them|they|which|whom|there|here|such|total|absence|presence|series|"
    r"delivery|procedures?|induced|evaluate|part|day|days|small|large|constant|variety|range|"
    r"number|resulting|undergo|one|two|three|four|five|six|seven|eight|nine|ten",
    re.IGNORECASE,
)


def _clean_level(value: str) -> str | None:
    """Nome del livello senza articoli, selettori e code generiche; None se non e un nome.

    Respinge numeri e dosi senza nome, lettere isolate, parole generiche
    ("drugs", "the indicated compounds") e reagenti di colorazione ("secondary
    antibody", "HRP-conjugated").
    """

    words = value.strip(" .,;:()[]").split()
    while words and words[0].casefold() in _LEVEL_LEADING:
        words.pop(0)
    while len(words) > 1 and (
        words[-1].casefold().strip(" .,;:") in _LEVEL_TRAILING
        # "diabetic transgenic mice" -> l'unita non fa parte del livello.
        or lookup_entity(words[-1].strip(" .,;:")) is not None
    ):
        words.pop()
    level = " ".join(words).strip(" .,;:()[]")
    lowered = level.casefold()
    if len(level) < 2 or _NUMERIC_LEVEL.fullmatch(level):
        return None
    if _LEVEL_BAD_START.fullmatch(words[0].strip(" .,;:()")):
        return None
    # Una parola sola che e un'unita ("cells") o un participio ("stored").
    if len(words) == 1 and (
        lookup_entity(level) is not None or (level.islower() and level.endswith("ed"))
    ):
        return None
    if lowered in _GENERIC_LEVELS or lowered.split()[-1] in _GENERIC_HEADS:
        return None
    if any(
        word.strip(" .,;:()") in _REAGENT_WORDS
        or word.endswith("-conjugated")
        or word.startswith("alexa")
        for word in lowered.split()
    ):
        return None
    return level


#: "randomly assigned to drug or vehicle", "allocated to receive X or Y".
ASSIGNED_TO_LEVELS = re.compile(
    rf"\b(?:randomly\s+)?(?:assigned|allocated|randomi[sz]ed)\s+(?:\w+\s+){{0,2}}?to\s+"
    rf"(?:receive\s+)?(?:either\s+)?(?:the\s+|an?\s+)?{_DOSE}?(?P<a>{_LEVEL_PHRASE})"
    rf"(?:\s+(?:group|arm))?{_PAREN}\s*,?\s*(?:or|vs\.?|versus)\s+(?:the\s+|an?\s+)?{_DOSE}?"
    rf"(?P<b>{_LEVEL_PHRASE})",
    re.IGNORECASE,
)
#: "received X or Y", "injected with X or Y", "fed a X or Y diet",
#: "received BPA (50 mg/kg/day) or vehicle".
ALTERNATIVE_LEVELS = re.compile(
    rf"\b(?:received|receiving|(?:injected|infused|dosed|gavaged|treated|supplemented)\s+"
    rf"{_ADVERBS}with|fed|given|administered)\s+(?:either\s+)?(?:an?\s+|the\s+)?{_ROUTE_OF}"
    rf"{_DOSE}?(?P<a>{_LEVEL_PHRASE}){_PAREN}"
    rf"(?:\s+(?:diet|chow|solution))?\s*,?\s*(?:or|vs\.?|versus)\s+(?:an?\s+|the\s+)?{_DOSE}?"
    rf"(?P<b>{_LEVEL_PHRASE})",
    re.IGNORECASE,
)
#: Alternative di routine offerte a tutti gli animali ("given food or water ad
#: libitum", "received training or habituation"): non sono livelli di un fattore.
_ROUTINE_LEVELS = frozenset(
    {
        "food",
        "water",
        "chow",
        "bedding",
        "training",
        "habituation",
        "handling",
        "acclimation",
        "acclimatization",
        "acclimatisation",
        "cibo",
        "acqua",
        "addestramento",
        "abituazione",
    }
)
AD_LIBITUM = re.compile(
    r"\bad\s+lib(?:itum)?\b|\bfreely\s+available\b|\bfree\s+access\b|"
    r"\blibero\s+accesso\b|\ba\s+volont[aà]\b",
    re.IGNORECASE,
)


#: Procedure di laboratorio sul materiale (colorazioni, blot, recupero antigenico):
#: "sections were incubated with the primary antibody" non e un fattore.
_PROCEDURE_CONTEXT = re.compile(
    r"\b(?:(?:primary|secondary)\s+(?:[\w\-]+\s+){0,3}?antibod(?:y|ies)|"
    r"incubated\s+(?:[\w\-]+\s+){0,6}?antibod(?:y|ies)|antiser(?:um|a)|"
    r"anti-[\w\-]+\s+IgG|IgG\s*\(\s*H\s*\+\s*L\s*\)|"
    r"immuno(?:histochem|cytochem|fluoresc|stain|"
    r"blot|reactiv|label|precipit)\w*|stain(?:ed|ing)|counterstain\w*|western\s+blot\w*|"
    r"immunoblots?|PVDF|nitrocellulose|[\w\-]*conjugated|peroxidase|streptavidin|avidin|"
    r"biotin\w*|DAPI|Hoechst|ECL|chemilumin\w*|TUNEL|Triton|Tween|permeabili[sz]\w*|"
    r"antigen\s+retrieval|de-?paraffini[sz]ed|de-?waxed|blocking\s+(?:solution|buffer|serum)|"
    r"X-ray\s+film|hydrogen\s+peroxide|H2O2|proteinase\s+K|lysis\s+buffer|RIPA|"
    r"reverse\s+transcri\w*|cDNA|hybridi[sz]\w*|cacodylate|glutaraldehyde|MTT|CCK-?8|"
    r"fluorochrome|mounting\s+medium)\b|\b1\s*:\s*\d{2,}\b",
    re.IGNORECASE,
)
#: Materiale trattato in laboratorio: "the slides were treated with 2 M HCl".
_MATERIAL_SUBJECT = re.compile(
    r"\b(?:sections?|slides?|membranes?|blots?|filters?|gels?|homogenates?|lysates?|"
    r"supernatants?|pellets?|coverslips?|grids?|samples?|specimens?|tissues?)\s+(?:were|was)\s+"
    r"(?:[\w\-]+\s+){0,2}?(?:incubated|treated|exposed|reacted|probed|immersed)\b",
    re.IGNORECASE,
)
#: "exposed to" seguito da un apparato o da una condizione di stabulazione: "exposed
#: to the elevated plus maze", "to a 12 h light/dark cycle", "to two identical
#: objects", "to an X-ray film". Non sono livelli di un trattamento.
_NOT_AN_EXPOSURE = re.compile(
    r"\b(?:maze|arena|apparatus|open[\s\-]field|context|objects?|film|"
    r"light[\s/\-]*(?:and\s+)?dark|dark[\s/\-]*(?:and\s+)?light|(?:light|dark)\s+(?:cycles?|phases?)|"
    r"tests?|testing|training|sessions?|trials?|EPM|MWM|OFT|NOR|FST|TST)\b",
    re.IGNORECASE,
)


def _procedure_sentence(sentence: str) -> bool:
    """Frase di laboratorio su materiale o reagenti, non l'applicazione di un fattore."""

    return bool(_PROCEDURE_CONTEXT.search(sentence) or _MATERIAL_SUBJECT.search(sentence))


def _treatment_levels(sentence: str) -> tuple[list[str], bool]:
    """Livelli del primo "treated with X (or Y)" che nomina un intervento.

    Il secondo valore dice se la frase descrive comunque un trattamento ("the rats
    were treated with a single dose"): i livelli generici si scartano, ma chi
    riceve l'intervento resta un'informazione utile.
    """

    treated = False
    for match in TREATMENT_LEVELS.finditer(sentence):
        verb = match.group("verb").casefold()
        if verb.startswith(("exposed", "espost")) and _NOT_AN_EXPOSURE.search(
            sentence[match.end("verb") : match.end("verb") + 60]
        ):
            continue
        treated = True
        levels = _level_names(match)
        if levels:
            return levels, True
    return [], treated


def _intervention_alternative(sentence: str) -> re.Match[str] | None:
    """Prima alternativa "received/given X or Y" che nomina un intervento."""
    if AD_LIBITUM.search(sentence):
        return None
    for match in ALTERNATIVE_LEVELS.finditer(sentence):
        names = {name.casefold() for name in _level_names(match)}
        if names and not names <= _ROUTINE_LEVELS:
            return match
    return None


#: "The drug was administered in the drinking water of each cage": solo soggetti
#: che nominano un intervento, mai anestesia o procedure di routine.
ADMINISTERED_SUBJECT = re.compile(
    r"\b(?:the\s+)?(?P<a>drugs?|compounds?|treatments?|inhibitors?|agonists?|antagonists?|"
    r"toxins?|antibod(?:y|ies)|peptides?|virus(?:es)?|vectors?|therap(?:y|ies)|agents?|"
    r"supplements?|farmac[oi]|compost[oi]|trattament[oi])\s+(?:was|were|is|are|e|è|sono|"
    r"(?:e|è)\s+stat[oa]|sono\s+stat[ie])\s+(?:then\s+)?(?:administered|delivered|provided|"
    r"added|given|supplied|somministrat\w+|aggiunt\w+)\b",
    re.IGNORECASE,
)
_GENOTYPE_WORD = (
    r"(?:wild[- ]?type|wt|knock[- ]?out|ko|knock[- ]?in|mutant|transgenic|tg|"
    r"het(?:erozygous)?|homozygous|null)"
)
#: "six wild-type and six knockout mice": il genotipo e una proprieta
#: dell'animale (o della linea), non un trattamento allocato.
GENOTYPE_COHORT = re.compile(
    rf"\b(?:(?:{_NUM})\s+)?{_GENOTYPE_WORD}\s*(?:and|or|vs\.?|versus|,)\s+(?:(?:{_NUM})\s+)?"
    rf"{_GENOTYPE_WORD}\s+(?:\w+\s+)?(?P<entity>mice|mouse|rats?|animals?|littermates?|donors?|"
    rf"patients?|zebrafish|fish|flies|pups?|topi|ratti|animali)\b",
    re.IGNORECASE,
)
#: Veicolo condiviso: "in the drinking water of each cage" applica il fattore
#: all'intera gabbia (tutti gli animali che bevono la stessa acqua).
VEHICLE_APPLICATION = re.compile(
    rf"(?:\b(?:in|via|through|with|into|attraverso|nella|nel)\s+|\bnell['’]\s*)(?:the\s+)?(?:drinking\s+water|water|food|diet|chow|feed|"
    rf"bedding|air|atmosphere|(?:culture\s+)?medium|acqua(?:\s+da\s+bere)?|cibo|dieta|lettiera|"
    rf"terreno)\s+(?:of|in|for|supplied\s+to|di|della|del|per)\s+(?:each|every|the|ogni|ciascun\w*)\s+"
    rf"(?P<level>{_ENT})\b",
    re.IGNORECASE,
)
#: Occasioni sperimentali distinte (giorni, lotti, corse): blocchi potenziali e
#: fonte di dipendenza tra unita dello stesso giorno (Lazic 2016, blocking).
BLOCK_OCCASIONS = re.compile(
    rf"\b(?:on|across)\s+(?:each\s+of\s+)?(?P<num>{_NUM})\s+"
    rf"(?:(?:separate|different|independent|consecutive)\s+)?(?P<kind>days|occasions|batches|runs)\b|"
    rf"\bin\s+(?P<num2>{_NUM})\s+(?:separate|different|independent)\s+(?P<kind2>batches|runs|days)\b|"
    rf"\bin\s+(?P<num3>{_NUM})\s+(?P<kind3>giorni|lotti)\s+(?:divers[ie]|separat[ie]|indipendenti)\b",
    re.IGNORECASE,
)
#: Testa del soggetto: in "slices per mouse were assigned" il soggetto e "slices".
_SUBJECT_HEAD = re.compile(
    r"(?<!\s)\s+(?:per|from each|for each|of each|in each|from|of|da ogni|per ogni|di ogni)\s+",
    re.IGNORECASE,
)


def _subject_level(phrase: str) -> NodeType | None:
    head = _SUBJECT_HEAD.split(phrase, maxsplit=1)[0]
    return resolve_phrase(head)


#: Nomi di sostanza generici che diventano un livello solo accanto a un controllo
#: ("drug or vehicle": il braccio attivo si chiama proprio "drug") o quando sono
#: il soggetto singolare della somministrazione ("The drug was administered in").
_SUBSTANCE_NOUNS = frozenset({"drug", "drugs", "compound", "compounds", "agent", "agents"})


def _level_names(match: re.Match[str]) -> list[str]:
    values = [value for key in ("a", "b") if (value := match.groupdict().get(key))]
    subject = match.re is ADMINISTERED_SUBJECT
    controlled = any(CONTROL_TERMS.fullmatch(value.strip(" .,;")) for value in values)
    levels: list[str] = []
    for value in values:
        level = _clean_level(value)
        if level is None and (controlled or subject):
            words = [w for w in value.strip(" .,;").split() if w.casefold() not in _LEVEL_LEADING]
            # Come soggetto vale solo il singolare: "Drugs were administered"
            # descrive tutte le sostanze dello studio, non un braccio.
            noun = words[0].casefold() if len(words) == 1 else ""
            if noun in _SUBSTANCE_NOUNS and (controlled or not noun.endswith("s")):
                level = words[0]
        if level is not None:
            levels.append(level)
    return levels


def _generic_level(value: str) -> bool:
    """ "treatment", "the daily treatment", "both groups" non nominano un livello."""

    return _clean_level(value) is None


CONTROL_TERMS = re.compile(
    r"\b(vehicle|control|untreated|sham|mock|dmso|saline|veicolo|controllo|non trattat\w+)\b",
    re.IGNORECASE,
)

GENOTYPE_TERMS = re.compile(
    r"\b(knock[- ]?out|knockout|ko|wild[- ]?type|wt|transgenic|tg|null|"
    r"heterozygous|homozygous|het|genotype|genotipo|mutant|mutante)\b",
    re.IGNORECASE,
)

DIET_TERMS = re.compile(r"\b(diet|dieta|chow|feeding|alimentazione)\b", re.IGNORECASE)

#: Nome di endpoint: da una a tre parole, senza verbi o congiunzioni.
_ENDPOINT_NAME = r"[A-Za-zÀ-ſ][\wÀ-ſ+/\-]{0,20}(?:\s+[A-Za-zÀ-ſ][\wÀ-ſ+/\-]{0,20}){0,2}"

#: Parole che non possono comparire in un nome di endpoint.
_ENDPOINT_STOPWORDS = {
    "were",
    "was",
    "are",
    "is",
    "and",
    "or",
    "in",
    "from",
    "with",
    "of",
    "the",
    "each",
    "per",
    "all",
    "as",
    "than",
    "that",
    "using",
    "acquired",
    "measured",
    "counted",
    "quantified",
    "assessed",
    "calculated",
    "computed",
    "scored",
    "shown",
    "expressed",
    "normalized",
    "plated",
    "seeded",
    "treated",
    "e",
    "di",
    "con",
    "da",
    "sono",
    "erano",
    "ogni",
    "tutte",
    "tutti",
    "come",
    "quantificata",
    "quantificate",
    "misurata",
    "misurate",
    "valutata",
}

ENDPOINT_PER_UNIT = re.compile(
    rf"(?P<name>{_ENDPOINT_NAME})\s+per\s+(?P<unit>{_ENT})\b",
    re.IGNORECASE,
)

ENDPOINT_QUANTIFIED = re.compile(
    rf"(?P<name>{_ENDPOINT_NAME})\s+(?:was|were)\s+"
    r"(?:quantified|measured|assessed|computed|calculated|scored|"
    r"quantificat\w+|misurat\w+|valutat\w+)"
    r"(?:\s+as\s+(?P<alias>[^.,;]{1,50}))?",
    re.IGNORECASE,
)


def _valid_endpoint_name(name: str) -> bool:
    tokens = [t for t in re.split(r"\s+", name.strip().lower()) if t]
    if not tokens or len(tokens) > 3:
        return False
    if any(t in _ENDPOINT_STOPWORDS for t in tokens):
        return False
    return not re.fullmatch(r"[\d.,]+", name.strip())


AGGREGATION_HINT = re.compile(
    r"\b(averaged|mean(?:ed)? (?:per|across|over)|median (?:per|across)|"
    r"summari[sz]ed (?:per|by)|collapsed (?:to|per)|aggregated (?:per|by|across)|"
    rf"mediat\w+ (?:per|su)|aggregat\w+ (?:per|su))\s+(?:each\s+)?(?P<unit>{_ENT})?",
    re.IGNORECASE,
)

N_GROUP_SCOPE = re.compile(
    r"\b(?:in|for|within|nel|nella|per)\s+(?:the\s+|il\s+|la\s+)?"
    r"(?P<group>[A-Za-zÀ-ſ0-9][\wÀ-ſ+./-]{0,31})\s+"
    r"(?:group|condition|arm|gruppo|condizione|braccio)\b",
    re.IGNORECASE,
)

N_ENDPOINT_SCOPE = re.compile(
    r"\b(?:for|at|on|per)\s+(?:the\s+|l['’])?"
    r"(?P<endpoint>[A-Za-zÀ-ſ][\wÀ-ſ+./-]*(?:\s+[A-Za-zÀ-ſ][\wÀ-ſ+./-]*){0,3})\s+"
    r"(?:endpoint|outcome|readout|esito)\b",
    re.IGNORECASE,
)

N_TIMEPOINT_SCOPE = re.compile(
    r"\b(?:at|after|a|dopo)\s+(?P<timepoint>\d+(?:[.,]\d+)?\s*"
    r"(?:h|hr|hrs|hours?|d|days?|weeks?|ore?|giorni?|settimane?))\b",
    re.IGNORECASE,
)


def _clean_phrase(phrase: str) -> str:
    tokens = [t for t in re.split(r"[\s\-]+", phrase.strip().lower()) if t]
    while tokens and tokens[0] in _MODIFIERS:
        tokens.pop(0)
    return " ".join(tokens).strip(" .,:;")


def resolve_phrase(phrase: str) -> NodeType | None:
    """Risolve una frase nominale al tipo di nodo, ignorando i modificatori."""
    cleaned = _clean_phrase(phrase)
    if not cleaned:
        return None
    node_type = lookup_entity(cleaned)
    if node_type is not None:
        return maternal_type(cleaned, node_type)
    tokens = cleaned.split()
    for size in (2, 1):
        if len(tokens) >= size:
            node_type = lookup_entity(" ".join(tokens[-size:]))
            if node_type is not None:
                # "Pregnant Sprague-Dawley rats", "time-mated females" -> Dam.
                return maternal_type(cleaned, node_type)
    return maternal_type(cleaned, None)


def resolve_head_noun(phrase: str) -> tuple[NodeType | None, str]:
    """Risolve il primo sostantivo utile della frase: 'cells per group' -> Cell.

    Restituisce anche il termine effettivamente riconosciuto, cosi che
    l'evidenza citi cio che e stato letto e non l'intera coda della frase.
    """
    cleaned = _clean_phrase(phrase)
    if not cleaned:
        return None, ""
    tokens = cleaned.split()
    for size in (3, 2, 1):
        if len(tokens) < size:
            continue
        candidate = " ".join(tokens[:size])
        node_type = lookup_entity(candidate)
        if node_type is not None:
            return maternal_type(candidate, node_type), candidate
    return resolve_phrase(phrase), cleaned


#: Parole che chiudono il sintagma nominale dopo un numero: preposizioni,
#: congiunzioni, verbi, unita di misura e di tempo. "20 pregnant dams were" ->
#: testa "dams"; "5 days old pups" non e un conteggio di cuccioli.
_COUNT_HEAD_STOP = frozenset(
    {
        "of",
        "per",
        "from",
        "in",
        "into",
        "at",
        "on",
        "to",
        "for",
        "with",
        "by",
        "and",
        "or",
        "vs",
        "versus",
        "than",
        "that",
        "which",
        "who",
        "were",
        "was",
        "are",
        "is",
        "had",
        "have",
        "received",
        "each",
        "old",
        "the",
        "a",
        "an",
        "this",
        "these",
        "those",
        "all",
        "both",
        "their",
        "its",
        "our",
        "as",
        "like",
        "such",
        "then",
        "after",
        "before",
        "during",
        "until",
        "since",
        "through",
        "throughout",
        "over",
        "under",
        "within",
        "without",
        "between",
        "among",
        "across",
        "via",
        "post",
        "prior",
        "th",
        "st",
        "nd",
        "rd",
        "hundred",
        "thousand",
        "times",
        "fold",
        "dose",
        "doses",
        "groups",
        "group",
        "di",
        "da",
        "con",
        "e",
        "o",
        "sono",
        "erano",
    }
)
_MEASUREMENT_TOKEN = re.compile(
    r"^(?:[munpµμ]?(?:g|l|m|mol|m)|kg|mg|µg|μg|ug|ng|ml|µl|μl|ul|mm|cm|µm|μm|um|nm|"
    r"h|hr|hrs|hours?|min|mins|minutes?|s|sec|secs|seconds?|days?|weeks?|wk|wks|months?|mo|"
    r"years?|yrs?|ore|giorni|settimane|mesi|anni|°c|%|x|mm|rpm|g/kg|mg/kg|µm|v|mv|hz|khz|db|"
    r"degrees?|deg|points?|scores?|units?|iu|cycles?|passages?|repetitions?|trials?)$",
    re.IGNORECASE,
)
_NP_TOKEN = re.compile(r"[A-Za-zÀ-ſ][\wÀ-ſ\-/'’]*|\d[\w\-/]*|[^\s\w]")
#: Prima di un numero: rapporti e diluizioni ("1:500 goat anti-rabbit"),
#: indici temporali o di etichetta ("postnatal day 21 pups", "group 2 mice").
_NOT_A_COUNT_BEFORE = re.compile(
    r"(?:[:/×x^]\s*|\d[.,]|[A-Za-z]-|(?<!\d)10\s+|\b(?:day|days|pnd|p|gd|e|week|weeks|month|months|"
    r"passage|lane|group|"
    r"cohort|figure|fig|table|panel|experiment|study|batch|giorno|settimana|gruppo)\.?\s+)$",
    re.IGNORECASE,
)
_ANTIBODY_AFTER = re.compile(r"\s*(?:[\w\-]+\s+){0,1}anti[-\s]", re.IGNORECASE)


#: Eta, peso e intervalli fra il numero e il nome: "Sixty 4-to 6-week-old female",
#: "41 male 8 week old mice", "40 aged albino rats", "(aged 12 wk)".
_AGE_OR_WEIGHT = re.compile(
    r"\s*(?:aged\s+|about\s+|approximately\s+|~|∼)?\d+(?:[.,]\d+)?"
    r"(?:\s*(?:-|–|to|-to)\s*\d+(?:[.,]\d+)?)?\s*-?\s*"
    r"(?:weeks?|wks?|wk|months?|mos?|days?|d|years?|yrs?|g|kg)\b(?:[-\s]*old\b|\s+of\s+age\b)?",
    re.IGNORECASE,
)


def _count_head(text: str, value_end: int) -> tuple[NodeType | None, int]:
    """Testa del sintagma dopo un numero, oltre aggettivi, ceppi, eta e parentesi.

    "118 adult Sprague Dawley rats" -> Animal; "Eighteen female white New
    Zealand rabbits" -> Animal; "Sixty 4-to 6-week-old female BALB/c mice" ->
    Animal. Si ferma a preposizioni, verbi, unita di misura e punteggiatura:
    "10 min after" e "5 days old pups" non producono conteggi. Restituisce il
    tipo e la fine della testa nel testo.
    """

    position = value_end
    limit = min(len(text), value_end + 140)
    modifiers = 0
    commas = 0
    while position < limit and modifiers <= 7:
        age = _AGE_OR_WEIGHT.match(text, position)
        if age and age.end() > position and modifiers + commas > 0:
            position = age.end()
            continue
        stripped = len(text) - len(text[position:].lstrip())
        position = stripped if stripped > position else position
        if position >= limit:
            break
        char = text[position]
        if char == "(":
            closing = text.find(")", position, position + 45)
            if closing == -1:
                break
            position = closing + 1
            continue
        if char == "," and commas < 2:
            commas += 1
            position += 1
            continue
        token = _NP_TOKEN.match(text, position)
        if token is None or not token.group(0)[0].isalnum():
            break
        word = token.group(0)
        lowered = word.casefold()
        if lowered in _COUNT_HEAD_STOP or _MEASUREMENT_TOKEN.match(lowered):
            break
        node_type = maternal_type(text[value_end : token.end()], lookup_entity(lowered))
        if node_type is not None:
            # "20 pregnant Wistar rats" e "12 time-mated females" sono madri.
            return node_type, token.end()
        modifiers += 1
        position = token.end()
    return None, value_end


def _parenthetical_owner(text: str, position: int) -> tuple[NodeType | None, str, str | None]:
    """Unita (e gruppo) di un n tra parentesi: "control dams (vehicle; n = 10)".

    La testa e l'ultima parola prima della parentesi aperta che contiene n; il
    gruppo sono le parole precedenti solo se nominano un controllo o un
    trattamento, non aggettivi come "adult male".
    """

    opening = text.rfind("(", max(0, position - 160), position)
    if opening == -1 or ")" in text[opening:position]:
        return None, "", None
    before = text[max(0, opening - 80) : opening]
    words = re.findall(r"[A-Za-zÀ-ſ][\wÀ-ſ\-/+]*", before)
    if not words or not before.rstrip().endswith(words[-1]):
        return None, "", None
    node_type = maternal_type(" ".join(words[-4:]), lookup_entity(words[-1]))
    if node_type is None:
        return None, "", None
    # Il gruppo sono le parole dopo l'ultimo separatore: in "groups: control dams"
    # e "control", in "n=10) and treated dams" e "treated".
    tail = re.split(r"[,;:()]|\band\b|\bor\b", before)[-1]
    label_words = re.findall(r"[A-Za-zÀ-ſ][\wÀ-ſ\-/+]*", tail)[:-1][-3:]
    label = " ".join(label_words)
    group = (
        label
        if label_words and (CONTROL_TERMS.search(label) or _TREATED_WORD.search(label))
        else None
    )
    return node_type, words[-1], group


_TREATED_WORD = re.compile(
    r"\b(?:treated|exposed|injected|infected|operated|lesioned|stimulated|sham|trattat\w+)\b",
    re.IGNORECASE,
)

#: Randomizzazione dell'allocazione: un verbo di allocazione legato a "random".
#: Non lo sono la selezione casuale di campi o sezioni da misurare ("randomly
#: selected fields"), le posizioni di partenza del labirinto, gli effetti casuali
#: dei modelli, la randomizzazione "quasi-random".
_ALLOCATION_VERB = (
    r"(?:assigned|allocated|divided|distributed|split|grouped|separated|classified|"
    r"sorted|placed|stratified|assegnat\w*|allocat\w*|suddivis\w*|ripartit\w*|distribuit\w*)"
)
RANDOM_ALLOCATION = re.compile(
    rf"(?<!quasi-)(?<!quasi\s)\b(?:randomly\s+(?:\w+\s+)?{_ALLOCATION_VERB}"
    rf"|{_ALLOCATION_VERB}\s+(?:[\w\-,()=/]+\s+){{0,8}}?(?:randomly|at\s+random|"
    rf"in\s+a\s+random(?:i[sz]ed)?\s+(?:fashion|manner|way|order)|by\s+randomi[sz]ation|"
    rf"casualmente|in\s+modo\s+casuale)"
    rf"|randomly\s+(?:selected|chosen)\s+to\s+(?:receive|be\s+treated|undergo|be\s+given)"
    rf"|groups?\s+(?:\w+\s+){{0,3}}?in\s+a\s+random(?:i[sz]ed)?\s+(?:fashion|manner|way|order)"
    rf"|randomi[sz]ed\s+(?:and\s+(?:\w+\s+)?)?(?:to|into|in|between|among|across)\b"
    rf"|(?:were|was)\s+randomi[sz]ed\b|random\s+(?:allocation|assignment|number\s+"
    rf"(?:table|generator|sequence)|sequence)|randomi[sz]ation\s+(?:was|were|procedure|"
    rf"sequence|list|schedule|scheme|table)|block\s+randomi[sz]ation|randomizzat\w+|"
    rf"randomizzazione)",
    re.IGNORECASE,
)
_RANDOM_NOT_ALLOCATION = re.compile(
    r"\b(?:quadrants?|zones?|sectors?|areas?|regions?|fields?|positions?|locations?|"
    r"sequences?|bases|primers?|oligonucleotides?)\b",
    re.IGNORECASE,
)
_RANDOM_NEGATED = re.compile(
    r"\b(?:not|non|no|without|neither|nor)[\s\-]+(?:\w+\s+){0,3}?random|"
    r"random\w*\s+(?:was|were)\s+not\b",
    re.IGNORECASE,
)
#: Solo per il testo del dettaglio: la parola che segnala la randomizzazione.
RANDOMIZATION = re.compile(
    r"\b(?:randomly|randomi[sz]ed|randomi[sz]ation|at\s+random|random|randomizzat\w+|"
    r"randomizzazione|casualmente|in\s+modo\s+casuale)\b",
    re.IGNORECASE,
)


def _random_word(sentence: str) -> str:
    match = RANDOMIZATION.search(sentence)
    return match.group(0) if match else "random"


def _randomized_allocation(sentence: str) -> bool:
    match = RANDOM_ALLOCATION.search(sentence)
    if match is None or _RANDOM_NEGATED.search(sentence):
        return False
    window = sentence[match.start() : match.end() + 30]
    return _RANDOM_NOT_ALLOCATION.search(window) is None


#: "Rats were randomly divided into four groups: sham, vehicle, ..."
GROUP_DIVISION = re.compile(
    rf"\b(?P<subject>{_ENT})\s+(?:were|was)\s+(?:then\s+|further\s+|subsequently\s+)?"
    rf"(?:(?:randomly|randomi[sz]ed)\s+(?:and\s+)?)?"
    rf"(?:divided|assigned|allocated|distributed|split|separated|grouped|randomi[sz]ed|"
    rf"categori[sz]ed|suddivis\w+|assegnat\w+|ripartit\w+)\s+"
    rf"(?:randomly\s+|at\s+random\s+)?(?:in|into|to|among|between|in\s+to)\s+"
    rf"(?:(?P<num>{_NUM})\s+)?(?:\w+\s+){{0,2}}?(?:groups?|cohorts?|arms?|gruppi|gruppo)\b",
    re.IGNORECASE,
)
_ENUMERATION_START = re.compile(
    r"\s*(?:\([^()]{0,40}\)\s*)?(?:\s*(?:according\s+to|based\s+on|by)\s+[^:.;()]{1,40})?"
    r"(?:,?\s*(?:as\s+follows|namely|i\.e\.|including|"
    r"come\s+segue))?\s*[:\-–]\s*",
    re.IGNORECASE,
)
_ENUMERATION_ITEM = re.compile(r"\s*(?:\(?\d{1,2}\)|\(?[a-hA-H]\)|\d{1,2}\.)\s*")
_ITEM_CUT = re.compile(
    r"\s+(?:received|receiving|treated|given|which|that|in\s+which|where|who|were|was|"
    r"with\s+(?:\d|n\b)|served|ricevut\w+|trattat\w+)\b|\s*\(|\s*[:=]",
    re.IGNORECASE,
)
_LEVEL_STRIP = re.compile(r"^(?:the|a|an|il|la|i|le|gli)\s+|\s+(?:groups?|gruppo|gruppi)$", re.I)


def _enumerated_levels(text: str, start: int) -> list[str]:
    """Livelli elencati dopo "into four groups:" fino alla fine della frase."""

    head = _ENUMERATION_START.match(text, start)
    if head is None:
        return []
    end = text.find(". ", head.end())
    segment = text[head.end() : end if end != -1 else min(len(text), head.end() + 400)]
    # Le parentesi descrivono il gruppo ("vehicle, corn oil; n = 10"), non lo elencano.
    segment = re.sub(r"\(\s*(?:\d{1,2}|[a-hA-H]|[ivx]{1,4})\s*\)", ";", segment)
    segment = re.sub(r"\([^()]*\)", " ", segment)
    segment = _ENUMERATION_ITEM.sub(";", segment)
    parts = re.split(r";|,|\band\b|\bor\b|\be\b(?=\s)", segment)
    levels: list[str] = []
    for part in parts:
        item = _ITEM_CUT.split(part.strip(), maxsplit=1)[0]
        item = _LEVEL_STRIP.sub("", item.strip(" .;:,")).strip(" .;:,")
        words = item.split()
        if len(words) >= 2 and lookup_entity(words[-1]) is not None:
            # "control dams" -> "control": l'unita e gia il soggetto allocato.
            item = " ".join(words[:-1])
        if not item or len(item.split()) > 5 or not re.search(r"[A-Za-z]", item):
            continue
        if item.casefold() in _GENERIC_LEVELS or re.fullmatch(r"n\s*=?\s*\d+", item, re.I):
            continue
        levels.append(" ".join(item.split()))
        if len(levels) >= 8:
            break
    return levels if len(levels) >= 2 else []


#: "The daily treatment or the vehicle was given orally to the dams",
#: "BPA (50 mg/kg/day) or vehicle was administered by gavage".
ADMINISTERED_ALTERNATIVE = re.compile(
    rf"\b(?:the\s+)?(?P<a>{_LEVEL_TOKEN}(?:\s+{_LEVEL_TOKEN})?){_PAREN}\s*,?\s+or\s+"
    rf"(?:the\s+)?(?P<b>{_LEVEL_TOKEN}){_PAREN}\s+(?:was|were)\s+(?:\w+\s+)?"
    rf"(?:given|administered|delivered|"
    rf"injected|applied|added|infused|somministrat\w+)\b",
    re.IGNORECASE,
)
#: Verbi di somministrazione con un veicolo condiviso ("given in the drinking water
#: of each cage"). Valgono solo per il veicolo: "housed five per cage and given BPA"
#: non applica l'intervento alla gabbia.
_VEHICLE_VERBS = re.compile(
    r"\b(?:given|fed|dosed|delivered|supplied|provided|supplemented|added|"
    r"somministrat\w+|aggiunt\w+)\b",
    re.IGNORECASE,
)
#: Fornitore prima dell'alternativa: "synthesized by Example Peptides (City) or
#: vehicle was injected" nomina chi produce la sostanza, non un livello.
_SUPPLIER_BEFORE = re.compile(r"\b(?:by|from|da)\s+(?:[A-Z][\w\-&.]*\s+){0,2}$")


def _administered_alternative(sentence: str) -> re.Match[str] | None:
    for match in ADMINISTERED_ALTERNATIVE.finditer(sentence):
        if not _SUPPLIER_BEFORE.search(sentence, 0, match.start("a")):
            return match
    return None


#: Destinatario esplicito dell'intervento: "given orally to the dams",
#: "added to each well", "administered to the mice by gavage".
APPLIED_TO = re.compile(
    r"\b(?:given|administered|delivered|applied|added|fed|gavaged|injected|supplied|"
    r"provided|infused|dosed|somministrat\w+|aggiunt\w+|applicat\w+)\s+"
    r"(?:[a-z]+\s+){0,3}?(?:to|a|ai|alle|agli)\s+(?:the\s+|each\s+|every\s+|all\s+|"
    r"ciascun\w*\s+|ogni\s+)?(?P<level>[A-Za-z])",
    re.IGNORECASE,
)


def _np_head_type(text: str, start: int) -> tuple[NodeType | None, int]:
    """Tipo della testa del sintagma che comincia in ``start`` ("culture medium" -> None)."""

    last: tuple[NodeType | None, int] = (None, start)
    for index, token in enumerate(_NP_TOKEN.finditer(text, start, start + 80)):
        word = token.group(0)
        lowered = word.casefold()
        if index >= 4 or not word[0].isalpha() or lowered in _COUNT_HEAD_STOP:
            break
        last = (maternal_type(text[start : token.end()], lookup_entity(lowered)), token.end())
    return last


def extract_from_document(ir: DocumentIR) -> ExtractionResult:
    """Estrae candidate facts dalle sole sezioni rilevanti per il disegno."""
    result = ExtractionResult()
    design_text = []
    statistics: list[tuple[ConsistencyCheck, EvidenceSpan | None]] = []
    for section, body in ir.design_text():
        design_text.append(body)
        statistics.extend(_extract_section(ir, section, body, result))
    # Una correzione per la molteplicita (o un esito primario prespecificato)
    # dichiarata in qualunque paragrafo del disegno annulla il segnale: il
    # controllo dell'errore non deve stare nella stessa frase dei test.
    if MULTIPLICITY_CORRECTION.search("\n".join(design_text)):
        result.processes = [item for item in result.processes if item.kind != "multiple_testing"]
    _compare_statistics_with_units(statistics, result)
    result.dedupe_evidence()
    return result


#: Processi prodotti dai controlli sulle statistiche riportate.
REPORTED_STATISTIC_INCONSISTENT = "reported_statistic_inconsistent"
REPORTED_STATISTIC_DECISION_ERROR = "reported_statistic_decision_error"
REPORTED_DF_EXCEEDS_UNITS = "reported_df_exceeds_declared_units"


def _extract_reported_statistics(
    text: str, evidence_for: EvidenceFactory, result: ExtractionResult
) -> list[tuple[ConsistencyCheck, EvidenceSpan | None]]:
    """p ricalcolati da t, F, chi2, r, z: le incoerenze diventano processi con evidenza."""

    checks: list[tuple[ConsistencyCheck, EvidenceSpan | None]] = []
    for check in check_text(text).checks:
        evidence = evidence_for(check.test.start, check.test.end)
        checks.append((check, evidence))
        if check.status not in ("inconsistent", "decision_error"):
            continue
        result.processes.append(
            ProcessFact(
                kind=REPORTED_STATISTIC_DECISION_ERROR
                if check.status == "decision_error"
                else REPORTED_STATISTIC_INCONSISTENT,
                detail=f"{check.test.raw.strip()}: {check.note}",
                evidence=evidence,
            )
        )
    return checks


def _compare_statistics_with_units(
    statistics: list[tuple[ConsistencyCheck, EvidenceSpan | None]], result: ExtractionResult
) -> None:
    """Confronta solo conteggi documentati; per un F la coorte deve essere locale."""

    levels = {factor.allocation_level for factor in result.factors if factor.allocation_level}
    if not statistics or len(levels) != 1:
        return
    allocated = next(iter(levels))
    counts = [
        entity
        for entity in result.entities
        if entity.node_type is allocated
        and entity.count
        and not entity.per_parent
        and "scope_qualifier" not in entity.attributes
        and "scope_group" not in entity.attributes
    ]
    for check, evidence in statistics:
        if not check.implied_n:
            continue
        scoped = counts
        if check.test.kind == "F":
            if not evidence or evidence.start is None or check.test.scope_span is None:
                continue
            offset = evidence.start - check.test.start
            lo, hi = check.test.scope_span
            scoped = [
                entity
                for entity in counts
                if entity.evidence
                and entity.evidence.file_id == evidence.file_id
                and entity.evidence.section_id == evidence.section_id
                and entity.evidence.start is not None
                and lo + offset <= entity.evidence.start < hi + offset
            ]
        totals = {entity.count for entity in scoped if entity.count is not None}
        if len(totals) != 1:
            continue
        for flagged in compare_with_units(
            ForensicsReport(checks=[check]), totals.pop(), str(allocated)
        ):
            result.processes.append(
                ProcessFact(
                    kind=REPORTED_DF_EXCEEDS_UNITS,
                    detail=flagged.note,
                    node_type=allocated,
                    value=flagged.implied_min_n,
                    evidence=evidence,
                )
            )


def _extract_section(
    ir: DocumentIR, section: Section, body: str, result: ExtractionResult
) -> list[tuple[ConsistencyCheck, EvidenceSpan | None]]:
    statistics: list[tuple[ConsistencyCheck, EvidenceSpan | None]] = []
    paragraphs = ir.paragraphs_of(section.id)
    for paragraph in paragraphs:
        text = paragraph.text
        base = paragraph.start

        # I riferimenti al paragrafo corrente sono legati come default: la closure
        # deve citare il paragrafo dell'iterazione in cui e stata creata.
        def evidence_for(
            start: int,
            end: int,
            snippet: str | None = None,
            *,
            _file_id: str = paragraph.file_id,
            _base: int = base,
            _text: str = text,
        ) -> EvidenceSpan | None:
            return result.register(
                make_evidence(
                    file_id=_file_id,
                    section_id=section.id,
                    section_title=section.title,
                    start=_base + start,
                    end=_base + end,
                    text=snippet if snippet is not None else _text[start:end],
                    parser_version=ir.parser_version,
                )
            )

        _extract_n(text, section, evidence_for, result)
        _extract_relations(text, evidence_for, result)
        _extract_factors(text, evidence_for, result)
        _extract_endpoints(text, section, evidence_for, result)
        _extract_process(text, evidence_for, result)
        statistics.extend(_extract_reported_statistics(text, evidence_for, result))
    return statistics


# ------------------------------------------------------------------ n statements


def _extract_n(
    text: str,
    section: Section,
    evidence_for: EvidenceFactory,
    result: ExtractionResult,
) -> None:
    sentences = _SentenceIndex(text)
    for mention in find_n_mentions(text):
        local_start = mention.start
        local_end = mention.end
        raw_entity = mention.entity_text or _entity_after(text, local_end)
        node_type, entity_text = resolve_head_noun(raw_entity) if raw_entity else (None, "")
        entity_text = entity_text or raw_entity.strip()
        sentence = sentences.around(mention.start)
        group_hint, endpoint_hint, timepoint_hint = _scope_hints(sentence)
        if node_type is None:
            # "Male Sprague-Dawley rats (n = 69)", "control dams (vehicle; n=10)":
            # l'unita e il sintagma prima della parentesi che contiene n.
            owner, owner_text, owner_group = _parenthetical_owner(text, local_start)
            if owner is not None:
                node_type, entity_text = owner, owner_text
                group_hint = group_hint or owner_group
        ambiguous = bool(entity_text) and node_type is None
        kind = _classify_kind(sentence, mention.qualifiers, entity_text)
        evidence = evidence_for(local_start, min(len(text), local_end + 30))
        result.n_facts.append(
            NFact(
                value=mention.value,
                entity_text=entity_text or "",
                node_type=node_type,
                kind=kind,
                raw_text=mention.raw_text,
                quantifier=mention.quantifier,
                lower_bound=mention.lower_bound,
                upper_bound=mention.upper_bound,
                qualifiers=mention.qualifiers,
                evidence=evidence,
                confidence=0.95 if node_type else 0.6,
                ambiguous_entity=ambiguous or not entity_text,
                endpoint_hint=endpoint_hint
                or (section.title if section.role is SectionRole.FIGURE_LEGEND else None),
                group_hint=group_hint,
                timepoint_hint=timepoint_hint,
            )
        )

    for mention in find_count_phrases(text):
        if _NOT_A_COUNT_BEFORE.search(text, max(0, mention.start - 24), mention.start):
            continue
        node_type = resolve_phrase(mention.entity_text)
        if node_type is None and not is_ambiguous(mention.entity_text):
            value_end = mention.start + len(mention.raw_text) - len(mention.entity_text)
            node_type, head_end = _count_head(text, value_end)
            if node_type is not None:
                if _ANTIBODY_AFTER.match(text, head_end):
                    continue
                mention.end = head_end
                mention.raw_text = text[mention.start : head_end]
        if node_type is None:
            if is_ambiguous(mention.entity_text):
                evidence = evidence_for(mention.start, mention.end)
                result.n_facts.append(
                    NFact(
                        value=mention.value,
                        entity_text=mention.entity_text,
                        node_type=None,
                        kind=NKind.DECLARED,
                        raw_text=mention.raw_text,
                        qualifiers=mention.qualifiers,
                        evidence=evidence,
                        confidence=0.5,
                        ambiguous_entity=True,
                    )
                )
            continue
        evidence = evidence_for(mention.start, mention.end)

        # "Due animali sono stati esclusi" e un conteggio di esclusioni, non il
        # numero di animali dello studio (PRD ANI-005, ARRIVE 2.0).
        sentence = sentences.around(mention.start)
        exclusion_tail = text[mention.end : min(len(text), mention.end + 32)]
        if EXCLUSION_HINTS.search(exclusion_tail):
            group_hint, endpoint_hint, _ = _scope_hints(sentence)
            result.processes.append(
                ProcessFact(
                    kind="exclusion",
                    detail=mention.raw_text,
                    node_type=node_type,
                    value=mention.value,
                    evidence=evidence,
                    endpoint_hint=endpoint_hint,
                    group_hint=group_hint,
                )
            )
            continue

        # "cinque campi per pozzetto" e una cardinalita gerarchica; "120 cellule per
        # gruppo" e un totale riferito a un gruppo sperimentale, non a un contenitore.
        per_parent = any(
            q.startswith("per_") and resolve_phrase(q.removeprefix("per_")) is not None
            for q in mention.qualifiers
        )
        group_hint, endpoint_hint, timepoint_hint = _scope_hints(sentence)
        attributes: dict[str, str | int | float | bool | None] = {"raw": mention.raw_text}
        if any(
            q in {"per_group", "per_condition", "per_treatment", "per_arm"}
            for q in mention.qualifiers
        ):
            attributes["scope_qualifier"] = "per_group"
        if group_hint:
            attributes["scope_group"] = group_hint
        if endpoint_hint:
            attributes["scope_endpoint"] = endpoint_hint
        if timepoint_hint:
            attributes["scope_timepoint"] = timepoint_hint
        result.entities.append(
            EntityFact(
                node_type=node_type,
                label=str(node_type),
                count=mention.value,
                per_parent=per_parent,
                evidence=evidence,
                confidence=0.9,
                attributes=attributes,
            )
        )


#: Metà della finestra di contesto quando una "frase" supera il limite: testo
#: senza punteggiatura (tabelle incollate, elenchi, dati grezzi) non e una frase
#: e un indizio di scope a migliaia di caratteri non descrive la menzione.
_CONTEXT_HALF_WINDOW = 500


class _SentenceIndex:
    """Confini delle frasi di un paragrafo, calcolati una volta sola.

    Cercare la frase di ogni menzione scorrendo tutto il paragrafo costava
    O(menzioni x lunghezza): un paragrafo di soli numeri da 80k caratteri
    richiedeva oltre un minuto.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        # Frasi e proposizioni separate da punto e virgola; decimali, sigle e
        # abbreviazioni ("0.5", "i.p.", "e.g.") non spezzano la frase.
        self._spans = sentence_spans(text, semicolon=True)
        self._starts = [start for start, _ in self._spans]

    def around(self, position: int) -> str:
        """Frase che contiene la posizione, limitata a una finestra attorno ad essa."""
        index = bisect_right(self._starts, position) - 1
        if index >= 0 and position < self._spans[index][1]:
            start, end = self._spans[index]
        else:
            start, end = 0, len(self._text)
        if end - start > 2 * _CONTEXT_HALF_WINDOW:
            start = max(start, position - _CONTEXT_HALF_WINDOW)
            end = min(end, position + _CONTEXT_HALF_WINDOW)
        return self._text[start:end]


def _entity_after(text: str, position: int) -> str:
    tail = text[position : position + 40]
    match = re.match(r"[\s,]*([a-zA-Z][a-zA-Z \-]{2,28})", tail)
    return match.group(1).strip() if match else ""


def _classify_kind(text: str, qualifiers: tuple[str, ...], entity_text: str) -> NKind:
    window = f"{entity_text} {' '.join(qualifiers)} {text}".lower()
    if re.search(r"\b(allocat(?:ed|i|o|e)|randomi[sz]ed|assegnat\w+)\b", window):
        return NKind.ALLOCATED
    # In "analysed n = 4 ... after one animal was excluded", la menzione
    # `n = 4` descrive il lifecycle analizzato; l'esclusione e una seconda
    # menzione/process fact. Dare precedenza alla parola "excluded" farebbe
    # collassare due conteggi semanticamente distinti.
    if re.search(r"\b(analy[sz]ed|included|after exclusions?|analizzat\w+|inclus\w+)\b", window):
        return NKind.ANALYZED
    if re.search(r"\b(exclud(?:ed|ing|i)|esclus\w+|drop(?:ped|out))\b", window):
        return NKind.EXCLUDED
    if re.search(r"\b(observations?|measurements?|records?|osservazioni|misure)\b", window):
        return NKind.OBSERVATIONAL
    if TECHNICAL_REPLICATE_HINTS.search(window):
        return NKind.DECLARED
    if BIOLOGICAL_REPLICATE_HINTS.search(entity_text or ""):
        return NKind.DECLARED
    return NKind.DECLARED


def _scope_hints(text: str) -> tuple[str | None, str | None, str | None]:
    """Estrae solo scope lessicalmente espliciti dalla frase della menzione."""

    group_match = N_GROUP_SCOPE.search(text)
    endpoint_match = N_ENDPOINT_SCOPE.search(text)
    timepoint_match = N_TIMEPOINT_SCOPE.search(text)
    group = group_match.group("group").strip(" .,;:") if group_match else None
    endpoint = endpoint_match.group("endpoint").strip(" .,;:") if endpoint_match else None
    timepoint = timepoint_match.group("timepoint").strip() if timepoint_match else None
    return group, endpoint, timepoint


# -------------------------------------------------------------------- relazioni


def _add_relation(
    result: ExtractionResult,
    *,
    rel_type: RelationType,
    child: NodeType,
    parent: NodeType,
    per_parent: int | None,
    evidence: EvidenceSpan | None,
    confidence: float,
    derivation: str,
) -> None:
    if child is parent:
        return
    child_rank, parent_rank = rank_of(child), rank_of(parent)
    if child_rank is not None and parent_rank is not None and child_rank <= parent_rank:
        # Il figlio deve stare sotto il genitore: relazioni invertite sono
        # segnalate come conflitto invece di essere corrette in silenzio.
        result.warnings.append(
            f"relazione ignorata perche invertita rispetto alla gerarchia: {child} -> {parent}"
        )
        return
    result.relations.append(
        RelationFact(
            type=rel_type,
            source_type=child,
            target_type=parent,
            per_parent_count=per_parent,
            evidence=evidence,
            confidence=confidence,
            derivation=derivation,
        )
    )


def _extract_relations(text: str, evidence_for: EvidenceFactory, result: ExtractionResult) -> None:
    for match in PER_RELATION.finditer(text):
        child = resolve_phrase(match.group("child"))
        parent = resolve_phrase(match.group("parent"))
        if child is None or parent is None:
            continue
        count = parse_number(match.group("num") or "")
        evidence = evidence_for(match.start(), match.end())
        _add_relation(
            result,
            rel_type=RelationType.NESTED_IN,
            child=child,
            parent=parent,
            per_parent=count,
            evidence=evidence,
            confidence=0.9,
            derivation="pattern 'X per Y'",
        )
        if count is not None:
            result.entities.append(
                EntityFact(
                    node_type=child,
                    label=str(child),
                    count=count,
                    per_parent=True,
                    evidence=evidence,
                    confidence=0.9,
                )
            )

    for match in BLOCK_OCCASIONS.finditer(text):
        count = parse_number(match.group("num") or match.group("num2") or match.group("num3") or "")
        kind = match.group("kind") or match.group("kind2") or match.group("kind3") or "batch"
        if count is None or count < 2:
            continue
        result.entities.append(
            EntityFact(
                node_type=NodeType.BATCH,
                label=str(NodeType.BATCH),
                count=count,
                evidence=evidence_for(match.start(), match.end()),
                confidence=0.8,
                attributes={"blocking_dimension": kind.lower()},
            )
        )

    for match in PLATED_RELATION.finditer(text):
        source = resolve_phrase(match.group("child"))
        destination = resolve_phrase(match.group("parent"))
        if source is None or destination is None:
            continue
        count = parse_number(match.group("num") or "")
        evidence = evidence_for(match.start(), match.end())

        # "X e stato seminato in Y": se X e piu grossolano di Y (una preparazione
        # distribuita in pozzetti), il contenitore Y e cio che deriva da X.
        source_rank, destination_rank = rank_of(source), rank_of(destination)
        inverted = (
            source_rank is not None
            and destination_rank is not None
            and source_rank < destination_rank
        )
        child, parent = (destination, source) if inverted else (source, destination)
        _add_relation(
            result,
            rel_type=RelationType.NESTED_IN,
            child=child,
            parent=parent,
            per_parent=count if inverted else None,
            evidence=evidence,
            confidence=0.85,
            derivation="pattern 'X seminate in Y'",
        )
        if count is not None:
            result.entities.append(
                EntityFact(
                    node_type=destination,
                    label=str(destination),
                    count=count,
                    per_parent=inverted,
                    evidence=evidence,
                    confidence=0.85,
                )
            )

    for pattern, derivation, rel in (
        (DERIVED_RELATION, "pattern 'X derivate da Y'", RelationType.DERIVED_FROM),
        (FROM_RELATION, "pattern 'N X da M Y'", RelationType.DERIVED_FROM),
    ):
        for match in pattern.finditer(text):
            child = resolve_phrase(match.group("child"))
            parent = resolve_phrase(match.group("parent"))
            if child is None or parent is None:
                continue
            evidence = evidence_for(match.start(), match.end())
            _add_relation(
                result,
                rel_type=rel,
                child=child,
                parent=parent,
                per_parent=None,
                evidence=evidence,
                confidence=0.85,
                derivation=derivation,
            )
            parent_count = parse_number(match.group("num") or "")
            if parent_count is not None:
                independent = bool(
                    BIOLOGICAL_REPLICATE_HINTS.search(match.group(0))
                    or re.search(
                        r"\b(independent|separate|distinct|indipendenti)\b",
                        match.group(0),
                        re.IGNORECASE,
                    )
                )
                result.entities.append(
                    EntityFact(
                        node_type=parent,
                        label=str(parent),
                        count=parent_count,
                        evidence=evidence,
                        confidence=0.9,
                        attributes={"declared_independent": independent},
                    )
                )
            child_count = parse_number(match.groupdict().get("childnum") or "")
            if child_count is not None:
                result.entities.append(
                    EntityFact(
                        node_type=child,
                        label=str(child),
                        count=child_count,
                        evidence=evidence,
                        confidence=0.9,
                    )
                )

    for match in SAME_SOURCE_RELATION.finditer(text):
        child = resolve_phrase(match.group("child"))
        parent = resolve_phrase(match.group("parent"))
        if child is None or parent is None:
            continue
        evidence = evidence_for(match.start(), match.end())
        _add_relation(
            result,
            rel_type=RelationType.NESTED_IN,
            child=child,
            parent=parent,
            per_parent=None,
            evidence=evidence,
            confidence=0.9,
            derivation="pattern 'stessa sorgente'",
        )

    for match in POOL_RELATION.finditer(text):
        child = resolve_phrase(match.group("child"))
        parent_phrase = match.group("parent")
        parent = resolve_phrase(parent_phrase) or NodeType.POOL
        if child is None:
            continue
        evidence = evidence_for(match.start(), match.end())
        result.relations.append(
            RelationFact(
                type=RelationType.POOLED_INTO,
                source_type=child,
                target_type=parent,
                per_parent_count=parse_number(match.group("num") or ""),
                evidence=evidence,
                confidence=0.9,
                derivation="pattern 'pooled into'",
            )
        )
        pool_count = parse_number(match.group("num") or "")
        result.entities.append(
            EntityFact(
                node_type=parent,
                label=str(parent),
                count=pool_count,
                evidence=evidence,
                confidence=0.9,
            )
        )
        member_count = parse_number(match.group("childnum") or "")
        if member_count is not None:
            result.entities.append(
                EntityFact(
                    node_type=child,
                    label=str(child),
                    count=member_count,
                    evidence=evidence,
                    confidence=0.9,
                )
            )
        result.processes.append(
            ProcessFact(
                kind="pooling",
                detail=match.group(0).strip(),
                node_type=child,
                value=pool_count,
                evidence=evidence,
            )
        )

    for match in REPEATED_MEASURE.finditer(text):
        entity_phrase = match.group("entity") or match.group("entity2") or ""
        entity = resolve_phrase(entity_phrase)
        evidence = evidence_for(match.start(), match.end())
        count = parse_number(match.group("num") or match.group("num2") or "")
        result.processes.append(
            ProcessFact(
                kind="repeated_measure",
                detail=match.group(0).strip(),
                node_type=entity,
                value=count,
                evidence=evidence,
            )
        )
        if entity is not None:
            result.relations.append(
                RelationFact(
                    type=RelationType.REPEATED_MEASURE_OF,
                    source_type=entity,
                    target_type=entity,
                    per_parent_count=count,
                    evidence=evidence,
                    confidence=0.8,
                    derivation="pattern 'misure ripetute'",
                )
            )


# ----------------------------------------------------------------------- fattori


def _extract_factors(text: str, evidence_for: EvidenceFactory, result: ExtractionResult) -> None:
    _extract_group_divisions(text, evidence_for, result)
    for offset, end in sentence_spans(text, semicolon=True):
        sentence = text[offset:end]
        if not sentence.strip():
            continue
        has_verb = bool(ASSIGNMENT_VERBS.search(sentence))

        # Colorazioni, blot e trattamenti del materiale non sono fattori del disegno.
        procedure = _procedure_sentence(sentence)
        treatment_levels, treated = ([], False) if procedure else _treatment_levels(sentence)
        alternative = (
            None
            if procedure
            else (
                ASSIGNED_TO_LEVELS.search(sentence)
                or _intervention_alternative(sentence)
                or ADMINISTERED_SUBJECT.search(sentence)
                or _administered_alternative(sentence)
            )
        )
        genotype = GENOTYPE_TERMS.search(sentence)
        genotype_cohort = GENOTYPE_COHORT.search(sentence)
        diet = DIET_TERMS.search(sentence)
        # "Offspring of exposed mothers were tested", "prenatal exposure to":
        # la frase non nomina i livelli ma dice a chi e applicato l'intervento.
        maternal = (
            None
            if procedure
            else (MATERNAL_ORIGIN.search(sentence) or MATERNAL_EXPOSURE.search(sentence))
        )

        if not (
            treatment_levels
            or alternative
            or maternal
            or treated
            or (genotype and (has_verb or genotype_cohort))
            or (diet and has_verb)
        ):
            continue

        evidence = evidence_for(offset, offset + len(sentence))
        allocation, allocation_conf, allocation_evidence = _allocation_level(
            sentence, offset, evidence_for
        )
        application, application_conf, application_evidence = _application_level(
            sentence, offset, evidence_for
        )

        if treatment_levels or alternative:
            levels = treatment_levels or _level_names(alternative)  # type: ignore[arg-type]
            control = CONTROL_TERMS.search(sentence)
            if control and control.group(0).casefold() not in {
                level.casefold() for level in levels
            }:
                levels.append(control.group(0))
            result.factors.append(
                FactorFact(
                    name="treatment",
                    levels=tuple(dict.fromkeys(x.strip(" .,;") for x in levels if x)),
                    kind="treatment",
                    allocation_level=allocation,
                    application_level=application,
                    allocation_confidence=allocation_conf,
                    application_confidence=application_conf,
                    allocation_evidence=allocation_evidence,
                    application_evidence=application_evidence,
                    evidence=evidence,
                    randomized=_randomized_allocation(sentence),
                )
            )
        elif (treated and application is not None) or (
            maternal is not None and application is NodeType.DAM
        ):
            # Fattore senza livelli: porta solo l'unita di applicazione ("the rats
            # were treated with a single dose", "offspring of exposed mothers").
            # I livelli arrivano dalle frasi che li nominano; il grafo li unisce.
            result.factors.append(
                FactorFact(
                    name="treatment",
                    levels=(),
                    kind="treatment",
                    allocation_level=allocation,
                    application_level=application,
                    allocation_confidence=allocation_conf,
                    application_confidence=application_conf,
                    allocation_evidence=allocation_evidence,
                    application_evidence=application_evidence,
                    evidence=evidence,
                )
            )
        if genotype:
            # Il genotipo appartiene all'animale (o alla linea) che lo porta: se la
            # frase nomina la coorte ("wild-type and knockout mice") quello e il
            # livello a cui il fattore e attaccato, non quello delle sue sezioni.
            carrier = (
                resolve_phrase(genotype_cohort.group("entity").rstrip("s"))
                or resolve_phrase(genotype_cohort.group("entity"))
                if genotype_cohort
                else None
            )
            if (
                genotype_cohort
                and carrier is None
                and genotype_cohort.group("entity").casefold().startswith("littermate")
            ):
                carrier = NodeType.ANIMAL
            genotype_application = carrier or (application if has_verb else None)
            genotype_evidence = (
                evidence_for(offset + genotype_cohort.start(), offset + genotype_cohort.end())
                if genotype_cohort and carrier is not None
                else application_evidence
            )
            result.factors.append(
                FactorFact(
                    name="genotype",
                    levels=tuple(
                        dict.fromkeys(m.group(0).lower() for m in GENOTYPE_TERMS.finditer(sentence))
                    ),
                    kind="genotype",
                    allocation_level=allocation if has_verb else None,
                    application_level=genotype_application,
                    allocation_confidence=allocation_conf if allocation and has_verb else 0.0,
                    application_confidence=(
                        0.7 if carrier is not None else (application_conf if application else 0.0)
                    ),
                    allocation_evidence=allocation_evidence if has_verb else None,
                    application_evidence=genotype_evidence,
                    evidence=evidence,
                )
            )
        if diet:
            result.factors.append(
                FactorFact(
                    name="diet",
                    levels=(),
                    kind="diet",
                    allocation_level=allocation,
                    application_level=application,
                    allocation_confidence=allocation_conf,
                    application_confidence=application_conf,
                    allocation_evidence=allocation_evidence,
                    application_evidence=application_evidence,
                    evidence=evidence,
                )
            )


def _extract_group_divisions(
    text: str, evidence_for: EvidenceFactory, result: ExtractionResult
) -> None:
    """Allocazione in gruppi: "Rats were randomly divided into four groups: ...".

    Il soggetto e il livello allocato; i livelli sono i gruppi elencati dopo i
    due punti, se ci sono. L'elenco puo contenere punti e virgola: si legge il
    paragrafo, non la singola frase.
    """

    for match in GROUP_DIVISION.finditer(text):
        clause_end = text.find(".", match.end())
        clause = text[match.start() : clause_end if clause_end != -1 else len(text)]
        if GENOTYPE_TERMS.search(clause[: match.end() - match.start() + 60]) and re.search(
            r"according\s+to\s+(?:their\s+)?(?:genotype|sex|gender)", clause, re.IGNORECASE
        ):
            continue
        node_type = _subject_level(match.group("subject"))
        if node_type is None:
            node_type, _ = _np_head_type(text, match.start("subject"))
        levels = _enumerated_levels(text, match.end())
        evidence = evidence_for(match.start(), match.end())
        allocation_evidence = evidence if node_type is not None else None
        randomized = _randomized_allocation(clause[:300])
        result.factors.append(
            FactorFact(
                name="treatment",
                levels=tuple(dict.fromkeys(levels)),
                kind="treatment",
                allocation_level=node_type,
                allocation_confidence=0.8 if node_type is not None else 0.0,
                allocation_evidence=allocation_evidence,
                evidence=evidence,
                randomized=randomized,
            )
        )


def _allocation_level(
    sentence: str, offset: int, evidence_for: EvidenceFactory
) -> tuple[NodeType | None, float, EvidenceSpan | None]:
    """Propone il livello allocato senza confonderlo con l'applicazione."""
    explicit = ASSIGNMENT_EXPLICIT.search(sentence)
    if explicit and not explicit.group(0).casefold().startswith("applied"):
        node_type = resolve_phrase(explicit.group("level"))
        if node_type is not None:
            evidence = evidence_for(offset + explicit.start(), offset + explicit.end())
            return node_type, 0.92, evidence

    subject = ALLOCATION_SUBJECT.search(sentence)
    if subject:
        node_type = _subject_level(subject.group("level"))
        if node_type is not None:
            evidence = evidence_for(offset + subject.start(), offset + subject.end())
            return node_type, 0.8, evidence

    if ALLOCATION_VERBS.search(sentence):
        for match in ASSIGNMENT_PER.finditer(sentence):
            node_type = resolve_phrase(match.group("level"))
            if node_type is not None:
                evidence = evidence_for(offset + match.start(), offset + match.end())
                return node_type, 0.75, evidence

    return None, 0.0, None


def _application_level(
    sentence: str, offset: int, evidence_for: EvidenceFactory
) -> tuple[NodeType | None, float, EvidenceSpan | None]:
    """Propone l'unita che riceve materialmente l'intervento."""

    # Il soggetto che riceve fisicamente l'intervento e distinto dal livello
    # esplicito di allocation. In "cells were treated ... at the level of the
    # culture", Cell resta application level e CellCulture allocation level.
    for subject in APPLICATION_SUBJECT.finditer(sentence):
        node_type = _subject_level(subject.group("level"))
        if node_type is not None:
            evidence = evidence_for(offset + subject.start(), offset + subject.end())
            return node_type, 0.88, evidence

    # "Dams were randomly assigned to receive BPA or vehicle": chi e allocato a
    # ricevere e anche chi riceve.
    for assigned in ASSIGNED_TO_RECEIVE.finditer(sentence):
        node_type = _subject_level(assigned.group("level"))
        if node_type is not None:
            evidence = evidence_for(offset + assigned.start(), offset + assigned.end())
            return node_type, 0.85, evidence

    for applied in APPLIED_TO.finditer(sentence):
        node_type, end = _np_head_type(sentence, applied.start("level"))
        if node_type is not None:
            evidence = evidence_for(offset + applied.start(), offset + end)
            return node_type, 0.8, evidence

    vehicle = VEHICLE_APPLICATION.search(sentence)
    if vehicle and (APPLICATION_VERBS.search(sentence) or _VEHICLE_VERBS.search(sentence)):
        node_type = resolve_head_noun(vehicle.group("level"))[0]
        if node_type is not None:
            evidence = evidence_for(offset + vehicle.start(), offset + vehicle.end())
            return node_type, 0.85, evidence

    # "Pregnant rats were administered BPA", "Pregnant dams received BPA or vehicle".
    for pattern in (RECIPIENT_SUBJECT, RECEIVED_SUBJECT):
        for recipient in pattern.finditer(sentence):
            node_type = _subject_level(recipient.group("level"))
            if node_type is not None:
                evidence = evidence_for(offset + recipient.start(), offset + recipient.end())
                return node_type, 0.82, evidence

    # Participio dopo la testa: "pups born to dams treated with BPA".
    for participle in PARTICIPLE_APPLICATION.finditer(sentence):
        head = participle.group("head")
        before = sentence[max(0, participle.start("head") - 40) : participle.end("head")]
        node_type = resolve_phrase(" ".join(before.split()[-3:])) if lookup_entity(head) else None
        if node_type is not None:
            evidence = evidence_for(offset + participle.start(), offset + participle.end())
            return node_type, 0.78, evidence

    # Participio prima della testa: "litters from treated dams", "BPA-exposed mothers".
    for treated in TREATED_HEAD.finditer(sentence):
        node_type, end = _np_head_type(sentence, treated.start("level"))
        if node_type is not None:
            evidence = evidence_for(offset + treated.start(), offset + end)
            return node_type, 0.75, evidence

    maternal = MATERNAL_ORIGIN.search(sentence) or MATERNAL_EXPOSURE.search(sentence)
    if maternal is not None:
        evidence = evidence_for(offset + maternal.start(), offset + maternal.end())
        return NodeType.DAM, 0.75, evidence

    explicit = ASSIGNMENT_EXPLICIT.search(sentence)
    if explicit and APPLICATION_VERBS.search(sentence):
        node_type = resolve_phrase(explicit.group("level"))
        if node_type is not None:
            evidence = evidence_for(offset + explicit.start(), offset + explicit.end())
            return node_type, 0.82, evidence

    if APPLICATION_VERBS.search(sentence):
        for match in ASSIGNMENT_PER.finditer(sentence):
            node_type = resolve_phrase(match.group("level"))
            if node_type is not None:
                evidence = evidence_for(offset + match.start(), offset + match.end())
                return node_type, 0.75, evidence

    return None, 0.0, None


def _assignment_level(
    sentence: str, offset: int, evidence_for: EvidenceFactory
) -> tuple[NodeType | None, float, EvidenceSpan | None]:
    """Alias legacy del solo livello di allocazione."""

    return _allocation_level(sentence, offset, evidence_for)


# ---------------------------------------------------------------------- endpoint


def _extract_endpoints(
    text: str,
    section: Section,
    evidence_for: EvidenceFactory,
    result: ExtractionResult,
) -> None:
    for match in ENDPOINT_PER_UNIT.finditer(text):
        unit = resolve_phrase(match.group("unit"))
        name = match.group("name").strip(" .,;")
        if unit is None or len(name) < 2 or not _valid_endpoint_name(name):
            continue
        if resolve_phrase(name) is not None:
            # "cells per well" descrive la gerarchia, non un endpoint.
            continue
        evidence = evidence_for(match.start(), match.end())
        result.endpoints.append(
            EndpointFact(
                name=f"{name} per {_clean_phrase(match.group('unit'))}",
                measured_on=unit,
                evidence=evidence,
            )
        )

    for match in ENDPOINT_QUANTIFIED.finditer(text):
        name = match.group("name").strip(" .,;")
        if len(name) < 2 or not _valid_endpoint_name(name):
            continue
        alias = (match.group("alias") or "").strip()
        unit = resolve_phrase(alias.split(" per ")[-1]) if " per " in alias else None
        evidence = evidence_for(match.start(), match.end())
        result.endpoints.append(
            EndpointFact(name=alias or name, measured_on=unit, evidence=evidence)
        )

    for match in AGGREGATION_HINT.finditer(text):
        unit = resolve_phrase(match.group("unit") or "")
        evidence = evidence_for(match.start(), match.end())
        result.processes.append(
            ProcessFact(
                kind="aggregation",
                detail=match.group(0).strip(),
                node_type=unit,
                evidence=evidence,
            )
        )


# ----------------------------------------------------------------------- processo


#: Misure ripetute nel tempo sulla stessa unita (Lazic 2016, cap. misure ripetute).
REPEATED_SCHEDULE = re.compile(
    r"\b(?:measured|assessed|recorded|imaged|weighed|tested|sampled|monitored|scored|"
    r"misurat\w+|valutat\w+|registrat\w+|pesat\w+)\s+(?:\w+\s+){0,2}?"
    r"(?:daily|weekly|monthly|repeatedly|longitudinally|twice\s+(?:a|per)\s+(?:day|week)|"
    r"every\s+(?:\w+\s+)?(?:days?|weeks?|hours?|months?)|"
    r"at\s+(?:each|every|multiple|several|(?:\d+|two|three|four|five|six)\s+)\s*"
    r"(?:time ?points?|sessions?|visits?)|"
    r"quotidianamente|settimanalmente|ripetutamente)\b",
    re.IGNORECASE,
)
#: "Data are from one representative experiment": n viene da un solo esperimento.
REPRESENTATIVE_EXPERIMENT = re.compile(
    r"\b(?:one|a|a\s+single|single)\s+representative\s+(?:experiment|assay|run|blot|replicate)\b|"
    r"\brepresentative\s+(?:experiment|result|data)\s+(?:of|from|out\s+of)\s+"
    r"(?:\d+|two|three|four|five|several|multiple)\b|"
    r"\b(?:esperimento|risultato)\s+rappresentativo\b",
    re.IGNORECASE,
)
#: Normalizzazione al controllo dello stesso esperimento (percentuale o fold change).
CONTROL_NORMALIZATION = re.compile(
    r"\bnormali[sz]ed\s+to\s+(?:the\s+)?(?:\w+\s+){0,2}?(?:control|vehicle|untreated|mock|baseline)\b|"
    r"\b(?:%|percent(?:age)?)\s+of\s+(?:the\s+)?(?:vehicle[- ]treated\s+|untreated\s+|vehicle\s+)?"
    r"control\b|\bfold[- ]change\s+(?:relative\s+to|over|versus|vs\.?|compared\s+to)\s+"
    r"(?:the\s+)?(?:\w+\s+)?control\b|\b(?:set|fixed)\s+(?:to|at|as)\s+(?:1|100\s*%?)\b|"
    r"\bnormalizzat\w+\s+(?:al|sul|rispetto\s+al)\s+controllo\b",
    re.IGNORECASE,
)
#: Test contro una costante (100% o 1) invece che contro il gruppo di controllo.
ONE_SAMPLE_TEST = re.compile(
    r"\bone[- ]sample\s+(?:t[- ]?test|wilcoxon)\b|"
    r"\b(?:compared|tested)\s+(?:with|to|against)\s+(?:a\s+)?(?:hypothetical\s+|theoretical\s+)?"
    r"(?:mean\s+|value\s+)?(?:of\s+)?(?:1(?:\.0)?|100\s*%?)(?!\d)|"
    r"\btest\s+t\s+a\s+un\s+campione\b",
    re.IGNORECASE,
)
#: Un test separato per esito, tempo o regione.
MULTIPLE_TESTS = re.compile(
    r"\b(?:each|every)\s+(?:outcome|endpoint|variable|measure|parameter|time ?point|region|"
    r"gene|protein|marker|behaviou?r|test)\s+(?:was|were)\s+(?:separately\s+)?"
    r"(?:compared|tested|analy[sz]ed)\b|"
    r"\b(?:t[- ]?tests?|compared|tested)\s+(?:\w+\s+){0,4}?at\s+each\s+time ?point\b|"
    r"\bat\s+each\s+time ?point\b[^.]{0,60}?\b(?:t[- ]?tests?|compared|tested)\b|"
    r"\b(?:separate|multiple|individual)\s+(?:t[- ]?tests|tests|anovas?|comparisons)\b",
    re.IGNORECASE,
)
#: Un solo animale per gabbia: la gabbia non e condivisa tra unita.
INDIVIDUAL_HOUSING = re.compile(
    r"\b(?:singly|individually|separately|single)[- ]housed\b|"
    r"\bhoused\s+(?:singly|individually|separately|alone)\b|"
    r"\bstabulat\w+\s+(?:singolarmente|individualmente)\b",
    re.IGNORECASE,
)
#: Dichiarazioni di controllo della molteplicita (qualunque metodo).
MULTIPLICITY_CORRECTION = re.compile(
    r"\b(?:bonferroni|holm|hochberg|benjamini|fdr|false\s+discovery|[sš]id[aá]k|tukey|dunnett|"
    r"sch[eé]ff[eé]|newman[- ]keuls|q[- ]?values?|family[- ]?wise|multiplicity|"
    r"(?:corrected|adjusted|correction|adjustment)\s+for\s+multiple|"
    r"multiple\s+(?:comparison|testing)\s+(?:correction|adjustment)|"
    r"primary\s+(?:outcome|endpoint)|pre-?specified|preregistered|pre-?registered)\b",
    re.IGNORECASE,
)


class _BlindingSearch:
    """Cecita dichiarata, esclusa la negazione ("Blinding ... was not performed")."""

    _NEGATED = re.compile(
        r"\b(?:not|no|without|non)\s+(?:\w+\s+){0,2}?(?:blind\w*|mask\w*)|"
        r"(?:blind\w*|mask\w*)[^.;]{0,60}?\b(?:was|were)\s+not\s+(?:performed|used|"
        r"possible|applied|done|carried)",
        re.IGNORECASE,
    )

    @classmethod
    def search(cls, text: str) -> re.Match[str] | None:
        for match in BLINDING_HINTS.finditer(text):
            start = text.rfind(".", 0, match.start()) + 1
            end = text.find(".", match.end())
            sentence = text[start : end if end != -1 else len(text)]
            if not cls._NEGATED.search(sentence):
                return match
        return None


def _extract_process(text: str, evidence_for: EvidenceFactory, result: ExtractionResult) -> None:
    mixed = MIXED_MODEL_HINTS.search(text)
    if mixed:
        evidence = evidence_for(mixed.start(), min(len(text), mixed.end() + 120))
        # I pattern del modello sono specifici: si legge l'intero paragrafo, cosi
        # un termine dichiarato prima della menzione del modello non va perso.
        accounts = _model_accounts_for(text)
        result.models.append(
            StatisticalModelFact(
                kind="mixed",
                accounts_for=accounts,
                raw_text=mixed.group(0),
                evidence=evidence,
            )
        )
    simple = SIMPLE_TEST_HINTS.search(text)
    if simple:
        evidence = evidence_for(simple.start(), simple.end())
        result.models.append(
            StatisticalModelFact(
                kind="simple",
                accounts_for=_blocking_terms(text),
                raw_text=simple.group(0),
                evidence=evidence,
            )
        )

    for start, end in sentence_spans(text, semicolon=True):
        if _randomized_allocation(text[start:end]):
            result.processes.append(
                ProcessFact(
                    kind="randomization",
                    detail=_random_word(text[start:end]),
                    evidence=evidence_for(start, end),
                )
            )
            break

    for pattern, kind in (
        (POOLING_HINTS, "pooling"),
        (EXCLUSION_HINTS, "exclusion"),
        (_BlindingSearch, "blinding"),
        (REPEATED_SCHEDULE, "repeated_measure"),
        (REPRESENTATIVE_EXPERIMENT, "representative_experiment"),
        (CONTROL_NORMALIZATION, "control_normalization"),
        (ONE_SAMPLE_TEST, "one_sample_test"),
        (MULTIPLE_TESTS, "multiple_testing"),
        (INDIVIDUAL_HOUSING, "individual_housing"),
    ):
        match = pattern.search(text)
        if match:
            evidence = evidence_for(match.start(), min(len(text), match.end() + 80))
            group_hint, endpoint_hint, _ = _scope_hints(text)
            result.processes.append(
                ProcessFact(
                    kind=kind,
                    detail=match.group(0),
                    evidence=evidence,
                    endpoint_hint=endpoint_hint,
                    group_hint=group_hint,
                )
            )


_RANDOM_TERM = r"random[- ](?:effects?|intercepts?|slopes?|factors?|terms?)"
_RE_RANDOM_FOR = re.compile(
    rf"\b{_RANDOM_TERM}\s+(?:(?:was|were)\s+(?:included|fitted|specified|used)\s+)?"
    r"(?:for|of|per|by|on|at the level of|accounting for)\s+(?P<terms>[^.;:()\[\]]{2,90})",
    re.IGNORECASE,
)
_RE_AS_RANDOM = re.compile(
    r"(?P<terms>[A-Za-z][\w\- ,]{1,60}?)\s+(?:was|were|is|are)\s+(?P<gap>(?:\w+\s+){0,2}?)"
    r"(?:included|modell?ed|entered|specified|treated|fitted|added|incorporated|considered)"
    rf"\s+as\s+(?:an?\s+)?(?:(?:crossed|nested)\s+)?{_RANDOM_TERM}",
    re.IGNORECASE,
)
_RE_WITH_AS_RANDOM = re.compile(
    rf"\b(?:with|including)\s+(?P<terms>[A-Za-z][\w\- ,]{{1,60}}?)\s+as\s+(?:an?\s+)?"
    rf"(?:(?:crossed|nested)\s+)?{_RANDOM_TERM}",
    re.IGNORECASE,
)
_GROUPING_EXPR = r"[A-Za-z_][\w.]*(?:\s*[/:]\s*[A-Za-z_][\w.]*)*"
#: lme4/glmmTMB/brms: ``(1 | animal)``, ``(1 + time || subject)``, ``(1|mouse/cell)``.
_RE_LME4 = re.compile(rf"\(\s*[^()|]*?\|\|?\s*(?P<group>{_GROUPING_EXPR})\s*\)")
#: nlme: ``random = ~1 | animal``.
_RE_NLME = re.compile(rf"\brandom\s*=\s*~\s*[^|,)]*\|\s*(?P<group>{_GROUPING_EXPR})", re.IGNORECASE)
_RE_CLUSTERED = re.compile(
    r"\b(?:clustered|grouped)\s+(?:(?:robust\s+)?standard\s+errors\s+)?"
    r"(?:by|on|at the level of)\s+(?P<terms>[^.;:()]{2,60})",
    re.IGNORECASE,
)
_TERM_SPLIT = re.compile(
    r",|&|/|\band\b|\bas well as\b|\bnested\s+(?:with)?in\b|\bwithin\b|\bcrossed with\b",
    re.IGNORECASE,
)
_TERM_STOP = re.compile(
    r"\b(?:was|were|is|are|to|that|which|with|using|in order|because|accounting|"
    r"respectively|while|whereas|but)\b",
    re.IGNORECASE,
)
_NEGATION = re.compile(
    r"\b(?:no|not|without|omit(?:ted|ting)?|ignor(?:ed|ing)|rather than|instead of|"
    r"excluding|neither|nor)\b",
    re.IGNORECASE,
)
_ID_SUFFIXES = frozenset({"id", "ids", "no", "nr", "number", "code", "idx", "index"})


def _identifier_phrase(identifier: str) -> str:
    """``animal_id`` -> ``animal``; ``MouseID`` -> ``mouse``; ``cage.nr`` -> ``cage``."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", identifier)
    tokens = [t for t in re.split(r"[\s_.]+", spaced.lower()) if t]
    while len(tokens) > 1 and tokens[-1] in _ID_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


_NEGATED_TAIL = re.compile(
    r"^\s*(?:was|were|is|are)\s+(?:not|never)\b|"
    r"^\s*(?:was|were)\s+(?:omitted|removed|dropped|excluded)\b",
    re.IGNORECASE,
)


#: Occasioni sperimentali come termini del modello. Valgono solo dentro un
#: termine dichiarato ("(1|day)", "day as the pairing factor"): il lessico non le
#: mappa ovunque, perche "10 mg/kg per day" non e un blocco.
_OCCASION_TERM = re.compile(
    r"^(?:(?:experimental|culture|assay|recording)\s+)?"
    r"(?:days?|dates?|runs?|occasions?|sessions?|batch(?:es)?|giorn[oi]|lott[oi])$",
    re.IGNORECASE,
)


def _occasion_level(term: str) -> NodeType | None:
    return NodeType.BATCH if _OCCASION_TERM.match(term.strip(" .,:;")) else None


def _resolve_model_term(term: str) -> NodeType | None:
    stop = _TERM_STOP.search(term)
    if stop is not None:
        if _NEGATED_TAIL.search(term[stop.start() :]):
            return None
        term = term[: stop.start()]
    term = term.strip(" .,:;")
    if not term or _NEGATION.search(term):
        return None
    node_type, _ = resolve_head_noun(term)
    return node_type or _occasion_level(term)


#: Blocco o appaiamento dichiarato nell'analisi, non nel disegno: "paired t-test
#: with day as the pairing factor", "paired by day", "day was included as a
#: blocking factor". "Stratified" e "blocked" descrivono spesso la
#: randomizzazione e non dicono che l'analisi rappresenti il blocco.
_RE_BLOCKING = re.compile(
    r"\bpaired\s+(?:\w+\s+){0,3}?(?:by|within|on)\s+(?:the\s+same\s+|each\s+)?"
    r"(?P<terms>[A-Za-z][\w\-]*(?:\s+[A-Za-z][\w\-]*)?)|"
    r"\bwith\s+(?P<terms2>[A-Za-z][\w\-]*(?:\s+[A-Za-z][\w\-]*)?)\s+as\s+(?:the\s+|a\s+)?"
    r"(?:pairing|blocking|block|matching)\s+(?:factor|variable|term)|"
    r"\b(?P<terms3>[A-Za-z][\w\-]*(?:\s+[A-Za-z][\w\-]*)?)\s+(?:was|were)\s+"
    r"(?:included|used|entered|treated|modell?ed)\s+as\s+(?:the\s+|a\s+)?"
    r"(?:pairing|blocking|block)\s+(?:factor|variable|term)",
    re.IGNORECASE,
)


def _blocking_terms(text: str) -> tuple[NodeType, ...]:
    """Livelli rappresentati da un blocco o da un appaiamento dell'analisi."""
    found: list[NodeType] = []
    for match in _RE_BLOCKING.finditer(text):
        if _negated_before(text, match.start()):
            continue
        term = match.group("terms") or match.group("terms2") or match.group("terms3") or ""
        for candidate in (term, term.split()[0] if term.split() else ""):
            node_type = _resolve_model_term(candidate)
            if node_type is not None:
                if node_type not in found:
                    found.append(node_type)
                break
    return tuple(found)


def _negated_before(text: str, start: int) -> bool:
    return _NEGATION.search(text[max(0, start - 30) : start]) is not None


def _model_accounts_for(text: str) -> tuple[NodeType, ...]:
    """Livelli dichiarati come effetto casuale o cluster nel modello (GEN-009).

    Solo formulazioni specifiche del modello contano: effetti casuali per/di X,
    "X incluso come effetto casuale", formule lme4/nlme e errori standard
    clusterizzati. Frasi di disegno ("30 cells per animal", "cells nested within
    cultures") non dichiarano un termine del modello: contarle sopprimerebbe
    alert di pseudoreplicazione su una struttura che l'analisi ignora. Le
    menzioni negate ("without a random effect for animal") sono escluse.
    """
    found: list[NodeType] = []

    def add(node_type: NodeType | None) -> None:
        if node_type is not None and node_type not in found:
            found.append(node_type)

    for pattern in (_RE_RANDOM_FOR, _RE_AS_RANDOM, _RE_WITH_AS_RANDOM, _RE_CLUSTERED):
        for match in pattern.finditer(text):
            if _negated_before(text, match.start()):
                continue
            if "gap" in pattern.groupindex and _NEGATION.search(match.group("gap") or ""):
                continue
            for term in _TERM_SPLIT.split(match.group("terms")):
                add(_resolve_model_term(term))
    for pattern in (_RE_LME4, _RE_NLME):
        for match in pattern.finditer(text):
            if _negated_before(text, match.start()):
                continue
            for identifier in re.split(r"\s*[/:]\s*", match.group("group")):
                phrase = _identifier_phrase(identifier)
                add(resolve_phrase(phrase) or _occasion_level(phrase))
    return tuple(found)


def biological_sources(result: ExtractionResult) -> list[NodeType]:
    """Tipi di sorgente biologica osservati, dal piu alto al piu basso."""
    seen = {e.node_type for e in result.entities if e.node_type in BIOLOGICAL_SOURCE_TYPES}
    return sorted(seen, key=lambda t: rank_of(t) or 0)
