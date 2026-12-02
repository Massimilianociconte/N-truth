"""PRD v9 Safe Methods Generation Contract.

Sentence-level Methods drafts preserve unknowns, planned/executed mode, and
claim/evidence refs. Semantic strengthening is a release blocker (NFR-42, AN.4).
This increment does not rewrite the v8 report kernel.

Appendice AN: le quattro mode normative (TEMPLATE_FROM_CONFIRMED_PLAN,
DESCRIPTIVE_RECORD_ONLY, CONDITIONAL_DRAFT, USER_EDITED_WITH_DIFF) coesistono
con le mode storiche PLANNED/EXECUTED/CONDITIONAL/UNKNOWN_PLACEHOLDER, che
restano valide come alias di compatibilita.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final, Self

from pydantic import Field, field_validator, model_validator

from ntruth.schemas.core import FrozenModel

ASSIGNMENT_MECHANISM_FIELD: Final = "assignment mechanism"
ASSIGNMENT_PLACEHOLDER: Final = "[UNKNOWN: assignment mechanism]"

_HEDGE_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("UNKNOWN", re.compile(r"UNKNOWN")),
    ("NOT_REPORTED", re.compile(r"NOT_REPORTED")),
    ("if", re.compile(r"\bif\b", re.IGNORECASE)),
    ("unless", re.compile(r"\bunless\b", re.IGNORECASE)),
)
_VISIBLE_PLACEHOLDER: Final = re.compile(r"\[(?:UNKNOWN|NOT_REPORTED):[^\]]+\]")
_N_EQUALS: Final = re.compile(r"\bn\s*=", re.IGNORECASE)
_ASSERTIVE_ASSIGNMENT: Final = re.compile(
    r"\b(?:were|was|are|is)\s+(?:independently\s+)?assigned\b",
    re.IGNORECASE,
)
# Randomizzazione e blinding sono affermazioni sull'allocazione quanto "assigned":
# con stato UNKNOWN/NOT_REPORTED non possono comparire come prosa assertiva.
_RANDOMISATION_CLAIM: Final = re.compile(
    r"\brandomi[sz]ed\b|"
    r"\brandomly\s+(?:allocated|assigned)\b|"
    r"\brandom\s+(?:assignment|allocation)\b|"
    r"\brandomizzat[oiae]\b|"
    r"\b(?:assegnat[oiae]|allocat[oiae])\s+(?:in\s+modo\s+)?casual(?:e|mente)\b|"
    r"\bcasualmente\s+(?:assegnat[oiae]|allocat[oiae])\b",
    re.IGNORECASE,
)
_BLINDING_CLAIM: Final = re.compile(
    r"\bblinded\b|\bmasked\b|\bin\s+cieco\b|\bmascherat[oiae]\b|"
    r"\b(?:double|single|triple)[-\s]+blind(?:ed)?\b|\bblind(?:ed)?\s+to\b|"
    r"\bunaware\s+of\s+(?:the\s+)?(?:allocation|treatment|group|assignment)s?\b|"
    r"\b(?:doppio|singolo|triplo)\s+cieco\b|"
    r"\bignar[ioe]\s+(?:del|della|dei|delle|dell')\s*"
    r"(?:trattament[oi]|allocazion[ei]|grupp[oi]|assegnazion[ei])\b",
    re.IGNORECASE,
)
_INDEPENDENT_ASSIGNMENT_CLAIM: Final = re.compile(
    r"\bindependently\s+assigned\b|"
    r"\bassegnat[oiae]\s+(?:in\s+modo\s+)?indipendente(?:mente)?\b|"
    r"\bindipendentemente\s+assegnat[oiae]\b",
    re.IGNORECASE,
)
_ASSERTIVE_ALLOCATION: Final = re.compile(
    r"\b(?:were|was|are|is|be|been|being)\s+(?:\w+ly\s+)?"
    r"(?:assigned|allocated|randomi[sz]ed|blinded|masked)\b|"
    r"\b(?:sono|è|furono|fu|vengono|viene|verranno|verrà|saranno|sarà)\s+"
    r"(?:stat[oiae]\s+)?(?:assegnat[oiae]|allocat[oiae]|randomizzat[oiae])\b",
    re.IGNORECASE,
)
# Frasi vietate a prescindere dallo stato (EN e la variante IT del draft).
_FORBIDDEN_PHRASES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "biological replicates",
        re.compile(r"biological\s+replicates|repliche\s+biologiche|replicati\s+biologici", re.I),
    ),
    ("validated design", re.compile(r"validated\s+design|disegno\s+validato", re.IGNORECASE)),
)
# Conteggi in lettere o cifre: "ten dams", "4 dams per group", "dieci madri".
# Il sostantivo deve essere la testa del sintagma: "one culture preparation per
# donor" descrive una struttura, non un conteggio di unita.
_COUNT_NUMBER: Final = (
    r"(?:(?<![\w.,/-])\d+(?![\w.,/%-])|"
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|(?:a\s+)?dozen|"
    r"uno|due|tre|quattro|cinque|sei|sette|otto|nove|dieci|undici|dodici|tredici|"
    r"quattordici|quindici|sedici|diciassette|diciotto|diciannove|venti|"
    r"(?:una\s+)?dozzina)\b)"
)
_COUNT_STOP_WORDS: Final = (
    r"(?:per|of|from|in|on|at|for|with|within|by|to|and|or|each|di|da|del|della|"
    r"dei|delle|su|con|e|o|tra|fra|ogni|ciascun[oa]?)"
)
_COUNT_UNIT_NOUN: Final = (
    r"(?:animals?|mice|mouse|rats?|dams?|litters?|pups?|cages?|pens?|females?|males?|"
    r"subjects?|patients?|participants?|donors?|individuals?|samples?|specimens?|"
    r"replicates?|units?|wells?|plates?|dish(?:es)?|flasks?|cultures?|embryos?|cells?|"
    r"animal[ei]|top[oi]|ratt[oi]|madr[ei]|nidiat[ae]|cuccioli|cucciolo|gabbi[ae]|"
    r"femmin[ae]|maschi|maschio|soggett[oi]|pazient[ei]|donator[ei]|campion[ei]|"
    r"repliche|replica|replicat[oi]|unità|pozzett[oi]|piastr[ae]|coltur[ae]|"
    r"embrion[ei]|cellul[ae])"
)
_COUNT_COMPOUND_HEAD: Final = (
    r"(?:preparations?|lines?|media|medium|density|densities|counts?|numbers?|types?|"
    r"levels?|ids?|identity|identities|batch(?:es)?|sizes?|preparazion[ei]|line[ae]|"
    r"terren[oi]|densità|tip[oi]|livell[oi]|numer[oi])"
)
# Conteggi senza sostantivo di unita: "eight per group", "dodici per gruppo",
# "groups of ten", "twenty were included". I numeri di tempo ("day 7") restano fuori.
_COUNT_GROUP_NOUN: Final = (
    r"(?:groups?|arms?|conditions?|levels?|treatments?|cohorts?|sex(?:es)?|strat(?:um|a)|"
    r"blocks?|grupp[oi]|bracci[oa]?|braccia|condizion[ei]|livell[oi]|trattament[oi]|"
    r"coort[ei]|sess[oi]|strat[oi]|blocch?[io])"
)
_COUNT_NOT_TIME: Final = (
    r"(?<!\bday\s)(?<!\bdays\s)(?<!\bweek\s)(?<!\bweeks\s)(?<!\bhour\s)(?<!\bpassage\s)"
    r"(?<!\bgiorno\s)(?<!\bgiorni\s)(?<!\bsettimana\s)"
)
_COUNT_PARTICIPLE: Final = (
    r"(?:included|enrolled|used|allocated|assigned|randomi[sz]ed|analy[sz]ed|measured|"
    r"studied|planned|treated|tested|housed|sampled|excluded|"
    r"inclus[ieao]|arruolat[ieao]|usat[ieao]|utilizzat[ieao]|allocat[ieao]|"
    r"assegnat[ieao]|randomizzat[ieao]|analizzat[ieao]|misurat[ieao]|pianificat[ieao]|"
    r"trattat[ieao]|esclus[ieao])"
)
_COUNT_EXPRESSION: Final = re.compile(
    _COUNT_NUMBER
    + r"(?:\s+(?!"
    + _COUNT_STOP_WORDS
    + r"\b)[^\s\d][^\s]*){0,2}?\s+"
    + _COUNT_UNIT_NOUN
    + r"\b(?![-\s]+"
    + _COUNT_COMPOUND_HEAD
    + r"\b)|"
    + _COUNT_NOT_TIME
    + _COUNT_NUMBER
    + r"\s+(?:per|in\s+each|for\s+each|in\s+every|for\s+every|per\s+ogni|in\s+ogni|"
    r"per\s+ciascun[oa]?)\s+(?:the\s+)?" + _COUNT_GROUP_NOUN + r"\b|"
    r"\b(?:groups?|arms?|grupp[oi]|bracci|braccia)\s+(?:of|di|da)\s+"
    + _COUNT_NUMBER
    + r"|(?:^|(?<=[.;:,(])\s*|\b(?:all|only|a\s+total\s+of|in\s+total|tutt[ie]|solo|"
    r"soltanto|un\s+totale\s+di)\s+)"
    + _COUNT_NUMBER
    + r"\s+(?:of\s+(?:them|these)\s+)?(?:were|was|are|is|will\s+be|sono|saranno|furono|"
    r"vengono|verranno)\s+(?:\w+ly\s+)?(?:stat[ieao]\s+)?" + _COUNT_PARTICIPLE + r"\b",
    re.IGNORECASE,
)
# AN.3 / §6.2: il draft non inventa esclusioni, blinding o randomizzazione.
_INVENTED_CLAIM_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "exclusion",
        re.compile(
            r"\b(?:was|were|is|are)\s+(?:then\s+)?excluded\b|"
            r"\b(?:è|sono|fu|furono)\s+(?:stat[oiae]\s+)?esclus[oiae]\b",
            re.IGNORECASE,
        ),
    ),
    (
        "blinding",
        re.compile(
            r"\bblind(?:ed)?\s+(?:assessment|analysis|scoring)|"
            r"\b(?:was|were)\s+blind(?:ed)?\b|"
            r"\bperform(?:ed)?\s+(?:under\s+)?blinding\b|" + _BLINDING_CLAIM.pattern,
            re.IGNORECASE,
        ),
    ),
    (
        "randomization",
        re.compile(
            r"\b(?:was|were)\s+random(?:ized|ised)\b|"
            r"\brandomi[sz]ation\s+(?:was|were)\s+(?:performed|applied|used)\b|"
            + _RANDOMISATION_CLAIM.pattern,
            re.IGNORECASE,
        ),
    ),
)
# Controlli attivi solo quando la frase e risolta contro un record esplicito.
_EXECUTED_TENSE: Final = re.compile(
    r"\b(?:was|were|has\s+been|have\s+been|had\s+been)\s+(?:\w+ly\s+)?"
    r"(?:assigned|allocated|randomi[sz]ed|blinded|masked|excluded|treated|dosed|exposed|"
    r"measured|weighed|collected|housed|mated|analy[sz]ed|performed|euthani[sz]ed|"
    r"sacrificed|enrolled|included|used|bred|born)\b|"
    r"\b(?:è|sono)\s+stat[oiae]\s+\w+|\b(?:fu|furono)\s+\w+",
    re.IGNORECASE,
)
_EXPERIMENTAL_UNIT_AS_DERIVED: Final = re.compile(
    r"\b(?:the\s+)?experimental\s+unit\s+(?:is|was|has\s+been|will\s+be)\b|"
    r"\bderived\s+experimental\s+unit\b|"
    r"\bexperimental\s+unit\s+(?:was\s+|is\s+|has\s+been\s+)?"
    r"(?:derived|determined|identified|established|confirmed)\b|"
    r"\bunità\s+sperimentale\s+(?:è|era|sarà|(?:è\s+stata\s+)?(?:derivata|determinata|"
    r"identificata|confermata))\b",
    re.IGNORECASE,
)
_TEST_RECOMMENDATION: Final = re.compile(
    r"\bt[\s-]?tests?\b|\btest\s+t\b|\ban(?:c)?ova\b|\bmann[\s-]+whitney\b|\bwilcoxon\b|"
    r"\bkruskal\b|\bchi[\s-]?squared?\b|\bfisher'?s\s+exact\b|"
    r"\bmixed[\s-]+(?:effects?[\s-]+)?models?\b|\bmodell[oi]\s+mist[oi]\b|\bglmm\b|\blmm\b|"
    r"\btukey\b|\bdunnett\b|\blog[\s-]?rank\b|\bcox\s+(?:model|regression)\b|"
    r"\b(?:linear|logistic|poisson)\s+regression\b|"
    r"\b(?:should|must|will)\s+be\s+(?:analy[sz]ed|tested|compared)\s+(?:with|using|by)\b|"
    r"\bwe\s+recommend\b|\b(?:is|are)\s+recommended\b|\bsi\s+raccomanda\b|"
    r"\braccomandat[oiae]\b",
    re.IGNORECASE,
)
_PRAISE: Final = re.compile(
    r"\b(good|great|valid(?:ated)?|quality|excellent|approved|certified|sound|robust)\b",
    re.IGNORECASE,
)
_COUNT_REF_SEGMENT: Final = re.compile(r"(?:^|[:/_-])(?:count|n)(?:$|[:/_-])", re.IGNORECASE)


class SafeMethodsMode(StrEnum):
    """Mode del contratto Appendice AN piu alias di compatibilita storici."""

    TEMPLATE_FROM_CONFIRMED_PLAN = "TEMPLATE_FROM_CONFIRMED_PLAN"
    DESCRIPTIVE_RECORD_ONLY = "DESCRIPTIVE_RECORD_ONLY"
    CONDITIONAL_DRAFT = "CONDITIONAL_DRAFT"
    USER_EDITED_WITH_DIFF = "USER_EDITED_WITH_DIFF"

    # Alias di compatibilita (contratto pre-AN). Non usare nei nuovi export.
    PLANNED = "PLANNED"
    EXECUTED = "EXECUTED"
    CONDITIONAL = "CONDITIONAL"
    UNKNOWN_PLACEHOLDER = "UNKNOWN_PLACEHOLDER"


class SafeMethodsKnowledgeState(StrEnum):
    PRESENT = "PRESENT"
    UNKNOWN = "UNKNOWN"
    NOT_REPORTED = "NOT_REPORTED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class SafeMethodsFactKind(StrEnum):
    """Tipo di fatto nel record: alcune affermazioni richiedono un fatto dedicato."""

    GENERIC = "GENERIC"
    COUNT = "COUNT"
    RANDOMISATION = "RANDOMISATION"
    BLINDING = "BLINDING"
    INDEPENDENT_ASSIGNMENT = "INDEPENDENT_ASSIGNMENT"
    POWER_PLAN = "POWER_PLAN"


class SafeMethodsRecordPhase(StrEnum):
    PLANNED = "PLANNED"
    EXECUTED = "EXECUTED"


class SafeMethodsRecordEntry(FrozenModel):
    """Un fatto del record contro cui si risolvono i riferimenti delle frasi."""

    ref: str = Field(min_length=1)
    knowledge_state: SafeMethodsKnowledgeState
    kind: SafeMethodsFactKind = SafeMethodsFactKind.GENERIC

    @field_validator("ref")
    @classmethod
    def _strip_ref(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("record refs must be non-blank")
        return stripped


class SafeMethodsRecord(FrozenModel):
    """Record esplicito: ogni ref di una frase deve risolversi qui, o la frase fallisce."""

    phase: SafeMethodsRecordPhase
    entries: tuple[SafeMethodsRecordEntry, ...] = ()

    @model_validator(mode="after")
    def _unique_refs(self) -> Self:
        refs = [entry.ref for entry in self.entries]
        if len(refs) != len(set(refs)):
            raise ValueError("record refs must be unique")
        return self

    def resolve(self, ref: str) -> SafeMethodsRecordEntry | None:
        for entry in self.entries:
            if entry.ref == ref:
                return entry
        return None


class SafeMethodsSentence(FrozenModel):
    """One generated Methods sentence with mode, refs, and knowledge state.

    Contratto AN.2: ogni frase conserva flag esplicito di preservation
    dell'incertezza e, quando una frase e stata modificata da utente, il diff
    dell'edit con l'approvatore (nuovo evento di asserzione/conferma, AN.4).
    """

    sentence_id: str = Field(min_length=1)
    mode: SafeMethodsMode
    text: str = Field(min_length=1)
    claim_or_evidence_refs: tuple[str, ...] = ()
    knowledge_state: SafeMethodsKnowledgeState
    uncertainty_preserved: bool = True
    approver: str | None = None
    user_edit_diff: str | None = None

    @field_validator("sentence_id", "text")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("sentence fields must be non-blank")
        return stripped

    @field_validator("claim_or_evidence_refs")
    @classmethod
    def _strip_refs(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for item in value:
            token = item.strip()
            if not token:
                raise ValueError("claim_or_evidence_refs must not contain blank entries")
            cleaned.append(token)
        return tuple(cleaned)

    @model_validator(mode="after")
    def _enforce_contract(self) -> Self:
        _assert_sentence_contract(self)
        return self


def render_safe_methods(
    sentences: tuple[SafeMethodsSentence, ...],
    *,
    record: SafeMethodsRecord | None = None,
) -> str:
    """Join sentence texts. Placeholders stay visible in the rendered draft.

    With ``record`` every reference must resolve against it (see
    :func:`validate_against_record`). Without a record the historical contract
    applies and references are not resolved: new drafts always pass a record.
    """

    texts: list[str] = []
    for sentence in sentences:
        _assert_sentence_contract(sentence)
        validate_no_strengthening(sentence, sentence.text, record=record)
        texts.append(sentence.text)
    return " ".join(texts)


def validate_against_record(
    sentence: SafeMethodsSentence,
    record: SafeMethodsRecord,
    *,
    text: str | None = None,
) -> None:
    """Resolve every reference against ``record`` or fail.

    - ogni ref deve esistere nel record;
    - una frase PRESENT non puo citare fatti UNKNOWN/NOT_REPORTED;
    - randomizzazione, blinding, assegnazione indipendente e conteggi richiedono
      un fatto PRESENT del tipo corrispondente tra i ref della frase;
    - un record PLANNED non diventa prosa eseguita;
    - l'unita sperimentale non e mai presentata come derivata e nessun test o
      modello statistico viene raccomandato (strategia HANDOFF_ONLY).
    """

    body = sentence.text if text is None else text
    resolved: list[SafeMethodsRecordEntry] = []
    for ref in sentence.claim_or_evidence_refs:
        entry = record.resolve(ref)
        if entry is None:
            raise ValueError(f"unresolved reference: {ref} is not in the provided record")
        resolved.append(entry)
    if sentence.knowledge_state is SafeMethodsKnowledgeState.PRESENT:
        for entry in resolved:
            if entry.knowledge_state in {
                SafeMethodsKnowledgeState.UNKNOWN,
                SafeMethodsKnowledgeState.NOT_REPORTED,
            }:
                raise ValueError(
                    f"reference {entry.ref} is {entry.knowledge_state.value} in the record; "
                    "a PRESENT sentence cannot assert it"
                )
    claims = _strip_visible_placeholders(body)
    required: list[tuple[str, SafeMethodsFactKind]] = []
    if _RANDOMISATION_CLAIM.search(claims):
        required.append(("randomisation", SafeMethodsFactKind.RANDOMISATION))
    if _BLINDING_CLAIM.search(claims):
        required.append(("blinding", SafeMethodsFactKind.BLINDING))
    if _INDEPENDENT_ASSIGNMENT_CLAIM.search(claims):
        required.append(("independently assigned", SafeMethodsFactKind.INDEPENDENT_ASSIGNMENT))
    if _states_count(body):
        required.append(("count", SafeMethodsFactKind.COUNT))
    for label, kind in required:
        if not any(
            entry.kind is kind and entry.knowledge_state is SafeMethodsKnowledgeState.PRESENT
            for entry in resolved
        ):
            raise ValueError(
                f"{label} claim is not confirmed by the record: cite a PRESENT {kind.value} fact"
            )
    if record.phase is SafeMethodsRecordPhase.PLANNED:
        if sentence.mode is SafeMethodsMode.EXECUTED:
            raise ValueError("cannot turn a PLANNED record into executed prose")
        if _EXECUTED_TENSE.search(claims):
            raise ValueError("cannot turn a PLANNED record into executed prose")
    if _EXPERIMENTAL_UNIT_AS_DERIVED.search(claims):
        raise ValueError(
            "cannot state the experimental unit as derived: the record holds declarations only"
        )
    if _TEST_RECOMMENDATION.search(claims):
        raise ValueError("cannot recommend a statistical test or model (HANDOFF_ONLY)")


def validate_no_strengthening(
    original: SafeMethodsSentence,
    edited_text: str,
    *,
    record: SafeMethodsRecord | None = None,
) -> None:
    """Reject edits that drop hedges or introduce forbidden strengthening."""

    _assert_sentence_contract(original)
    if _uses_determinate_as_praise(edited_text):
        raise ValueError("cannot use DETERMINATE as quality praise")
    lowered = edited_text.casefold()
    for label, pattern in _FORBIDDEN_PHRASES:
        if pattern.search(edited_text):
            raise ValueError(f"forbidden phrase: {label}")
    if (
        "independently assigned" in lowered
        or _INDEPENDENT_ASSIGNMENT_CLAIM.search(edited_text) is not None
    ) and original.knowledge_state is not SafeMethodsKnowledgeState.PRESENT:
        raise ValueError("forbidden phrase: independently assigned")
    if _N_EQUALS.search(edited_text) and not _has_count_claim_ref(original.claim_or_evidence_refs):
        raise ValueError("forbidden phrase: n =")
    for token, pattern in _HEDGE_PATTERNS:
        if pattern.search(original.text) and not pattern.search(edited_text):
            raise ValueError(f"removed hedge token: {token}")
    if "[" in original.text and "[" not in edited_text:
        raise ValueError("removed placeholder brackets")
    if "]" in original.text and "]" not in edited_text:
        raise ValueError("removed placeholder brackets")
    original_without_placeholders = _strip_visible_placeholders(original.text)
    edited_without_placeholders = _strip_visible_placeholders(edited_text)
    for label, pattern in _INVENTED_CLAIM_PATTERNS:
        invented = pattern.search(edited_without_placeholders) is not None
        already_there = pattern.search(original_without_placeholders) is not None
        if invented and not already_there:
            raise ValueError(f"invented {label}: the confirmed record does not state it")
    # Conteggi in lettere o cifre seguono la regola di "n =" (ref di conteggio).
    if _states_count(edited_text) and not _has_count_claim_ref(original.claim_or_evidence_refs):
        raise ValueError(_count_error(edited_text))
    if record is not None:
        validate_against_record(original, record, text=edited_text)


def draft_from_facts(
    *,
    planned: bool,
    assignment_known: bool,
    assignment_text: str | None,
    unit_text: str | None,
    unknown_fields: tuple[str, ...],
) -> tuple[SafeMethodsSentence, ...]:
    """Deterministic sentence draft. Unknown assignment stays a placeholder."""

    sentences: list[SafeMethodsSentence] = []
    known_mode = SafeMethodsMode.PLANNED if planned else SafeMethodsMode.EXECUTED
    tense = "Planned" if planned else "Executed"
    unit = _optional_text(unit_text)
    assignment = _optional_text(assignment_text)
    unknowns = _normalize_unknown_fields(unknown_fields)

    if unit is not None:
        sentences.append(
            SafeMethodsSentence(
                sentence_id="sm-unit",
                mode=known_mode,
                text=_as_sentence(f"{tense} experimental unit: {unit}"),
                claim_or_evidence_refs=("fact:unit",),
                knowledge_state=SafeMethodsKnowledgeState.PRESENT,
            )
        )

    if assignment_known:
        if assignment is None:
            raise ValueError("assignment_text is required when assignment_known is True")
        sentences.append(
            SafeMethodsSentence(
                sentence_id="sm-assignment",
                mode=known_mode,
                text=_as_sentence(f"{tense} assignment: {assignment}"),
                claim_or_evidence_refs=("fact:assignment",),
                knowledge_state=SafeMethodsKnowledgeState.PRESENT,
            )
        )
    else:
        sentences.append(
            SafeMethodsSentence(
                sentence_id="sm-assignment",
                mode=SafeMethodsMode.UNKNOWN_PLACEHOLDER,
                text=ASSIGNMENT_PLACEHOLDER,
                claim_or_evidence_refs=(),
                knowledge_state=SafeMethodsKnowledgeState.UNKNOWN,
            )
        )

    emitted = {ASSIGNMENT_MECHANISM_FIELD.casefold()} if not assignment_known else set()
    unknown_index = 0
    for field in unknowns:
        key = field.casefold()
        if key in emitted:
            continue
        unknown_index += 1
        emitted.add(key)
        sentences.append(
            SafeMethodsSentence(
                sentence_id=f"sm-unknown-{unknown_index:03d}",
                mode=SafeMethodsMode.UNKNOWN_PLACEHOLDER,
                text=f"[UNKNOWN: {field}]",
                claim_or_evidence_refs=(),
                knowledge_state=SafeMethodsKnowledgeState.UNKNOWN,
            )
        )

    if any(item.mode is SafeMethodsMode.UNKNOWN_PLACEHOLDER for item in sentences):
        sentences.append(
            SafeMethodsSentence(
                sentence_id="sm-conditional",
                mode=SafeMethodsMode.CONDITIONAL,
                text=(
                    "The draft remains incomplete if those fields stay UNKNOWN "
                    "unless they are reported."
                ),
                claim_or_evidence_refs=("fact:unknown-fields",),
                knowledge_state=SafeMethodsKnowledgeState.UNKNOWN,
            )
        )

    return tuple(sentences)


def _assert_sentence_contract(sentence: SafeMethodsSentence) -> None:
    if not sentence.claim_or_evidence_refs and sentence.mode is not (
        SafeMethodsMode.UNKNOWN_PLACEHOLDER
    ):
        raise ValueError("claim_or_evidence_refs may be empty only for UNKNOWN_PLACEHOLDER")
    unknown_or_unreported = sentence.knowledge_state in {
        SafeMethodsKnowledgeState.UNKNOWN,
        SafeMethodsKnowledgeState.NOT_REPORTED,
    }
    if unknown_or_unreported and not sentence.uncertainty_preserved:
        raise ValueError("UNKNOWN/NOT_REPORTED sentences must preserve the uncertainty flag")
    if not sentence.uncertainty_preserved and (
        unknown_or_unreported or sentence.mode is SafeMethodsMode.UNKNOWN_PLACEHOLDER
    ):
        raise ValueError("uncertainty_preserved=False requires a PRESENT, non-placeholder sentence")
    if sentence.mode is SafeMethodsMode.USER_EDITED_WITH_DIFF:
        if not sentence.user_edit_diff:
            raise ValueError("USER_EDITED_WITH_DIFF requires an explicit user_edit_diff")
        if not sentence.approver:
            raise ValueError("USER_EDITED_WITH_DIFF requires an approver for the edit event")
    elif sentence.user_edit_diff is not None:
        raise ValueError("user_edit_diff is allowed only on USER_EDITED_WITH_DIFF sentences")
    if (sentence.user_edit_diff is not None) != (sentence.approver is not None):
        raise ValueError("approver and user_edit_diff must be provided together")
    if _uses_determinate_as_praise(sentence.text):
        raise ValueError("cannot use DETERMINATE as quality praise")
    lowered = sentence.text.casefold()
    for label, pattern in _FORBIDDEN_PHRASES:
        if pattern.search(sentence.text):
            raise ValueError(f"forbidden phrase: {label}")
    if _states_count(sentence.text) and not _has_count_claim_ref(sentence.claim_or_evidence_refs):
        raise ValueError(_count_error(sentence.text))
    if unknown_or_unreported and sentence.mode is SafeMethodsMode.EXECUTED:
        raise ValueError("cannot turn UNKNOWN/NOT_REPORTED into assertive executed prose")
    if unknown_or_unreported and _is_assertive_executed_prose(sentence.text):
        raise ValueError("cannot turn UNKNOWN/NOT_REPORTED into assertive executed prose")
    if sentence.knowledge_state is not SafeMethodsKnowledgeState.PRESENT and (
        "independently assigned" in lowered
        or _INDEPENDENT_ASSIGNMENT_CLAIM.search(sentence.text) is not None
    ):
        raise ValueError("forbidden phrase: independently assigned")
    if sentence.mode is SafeMethodsMode.UNKNOWN_PLACEHOLDER and (
        _VISIBLE_PLACEHOLDER.search(sentence.text) is None
    ):
        raise ValueError("UNKNOWN_PLACEHOLDER text must remain a visible placeholder")


def _is_assertive_executed_prose(text: str) -> bool:
    """Assertive allocation prose outside visible placeholders.

    I placeholder vengono rimossi prima del controllo: un placeholder altrove
    nella frase non rende accettabile "Dams were randomised".
    """

    claims = _strip_visible_placeholders(text)
    if _INDEPENDENT_ASSIGNMENT_CLAIM.search(claims) is not None:
        return True
    return any(
        pattern.search(claims) is not None
        for pattern in (
            _ASSERTIVE_ASSIGNMENT,
            _ASSERTIVE_ALLOCATION,
            _RANDOMISATION_CLAIM,
            _BLINDING_CLAIM,
        )
    )


def _states_count(text: str) -> bool:
    """``n =`` or a count of units in words or digits ("ten dams", "4 dams")."""

    if _N_EQUALS.search(text) is not None:
        return True
    return _COUNT_EXPRESSION.search(_strip_visible_placeholders(text)) is not None


def _count_error(text: str) -> str:
    if _N_EQUALS.search(text) is not None:
        return "forbidden phrase: n ="
    match = _COUNT_EXPRESSION.search(_strip_visible_placeholders(text))
    stated = match.group(0) if match is not None else "count"
    return f"forbidden phrase: n = (count '{stated}' stated without a count reference)"


def _strip_visible_placeholders(text: str) -> str:
    """Remove visible placeholders so declared unknowns never count as claims."""

    return _VISIBLE_PLACEHOLDER.sub(" ", text)


def _uses_determinate_as_praise(text: str) -> bool:
    if "DETERMINATE" not in text:
        return False
    return _PRAISE.search(text) is not None


def _has_count_claim_ref(refs: tuple[str, ...]) -> bool:
    return any(_COUNT_REF_SEGMENT.search(ref) is not None for ref in refs)


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _normalize_unknown_fields(fields: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for field in fields:
        stripped = field.strip()
        if not stripped:
            continue
        key = stripped.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(stripped)
    return tuple(ordered)


def _as_sentence(text: str) -> str:
    body = " ".join(text.split())
    if not body.endswith((".", "!", "?")):
        return f"{body}."
    return body


__all__ = [
    "ASSIGNMENT_PLACEHOLDER",
    "SafeMethodsFactKind",
    "SafeMethodsKnowledgeState",
    "SafeMethodsMode",
    "SafeMethodsRecord",
    "SafeMethodsRecordEntry",
    "SafeMethodsRecordPhase",
    "SafeMethodsSentence",
    "draft_from_facts",
    "render_safe_methods",
    "validate_against_record",
    "validate_no_strengthening",
]
