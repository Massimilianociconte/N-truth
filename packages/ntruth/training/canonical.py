"""Schema canonico di staging per i dati di training del parser AI (v1.0.0).

Le fonti hanno formati eterogenei: sintetico graph-first, corpora pubblici di
NER, coreferenza e misure, casi di sviluppo. Lo schema canonico le rende
confrontabili senza cambiare cio che significano:

- conserva sempre i flag di idoneita della fonte e non li promuove mai (un
  record non addestrabile resta non addestrabile finche una decisione umana non
  cambia la fonte);
- porta le chiavi di raggruppamento necessarie agli split anti-leakage (studio,
  lignaggio del materiale, famiglia del generatore, template, bundle);
- classifica ogni esempio nei task di N-Truth (P0, P1, generazione, ausiliari);
- rifiuta target che contengono verdetti scientifici finali, che spettano al
  motore deterministico e non al modello (salvo esperimenti diagnostici).

``SupervisedRecord`` resta il contratto finale del gold del parser; questo
schema e lo stadio precedente, comune a tutte le fonti.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from ntruth.schemas.core import FrozenModel, content_checksum

__all__ = [
    "CANONICAL_SCHEMA_VERSION",
    "FORBIDDEN_TARGET_KEYS",
    "TASK_STAGE",
    "CanonicalRecord",
    "DataOrigin",
    "Difficulty",
    "Eligibility",
    "ErrorFamily",
    "GroupKeys",
    "LicenseDecision",
    "NTruthTask",
    "TaskStage",
    "forbidden_target_paths",
    "seal",
]

CANONICAL_SCHEMA_VERSION: Literal["ntruth-canonical-record/1.0.0"] = "ntruth-canonical-record/1.0.0"


class DataOrigin(StrEnum):
    """Da dove viene la supervisione del record."""

    REAL_HUMAN = "real_human"  # testo reale, annotazione umana (anche parziale)
    REAL_UNLABELED = "real_unlabeled"  # testo reale senza target di N-Truth
    SYNTHETIC = "synthetic"  # testo e target generati da una factory
    SILVER = "silver"  # target prodotti da un modello o da una conversione non verificata


class TaskStage(StrEnum):
    P0 = "P0_core_extraction"
    P1 = "P1_semantic_reconstruction"
    GENERATION = "generation"
    AUXILIARY = "auxiliary_skill"
    DIAGNOSTIC = "diagnostic_only"


class NTruthTask(StrEnum):
    """Tassonomia dei task del parser (brief del training, sezione 3)."""

    # P0: estrazione esplicita
    SECTION_ROUTING = "section_routing"
    EVIDENCE_SPAN = "evidence_span"
    EVIDENCE_TYPING = "evidence_typing"
    ENTITY_EXTRACTION = "entity_extraction"
    COUNT_EXTRACTION = "count_extraction"
    QUANTIFIER_EXTRACTION = "quantifier_extraction"
    FACTOR_ROLE = "factor_role"
    CONTRAST_TYPE = "contrast_type"
    FACTOR_LEVELS = "factor_levels"
    ENDPOINT_TIMEPOINT = "endpoint_timepoint"
    EXPLICIT_RELATION = "explicit_relation"
    PROVENANCE = "provenance"
    CONFLICT_CANDIDATE = "conflict_candidate"
    # P1: ricostruzione semantica
    PROCEDURAL_ORDERING = "procedural_ordering"
    MATERIAL_LINEAGE = "material_lineage"
    SPLIT_POOL_REPLATE = "split_pool_replate"
    ASSIGNMENT_CANDIDATE = "assignment_candidate"
    APPLICATION_CANDIDATE = "application_candidate"
    EXPOSURE_CANDIDATE = "exposure_candidate"
    REPEATED_MEASURE = "repeated_measure"
    ALIASING_CANDIDATE = "aliasing_candidate"
    DECISIVE_COREFERENCE = "decisive_coreference"
    MULTI_DOCUMENT_RECONCILIATION = "multi_document_reconciliation"
    AMBIGUITY_DETECTION = "ambiguity_detection"
    ALTERNATIVE_GRAPHS = "alternative_graphs"
    OOD_PROFILE_SHIFT = "ood_profile_shift"
    # Generazione
    QUESTION_GENERATION = "question_generation"
    SAFE_METHODS_GENERATION = "safe_methods_generation"
    UNCERTAINTY_PRESERVING_REWRITE = "uncertainty_preserving_rewrite"
    PROVENANCE_PRESERVING_GENERATION = "provenance_preserving_generation"
    # Abilita ausiliarie da corpora pubblici (non target N-Truth diretti)
    BIOMEDICAL_NER = "biomedical_ner"
    EXPERIMENTAL_ROLE_TAGGING = "experimental_role_tagging"
    COREFERENCE = "coreference"
    MEASUREMENT_EXTRACTION = "measurement_extraction"
    RIGOR_INDICATOR_EXTRACTION = "rigor_indicator_extraction"


_P0 = {
    NTruthTask.SECTION_ROUTING,
    NTruthTask.EVIDENCE_SPAN,
    NTruthTask.EVIDENCE_TYPING,
    NTruthTask.ENTITY_EXTRACTION,
    NTruthTask.COUNT_EXTRACTION,
    NTruthTask.QUANTIFIER_EXTRACTION,
    NTruthTask.FACTOR_ROLE,
    NTruthTask.CONTRAST_TYPE,
    NTruthTask.FACTOR_LEVELS,
    NTruthTask.ENDPOINT_TIMEPOINT,
    NTruthTask.EXPLICIT_RELATION,
    NTruthTask.PROVENANCE,
    NTruthTask.CONFLICT_CANDIDATE,
}
_GENERATION = {
    NTruthTask.QUESTION_GENERATION,
    NTruthTask.SAFE_METHODS_GENERATION,
    NTruthTask.UNCERTAINTY_PRESERVING_REWRITE,
    NTruthTask.PROVENANCE_PRESERVING_GENERATION,
}
_AUXILIARY = {
    NTruthTask.BIOMEDICAL_NER,
    NTruthTask.EXPERIMENTAL_ROLE_TAGGING,
    NTruthTask.COREFERENCE,
    NTruthTask.MEASUREMENT_EXTRACTION,
    NTruthTask.RIGOR_INDICATOR_EXTRACTION,
}

TASK_STAGE: dict[NTruthTask, TaskStage] = {
    task: (
        TaskStage.P0
        if task in _P0
        else TaskStage.GENERATION
        if task in _GENERATION
        else TaskStage.AUXILIARY
        if task in _AUXILIARY
        else TaskStage.P1
    )
    for task in NTruthTask
}


class ErrorFamily(StrEnum):
    """Trappole epistemiche che un esempio insegna o mette alla prova."""

    NONE = "none"
    NOT_REPORTED = "not_reported"
    UNKNOWN = "unknown"
    ABSENT_EXPLICIT = "absent_explicit"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    PLANNED_VS_EXECUTED = "planned_vs_executed"
    INTRINSIC_VS_ASSIGNED = "intrinsic_vs_assigned"
    REPEATED_MEASURES = "repeated_measures"
    BATCH_BLOCKING = "batch_blocking"
    SPLIT_POOL_LINEAGE = "split_pool_lineage"
    ASSIGNMENT_BEFORE_AFTER_SPLIT = "assignment_before_after_split"
    SHARED_EXPOSURE = "shared_exposure"
    INCOMPLETE_EVIDENCE = "incomplete_evidence"
    APPLICATION_VS_ASSIGNMENT_UNIT = "application_vs_assignment_unit"
    MEASUREMENT_VS_UNIT_COUNT = "measurement_vs_unit_count"
    DISTRACTOR_TEXT = "distractor_text"
    OTHER_STUDY_DESCRIBED = "other_study_described"


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    UNRATED = "unrated"


#: Chiavi che trasformerebbero il parser in un giudice scientifico. Appartengono
#: alla Derivation Theory e al motore deterministico.
FORBIDDEN_TARGET_KEYS = frozenset(
    {
        "n_independent",
        "independent_n",
        "experimental_unit",
        "experimental_unit_count",
        "experimental_unit_gold",
        "design_adequacy",
        "paper_validity",
        "pseudoreplication_verdict",
        "determinability",
        "determinability_state",
        "target_population_claim",
        "interference_absent",
        "verdict",
    }
)


def forbidden_target_paths(target: Any, prefix: str = "$") -> list[str]:
    """Percorsi JSON dei campi vietati presenti in un target, a qualunque profondita."""

    found: list[str] = []
    if isinstance(target, Mapping):
        for key, value in target.items():
            path = f"{prefix}.{key}"
            if str(key) in FORBIDDEN_TARGET_KEYS:
                found.append(path)
            found.extend(forbidden_target_paths(value, path))
    elif isinstance(target, list | tuple):
        for index, value in enumerate(target):
            found.extend(forbidden_target_paths(value, f"{prefix}[{index}]"))
    return found


class LicenseDecision(FrozenModel):
    """Decisione d'uso della fonte; ``None`` significa non ancora aggiudicata."""

    license_id: str = Field(min_length=1)
    training_allowed: bool | None = None
    redistribution_allowed: bool | None = None
    derived_labels_allowed: bool | None = None
    decision_basis: str = Field(min_length=1)


class Eligibility(FrozenModel):
    """Idoneita copiata dalla fonte; lo schema non la promuove mai."""

    training_eligible: bool = False
    evaluation_eligible: bool = False
    requires_review: bool = True
    blockers: tuple[str, ...] = ()


class GroupKeys(FrozenModel):
    """Chiavi per split group-aware: record della stessa famiglia restano insieme."""

    source_document_id: str | None = None
    study_family_id: str | None = None
    lineage_family_id: str | None = None
    generator_family_id: str | None = None
    template_family_id: str | None = None
    source_bundle_id: str | None = None

    def keys(self) -> dict[str, str]:
        return {
            name: value
            for name, value in self.model_dump().items()
            if isinstance(value, str) and value
        }


class CanonicalRecord(FrozenModel):
    """Un esempio in forma canonica, con provenienza e hash ricostruibili."""

    schema_version: Literal["ntruth-canonical-record/1.0.0"] = CANONICAL_SCHEMA_VERSION
    sample_id: str = Field(min_length=1)
    source_dataset: str = Field(min_length=1)
    source_record_id: str = Field(min_length=1)
    source_split: str | None = None
    groups: GroupKeys = Field(default_factory=GroupKeys)
    language: str = Field(min_length=2)
    task: NTruthTask
    tasks: tuple[NTruthTask, ...] = Field(min_length=1)
    task_stage: TaskStage
    difficulty: Difficulty = Difficulty.UNRATED
    error_families: tuple[ErrorFamily, ...] = (ErrorFamily.NONE,)
    origin: DataOrigin
    native_annotation_tier: str | None = None
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    provenance: dict[str, Any] = Field(default_factory=dict)
    license: LicenseDecision
    eligibility: Eligibility
    input_text: str = Field(min_length=1)
    target: dict[str, Any] | None = None
    evidence_spans: tuple[dict[str, Any], ...] = ()
    forbidden_targets_declared: tuple[str, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    record_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        if self.task not in self.tasks:
            raise ValueError("task primario assente da tasks")
        if (
            self.task_stage is not TaskStage.DIAGNOSTIC
            and self.task_stage is not TASK_STAGE[self.task]
        ):
            raise ValueError(f"task_stage {self.task_stage.value} incoerente con {self.task.value}")
        if self.eligibility.training_eligible and self.license.training_allowed is not True:
            raise ValueError("record addestrabile senza licenza d'uso per training aggiudicata")
        if self.target is not None and self.task_stage is not TaskStage.DIAGNOSTIC:
            paths = forbidden_target_paths(self.target)
            if paths:
                raise ValueError(f"target con verdetti riservati al motore: {paths}")
        return self


def seal(record: CanonicalRecord) -> CanonicalRecord:
    """Record con ``record_sha256`` calcolato sul contenuto (hash escluso)."""

    payload = record.model_dump(mode="json", exclude={"record_sha256"})
    return record.model_copy(update={"record_sha256": content_checksum(payload)})


def tasks_by_stage(records: Iterable[CanonicalRecord]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        counts[record.task_stage.value] = counts.get(record.task_stage.value, 0) + 1
    return counts
