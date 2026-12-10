#!/usr/bin/env python3
"""Valuta l'estrattore rapido (base, adapter o tutti i checkpoint di un run).

Modalita:

- ``dev`` (predefinita): insiemi ``eval/dev-*.jsonl`` del build; punteggio per
  fonte e task, punteggio composito (``fast_extract.composite_score``), tasso di
  JSON valido e di menzioni non presenti nel testo. Con ``--checkpoints`` valuta
  ogni checkpoint salvato da MLX-LM e sceglie il migliore sotto i vincoli.
- ``test``: insiemi ``eval/test-*.jsonl``, una sola volta per adapter (registro
  in ``--ledger``); mai per scegliere nulla.
- ``--constrained``: decodifica vincolata (``ntruth.training.constrained``): a ogni
  passo resta solo il token piu probabile che mantiene l'uscita un JSON dello
  schema del task, con i vocabolari chiusi e ogni stringa copiata dal passaggio.
- ``--sourcedata-benchmark``: F1 seqeval sui token originali di SourceData, lo
  stesso calcolo della lane ausiliaria (test 0.8207 entita, 0.7966 ruoli), anche
  nella finestra dell'encoder se si indica ``--window-tokenizer``.

Con ``--resume`` (solo dev) un candidato che ha gia ``report.json`` si riusa se la sua
impronta (``fingerprint.json``: pesi dell'adapter, file di valutazione, impostazioni di
generazione) coincide con quella attuale; gli altri si valutano. Serve a riprendere
una selezione interrotta senza rifare i checkpoint gia valutati.

Uso tipico dopo il training:
  uv run python training/scripts/eval_fast_extract.py --model models/local/minicpm5-2b-bf16 \\
    --build local-data/fast-extract/build --checkpoints <run>/adapter --include-base \\
    --out <run>/selection
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.constrained import DecoderFactory  # noqa: E402
from ntruth.training.fast_extract import (  # noqa: E402
    FastTask,
    TaskScore,
    build_messages,
    composite_score,
    parse_output,
    score_example,
    spec_from_dict,
)
from ntruth.training.fast_sources import (  # noqa: E402
    UNIT_TYPES,
    _as_list,
    detokenize,
    mentions_to_token_tags,
    read_jsonl,
)
from ntruth.training.span_tags import span_report  # noqa: E402

#: Vincoli di selezione (fissati prima dei risultati): JSON valido minimo e nessun
#: aumento delle menzioni non presenti nel testo rispetto alla base; 3% e l'obiettivo
#: riportato, non un veto (la base ne ha circa il 7%, soprattutto parafrasi).
MIN_JSON_VALID = 0.97
TARGET_UNSUPPORTED = 0.03
#: Fonti scritte dal progetto: fuori da ``composite_real`` (P0 e saturo, B4 annota solo
#: l'unita sperimentale, non tutte le menzioni di unita).
SYNTHETIC_SOURCES = frozenset({"p0_synthetic", "b4"})


def load_records(path: Path, limit: int | None) -> list[dict[str, Any]]:
    rows = read_jsonl(path)
    return rows[:limit] if limit else rows


def max_tokens_for(records: list[dict[str, Any]], tokenizer: Any, cap: int) -> int:
    lengths = sorted(
        len(
            tokenizer.encode(
                r["target"] if isinstance(r["target"], str) else json.dumps(r["target"])
            )
        )
        for r in records
    )
    p99 = lengths[min(len(lengths) - 1, int(0.99 * len(lengths)))] if lengths else 256
    return max(64, min(cap, int(p99 * 1.3) + 16))


def generate(
    model: Any,
    tokenizer: Any,
    records: list[dict[str, Any]],
    batch: int,
    cap: int,
    decoders: DecoderFactory | None = None,
) -> list[str]:
    prompts = [
        tokenizer.apply_chat_template(
            build_messages(r["text"], spec_from_dict(r["spec"], r.get("instruction", ""))),
            add_generation_prompt=True,
            enable_thinking=False,
        )
        for r in records
    ]
    budget = max_tokens_for(records, tokenizer, cap)
    if getattr(model, "backend", "mlx") == "torch":
        # Lane Colab: stessa valutazione, generazione PyTorch (training/colab/torch_infer.py).
        from torch_infer import generate as torch_generate

        return torch_generate(model, tokenizer, prompts, budget, batch)
    from mlx_lm.generate import BatchGenerator, batch_generate

    texts: list[str] = []
    for offset in range(0, len(prompts), batch):
        chunk = prompts[offset : offset + batch]
        if decoders is None:
            texts.extend(batch_generate(model, tokenizer, chunk, max_tokens=budget).texts)
            continue
        # Decodifica vincolata: un processore dei logit per sequenza (stato del parser).
        processors: list[list[Callable[[Any, Any], Any]]] = []
        for record in records[offset : offset + batch]:
            spec = spec_from_dict(record["spec"], record.get("instruction", ""))
            decoder = decoders(spec, record["text"])
            processors.append([decoder] if decoder is not None else [])
        generator = BatchGenerator(model, stop_tokens=[[t] for t in tokenizer.eos_token_ids])
        uids = generator.insert(chunk, [budget] * len(chunk), logits_processors=processors)
        tokens: dict[int, list[int]] = {uid: [] for uid in uids}
        while responses := generator.next_generated():
            for response in responses:
                if response.finish_reason != "stop":
                    tokens[response.uid].append(response.token)
        generator.close()
        texts.extend(tokenizer.decode(tokens[uid]) for uid in uids)
    return texts


def _token_f1(gold: str, predicted: str) -> float:
    g, p = gold.split(), predicted.split()
    if not g and not p:
        return 1.0
    common = sum(min(g.count(t), p.count(t)) for t in set(g))
    if not common:
        return 0.0
    precision, recall = common / len(p), common / len(g)
    return 2 * precision * recall / (precision + recall)


def evaluate(
    model: Any,
    tokenizer: Any,
    files: list[Path],
    args: argparse.Namespace,
    out: Path,
    decoders: DecoderFactory | None = None,
) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    per_file: dict[str, Any] = {}
    per_task: dict[str, TaskScore] = defaultdict(TaskScore)
    per_task_real: dict[str, TaskScore] = defaultdict(TaskScore)
    started = time.perf_counter()
    generated_tokens = 0
    for path in files:
        records = load_records(path, args.limit)
        if not records:
            continue
        texts = generate(model, tokenizer, records, args.batch_size, args.max_tokens, decoders)
        generated_tokens += sum(len(tokenizer.encode(t)) for t in texts)
        with (out / f"pred-{path.stem}.jsonl").open("w", encoding="utf-8") as writer:
            for record, text in zip(records, texts, strict=True):
                writer.write(
                    json.dumps(
                        {"example_id": record["example_id"], "raw": text}, ensure_ascii=False
                    )
                    + "\n"
                )
        spec = spec_from_dict(records[0]["spec"])
        if spec.task is FastTask.GENERAL:
            valid = sum(parse_output(t) is not None for t in texts) / len(texts)
            f1 = sum(
                _token_f1(str(r["target"]), t) for r, t in zip(records, texts, strict=True)
            ) / len(texts)
            per_file[path.stem] = {"examples": len(texts), "json_valid_rate": valid, "token_f1": f1}
            continue
        score = TaskScore()
        for record, text in zip(records, texts, strict=True):
            record_spec = spec_from_dict(record["spec"])
            by_set = bool((record.get("metadata") or {}).get("set_scoring"))
            buckets = [score, per_task[record_spec.task.value]]
            if record.get("source") not in SYNTHETIC_SOURCES:
                buckets.append(per_task_real[record_spec.task.value])
            for bucket in buckets:
                score_example(
                    bucket, record_spec, record["text"], record["target"], text, set_scoring=by_set
                )
        per_file[path.stem] = score.as_dict()
    elapsed = time.perf_counter() - started
    tasks = {name: score.as_dict() for name, score in per_task.items()}
    examples = sum(s.examples for s in per_task.values())
    report = {
        "per_file": per_file,
        "per_task": tasks,
        "composite": composite_score(tasks),
        # Misura in piu, mai selezione: senza i casi scritti dal progetto (P0, B4).
        "composite_real": composite_score(
            {name: score.as_dict() for name, score in per_task_real.items()}
        ),
        "json_valid_rate": (
            sum(s.examples - s.parse_failures for s in per_task.values()) / examples
            if examples
            else 0.0
        ),
        "unsupported_mention_rate": (
            sum(s.unsupported_mentions for s in per_task.values())
            / max(1, sum(s.mentions for s in per_task.values()))
        ),
        "seconds": elapsed,
        "generated_tokens_per_second": generated_tokens / elapsed if elapsed else 0.0,
        "decoding": "constrained" if decoders is not None else "greedy",
        "constrained": decoders.stats() if decoders is not None else None,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def sourcedata_benchmark(
    model: Any,
    tokenizer: Any,
    export: Path,
    split: str,
    args: argparse.Namespace,
    out: Path,
    decoders: DecoderFactory | None = None,
) -> dict[str, Any]:
    from ntruth.training.fast_sources import SOURCEDATA_SPEC, sourcedata_examples

    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("licence_closure_id") != args.sourcedata_closure:
        raise SystemExit(
            "il benchmark SourceData richiede la chiusura del manifest (--sourcedata-closure)"
        )
    rows = read_jsonl(export / f"{split}.jsonl")
    rows = rows[: args.limit] if args.limit else rows
    examples = list(sourcedata_examples(export, split, licence=""))[: len(rows)]
    records = [e.to_record() for e in examples]
    texts = generate(model, tokenizer, records, args.batch_size, args.max_tokens, decoders)
    window_tokenizer = None
    if args.window_tokenizer:
        from transformers import AutoTokenizer

        window_tokenizer = AutoTokenizer.from_pretrained(args.window_tokenizer)
    gold_e, pred_e, gold_r, pred_r, cuts = [], [], [], [], []
    for row, text in zip(rows, texts, strict=True):
        tokens = _as_list(row["tokens"])
        detok, spans = detokenize(tokens)
        predicted = parse_output(text)
        items = predicted if isinstance(predicted, list) else []
        entity_tags, role_tags = mentions_to_token_tags(
            [i for i in items if isinstance(i, list)], detok, spans
        )
        gold_e.append(_as_list(row["entity_labels"]))
        gold_r.append(_as_list(row["role_labels"]))
        pred_e.append(entity_tags)
        pred_r.append(role_tags)
        if window_tokenizer is not None:
            encoding = window_tokenizer(
                tokens, is_split_into_words=True, truncation=True, max_length=args.window
            )
            seen = [i for i in encoding.word_ids() if i is not None]
            cuts.append(max(seen) + 1 if seen else 0)
    report: dict[str, Any] = {
        "split": split,
        "rows": len(rows),
        "spec": SOURCEDATA_SPEC.to_dict(),
        "full_text": {
            "entity_micro_f1": span_report(gold_e, pred_e).micro.f1,
            "role_micro_f1": span_report(gold_r, pred_r).micro.f1,
        },
        "reference_lane": {
            "entity_test": 0.8207,
            "entity_test_ensemble": 0.8222,
            "role_test": 0.7966,
        },
    }
    if cuts:
        keep = [(i, k) for i, k in enumerate(cuts) if k]
        report["encoder_window"] = {
            "entity_micro_f1": span_report(
                [gold_e[i][:k] for i, k in keep], [pred_e[i][:k] for i, k in keep]
            ).micro.f1,
            "role_micro_f1": span_report(
                [gold_r[i][:k] for i, k in keep], [pred_r[i][:k] for i, k in keep]
            ).micro.f1,
        }
    out.mkdir(parents=True, exist_ok=True)
    (out / f"sourcedata-{split}.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def checkpoint_dirs(adapter_dir: Path, workdir: Path) -> list[tuple[str, Path]]:
    """Ogni ``NNNNNNN_adapters.safetensors`` diventa una cartella adapter caricabile."""

    config = adapter_dir / "adapter_config.json"
    found: list[tuple[str, Path]] = []
    seen_digests: set[str] = set()
    for weights in [
        *sorted(adapter_dir.glob("*_adapters.safetensors")),
        adapter_dir / "adapters.safetensors",
    ]:
        if not weights.is_file():
            continue
        digest = hashlib.sha256(weights.read_bytes()).hexdigest()
        if digest in seen_digests:
            continue  # l'adapter finale coincide con l'ultimo checkpoint
        seen_digests.add(digest)
        name = (
            weights.stem.replace("_adapters", "")
            if weights.name != "adapters.safetensors"
            else "final"
        )
        target = workdir / name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(config, target / "adapter_config.json")
        shutil.copy(weights, target / "adapters.safetensors")
        found.append((name, target))
    return found


FINGERPRINT = "fingerprint.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_fingerprint(
    args: argparse.Namespace, adapter: Path | None, files: list[Path]
) -> dict[str, Any]:
    """Cio che determina il report di un candidato in dev (greedy, deterministico)."""

    return {
        "model": str(args.model),
        "adapter_sha256": _sha256(adapter / "adapters.safetensors") if adapter else None,
        "eval_files": {path.name: _sha256(path) for path in files},
        "mode": args.mode,
        "limit": args.limit,
        "batch_size": args.batch_size,
        "max_tokens": args.max_tokens,
        "constrained": args.constrained,
        # Solo fuori da mlx: le impronte dei run gia fatti sul Mac restano valide.
        **({"backend": backend} if (backend := getattr(args, "backend", "mlx")) != "mlx" else {}),
    }


def reusable_report(target: Path, fingerprint: dict[str, Any]) -> dict[str, Any] | None:
    """Il report gia scritto per questo candidato, se l'impronta coincide."""

    report, stored = target / "report.json", target / FINGERPRINT
    if not (report.is_file() and stored.is_file()):
        return None
    if json.loads(stored.read_text(encoding="utf-8")) != fingerprint:
        return None
    loaded: dict[str, Any] = json.loads(report.read_text(encoding="utf-8"))
    return loaded


def admissible(report: dict[str, Any], base: dict[str, Any] | None) -> list[str]:
    reasons = []
    if report["json_valid_rate"] < MIN_JSON_VALID:
        reasons.append(f"JSON valido {report['json_valid_rate']:.3f} < {MIN_JSON_VALID}")
    if base is not None and report["unsupported_mention_rate"] > base["unsupported_mention_rate"]:
        reasons.append(
            f"menzioni non nel testo {report['unsupported_mention_rate']:.3f} > base "
            f"{base['unsupported_mention_rate']:.3f}"
        )
    return reasons


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, default=None)
    parser.add_argument("--checkpoints", type=Path, default=None, help="cartella adapter di un run")
    parser.add_argument("--include-base", action="store_true")
    parser.add_argument(
        "--build", type=Path, default=ROOT / "local-data" / "fast-extract" / "build"
    )
    parser.add_argument("--mode", choices=("dev", "test"), default="dev")
    parser.add_argument("--ledger", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--sourcedata-benchmark", type=Path, default=None)
    parser.add_argument("--sourcedata-split", choices=("validation", "test"), default="validation")
    parser.add_argument("--sourcedata-closure", default=None)
    parser.add_argument("--window-tokenizer", default=None)
    parser.add_argument("--window", type=int, default=384)
    parser.add_argument(
        "--constrained",
        action="store_true",
        help="decodifica vincolata: JSON dello schema del task e stringhe copiate dal passaggio",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="riusa i report dei candidati gia valutati con la stessa impronta (solo dev)",
    )
    parser.add_argument(
        "--backend",
        choices=("mlx", "torch"),
        default="mlx",
        help="torch: generazione PyTorch su GPU NVIDIA (lane Colab, training/colab/torch_infer.py)",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.resume and (args.mode != "dev" or args.sourcedata_benchmark is not None):
        raise SystemExit("--resume vale solo per la valutazione dev del build")

    if args.backend == "torch":
        if args.constrained or args.sourcedata_benchmark is not None or args.mode == "test":
            raise SystemExit("--backend torch vale solo per la selezione in dev, greedy")
        sys.path.insert(0, str(ROOT / "training" / "colab"))
        from torch_infer import load as load_torch

        load: Callable[..., Any] = load_torch
    else:
        from mlx_lm import load as load_mlx

        load = load_mlx

    files = sorted((args.build / "eval").glob(f"{args.mode}-*.jsonl"))
    if args.mode == "test":
        if args.checkpoints is not None or args.adapter is None:
            raise SystemExit("il test si esegue su un solo adapter scelto sul dev (--adapter)")
        ledger = args.ledger or (args.adapter.parent / "test_ledger.jsonl")
        key = str(args.adapter.resolve())
        seen = ledger.read_text(encoding="utf-8").splitlines() if ledger.is_file() else []
        if any(json.loads(line)["adapter"] == key for line in seen):
            raise SystemExit(f"test gia eseguito per {key}: non si ripete")
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"adapter": key, "at": time.time()}) + "\n")

    candidates: list[tuple[str, Path | None]] = []
    if args.include_base:
        candidates.append(("base", None))
    workdir = Path(tempfile.mkdtemp(prefix="fast-extract-ckpt-"))
    if args.checkpoints is not None:
        candidates.extend(checkpoint_dirs(args.checkpoints, workdir))
    elif args.adapter is not None:
        candidates.append(("adapter", args.adapter))
    elif not candidates:
        candidates.append(("base", None))

    results: dict[str, Any] = {}
    for name, adapter in candidates:
        target = args.out / name
        fingerprint = run_fingerprint(args, adapter, files)
        previous = reusable_report(target, fingerprint) if args.resume else None
        if previous is not None:
            results[name] = previous
            print(json.dumps({"candidate": name, "resumed": True}), flush=True)
            continue
        loaded = load(str(args.model), adapter_path=str(adapter) if adapter else None)
        model, tokenizer = loaded[0], loaded[1]
        decoders = (
            DecoderFactory(args.model, tokenizer.eos_token_ids, UNIT_TYPES)
            if args.constrained
            else None
        )
        if args.sourcedata_benchmark is not None:
            results[name] = sourcedata_benchmark(
                model,
                tokenizer,
                args.sourcedata_benchmark,
                args.sourcedata_split,
                args,
                target,
                decoders,
            )
        else:
            results[name] = evaluate(model, tokenizer, files, args, target, decoders)
            (target / FINGERPRINT).write_text(
                json.dumps(fingerprint, indent=2) + "\n", encoding="utf-8"
            )
            print(
                json.dumps(
                    {
                        "candidate": name,
                        "composite": round(results[name]["composite"], 4),
                        "json_valid": round(results[name]["json_valid_rate"], 4),
                        "unsupported": round(results[name]["unsupported_mention_rate"], 4),
                    }
                ),
                flush=True,
            )
        del model

    if args.mode == "dev" and args.sourcedata_benchmark is None and len(results) > 1:
        base = results.get("base")
        verdicts = {name: admissible(r, base) for name, r in results.items() if name != "base"}
        ranked = sorted(
            ((name, r) for name, r in results.items() if name != "base" and not verdicts[name]),
            key=lambda item: item[1]["composite"],
            reverse=True,
        )
        best = ranked[0] if ranked else None
        selected = (
            best[0]
            if best and (base is None or best[1]["composite"] > base["composite"])
            else "base"
        )
        selection: dict[str, Any] = {
            "selected": selected,
            "constraints": {
                "min_json_valid": MIN_JSON_VALID,
                "unsupported_not_above_base": True,
                "target_unsupported": TARGET_UNSUPPORTED,
            },
            "rejected": {name: reasons for name, reasons in verdicts.items() if reasons},
            "composite": {name: r["composite"] for name, r in results.items()},
            "unsupported_mention_rate": {
                name: r["unsupported_mention_rate"] for name, r in results.items()
            },
        }
        chosen = dict(candidates).get(str(selection["selected"]))
        if chosen is not None:
            # Copia persistente dell'adapter scelto: il test si esegue su questa cartella.
            shutil.copytree(chosen, args.out / "selected-adapter", dirs_exist_ok=True)
            selection["selected_adapter"] = str(args.out / "selected-adapter")
        (args.out / "selection.json").write_text(
            json.dumps(selection, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(selection, indent=2))
    shutil.rmtree(workdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
