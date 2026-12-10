"""Strumento di pianificazione in vivo, fuori dalla pipeline di derivazione.

Tre template:

- ``animal_individual`` (a): ogni animale e allocato individualmente;
- ``dam_litter`` (b): la madre e trattata, i cuccioli sono misurati; la madre
  (con la sua nidiata) e l'unita di allocazione, i cuccioli non sono mai
  randomizzati individualmente;
- ``cage_level`` (c): il trattamento e somministrato alla gabbia.

Produce unita e annidamento DICHIARATI dal ricercatore con la scelta del
template (mai derivati), un sample sheet CSV, una lista di randomizzazione
riproducibile (seme registrato, ``random.Random(seed)``), una bozza Methods
resa tramite :mod:`ntruth.reporting.safe_methods` e, se fornito, il
collegamento a un piano di potenza candidate-only.

La pipeline di derivazione non supporta ancora profili in vivo: ogni output
dichiara ``scientific_validation_status = not_performed`` e nessun dato viene
inviato al compilatore D0 prospettico.
"""

from __future__ import annotations

import csv
import io
import random
import re
import secrets
import sys
from enum import StrEnum
from typing import Any, Final, Literal, Self

from pydantic import Field, JsonValue, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from ntruth.ingest.safety import neutralize_formula
from ntruth.reporting.methods_draft import (
    MethodsCitation,
    MethodsDeclaredText,
    MethodsPlannedCount,
    MethodsUnit,
    MethodsUnitRole,
    ProspectiveMethodsPlan,
    build_prospective_methods_draft,
)
from ntruth.reporting.safe_methods import (
    SafeMethodsFactKind,
    SafeMethodsKnowledgeState,
    SafeMethodsRecord,
    SafeMethodsRecordEntry,
    SafeMethodsSentence,
)
from ntruth.schemas.core import FrozenModel, NTruthModel, content_checksum, stable_id

IN_VIVO_PLAN_CONTRACT: Final = "NTRUTH_IN_VIVO_PLANNING_AID"
IN_VIVO_PLAN_CONTRACT_VERSION: Final = "0.1.0"
IN_VIVO_SAMPLE_SHEET_COLUMNS: Final[tuple[str, ...]] = (
    "animal_id",
    "dam_id",
    "litter_id",
    "cage_id",
    "sex",
    "cohort_id",
    "allocation_unit_id",
    "factor_level",
    "endpoint_id",
    "timepoint_id",
    "lifecycle_status",
    "exclusion_reason",
)
MAX_IN_VIVO_ALLOCATION_UNITS: Final = 5_000
MAX_IN_VIVO_SAMPLE_SHEET_ROWS: Final = 100_000
RANDOMISATION_ALGORITHM: Final = "stratified_equal_allocation_shuffle_v1"
RANDOMISATION_RNG: Final = "python_random.Random_MT19937"

DECLARED_LABEL_EN: Final = "declared by the researcher, not derived"
DECLARED_LABEL_IT: Final = "dichiarate dal ricercatore, non derivate"
DERIVATION_LANE_STATEMENT_EN: Final = (
    "The derivation lane does not yet support in-vivo profiles: this plan is not sent "
    "to it, and experimental-unit identity, independence and design adequacy are not "
    "derived here. Scientific validation status: not_performed."
)
DERIVATION_LANE_STATEMENT_IT: Final = (
    "La pipeline di derivazione non supporta ancora profili in vivo: questo piano non "
    "le viene inviato e identità dell'unità sperimentale, indipendenza e adeguatezza "
    "del disegno non sono derivate qui. Stato della validazione scientifica: "
    "not_performed."
)
_PROHIBITED_OUTPUTS: Final[tuple[str, ...]] = (
    "experimental_unit_derivation",
    "statistical_test_selection",
    "model_formula",
    "scientific_validity_certification",
)


class InVivoTemplateId(StrEnum):
    ANIMAL_INDIVIDUAL = "animal_individual"
    DAM_LITTER = "dam_litter"
    CAGE_LEVEL = "cage_level"


class InVivoBlockingFactor(StrEnum):
    COHORT = "cohort"
    SEX = "sex"


class InVivoSex(StrEnum):
    F = "F"
    M = "M"


class InVivoPlanError(ValueError):
    """Errore bilingue del piano in vivo, con codice stabile per API e CLI."""

    def __init__(self, code: str, message_it: str, message_en: str) -> None:
        self.code = code
        self.message_it = message_it
        self.message_en = message_en
        super().__init__(f"{message_it} / {message_en}")

    def detail(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message_it": self.message_it,
            "message_en": self.message_en,
        }


class _TemplateSpec(FrozenModel):
    letter: str
    title_en: str
    title_it: str
    allocation: tuple[str, str]
    application: tuple[str, str]
    exposure: tuple[str, str] | None
    measured_on: tuple[str, str]
    measured_nested_in: tuple[str, str] | None
    housing: tuple[str, str] | None
    nesting: tuple[str, str]
    allocation_synonyms: frozenset[str]


_TEMPLATES: Final[dict[InVivoTemplateId, _TemplateSpec]] = {
    InVivoTemplateId.ANIMAL_INDIVIDUAL: _TemplateSpec(
        letter="a",
        title_en="(a) animal allocated individually",
        title_it="(a) animale allocato individualmente",
        allocation=("animal", "animale"),
        application=("animal", "animale"),
        exposure=None,
        measured_on=("animal", "animale"),
        measured_nested_in=None,
        housing=None,
        nesting=(
            "animal; housing above the animal is not declared",
            "animale; la stabulazione sopra l'animale non è dichiarata",
        ),
        allocation_synonyms=frozenset(
            {"animal", "animals", "mouse", "mice", "rat", "rats", "subject", "subjects"}
            | {"animale", "animali", "topo", "topi", "ratto", "ratti"}
        ),
    ),
    InVivoTemplateId.DAM_LITTER: _TemplateSpec(
        letter="b",
        title_en="(b) dam treated, pups measured",
        title_it="(b) madre trattata, cuccioli misurati",
        allocation=("dam", "madre"),
        application=("dam", "madre"),
        exposure=("litter, via the dam", "nidiata, tramite la madre"),
        measured_on=("pup", "cucciolo"),
        measured_nested_in=("litter within dam", "nidiata nella madre"),
        housing=None,
        nesting=("pup within litter within dam", "cucciolo nella nidiata nella madre"),
        allocation_synonyms=frozenset(
            {"dam", "dams", "litter", "litters", "madre", "madri", "nidiata", "nidiate"}
        ),
    ),
    InVivoTemplateId.CAGE_LEVEL: _TemplateSpec(
        letter="c",
        title_en="(c) cage-level treatment",
        title_it="(c) trattamento a livello di gabbia",
        allocation=("cage", "gabbia"),
        application=("cage", "gabbia"),
        exposure=("cage", "gabbia"),
        measured_on=("animal", "animale"),
        measured_nested_in=("cage", "gabbia"),
        housing=("cage", "gabbia"),
        nesting=("animal within cage", "animale nella gabbia"),
        allocation_synonyms=frozenset({"cage", "cages", "pen", "pens", "gabbia", "gabbie"}),
    ),
}


class InVivoPlanRequest(NTruthModel):
    """Dichiarazioni del ricercatore per un piano in vivo; nessun campo e inferito."""

    template_id: InVivoTemplateId
    title: str = Field(min_length=1, max_length=200)
    species_strain: str | None = Field(default=None, max_length=300)
    factor_id: str = Field(min_length=1, max_length=100)
    factor_levels: tuple[str, ...] = Field(min_length=2, max_length=20)
    endpoint_id: str = Field(min_length=1, max_length=100)
    timepoint_id: str = Field(min_length=1, max_length=100)
    allocation_units_per_level: int = Field(ge=1, le=1_000)
    pups_per_litter: int | None = Field(default=None, ge=1, le=50)
    animals_per_cage: int | None = Field(default=None, ge=1, le=50)
    cohort_ids: tuple[str, ...] = Field(default=(), max_length=50)
    sexes: tuple[InVivoSex, ...] = Field(default=(), max_length=2)
    block_by: tuple[InVivoBlockingFactor, ...] = Field(default=(), max_length=2)
    seed: int | None = Field(default=None, ge=0, lt=2**63)
    blinding: str | None = Field(default=None, max_length=1_000)
    power_plan: dict[str, JsonValue] | None = None
    subsampling: dict[str, JsonValue] | None = None
    language: Literal["en", "it"] = "en"

    @field_validator(
        "title",
        "species_strain",
        "factor_id",
        "endpoint_id",
        "timepoint_id",
        "blinding",
        mode="before",
    )
    @classmethod
    def _strip(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator("factor_levels", "cohort_ids", mode="before")
    @classmethod
    def _strip_items(cls, value: object) -> object:
        if isinstance(value, (list, tuple)):
            return tuple(item.strip() if isinstance(item, str) else item for item in value)
        return value

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        _require(
            all(self.factor_levels) and all(self.cohort_ids),
            "blank_identifier",
            "livelli e coorti non possono essere vuoti",
            "levels and cohorts must be non-blank",
        )
        _require(
            len({level.casefold() for level in self.factor_levels}) == len(self.factor_levels),
            "duplicate_levels",
            "i livelli del fattore devono essere distinti",
            "factor levels must be distinct",
        )
        _require(
            len(set(self.cohort_ids)) == len(self.cohort_ids)
            and len(set(self.sexes)) == len(self.sexes)
            and len(set(self.block_by)) == len(self.block_by),
            "duplicate_strata",
            "coorti, sessi e fattori di blocco non possono ripetersi",
            "cohorts, sexes and blocking factors must not repeat",
        )
        template = self.template_id
        _require(
            (self.pups_per_litter is not None) == (template is InVivoTemplateId.DAM_LITTER),
            "pups_per_litter_template",
            "pups_per_litter è richiesto solo (e sempre) dal template (b) dam_litter",
            "pups_per_litter is required by, and only by, template (b) dam_litter",
        )
        _require(
            (self.animals_per_cage is not None) == (template is InVivoTemplateId.CAGE_LEVEL),
            "animals_per_cage_template",
            "animals_per_cage è richiesto solo (e sempre) dal template (c) cage_level",
            "animals_per_cage is required by, and only by, template (c) cage_level",
        )
        _require(
            template is not InVivoTemplateId.DAM_LITTER or not self.sexes,
            "dam_litter_sex",
            "nel template (b) l'unità di allocazione è la madre: il sesso dei cuccioli si "
            "registra alla nascita nel sample sheet, non nella lista di allocazione",
            "in template (b) the allocation unit is the dam: record pup sex at birth in "
            "the sample sheet, not in the allocation list",
        )
        _require(
            InVivoBlockingFactor.COHORT not in self.block_by or bool(self.cohort_ids),
            "block_by_cohort_without_cohorts",
            "il blocco per coorte richiede cohort_ids",
            "blocking by cohort requires cohort_ids",
        )
        _require(
            InVivoBlockingFactor.SEX not in self.block_by or bool(self.sexes),
            "block_by_sex_without_sexes",
            "il blocco per sesso richiede sexes",
            "blocking by sex requires sexes",
        )
        levels = len(self.factor_levels)
        total = self.allocation_units_per_level * levels
        _require(
            total <= MAX_IN_VIVO_ALLOCATION_UNITS,
            "too_many_allocation_units",
            f"oltre {MAX_IN_VIVO_ALLOCATION_UNITS} unità di allocazione (limite operativo)",
            f"more than {MAX_IN_VIVO_ALLOCATION_UNITS} allocation units (operational limit)",
        )
        per_unit = self.pups_per_litter or self.animals_per_cage or 1
        _require(
            total * per_unit <= MAX_IN_VIVO_SAMPLE_SHEET_ROWS,
            "too_many_rows",
            f"oltre {MAX_IN_VIVO_SAMPLE_SHEET_ROWS} righe nel sample sheet (limite operativo)",
            f"more than {MAX_IN_VIVO_SAMPLE_SHEET_ROWS} sample-sheet rows (operational limit)",
        )
        cells = max(1, len(self.cohort_ids)) * max(1, len(self.sexes))
        _require(
            total % cells == 0,
            "uneven_cells",
            f"le {total} unità di allocazione non si dividono in parti uguali tra le "
            f"{cells} combinazioni coorte x sesso",
            f"the {total} allocation units do not split evenly across the {cells} "
            "cohort x sex cells",
        )
        strata = (len(self.cohort_ids) if InVivoBlockingFactor.COHORT in self.block_by else 1) * (
            len(self.sexes) if InVivoBlockingFactor.SEX in self.block_by else 1
        )
        _require(
            self.allocation_units_per_level % strata == 0,
            "unbalanced_strata",
            f"allocation_units_per_level ({self.allocation_units_per_level}) deve essere "
            f"multiplo del numero di strati ({strata}) per un'allocazione bilanciata",
            f"allocation_units_per_level ({self.allocation_units_per_level}) must be a "
            f"multiple of the number of strata ({strata}) for balanced allocation",
        )
        _require(
            self.power_plan is None or self.subsampling is None,
            "power_link_ambiguous",
            "collegare un solo risultato di potenza: power_plan oppure subsampling",
            "link one power result only: power_plan or subsampling",
        )
        return self


def _require(condition: bool, code: str, message_it: str, message_en: str) -> None:
    """Errore di validazione con tipo stabile (``code``) e messaggi IT/EN nel contesto."""

    if not condition:
        raise PydanticCustomError(
            code,
            f"{message_it} / {message_en}",
            {"message_it": message_it, "message_en": message_en},
        )


class InVivoDeclaredUnits(FrozenModel):
    """Unita e annidamento dichiarati con la scelta del template, mai derivati."""

    template_id: InVivoTemplateId
    status: Literal["DECLARED_NOT_DERIVED"] = "DECLARED_NOT_DERIVED"
    status_label_en: str = DECLARED_LABEL_EN
    status_label_it: str = DECLARED_LABEL_IT
    allocation_unit: str
    application_unit: str
    exposure_unit: str | None
    measured_on_unit: str
    housing_unit: str | None
    nesting_en: str
    nesting_it: str
    scientific_validation_status: Literal["not_performed"] = "not_performed"


class InVivoAllocationEntry(FrozenModel):
    sequence: int = Field(ge=1)
    allocation_unit_id: str
    stratum: str
    cohort_id: str | None = None
    sex: InVivoSex | None = None
    factor_level: str


class InVivoRandomisationList(FrozenModel):
    """Lista riproducibile: stesso seme e stesse dichiarazioni, stessa lista."""

    list_id: str
    seed: int = Field(ge=0)
    seed_source: Literal["researcher", "secrets.randbits(63)"]
    algorithm: Literal["stratified_equal_allocation_shuffle_v1"] = RANDOMISATION_ALGORITHM
    algorithm_description: str
    rng: Literal["python_random.Random_MT19937"] = RANDOMISATION_RNG
    python_version: str
    allocation_unit: str
    blocked_by: tuple[InVivoBlockingFactor, ...]
    entries: tuple[InVivoAllocationEntry, ...]
    scientific_validation_status: Literal["not_performed"] = "not_performed"


class InVivoWarning(FrozenModel):
    code: str
    message_en: str
    message_it: str


class InVivoPowerLink(FrozenModel):
    """Collegamento candidate-only a un piano di potenza o di sottocampionamento."""

    kind: Literal["power_plan", "subsampling"]
    status: Literal["LINKED", "BLOCKED"]
    candidate_only: Literal[True] = True
    plan_id: str | None = None
    counted_unit: str | None = None
    required_per_group: tuple[int, ...] = ()
    blocked_code: str | None = None
    blocked_message: str | None = None
    result: dict[str, JsonValue] | None = None
    strategy: Literal["HANDOFF_ONLY"] = "HANDOFF_ONLY"
    scientific_validation_status: Literal["not_performed"] = "not_performed"


class InVivoPlanResult(FrozenModel):
    contract: Literal["NTRUTH_IN_VIVO_PLANNING_AID"] = IN_VIVO_PLAN_CONTRACT
    contract_version: Literal["0.1.0"] = IN_VIVO_PLAN_CONTRACT_VERSION
    plan_id: str
    template_id: InVivoTemplateId
    title: str
    language: Literal["en", "it"]
    declared_units: InVivoDeclaredUnits
    sample_sheet_columns: tuple[str, ...] = IN_VIVO_SAMPLE_SHEET_COLUMNS
    sample_sheet_csv: str
    randomisation: InVivoRandomisationList
    methods_draft: str
    methods_sentences: tuple[SafeMethodsSentence, ...]
    methods_record: SafeMethodsRecord
    methods_withheld: tuple[str, ...] = ()
    power_link: InVivoPowerLink | None = None
    warnings: tuple[InVivoWarning, ...] = ()
    derivation_lane_status: Literal["NOT_SUPPORTED_FOR_IN_VIVO_PROFILES"] = (
        "NOT_SUPPORTED_FOR_IN_VIVO_PROFILES"
    )
    derivation_lane_statement_en: str = DERIVATION_LANE_STATEMENT_EN
    derivation_lane_statement_it: str = DERIVATION_LANE_STATEMENT_IT
    scientific_validation_status: Literal["not_performed"] = "not_performed"
    strategy: Literal["HANDOFF_ONLY"] = "HANDOFF_ONLY"
    prohibited_outputs: tuple[str, ...] = _PROHIBITED_OUTPUTS


class _Cell(FrozenModel):
    cohort_id: str | None
    sex: InVivoSex | None


def build_in_vivo_plan(request: InVivoPlanRequest) -> InVivoPlanResult:
    """Piano in vivo deterministico dato il seme; fuori dalla pipeline di derivazione."""

    request = InVivoPlanRequest.model_validate(request.model_dump())
    spec = _TEMPLATES[request.template_id]
    allocation_ids = _allocation_ids(request)
    cells = _cell_by_unit(request, allocation_ids)
    seed_source: Literal["researcher", "secrets.randbits(63)"]
    if request.seed is not None:
        seed, seed_source = request.seed, "researcher"
    else:
        seed, seed_source = secrets.randbits(63), "secrets.randbits(63)"
    randomisation = _randomisation_list(request, spec, allocation_ids, cells, seed, seed_source)
    level_by_unit = {
        entry.allocation_unit_id: entry.factor_level for entry in randomisation.entries
    }
    sample_sheet = _sample_sheet(request, allocation_ids, cells, level_by_unit)
    declared = InVivoDeclaredUnits(
        template_id=request.template_id,
        allocation_unit=spec.allocation[0],
        application_unit=spec.application[0],
        exposure_unit=spec.exposure[0] if spec.exposure else None,
        measured_on_unit=spec.measured_on[0],
        housing_unit=spec.housing[0] if spec.housing else None,
        nesting_en=spec.nesting[0],
        nesting_it=spec.nesting[1],
    )
    power_link, warnings = _power_link(request, spec)
    plan_id = stable_id(
        "IVPLAN",
        request.model_dump(mode="json", exclude={"seed"}),
        seed,
    )
    methods = build_prospective_methods_draft(
        _methods_plan(request, spec, randomisation, power_link),
        language=request.language,
    )
    return InVivoPlanResult(
        plan_id=plan_id,
        template_id=request.template_id,
        title=request.title,
        language=request.language,
        declared_units=declared,
        sample_sheet_csv=sample_sheet,
        randomisation=randomisation,
        methods_draft=methods.markdown,
        methods_sentences=tuple(
            sentence for section in methods.sections for sentence in section.sentences
        ),
        methods_record=methods.record,
        methods_withheld=methods.withheld,
        power_link=power_link,
        warnings=warnings,
    )


def _allocation_ids(request: InVivoPlanRequest) -> tuple[str, ...]:
    total = request.allocation_units_per_level * len(request.factor_levels)
    if request.template_id is InVivoTemplateId.DAM_LITTER:
        return tuple(f"DAM-{index:03d}" for index in range(1, total + 1))
    if request.template_id is InVivoTemplateId.CAGE_LEVEL:
        return tuple(f"CAGE-{index:02d}" for index in range(1, total + 1))
    return tuple(f"M-{index:03d}" for index in range(1, total + 1))


def _cell_by_unit(
    request: InVivoPlanRequest,
    allocation_ids: tuple[str, ...],
) -> dict[str, _Cell]:
    """Unita in ordine di ID divise in blocchi consecutivi per coorte x sesso."""

    cohorts: tuple[str | None, ...] = request.cohort_ids or (None,)
    sexes: tuple[InVivoSex | None, ...] = request.sexes or (None,)
    cells = [_Cell(cohort_id=cohort, sex=sex) for cohort in cohorts for sex in sexes]
    size = len(allocation_ids) // len(cells)
    return {unit_id: cells[index // size] for index, unit_id in enumerate(allocation_ids)}


def _stratum_label(cell: _Cell, blocked: tuple[InVivoBlockingFactor, ...]) -> str:
    parts: list[str] = []
    if InVivoBlockingFactor.COHORT in blocked and cell.cohort_id is not None:
        parts.append(f"cohort={cell.cohort_id}")
    if InVivoBlockingFactor.SEX in blocked and cell.sex is not None:
        parts.append(f"sex={cell.sex.value}")
    return ";".join(parts) or "all"


def _randomisation_list(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    allocation_ids: tuple[str, ...],
    cells: dict[str, _Cell],
    seed: int,
    seed_source: Literal["researcher", "secrets.randbits(63)"],
) -> InVivoRandomisationList:
    """Allocazione bilanciata entro strato: ``random.Random(seed).shuffle`` delle etichette.

    Solo le unita di allocazione entrano nella lista (madri nel template (b),
    gabbie nel (c)): i cuccioli e gli animali annidati ereditano il livello.
    """

    blocked = tuple(
        factor
        for factor in (InVivoBlockingFactor.COHORT, InVivoBlockingFactor.SEX)
        if factor in request.block_by
    )
    strata: dict[str, list[str]] = {}
    for unit_id in allocation_ids:
        strata.setdefault(_stratum_label(cells[unit_id], blocked), []).append(unit_id)
    rng = random.Random(seed)
    entries: list[InVivoAllocationEntry] = []
    levels = request.factor_levels
    for stratum, units in strata.items():
        per_level = len(units) // len(levels)
        labels = [level for level in levels for _ in range(per_level)]
        rng.shuffle(labels)
        for unit_id, level in zip(units, labels, strict=True):
            cell = cells[unit_id]
            entries.append(
                InVivoAllocationEntry(
                    sequence=len(entries) + 1,
                    allocation_unit_id=unit_id,
                    stratum=stratum,
                    cohort_id=cell.cohort_id,
                    sex=cell.sex,
                    factor_level=level,
                )
            )
    blocked_text = " x ".join(factor.value for factor in blocked) or "none"
    description = (
        f"Equal allocation of {spec.allocation[0]} units to {len(levels)} levels; strata: "
        f"{blocked_text}. Within each stratum, in stratum order, the level labels are "
        "shuffled with random.Random(seed).shuffle (one generator for the whole list) "
        "and assigned to the allocation units in ID order. Nested units are never "
        "allocated individually."
    )
    list_id = stable_id(
        "RL",
        seed,
        RANDOMISATION_ALGORITHM,
        [entry.model_dump(mode="json") for entry in entries],
    )
    return InVivoRandomisationList(
        list_id=list_id,
        seed=seed,
        seed_source=seed_source,
        algorithm_description=description,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}",
        allocation_unit=spec.allocation[0],
        blocked_by=blocked,
        entries=tuple(entries),
    )


def _csv_cell(value: str | None) -> str:
    if value is None:
        return ""
    neutralized, _ = neutralize_formula(value)
    return neutralized


def _sample_sheet(
    request: InVivoPlanRequest,
    allocation_ids: tuple[str, ...],
    cells: dict[str, _Cell],
    level_by_unit: dict[str, str],
) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(IN_VIVO_SAMPLE_SHEET_COLUMNS)

    def row(
        *,
        animal_id: str,
        allocation_unit_id: str,
        dam_id: str = "",
        litter_id: str = "",
        cage_id: str = "",
        sex: InVivoSex | None = None,
    ) -> None:
        cell = cells[allocation_unit_id]
        writer.writerow(
            (
                animal_id,
                dam_id,
                litter_id,
                cage_id,
                sex.value if sex is not None else "",
                _csv_cell(cell.cohort_id),
                allocation_unit_id,
                _csv_cell(level_by_unit[allocation_unit_id]),
                _csv_cell(request.endpoint_id),
                _csv_cell(request.timepoint_id),
                "planned",
                "",
            )
        )

    if request.template_id is InVivoTemplateId.DAM_LITTER:
        pups = request.pups_per_litter or 0
        for dam_id in allocation_ids:
            dam_number = dam_id.removeprefix("DAM-")
            for pup in range(1, pups + 1):
                row(
                    animal_id=f"PUP-{dam_number}-{pup:02d}",
                    allocation_unit_id=dam_id,
                    dam_id=dam_id,
                    litter_id=f"LIT-{dam_number}",
                )
    elif request.template_id is InVivoTemplateId.CAGE_LEVEL:
        per_cage = request.animals_per_cage or 0
        animal = 0
        for cage_id in allocation_ids:
            for _ in range(per_cage):
                animal += 1
                row(
                    animal_id=f"M-{animal:03d}",
                    allocation_unit_id=cage_id,
                    cage_id=cage_id,
                    sex=cells[cage_id].sex,
                )
    else:
        for animal_id in allocation_ids:
            row(animal_id=animal_id, allocation_unit_id=animal_id, sex=cells[animal_id].sex)
    return stream.getvalue()


def _planned_obs_per_unit(request: InVivoPlanRequest) -> int:
    return request.pups_per_litter or request.animals_per_cage or 1


def _power_link(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
) -> tuple[InVivoPowerLink | None, tuple[InVivoWarning, ...]]:
    """Calcolo candidate-only tramite le API stabili di ``ntruth.power`` (import pigro)."""

    if request.power_plan is not None:
        return _link_power_plan(request, spec, request.power_plan)
    if request.subsampling is not None:
        return _link_subsampling(request, spec, request.subsampling)
    return None, ()


def _link_power_plan(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    payload: dict[str, JsonValue],
) -> tuple[InVivoPowerLink, tuple[InVivoWarning, ...]]:
    from ntruth.power.planner import PowerBlockedError, build_power_plan
    from ntruth.power.schema import PowerPlanInput

    try:
        parsed = PowerPlanInput.model_validate(payload)
    except ValidationError as exc:
        raise InVivoPlanError(
            "power_plan_invalid",
            f"power_plan non valido: {_first_error(exc)}",
            f"invalid power_plan: {_first_error(exc)}",
        ) from exc
    try:
        plan = build_power_plan(parsed)
    except PowerBlockedError as exc:
        return (
            InVivoPowerLink(
                kind="power_plan",
                status="BLOCKED",
                counted_unit=parsed.experimental_unit_type,
                blocked_code=exc.code,
                blocked_message=str(exc),
            ),
            (
                InVivoWarning(
                    code="power_plan_blocked",
                    message_en=f"The power plan was not issued ({exc.code}); no sample "
                    "size justification is quoted.",
                    message_it=f"Il piano di potenza non è stato emesso ({exc.code}); "
                    "nessuna giustificazione della numerosità è citata.",
                ),
            ),
        )
    warnings = list(_unit_mismatch(spec, parsed.experimental_unit_type))
    required = max(plan.required_per_group, default=plan.required_total_eu)
    if request.allocation_units_per_level < required:
        warnings.append(_below_requirement(request, spec, required))
    return (
        InVivoPowerLink(
            kind="power_plan",
            status="LINKED",
            plan_id=plan.plan_id,
            counted_unit=parsed.experimental_unit_type,
            required_per_group=plan.required_per_group,
            result=plan.model_dump(mode="json"),
        ),
        tuple(warnings),
    )


def _link_subsampling(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    payload: dict[str, JsonValue],
) -> tuple[InVivoPowerLink, tuple[InVivoWarning, ...]]:
    from ntruth.power.calculator import PowerComputationError
    from ntruth.power.schema import SubsamplingInput
    from ntruth.power.subsampling import subsampling_plan

    planned_m = _planned_obs_per_unit(request)
    try:
        parsed = SubsamplingInput.model_validate(payload)
        if planned_m not in parsed.obs_per_unit_options:
            parsed = SubsamplingInput.model_validate(
                {
                    **parsed.model_dump(mode="json"),
                    "obs_per_unit_options": sorted({*parsed.obs_per_unit_options, planned_m}),
                }
            )
        result = subsampling_plan(parsed)
    except ValidationError as exc:
        raise InVivoPlanError(
            "subsampling_invalid",
            f"subsampling non valido: {_first_error(exc)}",
            f"invalid subsampling: {_first_error(exc)}",
        ) from exc
    except PowerComputationError as exc:
        raise InVivoPlanError(
            "subsampling_invalid",
            f"subsampling non calcolabile: {exc}",
            f"subsampling cannot be computed: {exc}",
        ) from exc
    row = next(item for item in result.rows if item.obs_per_unit == planned_m)
    plan_id = stable_id("SUBS", parsed.model_dump(mode="json"))
    warnings: list[InVivoWarning] = []
    if request.allocation_units_per_level < row.units_per_group:
        warnings.append(_below_requirement(request, spec, row.units_per_group))
    return (
        InVivoPowerLink(
            kind="subsampling",
            status="LINKED",
            plan_id=plan_id,
            counted_unit=spec.allocation[0],
            required_per_group=(row.units_per_group,),
            result=result.model_dump(mode="json"),
        ),
        tuple(warnings),
    )


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return str(exc)
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    return f"{location}: {first.get('msg', '')}".strip(": ")


def _unit_mismatch(spec: _TemplateSpec, counted_unit: str) -> tuple[InVivoWarning, ...]:
    tokens = set(_tokens(counted_unit))
    if tokens & spec.allocation_synonyms:
        return ()
    return (
        InVivoWarning(
            code="power_unit_mismatch",
            message_en=(
                f"The linked power plan counts '{counted_unit}' while the declared "
                f"allocation unit is '{spec.allocation[0]}': its sample size refers to "
                "its own unit and cannot be read as allocation units of this plan."
            ),
            message_it=(
                f"Il piano di potenza collegato conta '{counted_unit}' mentre l'unità di "
                f"allocazione dichiarata è '{spec.allocation[1]}': la sua numerosità si "
                "riferisce alla sua unità e non va letta come unità di allocazione."
            ),
        ),
    )


def _below_requirement(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    required: int,
) -> InVivoWarning:
    return InVivoWarning(
        code="planned_below_candidate_requirement",
        message_en=(
            f"Planned {spec.allocation[0]} units per level "
            f"({request.allocation_units_per_level}) are fewer than the candidate-only "
            f"requirement ({required}) of the linked plan."
        ),
        message_it=(
            f"Le unità pianificate per livello ({request.allocation_units_per_level}, "
            f"{spec.allocation[1]}) sono meno del requisito provvisorio ({required}) "
            "del piano collegato, da confermare con un biostatistico."
        ),
    )


def _tokens(value: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", value.casefold())


def _methods_plan(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    randomisation: InVivoRandomisationList,
    power_link: InVivoPowerLink | None,
) -> ProspectiveMethodsPlan:
    allocation_en, allocation_it = spec.allocation
    random_ref = SafeMethodsRecordEntry(
        ref=f"randomisation:{randomisation.list_id}",
        knowledge_state=SafeMethodsKnowledgeState.PRESENT,
        kind=SafeMethodsFactKind.RANDOMISATION,
    )
    strata_en = " x ".join(factor.value for factor in randomisation.blocked_by) or "none"
    strata_it = (
        " x ".join(
            {"cohort": "coorte", "sex": "sesso"}[factor.value]
            for factor in randomisation.blocked_by
        )
        or "nessuno"
    )
    pups_note_en = (
        "; pups are never randomised individually"
        if request.template_id is InVivoTemplateId.DAM_LITTER
        else ""
    )
    pups_note_it = (
        "; i cuccioli non sono mai randomizzati individualmente"
        if request.template_id is InVivoTemplateId.DAM_LITTER
        else ""
    )
    randomisation_citation = MethodsCitation(
        text_en=(
            f"Allocation units ({allocation_en}) are planned to be allocated to the levels "
            f"of `{request.factor_id}` from the seeded computer-generated list "
            f"`{randomisation.list_id}` (seed {randomisation.seed}; strata: {strata_en}; "
            f"algorithm {randomisation.algorithm}){pups_note_en}"
        ),
        text_it=(
            f"Le unità di allocazione ({allocation_it}) sono pianificate per l'allocazione "
            f"ai livelli di `{request.factor_id}` dalla lista generata al computer con seme "
            f"`{randomisation.list_id}` (seme {randomisation.seed}; strati: {strata_it}; "
            f"algoritmo {randomisation.algorithm}){pups_note_it}"
        ),
        facts=(random_ref,),
        label_en="randomisation list",
        label_it="lista di randomizzazione",
    )
    blinding_citation = (
        MethodsCitation(
            text_en=f"Blinding (declared by the researcher): {request.blinding}",
            text_it=f"Cecità (dichiarazione del ricercatore): {request.blinding}",
            facts=(
                SafeMethodsRecordEntry(
                    ref="blinding:declared",
                    knowledge_state=SafeMethodsKnowledgeState.PRESENT,
                    kind=SafeMethodsFactKind.BLINDING,
                ),
            ),
            label_en="declared blinding",
            label_it="cecità dichiarata",
        )
        if request.blinding
        else None
    )
    cohort_text = ", ".join(request.cohort_ids) or None
    lang_unit = allocation_en if request.language == "en" else allocation_it
    planned_counts = tuple(
        MethodsPlannedCount(
            count_ref=f"count:IV-ALLOC-{index:02d}",
            group_id=level,
            factor_level=level,
            cohort_id=cohort_text,
            count=request.allocation_units_per_level,
            unit_type=lang_unit,
        )
        for index, level in enumerate(request.factor_levels, start=1)
    )
    nested_counts: tuple[MethodsPlannedCount, ...] = ()
    if request.template_id is InVivoTemplateId.DAM_LITTER and request.pups_per_litter:
        nested_counts = (
            MethodsPlannedCount(
                count_ref="count:IV-PUPS-PER-LITTER",
                group_id="pups_per_litter",
                count=request.pups_per_litter,
                unit_type=spec.measured_on[0 if request.language == "en" else 1],
                per_unit="litter" if request.language == "en" else "nidiata",
            ),
        )
    if request.template_id is InVivoTemplateId.CAGE_LEVEL and request.animals_per_cage:
        nested_counts = (
            MethodsPlannedCount(
                count_ref="count:IV-ANIMALS-PER-CAGE",
                group_id="animals_per_cage",
                count=request.animals_per_cage,
                unit_type=spec.measured_on[0 if request.language == "en" else 1],
                per_unit="cage" if request.language == "en" else "gabbia",
            ),
        )
    extra_gaps: list[tuple[str, str]] = [
        ("allocation concealment", "occultamento dell'allocazione")
    ]
    if request.template_id is InVivoTemplateId.DAM_LITTER:
        extra_gaps.append(
            (
                "litter size standardisation and cross-fostering",
                "standardizzazione della nidiata e cross-fostering",
            )
        )
    lang = 0 if request.language == "en" else 1
    units = [
        MethodsUnit(role=MethodsUnitRole.ALLOCATION, unit_type=spec.allocation[lang]),
        MethodsUnit(role=MethodsUnitRole.APPLICATION, unit_type=spec.application[lang]),
        MethodsUnit(
            role=MethodsUnitRole.EXPOSURE,
            unit_type=spec.exposure[lang] if spec.exposure else None,
        ),
        MethodsUnit(
            role=MethodsUnitRole.MEASURED_ON,
            unit_type=spec.measured_on[lang],
            nested_in=spec.measured_nested_in[lang] if spec.measured_nested_in else None,
        ),
        MethodsUnit(
            role=MethodsUnitRole.HOUSING,
            unit_type=spec.housing[lang] if spec.housing else None,
        ),
    ]
    if spec.exposure is None:
        units = [unit for unit in units if unit.role is not MethodsUnitRole.EXPOSURE]
    return ProspectiveMethodsPlan(
        context_en=f"in-vivo planning aid, template {spec.title_en}",
        context_it=f"lo strumento di pianificazione in vivo, template {spec.title_it}",
        factor_id=request.factor_id,
        factor_levels=request.factor_levels,
        endpoint_id=request.endpoint_id,
        timepoint_id=request.timepoint_id,
        source_texts=(
            MethodsDeclaredText(
                key="species_strain",
                label_en="Animals",
                label_it="Animali",
                text=request.species_strain,
            ),
        ),
        units=tuple(units),
        nesting_en=spec.nesting[0],
        nesting_it=spec.nesting[1],
        randomisation=randomisation_citation,
        blinding=blinding_citation,
        planned_counts=planned_counts,
        nested_counts=nested_counts,
        sample_size=_sample_size_citations(request, spec, power_link),
        extra_gaps=tuple(extra_gaps),
        units_intro_en=(
            "Units below are declared by the researcher with the template choice, not "
            "derived; this aid does not derive experimental-unit identity"
        ),
        units_intro_it=(
            "Le unità che seguono sono dichiarate dal ricercatore con la scelta del "
            "template, non derivate; questo strumento non deriva l'identità dell'unità "
            "sperimentale"
        ),
        scope_en=(
            "Scientific validation status: not_performed. The derivation lane does not "
            "yet support in-vivo profiles, so experimental-unit identity is not derived by "
            "this aid"
        ),
        scope_it=(
            "Stato della validazione scientifica: not_performed. La pipeline di derivazione "
            "non supporta ancora profili in vivo: l'identità dell'unità sperimentale non è "
            "derivata da questo strumento"
        ),
    )


def _sample_size_citations(
    request: InVivoPlanRequest,
    spec: _TemplateSpec,
    power_link: InVivoPowerLink | None,
) -> tuple[MethodsCitation, ...]:
    if power_link is None or power_link.status != "LINKED" or power_link.result is None:
        return ()
    plan_ref = SafeMethodsRecordEntry(
        ref=f"power-plan:{power_link.plan_id}",
        knowledge_state=SafeMethodsKnowledgeState.PRESENT,
        kind=SafeMethodsFactKind.POWER_PLAN,
    )
    count_ref = SafeMethodsRecordEntry(
        ref=f"count:{power_link.plan_id}-required",
        knowledge_state=SafeMethodsKnowledgeState.PRESENT,
        kind=SafeMethodsFactKind.COUNT,
    )
    required = ", ".join(str(value) for value in power_link.required_per_group)
    result = power_link.result
    if power_link.kind == "power_plan":
        target = _number(result.get("target_power"))
        alpha = _number(result.get("alpha_nominal"))
        return (
            MethodsCitation(
                text_en=(
                    f"Candidate-only power plan `{power_link.plan_id}`, not reviewed by a "
                    f"biostatistician, reports a required n = {required} per group counted "
                    f"as `{power_link.counted_unit}`, for target power {target} at alpha "
                    f"{alpha}"
                ),
                text_it=(
                    f"Il piano di potenza candidate-only `{power_link.plan_id}`, non rivisto "
                    f"da un biostatistico, riporta n = {required} richiesto per gruppo, "
                    f"contato come `{power_link.counted_unit}`, per potenza obiettivo "
                    f"{target} con alpha {alpha}"
                ),
                facts=(plan_ref, count_ref),
                label_en="linked power plan",
                label_it="piano di potenza collegato",
            ),
        )
    payload = request.subsampling or {}
    icc = _number(payload.get("icc"))
    effect = _number(payload.get("effect_size_d"))
    floor = result.get("units_floor_per_group")
    floor_en = (
        f"; whatever the measurements per {spec.allocation[0]}, at least n = {floor} per "
        "level are required"
        if isinstance(floor, int)
        else ""
    )
    floor_it = (
        f"; con qualunque numero di misure per {spec.allocation[1]} servono almeno "
        f"n = {floor} per livello"
        if isinstance(floor, int)
        else ""
    )
    measured = _planned_obs_per_unit(request)
    return (
        MethodsCitation(
            text_en=(
                f"Candidate-only subsampling plan `{power_link.plan_id}` (declared ICC "
                f"{icc}, standardised effect {effect}), not reviewed by a biostatistician: "
                f"with n = {measured} measured per {spec.allocation[0]}, n = {required} "
                f"per level are required{floor_en}"
            ),
            text_it=(
                f"Piano di sottocampionamento candidate-only `{power_link.plan_id}` (ICC "
                f"dichiarata {icc}, effetto standardizzato {effect}), non rivisto da un "
                f"biostatistico: con n = {measured} misure per {spec.allocation[1]} "
                f"servono n = {required} per livello{floor_it}"
            ),
            facts=(plan_ref, count_ref),
            label_en="linked subsampling plan",
            label_it="piano di sottocampionamento collegato",
        ),
    )


def _number(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "[NOT_REPORTED: value]"
    return f"{value:g}"


def in_vivo_plan_checksum(result: InVivoPlanResult) -> str:
    """Checksum del risultato serializzato, per manifest locali."""

    return content_checksum(result.model_dump(mode="json"))


__all__ = [
    "DECLARED_LABEL_EN",
    "DECLARED_LABEL_IT",
    "DERIVATION_LANE_STATEMENT_EN",
    "DERIVATION_LANE_STATEMENT_IT",
    "IN_VIVO_PLAN_CONTRACT",
    "IN_VIVO_PLAN_CONTRACT_VERSION",
    "IN_VIVO_SAMPLE_SHEET_COLUMNS",
    "InVivoAllocationEntry",
    "InVivoBlockingFactor",
    "InVivoDeclaredUnits",
    "InVivoPlanError",
    "InVivoPlanRequest",
    "InVivoPlanResult",
    "InVivoPowerLink",
    "InVivoRandomisationList",
    "InVivoSex",
    "InVivoTemplateId",
    "InVivoWarning",
    "build_in_vivo_plan",
    "in_vivo_plan_checksum",
]
