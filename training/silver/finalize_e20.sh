#!/usr/bin/env bash
# Dal silver v1.3 (primo silver uniformato + fasi, silver mirato) ai build di E20.
#
#   1. riconciliazione dei due silver con uniformazione v1.3 e fasi dei conteggi;
#      si ferma se restano contese aperte (compiti o fasi);
#   2. tabelle di attribuzione per articolo;
#   3. build E20 (E18 + i due silver) e build con i pesi per compito (varianti F);
#   4. verifica: sviluppo identico fra i due build, impronta della tokenizzazione.
#
# Uso: NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets> training/silver/finalize_e20.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ARCHIVE="${NTRUTH_DATA_ARCHIVE:?indicare NTRUTH_DATA_ARCHIVE}"
BASE_SILVER="$ROOT/local-data/silver-methods/v2026-09-27"
TARGETED_SILVER="$ROOT/local-data/silver-methods/v2026-09-30"
BUILD="$ROOT/local-data/fast-extract/build-e20"
BUILD_TW="$ROOT/local-data/fast-extract/build-e20-taskweights"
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

uv run python training/silver/attribution.py --root "$ARCHIVE" --version v2026-09-27 --dir "$BASE_SILVER"
uv run python training/silver/attribution.py --root "$ARCHIVE" --version v2026-09-30 --dir "$TARGETED_SILVER"

uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825 \
  --out "$BUILD" --silver "$BASE_SILVER" --silver "$TARGETED_SILVER"
uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825 \
  --out "$BUILD_TW" --silver "$BASE_SILVER" --silver "$TARGETED_SILVER" \
  --silver-upsample counts=2 --silver-upsample relations=2

uv run python training/scripts/sweep_fast_extract.py plan
uv run python training/colab/check_equivalence.py --tokenization-only --model models/local/minicpm5-2b-bf16 \
  --data "$BUILD" --config "$CONFIG" --out "$BUILD/tokenization-fingerprint.json"
echo "build E20 pronti: $BUILD e $BUILD_TW (varianti in local-data/fast-extract/sweep-e20/plan.json)"
