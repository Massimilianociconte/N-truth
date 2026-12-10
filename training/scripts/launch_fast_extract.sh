#!/usr/bin/env bash
# Lancia il fine-tuning dell'estrattore rapido (Train A pre-grafo) su MiniCPM5-2B.
#
# Fasi: preflight (pesi, dati, memoria, disco) -> training MLX-LM -> selezione del
# checkpoint sul dev (base compresa) -> manifest del run. Il test si esegue a parte,
# una sola volta, sul checkpoint scelto (comando stampato alla fine).
#
# Ripresa: se il run ha gia il training completo (pesi finali e "Saved final weights"
# nel log), il training non si rifa e non si sovrascrive; la selezione riprende con
# --resume e salta i checkpoint gia valutati con la stessa impronta.
#
# Uso:
#   training/scripts/launch_fast_extract.sh --dry-run      # solo preflight
#   training/scripts/launch_fast_extract.sh                # run completo (7-8 ore)
#   RUN_ID=prova CONFIG=... training/scripts/launch_fast_extract.sh
#
# Ambito: LOCAL_AUXILIARY_ENGINEERING_ONLY. I dati pubblici e sintetici non sono
# l'ancora reale: il gate HOLD_PENDING_REAL_ANCHOR resta valido per ogni claim.
set -euo pipefail

cd "$(dirname "$0")/../.."
CONFIG="${CONFIG:-training/configs/mlx/fast-extract-lora-bf16.yaml}"
BUILD="${BUILD:-local-data/fast-extract/build}"
MODEL="${MODEL:-models/local/minicpm5-2b-bf16}"
RUN_ID="${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_DIR="local-data/fast-extract/runs/${RUN_ID}"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

log() { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*"; }
fail() { log "STOP: $*"; exit 1; }

log "preflight: pesi"
uv run python scripts/models/acquire_minicpm.py --variant 2b-bf16 --verify-only >/dev/null \
  || fail "pesi bf16 assenti o alterati (acquire_minicpm.py --variant 2b-bf16)"

log "preflight: dati"
[[ -f "$BUILD/manifest.json" && -f "$BUILD/train.jsonl" && -f "$BUILD/valid.jsonl" ]] \
  || fail "build mancante: eseguire training/scripts/build_fast_extract.py"
uv run python - "$BUILD" <<'PY' || fail "hash del build diversi dal manifest"
import hashlib, json, sys
from pathlib import Path
build = Path(sys.argv[1])
manifest = json.loads((build / "manifest.json").read_text())
for name in ("train.jsonl", "valid.jsonl"):
    if hashlib.sha256((build / name).read_bytes()).hexdigest() != manifest["files"][name]["sha256"]:
        raise SystemExit(f"{name}: hash diverso")
print(json.dumps(manifest["tokens"]))
PY

log "preflight: disco e memoria"
free_gb=$(df -g . | awk 'NR==2 {print $4}')
(( free_gb >= 10 )) || fail "spazio libero ${free_gb} GB < 10 GB"
page_size=$(sysctl -n hw.pagesize)
free_pages=$(vm_stat | awk '/Pages free|Pages inactive|Pages speculative/ {gsub("\\.",""); s+=$NF} END {print s}')
avail_gb=$(( free_pages * page_size / 1024 / 1024 / 1024 ))
log "memoria disponibile circa ${avail_gb} GB (picco misurato del training: 12.3 GB)"
(( avail_gb >= 13 )) || log "ATTENZIONE: chiudere applicazioni pesanti prima del lancio"

grep -q '^model: models/local/minicpm5-2b-bf16' "$CONFIG" || fail "la config non punta ai pesi bf16"
if (( DRY_RUN )); then
  log "dry-run completato: pronto al lancio (${CONFIG}, run ${RUN_ID})"
  exit 0
fi

if [[ -f "$RUN_DIR/adapter/adapters.safetensors" ]] \
  && grep -q "Saved final weights" "$RUN_DIR/train.log" 2>/dev/null; then
  log "training gia completo in $RUN_DIR: non si rifa, riprende la selezione"
  started=$(cat "$RUN_DIR/started_at" 2>/dev/null || date -u +%FT%TZ)
else
  mkdir -p "$RUN_DIR"
  started=$(date -u +%FT%TZ)
  echo "$started" > "$RUN_DIR/started_at"
  cp "$CONFIG" "$RUN_DIR/config.yaml"
  cp "$BUILD/manifest.json" "$RUN_DIR/data-manifest.json"

  log "training (log in $RUN_DIR/train.log)"
  caffeinate -dimsu uv run python -m mlx_lm lora -c "$CONFIG" \
    --adapter-path "$RUN_DIR/adapter" 2>&1 | tee "$RUN_DIR/train.log"
fi

log "selezione sul dev (base compresa)"
caffeinate -dimsu uv run python training/scripts/eval_fast_extract.py --model "$MODEL" \
  --build "$BUILD" --checkpoints "$RUN_DIR/adapter" --include-base --resume \
  --out "$RUN_DIR/selection" 2>&1 | tee -a "$RUN_DIR/selection.log"

uv run python training/scripts/write_run_manifest.py --stage fast-extract-sft \
  --config "$RUN_DIR/config.yaml" --data-manifest "$RUN_DIR/data-manifest.json" \
  --seed 13 --started-at "$started" --finished-at "$(date -u +%FT%TZ)" \
  --metrics "$RUN_DIR/selection/selection.json" --out "$RUN_DIR/run-manifest.json"

selected=$(uv run python -c "import json;print(json.load(open('$RUN_DIR/selection/selection.json'))['selected'])")
log "checkpoint scelto sul dev: ${selected}"
cat <<EOF

Test (una sola volta, sul checkpoint scelto; mai per scegliere):
  uv run python training/scripts/eval_fast_extract.py --model $MODEL --build $BUILD \\
    --mode test --adapter <cartella del checkpoint ${selected}> --out $RUN_DIR/test
Confronto con la lane ausiliaria (SourceData test, stessa metrica, finestra dell'encoder):
  uv run python training/scripts/eval_fast_extract.py --model $MODEL --adapter <checkpoint> \\
    --sourcedata-benchmark \$NTRUTH_DATA_ARCHIVE/training_ready/entity_roles_sourcedata/v2.0.3 \\
    --sourcedata-split test --sourcedata-closure LSC-SOURCEDATA-20260825 \\
    --window-tokenizer almanach/ModernBERT-bio-base --out $RUN_DIR/sourcedata-test
EOF
