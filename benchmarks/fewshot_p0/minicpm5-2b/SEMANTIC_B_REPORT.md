# B4 semantic score — condizione B (DEV)

**Scorer:** `1.0.0`  
**benchmark_role:** `B4_CONSTRAINED_DEV`  
**split_role:** `DEVELOPMENT` (n=39)  

```yaml
migration_status: ARCHITECTURE_MIGRATED
runtime_qualification_status: PARTIALLY_VERIFIED
scientific_validation_status: NOT_STARTED
```

> Non è validazione scientifica né test finale. I 39 casi sono DEVELOPMENT e guideranno LoRA/prompt — non trainare su di essi.

## Primary F1 (bootstrap 95% CI)

| Stage | ALL-CASE mean [low, high] | COMPLETE mean [low, high] | empty% ALL |
|-------|---------------------------:|---------------------------:|-----------:|
| evidence_extraction | 0.077 [0.000, 0.179] (n=39) | 0.077 [0.000, 0.154] (n=39) | 35.9% |
| entity_count | 0.205 [0.103, 0.333] (n=39) | 0.205 [0.077, 0.333] (n=39) | 64.1% |
| candidate_relations | 0.821 [0.692, 0.923] (n=39) | 0.865 [0.757, 0.973] (n=37) | 94.9% |
| candidate_graph_minimal | 0.500 [0.397, 0.603] (n=39) | 0.513 [0.408, 0.618] (n=38) | 59.0% |

## Failure taxonomy (top)

### evidence_extraction
- `MISSED_EVIDENCE`: 47
- `HALLUCINATED_EVIDENCE`: 25
- `WRONG_ENTITY_BOUNDARY`: 25
- `CORRECT_SCHEMA_WRONG_CONTENT`: 25
- `EMPTY_OUTPUT_BIAS`: 11
- `UNDER_EXTRACTION`: 11

### entity_count
- `MISSED_EVIDENCE`: 28
- `EMPTY_OUTPUT_BIAS`: 18
- `UNDER_EXTRACTION`: 18
- `HALLUCINATED_EVIDENCE`: 16
- `WRONG_ENTITY_TYPE`: 12
- `WRONG_COUNT_SCOPE`: 11

### candidate_relations
- `MISSING_REQUIRED_RELATION`: 12
- `EMPTY_OUTPUT_BIAS`: 5
- `UNDER_EXTRACTION`: 5
- `UNSUPPORTED_RELATION`: 2

### candidate_graph_minimal
- `CORRECT_SCHEMA_WRONG_CONTENT`: 31
- `EMPTY_OUTPUT_BIAS`: 23
- `UNDER_EXTRACTION`: 23
- `MISSING_REQUIRED_RELATION`: 7

## A vs B (diagnostico, non superiority claim)

- **evidence_extraction**: comparable_A_json=11, mean_f1_A≈0.18181818181818182, mean_f1_B=0.18181818181818182, empty_A=1.0, empty_B=0.5454545454545454
- **entity_count**: comparable_A_json=24, mean_f1_A≈0.4166666666666667, mean_f1_B=0.2916666666666667, empty_A=1.0, empty_B=0.7083333333333334
- **candidate_relations**: comparable_A_json=14, mean_f1_A≈0.8571428571428571, mean_f1_B=0.8571428571428571, empty_A=1.0, empty_B=0.9285714285714286
- **candidate_graph_minimal**: comparable_A_json=7, mean_f1_A≈0.5714285714285714, mean_f1_B=0.5, empty_A=1.0, empty_B=0.5714285714285714

## Decisione

**`GO_LORA_P0`**

Schema stabile (C), semantica insufficiente, errori concentrati in task supervisionabili (evidence/entity/count/relations). Primo adapter P0 giustificato; i 39 casi restano DEV, non train.

Reasons:
- evidence_extraction: primary_f1_all_case=0.077 < 0.35
- evidence_extraction: top_failures=['MISSED_EVIDENCE', 'HALLUCINATED_EVIDENCE', 'WRONG_ENTITY_BOUNDARY']
- entity_count: primary_f1_all_case=0.205 < 0.35
- entity_count: empty_output_rate=0.641
- entity_count: top_failures=['MISSED_EVIDENCE', 'EMPTY_OUTPUT_BIAS', 'UNDER_EXTRACTION']
- candidate_relations: empty_output_rate=0.949
- candidate_relations: top_failures=['MISSING_REQUIRED_RELATION', 'EMPTY_OUTPUT_BIAS', 'UNDER_EXTRACTION']
- candidate_graph_minimal: empty_output_rate=0.590
- candidate_graph_minimal: top_failures=['CORRECT_SCHEMA_WRONG_CONTENT', 'EMPTY_OUTPUT_BIAS', 'UNDER_EXTRACTION']

I 39 casi restano DEVELOPMENT / B4_CONSTRAINED_DEV; non usare per training né come test finale.

Scope primo adapter:
- `TASK_EVIDENCE`
- `TASK_ENTITY_COUNT`
- `TASK_FACTOR_ENDPOINT`
- `TASK_EXPLICIT_RELATIONS`

