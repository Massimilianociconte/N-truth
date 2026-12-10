"""Adattatori dalle fonti esistenti allo schema canonico (sola lettura delle fonti).

Ogni adattatore conserva i flag di idoneita e i target vietati della fonte, e
ricava le chiavi di raggruppamento usate dagli split anti-leakage. Nessun
adattatore rende addestrabile un record che la fonte dichiara non addestrabile.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ntruth.training.canonical import (
    TASK_STAGE,
    CanonicalRecord,
    DataOrigin,
    Difficulty,
    Eligibility,
    ErrorFamily,
    GroupKeys,
    LicenseDecision,
    NTruthTask,
    TaskStage,
    seal,
)

__all__ = [
    "P0_GENERATOR_LICENSE",
    "from_b4_case",
    "from_entity_roles",
    "from_p0_alpha",
    "from_processed_public",
    "license_from_manifest",
]

#: Testi e target generati dalla factory del progetto: nessun diritto di terzi.
P0_GENERATOR_LICENSE = LicenseDecision(
    license_id="ntruth-generated",
    training_allowed=True,
    redistribution_allowed=True,
    derived_labels_allowed=True,
    decision_basis="generati dalla factory graph-first di N-Truth (ntruth.training.p0_synthetic)",
)

_P0_TASKS: dict[str, tuple[NTruthTask, ...]] = {
    "TASK_EVIDENCE": (NTruthTask.EVIDENCE_SPAN,),
    "TASK_ENTITY_COUNT": (
        NTruthTask.ENTITY_EXTRACTION,
        NTruthTask.COUNT_EXTRACTION,
        NTruthTask.QUANTIFIER_EXTRACTION,
    ),
    "TASK_EXPLICIT_RELATIONS": (NTruthTask.EXPLICIT_RELATION,),
    "TASK_FACTOR_ENDPOINT": (NTruthTask.FACTOR_LEVELS, NTruthTask.ENDPOINT_TIMEPOINT),
    "TASK_CANDIDATE_GRAPH": (NTruthTask.ALTERNATIVE_GRAPHS,),
}

_B4_KIND: dict[str, tuple[tuple[NTruthTask, ...], tuple[ErrorFamily, ...]]] = {
    "contradiction": ((NTruthTask.CONFLICT_CANDIDATE,), (ErrorFamily.CONFLICTING_EVIDENCE,)),
    "empty_incomplete": (
        (NTruthTask.AMBIGUITY_DETECTION,),
        (ErrorFamily.NOT_REPORTED, ErrorFamily.INCOMPLETE_EVIDENCE),
    ),
    "candidate_graph": ((NTruthTask.ALTERNATIVE_GRAPHS,), (ErrorFamily.NONE,)),
    "entity_count": (
        (NTruthTask.ENTITY_EXTRACTION, NTruthTask.COUNT_EXTRACTION),
        (ErrorFamily.NONE,),
    ),
    "evidence_only": ((NTruthTask.EVIDENCE_SPAN,), (ErrorFamily.NONE,)),
    "factor_endpoint": (
        (NTruthTask.FACTOR_LEVELS, NTruthTask.ENDPOINT_TIMEPOINT),
        (ErrorFamily.NONE,),
    ),
    "explicit_relation": ((NTruthTask.EXPLICIT_RELATION,), (ErrorFamily.NONE,)),
    "realistic": ((NTruthTask.EVIDENCE_SPAN, NTruthTask.ENTITY_EXTRACTION), (ErrorFamily.NONE,)),
}

_PUBLIC_TASKS: dict[str, tuple[NTruthTask, ...]] = {
    "CRAFT": (NTruthTask.COREFERENCE,),
    "SourceData": (NTruthTask.BIOMEDICAL_NER, NTruthTask.EXPERIMENTAL_ROLE_TAGGING),
    "PreClinIE": (NTruthTask.RIGOR_INDICATOR_EXTRACTION,),
    "MeasEval": (NTruthTask.MEASUREMENT_EXTRACTION, NTruthTask.QUANTIFIER_EXTRACTION),
}


def _stage(tasks: tuple[NTruthTask, ...]) -> TaskStage:
    return TASK_STAGE[tasks[0]]


def _p0_error_families(record: Mapping[str, Any]) -> tuple[ErrorFamily, ...]:
    family = str(record.get("family_id", ""))
    manifest = {str(item) for item in record.get("perturbation_manifest") or ()}
    found: list[ErrorFamily] = []
    if "count_unknown" in family:
        found.append(ErrorFamily.UNKNOWN)
    if "empty_methods" in family:
        found += [ErrorFamily.NOT_REPORTED, ErrorFamily.INCOMPLETE_EVIDENCE]
    if "distract:True" in manifest:
        found.append(ErrorFamily.DISTRACTOR_TEXT)
    if "derived_from" in family or "batches" in family or "aliquots" in family:
        found.append(ErrorFamily.SPLIT_POOL_LINEAGE)
    return tuple(dict.fromkeys(found)) or (ErrorFamily.NONE,)


def from_p0_alpha(record: Mapping[str, Any]) -> CanonicalRecord:
    """Record della snapshot sintetica P0-alpha (graph-first)."""

    tasks = _P0_TASKS[str(record["task"])]
    graph = str(record.get("graph_hash") or "")
    spans = (record.get("target") or {}).get("evidence_spans") or ()
    return seal(
        CanonicalRecord(
            sample_id=f"p0-alpha:{record['record_id']}",
            source_dataset="p0-alpha",
            source_record_id=str(record["record_id"]),
            source_split=str(record.get("split") or ""),
            groups=GroupKeys(
                source_document_id=str(record.get("record_id")),
                # Il grafo sottostante e lo "studio": rese diverse dello stesso
                # grafo non sono esempi indipendenti.
                study_family_id=f"graph:{graph}" if graph else None,
                lineage_family_id=f"graph:{graph}" if graph else None,
                generator_family_id=str(record.get("renderer_version") or "p0-graph-first"),
                template_family_id=str(record.get("family_id") or ""),
                source_bundle_id=str(record.get("leakage_group") or ""),
            ),
            language="en",
            task=tasks[0],
            tasks=tasks,
            task_stage=_stage(tasks),
            difficulty=Difficulty.EASY,
            error_families=_p0_error_families(record),
            origin=DataOrigin.SYNTHETIC,
            native_annotation_tier=str(record.get("grade") or ""),
            provenance={
                "renderer_version": record.get("renderer_version"),
                "seed": record.get("seed"),
                "graph_hash": graph,
                "perturbation_manifest": list(record.get("perturbation_manifest") or ()),
                "text_sha256": record.get("text_sha256"),
            },
            license=P0_GENERATOR_LICENSE,
            eligibility=Eligibility(
                training_eligible=bool(record.get("training_eligible")),
                evaluation_eligible=bool(record.get("evaluation_eligible")),
                requires_review=False,
                blockers=("SYN_G1_UNANCHORED", "HOLD_PENDING_REAL_ANCHOR"),
            ),
            input_text=str(record["source_text"]),
            target=dict(record.get("target") or {}),
            evidence_spans=tuple(dict(span) for span in spans),
            # Prompt originale (system e user) per SFT e coppie di preferenza; la
            # risposta dell'assistente e sempre il target serializzato.
            metadata={
                "messages": [
                    {"role": str(message["role"]), "content": str(message["content"])}
                    for message in record.get("messages") or ()
                    if message.get("role") in {"system", "user"}
                ]
            },
        )
    )


def from_b4_case(case: Mapping[str, Any]) -> CanonicalRecord:
    """Caso del set di sviluppo B4: mai addestrabile, solo valutazione di sviluppo."""

    tasks, families = _B4_KIND.get(str(case.get("kind")), ((NTruthTask.EVIDENCE_SPAN,), ()))
    gold = case.get("gold") or {}
    return seal(
        CanonicalRecord(
            sample_id=f"b4:{case['case_id']}",
            source_dataset="b4-constrained-dev",
            source_record_id=str(case["case_id"]),
            source_split=str(case.get("split") or ""),
            groups=GroupKeys(
                source_document_id=str(case["case_id"]),
                study_family_id=f"b4:{case['case_id']}",
                generator_family_id="b4-fixture",
                template_family_id=f"b4-kind:{case.get('kind')}",
            ),
            language="en",
            task=tasks[0],
            tasks=tasks,
            task_stage=_stage(tasks),
            error_families=families or (ErrorFamily.NONE,),
            origin=DataOrigin.SYNTHETIC,
            native_annotation_tier="DEVELOPMENT_FIXTURE",
            provenance={"path": "benchmarks/fewshot_p0/cases.jsonl", "notes": case.get("notes")},
            license=LicenseDecision(
                license_id="ntruth-authored-fixture",
                training_allowed=False,
                redistribution_allowed=True,
                derived_labels_allowed=False,
                decision_basis="B4_CONSTRAINED_DEV: training_eligible=false per manifest P0-alpha",
            ),
            eligibility=Eligibility(
                training_eligible=False,
                evaluation_eligible=True,
                requires_review=False,
                blockers=("B4_DEV_PROTECTED",),
            ),
            input_text=str(case.get("source_text") or ""),
            target=dict(gold),
            evidence_spans=tuple(dict(span) for span in gold.get("evidence_spans") or ()),
        )
    )


def license_from_manifest(info: Mapping[str, Any]) -> LicenseDecision:
    """Decisione d'uso dal manifest dei corpora: bloccato finche non aggiudicato."""

    blockers = list(info.get("model_use_blockers") or ())
    status = str(info.get("model_use_status") or "UNKNOWN")
    return LicenseDecision(
        license_id=str(info.get("license") or "not_recorded"),
        training_allowed=None if status != "ALLOWED" else True,
        redistribution_allowed=None,
        derived_labels_allowed=None,
        decision_basis=f"model_use_status={status}; blockers={blockers}",
    )


def _tokens_text(payload: Mapping[str, Any]) -> str:
    for key in ("original_text", "normalized_text", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return " ".join(str(token) for token in payload.get("tokens") or ())


def from_processed_public(
    record: Mapping[str, Any], manifest_info: Mapping[str, Any]
) -> CanonicalRecord:
    """Record processato di CRAFT, SourceData, PreClinIE o MeasEval."""

    source = record.get("source") or {}
    dataset = str(source.get("dataset"))
    split = record.get("split") or {}
    payload = record.get("payload") or {}
    eligibility = record.get("eligibility") or {}
    tasks = _PUBLIC_TASKS[dataset]
    group = str(split.get("group_id") or source.get("document_id") or "")
    target = {
        key: value
        for key, value in payload.items()
        if key
        not in {
            "text",
            "normalized_text",
            "original_text",
            "tokens",
            "token_offsets",
            "source_metadata",
        }
    }
    return seal(
        CanonicalRecord(
            sample_id=f"{dataset.lower()}:{record['record_id']}",
            source_dataset=dataset,
            source_record_id=str(record["record_id"]),
            source_split=str(split.get("name") or ""),
            groups=GroupKeys(
                source_document_id=str(source.get("document_id") or "") or None,
                study_family_id=group or None,
                lineage_family_id=group or None,
                source_bundle_id=f"{dataset}:{source.get('version')}",
            ),
            language="en",
            task=tasks[0],
            tasks=tasks,
            task_stage=_stage(tasks),
            origin=DataOrigin.REAL_HUMAN,
            native_annotation_tier=str(record.get("native_annotation_tier") or ""),
            provenance=dict(record.get("provenance") or {}),
            license=license_from_manifest(manifest_info),
            eligibility=Eligibility(
                training_eligible=bool(eligibility.get("training_eligible")),
                evaluation_eligible=bool(eligibility.get("evaluation_eligible")),
                requires_review=bool(eligibility.get("requires_review", True)),
                blockers=tuple(manifest_info.get("model_use_blockers") or ()),
            ),
            input_text=_tokens_text(payload),
            target=target,
            forbidden_targets_declared=tuple(record.get("forbidden_targets") or ()),
            metadata={
                "allowed_tasks": list(record.get("allowed_tasks") or ()),
                "annotation_status": record.get("annotation_status"),
                "split_authority": split.get("authority"),
            },
        )
    )


def from_entity_roles(record: Mapping[str, Any]) -> CanonicalRecord:
    """Task corpus derivato da SourceData: stessa famiglia del record genitore."""

    source = record.get("source") or {}
    licence = record.get("licence") or {}
    payload = record.get("payload") or {}
    lineage = record.get("transform_lineage") or {}
    parent = str(source.get("source_record_id") or "")
    group = str(record.get("leakage_group") or "")
    tasks = (NTruthTask.EXPERIMENTAL_ROLE_TAGGING, NTruthTask.BIOMEDICAL_NER)
    return seal(
        CanonicalRecord(
            sample_id=f"entity-roles:{record['record_id']}",
            source_dataset="SourceData-entity-roles",
            source_record_id=str(record["record_id"]),
            source_split=str(record.get("split") or ""),
            groups=GroupKeys(
                source_document_id=str(source.get("document_id") or "") or None,
                study_family_id=group or None,
                lineage_family_id=parent or group or None,
                source_bundle_id=f"SourceData:{source.get('version')}",
            ),
            language="en",
            task=tasks[0],
            tasks=tasks,
            task_stage=_stage(tasks),
            origin=DataOrigin.REAL_HUMAN,
            native_annotation_tier=str(record.get("supervision_source") or ""),
            provenance={"transform_lineage": dict(lineage), "checksum": record.get("checksum")},
            license=LicenseDecision(
                license_id=str(licence.get("license_status") or "not_recorded"),
                training_allowed=licence.get("training_allowed"),
                redistribution_allowed=licence.get("redistribution_allowed"),
                derived_labels_allowed=licence.get("derived_labels_allowed"),
                decision_basis=str(licence.get("decision_basis") or "not_recorded"),
            ),
            eligibility=Eligibility(
                training_eligible=bool(record.get("training_eligible")),
                evaluation_eligible=bool(record.get("evaluation_eligible")),
                requires_review=bool(record.get("requires_review", True)),
                blockers=("derived_from_sourcedata",),
            ),
            input_text=str(payload.get("normalized_text") or " ".join(payload.get("tokens") or ())),
            target={key: payload.get(key) for key in ("entity_labels", "role_labels")},
            forbidden_targets_declared=tuple(record.get("forbidden_uses") or ()),
            metadata={
                "derived_from": parent,
                "allowed_uses": list(record.get("allowed_uses") or ()),
            },
        )
    )
