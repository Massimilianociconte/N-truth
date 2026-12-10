#!/usr/bin/env bash
# Dal silver annotato alla lane Colab di E19, in ordine e fermandosi al primo errore.
#
#   1. riconciliazione globale (final.jsonl, reconcile_report.json);
#   2. tabella di attribuzione per articolo;
#   3. build E19 (E18 + silver) e impronta della tokenizzazione;
#   4. cartella della lane da caricare su Drive.
#
# Uso: NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets> training/silver/finalize_e19.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ARCHIVE="${NTRUTH_DATA_ARCHIVE:?indicare NTRUTH_DATA_ARCHIVE}"
VERSION="${SILVER_VERSION:-v2026-09-27}"
SILVER="$ROOT/local-data/silver-methods/$VERSION"
BUILD="$ROOT/local-data/fast-extract/build-e19"
LANE="$ROOT/local-data/fast-extract/drive-lane-e19"
CONFIG="$ROOT/training/configs/mlx/fast-extract-lora-bf16.yaml"

cd "$ROOT"
uv run python training/silver/reconcile.py --dir "$SILVER"
open_disputes=$(python3 -c "import json;print(json.load(open('$SILVER/reconcile_report.json'))['disputes_open'])")
if [ "$open_disputes" != "0" ]; then
  echo "contese ancora aperte: $open_disputes (vedi $SILVER/disputes/)" >&2
  exit 1
fi
uv run python training/silver/attribution.py --root "$ARCHIVE" --version "$VERSION" --dir "$SILVER"
uv run python training/scripts/build_fast_extract.py --sourcedata-closure LSC-SOURCEDATA-20260825 \
  --out "$BUILD" --silver "$SILVER"
mkdir -p "$LANE"
uv run python training/colab/check_equivalence.py --tokenization-only --model models/local/minicpm5-2b-bf16 \
  --data "$BUILD" --config "$CONFIG" --out "$LANE/tokenization-fingerprint.json"
uv run python training/colab/prepare_lane.py --build "$BUILD" --archive "$ARCHIVE" \
  --fingerprint "$LANE/tokenization-fingerprint.json" \
  --data-use-record "$ROOT/local-data/silver-methods/data-use-record-e19.json" \
  --silver-attribution "$SILVER/attribution.json" --out "$LANE/upload"
echo "lane pronta in $LANE/upload"
