#!/usr/bin/env bash
# Dal silver v1.4 (primo silver, silver mirato, terzo giro mirato) ai build di E21.
#
#   1. riconciliazione dei silver con uniformazione v1.4 (i giri di revisione
#      review-v14-* entrano per ultimi); si ferma se restano contese aperte;
#   2. tabelle di attribuzione per articolo;
#   3. build E21 (E18 + i silver) e build con i pesi per compito (varianti F);
#   4. verifica: sviluppo identico fra i due build, impronta della tokenizzazione
#      di entrambi (il build stampa anche l'allineamento X-WLP e le menzioni gold rotte).
#
# Il terzo giro (v2026-10-01) entra solo se il suo final.jsonl esiste.
#
# Uso: NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets> training/silver/finalize_e21.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ARCHIVE="${NTRUTH_DATA_ARCHIVE:?indicare NTRUTH_DATA_ARCHIVE}"
BASE_SILVER="$ROOT/local-data/silver-methods/v2026-09-27"
TARGETED_SILVER="$ROOT/local-data/silver-methods/v2026-09-30"
ROUND3_SILVER="$ROOT/local-data/silver-methods/v2026-10-01"
BUILD="$ROOT/local-data/fast-extract/build-e21"
BUILD_TW="$ROOT/local-data/fast-extract/build-e21-taskweights"
CONFIG="$ROOT/training/configs/mlx/fast-extract-lora-bf16.yaml"

cd "$ROOT"
check_open() {
  python3 - "$1" <<'PY'
import json, sys
report = json.load(open(f"{sys.argv[1]}/reconcile_report.json"))
stages = report.get("stages") or {}
open_tasks, open_stages = report["disputes_open"], stages.get("disputes_open", 0)
if open_tasks or open_stages:
    raise SystemExit(f"{sys.argv[1]}: contese aperte, compiti {open_tasks}, fasi {open_stages}")
PY
}
uv run python training/silver/reconcile.py --dir "$BASE_SILVER" --normalize --stages
check_open "$BASE_SILVER"
uv run python training/silver/reconcile.py --dir "$TARGETED_SILVER" --normalize
check_open "$TARGETED_SILVER"
SILVERS=(--silver "$BASE_SILVER" --silver "$TARGETED_SILVER")

uv run python training/silver/attribution.py --root "$ARCHIVE" --version v2026-09-27 --dir "$BASE_SILVER"
uv run python training/silver/attribution.py --root "$ARCHIVE" --version v2026-09-30 --dir "$TARGETED_SILVER"
if [[ -d "$ROUND3_SILVER/annotations" ]]; then
  uv run python training/silver/reconcile.py --dir "$ROUND3_SILVER" --normalize
  check_open "$ROUND3_SILVER"
  uv run python training/silver/attribution.py --root "$ARCHIVE" --version v2026-10-01 --dir "$ROUND3_SILVER"
  SILVERS+=(--silver "$ROUND3_SILVER")
fi

uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825 \
  --out "$BUILD" "${SILVERS[@]}"
uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825 \
  --out "$BUILD_TW" "${SILVERS[@]}" --silver-upsample counts=2 --silver-upsample relations=2

uv run python training/scripts/sweep_fast_extract.py --experiment e21 plan
# Impronta per ogni build: la lane Colab di ogni variante la ricontrolla.
for B in "$BUILD" "$BUILD_TW"; do
  uv run python training/colab/check_equivalence.py --tokenization-only --model models/local/minicpm5-2b-bf16 \
    --data "$B" --config "$CONFIG" --out "$B/tokenization-fingerprint.json"
done
echo "build E21 pronti: $BUILD e $BUILD_TW (varianti in local-data/fast-extract/sweep-e21/plan.json)"
