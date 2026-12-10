"""Bozza Methods prospettica, strutturata e sicura (Appendice AN).

Ogni frase passa da :mod:`ntruth.reporting.safe_methods` con un record
esplicito: i riferimenti si risolvono contro il record o la frase fallisce.
Il testo dichiarato dall'utente che contiene affermazioni non supportate dal
record (conteggi senza ref, randomizzazione, blinding, prosa eseguita, test
statistici) non viene copiato: resta un placeholder visibile e una lacuna.

La bozza non deriva l'unita sperimentale, non usa "biological replicates" ne
"validated design", non trasforma il pianificato in eseguito e non raccomanda
test o modelli (strategia HANDOFF_ONLY).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final, Literal

from pydantic import Field, ValidationError

from ntruth.reporting.safe_methods import (
    SafeMethodsFactKind,
    SafeMethodsKnowledgeState,
    SafeMethodsMode,
    SafeMethodsRecord,
    SafeMethodsRecordEntry,
    SafeMethodsRecordPhase,
    SafeMethodsSentence,
    render_safe_methods,
    validate_against_record,
)
from ntruth.schemas.core import FrozenModel

MethodsLanguage = Literal["en", "it"]

DESIGN_REF: Final = "fact:design"
HANDOFF_REF: Final = "handoff:statistical-strategy"
SCOPE_REF: Final = "scope:derivation-lane"
UNITS_DECLARED_REF: Final = "fact:units-declared"
COUNTS_PLANNED_REF: Final = "fact:counts-planned"


class MethodsUnitRole(StrEnum):
    ALLOCATION = "allocation"
    APPLICATION = "application"
    EXPOSURE = "exposure"
    MEASURED_ON = "measured_on"
    CANDIDATE = "candidate"
    BIOLOGICAL_SOURCE = "biological_source"
    PLANNED_COUNT = "planned_count"
    HOUSING = "housing"


_ROLE_LABELS: Final[dict[MethodsUnitRole, tuple[str, str]]] = {
    MethodsUnitRole.ALLOCATION: ("Allocation unit", "Unità di allocazione"),
    MethodsUnitRole.APPLICATION: ("Application unit", "Unità di applicazione"),
    MethodsUnitRole.EXPOSURE: ("Exposure unit", "Unità di esposizione"),
    MethodsUnitRole.MEASURED_ON: ("Measured-on unit", "Unità su cui si misura"),
    MethodsUnitRole.CANDIDATE: ("Candidate unit", "Unità candidata"),
    MethodsUnitRole.BIOLOGICAL_SOURCE: ("Biological source unit", "Unità di sorgente biologica"),
    MethodsUnitRole.PLANNED_COUNT: ("Planned counting unit", "Unità di conteggio pianificata"),
    MethodsUnitRole.HOUSING: ("Housing unit", "Unità di stabulazione"),
}


class MethodsDeclaredText(FrozenModel):
    """Testo dichiarato dal ricercatore; ``text=None`` lo rende una lacuna visibile."""

    key: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.:-]+$")
    label_en: str = Field(min_length=1)
    label_it: str = Field(min_length=1)
    text: str | None = None


class MethodsUnit(FrozenModel):
    """Unita dichiarata per un ruolo; mai derivata da questa bozza."""

    role: MethodsUnitRole
    unit_type: str | None = None
    nested_in: str | None = None
    ids: tuple[str, ...] = ()


class MethodsPlannedCount(FrozenModel):
    """Conteggio pianificato con il suo ref nel registro dei conteggi."""

    count_ref: str = Field(min_length=1)
    group_id: str = Field(min_length=1)
    factor_level: str | None = None
    cohort_id: str | None = None
    count: int = Field(ge=1)
    unit_type: str | None = None
    per_unit: str | None = None


class MethodsCitation(FrozenModel):
    """Frase gia composta dal chiamante con i fatti che cita (es. piano di potenza)."""

    text_en: str = Field(min_length=1)
    text_it: str = Field(min_length=1)
    facts: tuple[SafeMethodsRecordEntry, ...] = Field(min_length=1)
    label_en: str = Field(min_length=1)
    label_it: str = Field(min_length=1)


class ProspectiveMethodsPlan(FrozenModel):
    """Input strutturato della bozza: solo dichiarazioni del ricercatore."""

    context_en: str = Field(min_length=1)
    context_it: str = Field(min_length=1)
    factor_id: str = Field(min_length=1)
    factor_levels: tuple[str, ...] = Field(min_length=2)
    contrast_id: str | None = None
    endpoint_id: str = Field(min_length=1)
    timepoint_id: str = Field(min_length=1)
    source_texts: tuple[MethodsDeclaredText, ...] = ()
    units: tuple[MethodsUnit, ...] = ()
    nesting_en: str | None = None
    nesting_it: str | None = None
    unit_details: tuple[MethodsDeclaredText, ...] = ()
    randomisation: MethodsCitation | None = None
    blinding: MethodsCitation | None = None
    planned_counts: tuple[MethodsPlannedCount, ...] = ()
    nested_counts: tuple[MethodsPlannedCount, ...] = ()
    sample_size: tuple[MethodsCitation, ...] = ()
    extra_gaps: tuple[tuple[str, str], ...] = ()
    # Frase d'apertura delle unita; None usa il testo standard (lane di derivazione).
    units_intro_en: str | None = None
    units_intro_it: str | None = None
    scope_en: str = Field(min_length=1)
    scope_it: str = Field(min_length=1)


class SafeMethodsDraftSection(FrozenModel):
    section_id: str
    heading: str
    sentences: tuple[SafeMethodsSentence, ...]
    text: str


class SafeMethodsDraft(FrozenModel):
    """Bozza resa: sezioni, record usato per risolvere i ref e testi trattenuti."""

    language: MethodsLanguage
    record: SafeMethodsRecord
    sections: tuple[SafeMethodsDraftSection, ...]
    withheld: tuple[str, ...] = ()
    markdown: str


_SECTION_HEADINGS: Final[dict[str, tuple[str, str]]] = {
    "design": ("Design and factor", "Disegno e fattore"),
    "levels": ("Levels", "Livelli"),
    "units": ("Units and nesting", "Unità e annidamento"),
    "randomisation": ("Randomisation and allocation", "Randomizzazione e allocazione"),
    "blinding": ("Blinding", "Cecità (blinding)"),
    "counts": ("Planned counts", "Conteggi pianificati"),
    "sample_size": ("Sample size justification", "Giustificazione della numerosità"),
    "handoff": ("Statistical hand-off", "Passaggio al biostatistico"),
    "gaps": ("Open gaps", "Lacune aperte"),
}

_TITLE: Final = ("# Prospective Methods draft", "# Bozza prospettica dei Metodi")


class _Assembler:
    """Costruisce frasi verificate contro il record; il fallback e un placeholder."""

    def __init__(self, language: MethodsLanguage) -> None:
        self.language = language
        self.entries: dict[str, SafeMethodsRecordEntry] = {}
        self.sections: dict[str, list[SafeMethodsSentence]] = {}
        self.withheld: list[str] = []
        self._counter = 0

    def t(self, en: str, it: str) -> str:
        return en if self.language == "en" else it

    def fact(
        self,
        ref: str,
        kind: SafeMethodsFactKind = SafeMethodsFactKind.GENERIC,
        state: SafeMethodsKnowledgeState = SafeMethodsKnowledgeState.PRESENT,
    ) -> SafeMethodsRecordEntry:
        entry = SafeMethodsRecordEntry(ref=ref, knowledge_state=state, kind=kind)
        existing = self.entries.get(entry.ref)
        if existing is not None and existing != entry:
            raise ValueError(f"conflicting record facts for {entry.ref}")
        self.entries[entry.ref] = entry
        return entry

    def _next_id(self, section: str) -> str:
        self._counter += 1
        return f"md-{section}-{self._counter:03d}"

    def placeholder(self, section: str, label: str) -> None:
        self.sections.setdefault(section, []).append(
            SafeMethodsSentence(
                sentence_id=self._next_id(section),
                mode=SafeMethodsMode.UNKNOWN_PLACEHOLDER,
                text=f"[NOT_REPORTED: {_placeholder_label(label)}]",
                claim_or_evidence_refs=(),
                knowledge_state=SafeMethodsKnowledgeState.NOT_REPORTED,
            )
        )

    def statement(
        self,
        section: str,
        text: str,
        facts: tuple[SafeMethodsRecordEntry, ...],
        *,
        withheld_label: str,
        mode: SafeMethodsMode = SafeMethodsMode.TEMPLATE_FROM_CONFIRMED_PLAN,
    ) -> None:
        """Aggiunge la frase se il contratto regge, altrimenti un placeholder visibile."""

        for entry in facts:
            self.fact(entry.ref, entry.kind, entry.knowledge_state)
        record = self.record()
        try:
            sentence = SafeMethodsSentence(
                sentence_id=self._next_id(section),
                mode=mode,
                text=_as_sentence(text),
                claim_or_evidence_refs=tuple(entry.ref for entry in facts),
                knowledge_state=SafeMethodsKnowledgeState.PRESENT,
            )
            validate_against_record(sentence, record)
        except (ValidationError, ValueError):
            self.withheld.append(withheld_label)
            self.placeholder(
                section,
                self.t(
                    f"{withheld_label}; the declared text is withheld because it states a "
                    "claim this record does not support",
                    f"{withheld_label}; il testo dichiarato è omesso perché contiene "
                    "un'affermazione non supportata dal record",
                ),
            )
            return
        self.sections.setdefault(section, []).append(sentence)

    def record(self) -> SafeMethodsRecord:
        return SafeMethodsRecord(
            phase=SafeMethodsRecordPhase.PLANNED,
            entries=tuple(self.entries.values()),
        )


def build_prospective_methods_draft(
    plan: ProspectiveMethodsPlan,
    *,
    language: MethodsLanguage = "en",
) -> SafeMethodsDraft:
    """Bozza multi-paragrafo, deterministica, resa solo tramite ``safe_methods``."""

    a = _Assembler(language)
    design = (a.fact(DESIGN_REF),)

    # Disegno e fattore.
    a.statement(
        "design",
        a.t(
            f"This draft restates a planned design from the {plan.context_en}; every "
            "statement below is planned, not executed",
            f"Questa bozza riporta un disegno pianificato da {plan.context_it}; ogni "
            "affermazione che segue è pianificata, non eseguita",
        ),
        design,
        withheld_label=a.t("design context", "contesto del disegno"),
    )
    a.statement(
        "design",
        a.t(
            f"Planned factor `{plan.factor_id}` is studied for endpoint "
            f"`{plan.endpoint_id}` at `{plan.timepoint_id}`",
            f"Il fattore pianificato `{plan.factor_id}` è studiato per l'endpoint "
            f"`{plan.endpoint_id}` al tempo `{plan.timepoint_id}`",
        ),
        design,
        withheld_label=a.t("factor and endpoint", "fattore ed endpoint"),
    )
    if plan.contrast_id:
        a.statement(
            "design",
            a.t(
                f"Planned contrast: `{plan.contrast_id}`",
                f"Contrasto pianificato: `{plan.contrast_id}`",
            ),
            design,
            withheld_label=a.t("contrast", "contrasto"),
        )
    for item in plan.source_texts:
        _declared_text(a, "design", item)

    # Livelli.
    a.statement(
        "levels",
        a.t(
            f"Levels of `{plan.factor_id}` declared by the researcher: "
            + "; ".join(plan.factor_levels),
            f"Livelli di `{plan.factor_id}` dichiarati dal ricercatore: "
            + "; ".join(plan.factor_levels),
        ),
        design,
        withheld_label=a.t("factor levels", "livelli del fattore"),
    )

    # Unita e annidamento: dichiarate, mai derivate.
    units_fact = (a.fact(UNITS_DECLARED_REF),)
    a.statement(
        "units",
        a.t(
            plan.units_intro_en
            or "Units below are declared by the researcher, not derived; experimental-unit "
            "identity is left to the derivation lane",
            plan.units_intro_it
            or "Le unità che seguono sono dichiarate dal ricercatore, non derivate; "
            "l'identità dell'unità sperimentale resta alla pipeline di derivazione",
        ),
        units_fact,
        withheld_label=a.t("unit declaration scope", "ambito delle unità dichiarate"),
    )
    for unit in plan.units:
        _declared_unit(a, unit)
    if plan.nesting_en and plan.nesting_it:
        a.statement(
            "units",
            a.t(
                f"Declared nesting: {plan.nesting_en}",
                f"Annidamento dichiarato: {plan.nesting_it}",
            ),
            (a.fact("fact:nesting"),),
            withheld_label=a.t("declared nesting", "annidamento dichiarato"),
        )
    else:
        a.placeholder("units", a.t("declared nesting of units", "annidamento delle unità"))
    for item in plan.unit_details:
        _declared_text(a, "units", item)

    # Randomizzazione e blinding: dichiarati o placeholder.
    _citation_or_gap(
        a,
        "randomisation",
        plan.randomisation,
        a.t(
            "randomisation method and allocation sequence",
            "metodo di randomizzazione e sequenza di allocazione",
        ),
    )
    _citation_or_gap(
        a,
        "blinding",
        plan.blinding,
        a.t(
            "blinding of caregivers, outcome assessors and analysts",
            "cecità di chi accudisce, di chi valuta gli esiti e di chi analizza",
        ),
    )

    # Conteggi pianificati con ref di conteggio.
    planned_fact = (a.fact(COUNTS_PLANNED_REF),)
    a.statement(
        "counts",
        a.t(
            "Counts below are planned counts only; each one cites its count record",
            "I conteggi che seguono sono solo pianificati; ciascuno cita il proprio "
            "record di conteggio",
        ),
        planned_fact,
        withheld_label=a.t("planned count scope", "ambito dei conteggi"),
    )
    if not plan.planned_counts:
        a.placeholder("counts", a.t("planned counts", "conteggi pianificati"))
    for count in plan.planned_counts:
        _planned_count(a, count, nested=False)
    for count in plan.nested_counts:
        _planned_count(a, count, nested=True)

    # Giustificazione della numerosita: solo candidate-only.
    if plan.sample_size:
        for citation in plan.sample_size:
            a.statement(
                "sample_size",
                a.t(citation.text_en, citation.text_it),
                citation.facts,
                withheld_label=a.t(citation.label_en, citation.label_it),
            )
    else:
        a.placeholder(
            "sample_size",
            a.t(
                "sample size justification; no power plan is linked to this draft",
                "giustificazione della numerosità; nessun piano di potenza è collegato",
            ),
        )

    # Passaggio neutro al biostatistico.
    a.statement(
        "handoff",
        a.t(
            "The statistical analysis strategy is handed off to a biostatistician; this "
            "draft names no test or model",
            "La strategia di analisi statistica passa a un biostatistico; questa bozza "
            "non nomina alcun test o modello",
        ),
        (a.fact(HANDOFF_REF),),
        withheld_label=a.t("statistical hand-off", "passaggio al biostatistico"),
    )

    # Lacune esplicite.
    for gap_en, gap_it in (
        ("exclusion criteria", "criteri di esclusione"),
        ("handling of attrition and missing data", "gestione di perdite e dati mancanti"),
        *plan.extra_gaps,
    ):
        a.placeholder("gaps", a.t(gap_en, gap_it))
    a.statement(
        "gaps",
        a.t(plan.scope_en, plan.scope_it),
        (a.fact(SCOPE_REF),),
        withheld_label=a.t("derivation scope", "ambito della derivazione"),
    )

    record = a.record()
    sections: list[SafeMethodsDraftSection] = []
    for section_id, (heading_en, heading_it) in _SECTION_HEADINGS.items():
        sentences = tuple(a.sections.get(section_id, ()))
        if not sentences:
            continue
        sections.append(
            SafeMethodsDraftSection(
                section_id=section_id,
                heading=a.t(heading_en, heading_it),
                sentences=sentences,
                text=render_safe_methods(sentences, record=record),
            )
        )
    title = a.t(*_TITLE)
    markdown = (
        title
        + "\n\n"
        + "\n\n".join(f"## {section.heading}\n\n{section.text}" for section in sections)
        + "\n"
    )
    return SafeMethodsDraft(
        language=language,
        record=record,
        sections=tuple(sections),
        withheld=tuple(a.withheld),
        markdown=markdown,
    )


def _declared_text(a: _Assembler, section: str, item: MethodsDeclaredText) -> None:
    label = a.t(item.label_en, item.label_it)
    if item.text is None or not item.text.strip():
        a.placeholder(section, label)
        return
    a.statement(
        section,
        a.t(
            f"{item.label_en} (declared by the researcher): {item.text.strip()}",
            f"{item.label_it} (dichiarazione del ricercatore): {item.text.strip()}",
        ),
        (a.fact(f"fact:{item.key}"),),
        withheld_label=label,
        mode=SafeMethodsMode.DESCRIPTIVE_RECORD_ONLY,
    )


def _declared_unit(a: _Assembler, unit: MethodsUnit) -> None:
    label_en, label_it = _ROLE_LABELS[unit.role]
    label = a.t(label_en, label_it)
    if unit.unit_type is None or not unit.unit_type.strip():
        a.placeholder("units", label.casefold() if a.language == "en" else label)
        return
    unit_type = unit.unit_type.strip()
    nested_en = f", nested in {unit.nested_in}" if unit.nested_in else ""
    nested_it = f", annidata in {unit.nested_in}" if unit.nested_in else ""
    ref = f"fact:unit-{unit.role.value}"
    a.statement(
        "units",
        a.t(
            f"{label_en} (declared, not derived): {unit_type}{nested_en}",
            f"{label_it} (dichiarata, non derivata): {unit_type}{nested_it}",
        ),
        (a.fact(ref),),
        withheld_label=label,
    )
    if unit.ids:
        a.statement(
            "units",
            a.t(
                f"{label_en} IDs (declared): " + ", ".join(unit.ids),
                f"ID {label_it.casefold()} (dichiarati): " + ", ".join(unit.ids),
            ),
            (a.fact(f"{ref}-ids"),),
            withheld_label=a.t(f"{label_en} IDs", f"ID {label_it.casefold()}"),
        )


def _citation_or_gap(
    a: _Assembler,
    section: str,
    citation: MethodsCitation | None,
    gap_label: str,
) -> None:
    if citation is None:
        a.placeholder(section, gap_label)
        return
    a.statement(
        section,
        a.t(citation.text_en, citation.text_it),
        citation.facts,
        withheld_label=a.t(citation.label_en, citation.label_it),
    )


def _planned_count(a: _Assembler, count: MethodsPlannedCount, *, nested: bool) -> None:
    count_fact = a.fact(count.count_ref, SafeMethodsFactKind.COUNT)
    unit_en = count.unit_type if count.unit_type else "[NOT_REPORTED: planned unit type]"
    unit_it = count.unit_type if count.unit_type else "[NOT_REPORTED: tipo di unità pianificata]"
    if nested:
        per = count.per_unit or "[NOT_REPORTED: enclosing unit]"
        text = a.t(
            f"Planned measurements `{count.group_id}`: n = {count.count} per {per} "
            f"(counting unit: {unit_en}; nested within {per}, not additional allocation "
            "units)",
            f"Misure pianificate `{count.group_id}`: n = {count.count} per {per} "
            f"(unità di conteggio: {unit_it}; annidate in {per}, non unità di allocazione "
            "aggiuntive)",
        )
    else:
        level_en = f"level {count.factor_level}" if count.factor_level else "level"
        level_it = f"livello {count.factor_level}" if count.factor_level else "livello"
        cohort_en = count.cohort_id or "[NOT_REPORTED: cohort]"
        cohort_it = count.cohort_id or "[NOT_REPORTED: coorte]"
        text = a.t(
            f"Group `{count.group_id}` ({level_en}, cohort {cohort_en}): planned "
            f"n = {count.count} (counting unit: {unit_en})",
            f"Gruppo `{count.group_id}` ({level_it}, coorte {cohort_it}): n = {count.count} "
            f"pianificato (unità di conteggio: {unit_it})",
        )
    a.statement(
        "counts",
        text,
        (count_fact,),
        withheld_label=a.t(f"planned count {count.group_id}", f"conteggio {count.group_id}"),
    )


def _placeholder_label(label: str) -> str:
    """Le etichette dei placeholder non possono chiudere la parentesi in anticipo."""

    cleaned = " ".join(label.replace("[", "(").replace("]", ")").split())
    return cleaned or "field"


def _as_sentence(text: str) -> str:
    body = " ".join(text.split())
    if not body.endswith((".", "!", "?")):
        return f"{body}."
    return body


__all__ = [
    "COUNTS_PLANNED_REF",
    "DESIGN_REF",
    "HANDOFF_REF",
    "SCOPE_REF",
    "UNITS_DECLARED_REF",
    "MethodsCitation",
    "MethodsDeclaredText",
    "MethodsLanguage",
    "MethodsPlannedCount",
    "MethodsUnit",
    "MethodsUnitRole",
    "ProspectiveMethodsPlan",
    "SafeMethodsDraft",
    "SafeMethodsDraftSection",
    "build_prospective_methods_draft",
]
