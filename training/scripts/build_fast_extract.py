#!/usr/bin/env python3
"""Costruisce il corpus dell'estrattore rapido (Train A pre-grafo) per MiniCPM5-2B.

Legge le fonti dall'archivio dati esterno (mai dal repository), le converte in
esempi a citazione (``ntruth.training.fast_sources``), poi:

1. **split per gruppo**: split ufficiali delle fonti, gruppi = articolo (DOI),
   protocollo o grafo sintetico; X-WLP eredita lo split del protocollo WLP;
2. **duplicati**: i protocolli WLP quasi identici (MinHash, Jaccard >= 0.8) a un
   protocollo di dev o test escono dal training;
3. **contaminazione**: nessun esempio di training condivide un 13-gramma con B4,
   sonde, casi di validazione locali o testi di dev e test;
4. **lunghezza**: token misurati con il tokenizer e il chat template di MiniCPM
   (pensiero spento); gli esempi oltre ``--max-seq-length`` vengono scartati;
5. **mixing** per task con tetti per fonte, deterministico (seed);
6. scrive ``train.jsonl``/``valid.jsonl`` (formato chat MLX-LM), gli insiemi di
   valutazione per fonte e un manifest con hash, licenze e statistiche.

Uso:
  export NTRUTH_DATA_ARCHIVE=<radice N-Truth-Datasets>
  uv run python training/scripts/build_fast_extract.py \\
    --sourcedata-closure LSC-SOURCEDATA-20260825 --out local-data/fast-extract/build
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.data_audit import (  # noqa: E402
    minhash_signatures,
    near_duplicate_pairs,
    ngrams,
    normalize_for_dedup,
)
from ntruth.training.fast_extract import (  # noqa: E402
    FAST_EXTRACT_VERSION,
    FastExample,
)
from ntruth.training.fast_sources import (  # noqa: E402
    b4_examples,
    gold_integrity,
    measeval_examples,
    p0_examples,
    read_jsonl,
    read_text_file,
    sciriff_examples,
    sourcedata_examples,
    visible_files,
    wlp_examples,
    xwlp_examples,
)
from ntruth.training.silver_methods import (  # noqa: E402
    SILVER_SOURCE,
    SILVER_TARGETED2_SOURCE,
    SILVER_TARGETED_SOURCE,
    silver_examples,
)

EXTERNAL = "external_corpora/20260927"
WLP_DIR = f"{EXTERNAL}/wlp_wnut2020/WNUT_2020_NER-9a02914e00f0a16c0c6820c4285dd72403a5a5a8/data"
XWLP_DIR = f"{EXTERNAL}/xwlp/textlabs-xwlp-data-db06ed1f27f9e9ef86a7324df5a0ee3607956db1/data"
SCIRIFF_DIR = f"{EXTERNAL}/sciriff/snapshot/4096"
MEASEVAL_DIR = "processed/measeval/1fa738b6bc9b72c84c88a80344ca3ab39a310a44"
#: Licenza per articolo (Crossref, versione pubblicata): D2 la richiede prima di ogni uso
#: non locale; gli articoli non CC BY escono dal build in ogni caso.
MEASEVAL_ATTRIBUTION = "manifests/licenses/measeval_attribution_20260927.json"
SOURCEDATA_DIR = "training_ready/entity_roles_sourcedata/v2.0.3"
WLP_SPLITS = {
    "train_data": "train",
    "dev_data": "validation",
    "test_data": "test",
    "test_data_2020": "test",
}

#: Tetti di training per (fonte, task): bilanciano i task senza gonfiare le fonti piccole.
DEFAULT_CAPS: dict[tuple[str, str], int] = {
    ("sourcedata", "entities"): 6000,
    ("wlp", "entities"): 1200,
    ("wlp", "events"): 1200,
    ("wlp", "quantities"): 900,
    ("xwlp", "events"): 400,
    ("xwlp", "relations"): 400,
    ("measeval", "quantities"): 200,
    ("p0_synthetic", "entities"): 400,
    ("p0_synthetic", "counts"): 500,
    ("p0_synthetic", "relations"): 400,
    ("sciriff", "general"): 2400,
}
#: Ripetizioni ammesse per le fonti piccole e preziose (MeasEval, X-WLP tipizzato).
UPSAMPLE = {("measeval", "quantities"): 3, ("xwlp", "events"): 2}
#: Quota massima di esempi con target vuoto per (fonte, task).
MAX_EMPTY_SHARE = 0.25
#: Quota massima di finestre X-WLP scartate per span disallineati (``xwlp_examples``).
XWLP_MAX_DROPPED = 0.05
#: Esempi di sviluppo per fonte e task (selezione dei checkpoint).
DEV_PER_SOURCE_TASK = 150
#: Tetti del silver dai Metodi reali (E19), per task: di fatto tutto il disponibile, con
#: la stessa quota di target vuoti delle altre fonti.
SILVER_CAPS: dict[str, int] = {
    "entities": 1500,
    "counts": 1500,
    "relations": 1500,
    "quantities": 1500,
}


def sha256_lines(lines: Iterable[str]) -> str:
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode("utf-8"))
    return digest.hexdigest()


def measeval_licence_exclusions(
    archive: Path, examples: Sequence[FastExample]
) -> tuple[set[str], dict[str, Any]]:
    """Articoli MeasEval senza licenza CC BY verificata (tutti, se manca la tabella)."""

    groups = {e.group_id for e in examples if e.source == "measeval"}
    path = archive / MEASEVAL_ATTRIBUTION
    if not path.is_file():
        return groups, {"missing": MEASEVAL_ATTRIBUTION, "excluded_documents": sorted(groups)}
    table = json.loads(path.read_text(encoding="utf-8"))
    verified = {d["document_id"] for d in table["documents"] if d["status"] == "CC_BY_VERIFIED"}
    excluded = groups - verified
    return excluded, {
        "path": MEASEVAL_ATTRIBUTION,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "cc_by_verified": len(groups & verified),
        "excluded_documents": sorted(excluded),
    }


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def silver_source_of(directory: Path) -> str:
    """Fonte degli esempi: il silver mirato (profilo della selezione) ha tetti e dev propri."""

    manifest = directory / "selection_manifest.json"
    if manifest.is_file():
        profile = json.loads(manifest.read_text(encoding="utf-8")).get("profile")
        if profile == "targeted":
            return SILVER_TARGETED_SOURCE
        if profile == "targeted2":
            return SILVER_TARGETED2_SOURCE
    return SILVER_SOURCE


def load_silver(directory: Path) -> tuple[list[FastExample], dict[str, Any]]:
    """Esempi silver dall'annotazione finale (concorde o adjudicata) di ``reconcile.py``."""

    passages = read_jsonl(directory / "passages.jsonl")
    final = {row["passage_id"]: row for row in read_jsonl(directory / "final.jsonl")}
    source = silver_source_of(directory)
    examples = silver_examples(passages, final, source)
    report_path = directory / "reconcile_report.json"
    info: dict[str, Any] = {
        "directory": directory.name,
        "passages_sha256": sha256_file(directory / "passages.jsonl"),
        "final_sha256": sha256_file(directory / "final.jsonl"),
        "reconcile_report_sha256": sha256_file(report_path) if report_path.is_file() else None,
        "passages_final": len(final),
        "examples": len(examples),
        "by_split": dict(Counter(e.split for e in examples)),
        "resolution": dict(Counter(str(e.metadata["resolution"]) for e in examples)),
        "use": "silver, non gold: training e selezione dell'estrattore; test silver separato",
    }
    return examples, info


def wlp_split_map(root: Path) -> dict[str, str]:
    mapping = {}
    for folder, split in WLP_SPLITS.items():
        for txt in visible_files(root / folder / "Standoff_Format", "*.txt"):
            mapping[txt.stem] = split
    return mapping


def wlp_leaking_train_protocols(root: Path, split_of: dict[str, str]) -> tuple[set[str], int]:
    """Protocolli di training quasi identici a un protocollo di dev o test."""

    names, texts = [], []
    for folder in WLP_SPLITS:
        for txt in visible_files(root / folder / "Standoff_Format", "*.txt"):
            names.append(txt.stem)
            texts.append(read_text_file(txt))
    exact: dict[str, list[int]] = defaultdict(list)
    for index, text in enumerate(texts):
        exact[normalize_for_dedup(text)].append(index)
    pairs, _ = near_duplicate_pairs(minhash_signatures(texts), threshold=0.8)
    linked = [(a, b) for a, b, _ in pairs] + [
        (group[0], other) for group in exact.values() for other in group[1:]
    ]
    leaking: set[str] = set()
    cross = 0
    for a, b in linked:
        sa, sb = split_of[names[a]], split_of[names[b]]
        if sa == sb:
            continue
        cross += 1
        if sa == "train":
            leaking.add(names[a])
        if sb == "train":
            leaking.add(names[b])
    return leaking, cross


def load_p0(out_dir: Path) -> list[dict[str, Any]]:
    snapshot = out_dir / "p0-1.1.0"
    if not (snapshot / "train.jsonl").is_file():
        from ntruth.training.p0_synthetic import write_snapshot

        write_snapshot(
            snapshot,
            n_train=2000,
            n_val=300,
            seed=13,
            dev_cases_path=ROOT / "benchmarks" / "fewshot_p0" / "cases.jsonl",
        )
    return [
        row for name in ("train.jsonl", "validation.jsonl") for row in read_jsonl(snapshot / name)
    ]


def load_sciriff(root: Path, split: str) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    files = sorted((root / SCIRIFF_DIR).glob(f"{split}-*.parquet"))
    rows: list[dict[str, Any]] = []
    for path in files:
        if path.name.startswith("._"):
            continue
        rows.extend(pq.read_table(path, columns=["input", "output", "_instance_id"]).to_pylist())
    return rows


def evaluation_references(exclude: Sequence[FastExample]) -> dict[str, str]:
    """Testi che il training non deve contenere: dev/test delle fonti piu i set N-Truth."""

    refs = {f"heldout:{e.example_id}": e.text for e in exclude if e.text}
    cases = ROOT / "benchmarks" / "fewshot_p0" / "cases.jsonl"
    if cases.is_file():
        for case in read_jsonl(cases):
            refs[f"b4:{case['case_id']}"] = str(case.get("source_text", ""))
    probes = ROOT / "local-data" / "pipeline" / "evaluation" / "contrast_probes.jsonl"
    if probes.is_file():
        for probe in read_jsonl(probes):
            refs[f"probe:{probe['probe_id']}"] = probe["text"]
    # Casi di validazione locale (mai nel repository): qualunque raccolta sotto local-data/validation.
    for path in sorted((ROOT / "local-data" / "validation").glob("*/ir_text/*.txt")):
        refs[f"local-validation:{path.stem}"] = path.read_text(encoding="utf-8")
    return refs


def contaminated(train: Sequence[FastExample], refs: dict[str, str]) -> dict[str, list[str]]:
    index: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for ref_id, text in refs.items():
        for gram in ngrams(text):
            index[gram].add(ref_id)
    hits: dict[str, list[str]] = {}
    for example in train:
        text = example.text or example.spec.instruction
        found: set[str] = set()
        for gram in ngrams(text):
            found |= index.get(gram, set())
        if found:
            hits[example.example_id] = sorted(found)[:5]
    return hits


def token_lengths(examples: Sequence[FastExample], model_dir: Path) -> dict[str, tuple[int, int]]:
    from mlx_lm.tokenizer_utils import load as load_tokenizer

    tokenizer = load_tokenizer(model_dir)
    lengths = {}
    for example in examples:
        messages = example.messages()
        full = tokenizer.apply_chat_template(messages, enable_thinking=False)
        prompt = tokenizer.apply_chat_template(
            messages[:-1], add_generation_prompt=True, enable_thinking=False
        )
        lengths[example.example_id] = (len(full), len(full) - len(prompt))
    return lengths


def dev_rng(seed: int, key: tuple[str, str]) -> random.Random:
    """Generatore del campione di sviluppo di (fonte, task), indipendente dal resto.

    Fino a E21 il dev usava il generatore del build dopo il mix del training: una
    correzione a una fonte (le finestre X-WLP) cambiava i campioni di tutte. Ora una
    fonte cambia solo il proprio dev.
    """

    return random.Random(f"dev:{seed}:{key[0]}/{key[1]}")


def take(
    examples: Sequence[FastExample], cap: int, rng: random.Random, upsample: int = 1
) -> list[FastExample]:
    """Campione bilanciato per gruppo (round-robin) con quota di target vuoti limitata."""

    empty = [e for e in examples if not e.target]
    full = [e for e in examples if e.target]
    allowed_empty = int(MAX_EMPTY_SHARE * min(cap, len(full) * upsample + len(empty)))
    rng.shuffle(empty)
    pool = full + empty[:allowed_empty]
    by_group: dict[str, list[FastExample]] = defaultdict(list)
    for example in sorted(pool, key=lambda e: e.example_id):
        by_group[example.group_id].append(example)
    groups = sorted(by_group)
    rng.shuffle(groups)
    for group in groups:
        rng.shuffle(by_group[group])
    picked: list[FastExample] = []
    round_index = 0
    while len(picked) < cap and any(len(by_group[g]) > round_index for g in groups):
        for group in groups:
            if round_index < len(by_group[group]) and len(picked) < cap:
                picked.append(by_group[group][round_index])
        round_index += 1
    repeats = [e for _ in range(upsample - 1) for e in picked]
    return (picked + repeats)[: max(cap, len(picked))] if upsample > 1 else picked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=os.environ.get("NTRUTH_DATA_ARCHIVE"))
    parser.add_argument("--out", type=Path, default=ROOT / "local-data" / "fast-extract" / "build")
    parser.add_argument(
        "--model", type=Path, default=ROOT / "models" / "local" / "minicpm5-2b-bf16"
    )
    parser.add_argument("--sourcedata-closure", default=None)
    parser.add_argument("--sourcedata-train-cap", type=int, default=None)
    parser.add_argument("--max-seq-length", type=int, default=2048)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument(
        "--silver",
        type=Path,
        action="append",
        default=None,
        help="cartella silver con passages.jsonl e final.jsonl (ripetibile: base e mirato)",
    )
    parser.add_argument(
        "--silver-upsample",
        action="append",
        default=[],
        metavar="TASK=K",
        help="ripete K volte gli esempi silver di training del task (pesi per compito)",
    )
    args = parser.parse_args()
    upsample_silver = {
        task: int(times) for task, times in (item.split("=", 1) for item in args.silver_upsample)
    }
    if args.archive is None:
        raise SystemExit("indicare --archive o NTRUTH_DATA_ARCHIVE (radice N-Truth-Datasets)")
    archive: Path = args.archive
    rng = random.Random(args.seed)
    caps = dict(DEFAULT_CAPS)
    if args.sourcedata_train_cap is not None:
        caps[("sourcedata", "entities")] = args.sourcedata_train_cap
    report: dict[str, Any] = {"schema_version": FAST_EXTRACT_VERSION, "sources": {}}
    examples: list[FastExample] = []

    # SourceData: solo con la chiusura di licenza del manifest.
    sd_dir = archive / SOURCEDATA_DIR
    sd_manifest = json.loads((sd_dir / "manifest.json").read_text(encoding="utf-8"))
    if args.sourcedata_closure and sd_manifest.get("licence_closure_id") == args.sourcedata_closure:
        licence = f"SourceData CC-BY-4.0; {args.sourcedata_closure}; D1 local auxiliary"
        for split in ("train", "validation", "test"):
            examples.extend(sourcedata_examples(sd_dir, split, licence=licence))
        report["sources"]["sourcedata"] = {"closure": args.sourcedata_closure}
    else:
        report["sources"]["sourcedata"] = {"excluded": "chiusura di licenza non dichiarata"}

    # MeasEval: D2, training su train (post-rimozione), sviluppo su validation; test escluso.
    me_dir = archive / MEASEVAL_DIR
    for split in ("train", "validation"):
        examples.extend(measeval_examples(me_dir, split))
    excluded_groups, attribution = measeval_licence_exclusions(archive, examples)
    report["sources"]["measeval"] = {
        "test": "escluso: D2 ammette solo smoke di formato",
        "attribution_table": attribution,
    }

    # WLP + X-WLP con split allineati e protocolli duplicati fuori dal training.
    wlp_root = archive / WLP_DIR
    split_of = wlp_split_map(wlp_root)
    leaking, cross_pairs = wlp_leaking_train_protocols(wlp_root, split_of)
    for folder, split in WLP_SPLITS.items():
        allowed = {name for name, s in split_of.items() if s == split and name not in leaking}
        examples.extend(wlp_examples(wlp_root, folder, split, allowed))
    xwlp_split = {name: split for name, split in split_of.items() if name not in leaking}
    xwlp_stats: dict[str, int] = {}
    examples.extend(xwlp_examples(archive / XWLP_DIR, xwlp_split, stats=xwlp_stats))
    report["sources"]["wlp"] = {
        "cross_split_duplicate_links": cross_pairs,
        "train_protocols_removed_as_duplicates": sorted(leaking),
    }
    report["sources"]["xwlp"] = {"alignment": xwlp_stats}
    if xwlp_stats.get("windows_dropped_misaligned", 0) > XWLP_MAX_DROPPED * max(
        1, xwlp_stats.get("windows", 0)
    ):
        raise SystemExit(f"X-WLP: troppi span disallineati {xwlp_stats}")

    # P0 sintetico 1.1.0 (generatore corretto), rigenerato in local-data.
    p0, p0_stats = p0_examples(load_p0(args.out.parent))
    examples.extend(p0)
    report["sources"]["p0_synthetic"] = p0_stats

    # B4 DEVELOPMENT: solo sviluppo, stesso inventario canonico di unita di P0.
    cases = ROOT / "benchmarks" / "fewshot_p0" / "cases.jsonl"
    if cases.is_file():
        examples.extend(b4_examples(cases))
        report["sources"]["b4"] = {"use": "solo sviluppo (selezione), mai training"}

    # SciRIFF: sotto-task con licenza chiara.
    for split, target_split in (("train", "train"), ("validation", "validation")):
        examples.extend(sciriff_examples(load_sciriff(archive, split), target_split))

    # Gruppi disgiunti tra split per costruzione; si verifica comunque.
    split_by_group: dict[str, set[str]] = defaultdict(set)
    for example in examples:
        split_by_group[example.group_id].add(example.split)
    leaking_groups = {g for g, s in split_by_group.items() if len(s) > 1}
    if leaking_groups:
        raise SystemExit(f"gruppi in piu split: {sorted(leaking_groups)[:5]}")

    train_pool = [e for e in examples if e.split == "train"]
    heldout = [e for e in examples if e.split in {"validation", "test"}]
    hits = contaminated(train_pool, evaluation_references(heldout))
    train_pool = [e for e in train_pool if e.example_id not in hits]
    report["contamination"] = {
        "removed": len(hits),
        "removed_by_source": dict(Counter(i.split(":", 1)[0] for i in hits)),
        "matched_reference_kinds": dict(
            Counter(
                ref.split(":", 2)[0] + ":" + ref.split(":", 2)[1]
                for v in hits.values()
                for ref in v
            )
        ),
        "examples": dict(list(hits.items())[:20]),
    }

    # Mixing per (fonte, task).
    by_key: dict[tuple[str, str], list[FastExample]] = defaultdict(list)
    for example in train_pool:
        by_key[(example.source, example.spec.task.value)].append(example)
    train: list[FastExample] = []
    for key in sorted(by_key):
        cap = caps.get(key, 0)
        chosen = take(by_key[key], cap, rng, UPSAMPLE.get(key, 1)) if cap else []
        train.extend(chosen)
        report.setdefault("mixing", {})[f"{key[0]}/{key[1]}"] = {
            "available": len(by_key[key]),
            "chosen": len(chosen),
        }

    # Sviluppo (selezione) e test, per fonte e task.
    dev_pool: dict[tuple[str, str], list[FastExample]] = defaultdict(list)
    test_pool: dict[tuple[str, str], list[FastExample]] = defaultdict(list)
    for example in heldout:
        target = dev_pool if example.split == "validation" else test_pool
        target[(example.source, example.spec.task.value)].append(example)
    dev = {
        key: take(items, DEV_PER_SOURCE_TASK, dev_rng(args.seed, key))
        for key, items in sorted(dev_pool.items())
    }

    # Lunghezze reali in token e filtro.
    lengths = token_lengths([*train, *(e for items in dev.values() for e in items)], args.model)
    too_long = {i for i, (total, _) in lengths.items() if total > args.max_seq_length}
    train = [e for e in train if e.example_id not in too_long]
    dev = {k: [e for e in v if e.example_id not in too_long] for k, v in dev.items()}
    rng.shuffle(train)
    # Filtro di licenza per ultimo: non consuma il generatore casuale, quindi il mix
    # delle altre fonti, lo sviluppo e valid.jsonl restano identici.
    train = [e for e in train if e.group_id not in excluded_groups]
    dev = {k: [e for e in v if e.group_id not in excluded_groups] for k, v in dev.items()}

    # Silver dai Metodi reali (E19). Tutto dopo il resto e con un generatore suo: senza
    # --silver il build e identico byte per byte; con --silver cambiano solo l'aggiunta,
    # l'ordine del training e gli esempi di altre fonti che toccano il dev/test silver.
    silver_dev: dict[tuple[str, str], list[FastExample]] = {}
    if args.silver:
        silver_rng = random.Random(f"silver:{args.seed}")
        silver: list[FastExample] = []
        loaded_infos: dict[str, dict[str, Any]] = {}
        for directory in args.silver:
            loaded, loaded_info = load_silver(directory)
            silver.extend(loaded)
            loaded_infos[silver_source_of(directory)] = loaded_info
        silver_train = [e for e in silver if e.split == "train"]
        silver_heldout = [e for e in silver if e.split in {"validation", "test"}]
        silver_hits = contaminated(silver_train, evaluation_references([*heldout, *silver_heldout]))
        silver_train = [e for e in silver_train if e.example_id not in silver_hits]
        back_hits = contaminated(
            train, {f"heldout:{e.example_id}": e.text for e in silver_heldout if e.text}
        )
        train = [e for e in train if e.example_id not in back_hits]
        by_task: dict[tuple[str, str], list[FastExample]] = defaultdict(list)
        for example in silver_train:
            by_task[(example.source, example.spec.task.value)].append(example)
        silver_chosen: list[FastExample] = []
        for source, task in sorted(by_task):
            picked = take(by_task[(source, task)], SILVER_CAPS[task], silver_rng)
            repeats = upsample_silver.get(task, 1)
            # Pesi per compito (varianti F): ripetizioni dopo la scelta, stesso generatore.
            picked = [e for e in picked for _ in range(repeats)]
            silver_chosen.extend(picked)
            report.setdefault("mixing", {})[f"{source}/{task}"] = {
                "available": len(by_task[(source, task)]),
                "chosen": len(picked),
                **({"upsample": repeats} if repeats > 1 else {}),
            }
        silver_dev_pool: dict[tuple[str, str], list[FastExample]] = defaultdict(list)
        for example in silver_heldout:
            key = (example.source, example.spec.task.value)
            (silver_dev_pool if example.split == "validation" else test_pool)[key].append(example)
        silver_dev = {
            key: take(items, DEV_PER_SOURCE_TASK, dev_rng(args.seed, key))
            for key, items in sorted(silver_dev_pool.items())
        }
        silver_lengths = token_lengths(
            [*silver_chosen, *(e for items in silver_dev.values() for e in items)], args.model
        )
        silver_long = {i for i, (t, _) in silver_lengths.items() if t > args.max_seq_length}
        silver_chosen = [e for e in silver_chosen if e.example_id not in silver_long]
        silver_dev = {
            k: [e for e in v if e.example_id not in silver_long] for k, v in silver_dev.items()
        }
        lengths.update(silver_lengths)
        train = [*train, *silver_chosen]
        silver_rng.shuffle(train)
        silver_info: dict[str, Any] = {
            "train_chosen": len(silver_chosen),
            "dropped_too_long": len(silver_long),
            "contamination_removed": len(silver_hits),
            "other_sources_removed_for_silver_heldout": len(back_hits),
            "rng": "random.Random('silver:<seed>'), separato dal resto del build",
            "valid_jsonl": "invariato: il silver entra solo nei file eval/ di sviluppo e test",
        }
        # Una sola cartella: il report resta quello di E19 (stesse chiavi).
        if len(loaded_infos) == 1:
            ((name, first_info),) = loaded_infos.items()
            report["sources"][name] = {**first_info, **silver_info}
        else:
            report["sources"]["silver"] = {"directories": loaded_infos, **silver_info}
    totals = sorted(lengths[e.example_id][0] for e in train)
    answers = sorted(lengths[e.example_id][1] for e in train)

    def pct(values: list[int], q: float) -> int:
        return values[min(len(values) - 1, int(q * len(values)))] if values else 0

    report["tokens"] = {
        "train_examples": len(train),
        "dropped_too_long": len(too_long),
        "train_tokens_total": sum(totals),
        "train_answer_tokens_total": sum(answers),
        "per_example_p50_p95_max": [
            pct(totals, 0.5),
            pct(totals, 0.95),
            totals[-1] if totals else 0,
        ],
        "answer_p50_p95_max": [
            pct(answers, 0.5),
            pct(answers, 0.95),
            answers[-1] if answers else 0,
        ],
    }
    report["train_by_task"] = dict(Counter(e.spec.task.value for e in train))
    report["train_by_source"] = dict(Counter(e.source for e in train))
    report["licences"] = sorted({e.licence for e in train})

    # Scrittura.
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "eval").mkdir(exist_ok=True)
    train_lines = [json.dumps({"messages": e.messages()}, ensure_ascii=False) + "\n" for e in train]
    dev_flat = [e for items in dev.values() for e in items]
    random.Random(f"valid:{args.seed}").shuffle(dev_flat)
    valid_lines = [
        json.dumps({"messages": e.messages()}, ensure_ascii=False) + "\n" for e in dev_flat[:600]
    ]
    (args.out / "train.jsonl").write_text("".join(train_lines), encoding="utf-8")
    (args.out / "valid.jsonl").write_text("".join(valid_lines), encoding="utf-8")
    eval_files = {}
    for kind, pool in (("dev", {**dev, **silver_dev}), ("test", test_pool)):
        for (source, task), items in sorted(pool.items()):
            lines = [json.dumps(e.to_record(), ensure_ascii=False) + "\n" for e in items]
            name = f"{kind}-{source}-{task}.jsonl"
            (args.out / "eval" / name).write_text("".join(lines), encoding="utf-8")
            eval_files[name] = {"examples": len(lines), "sha256": sha256_lines(lines)}
    report["files"] = {
        "train.jsonl": {"examples": len(train_lines), "sha256": sha256_lines(train_lines)},
        "valid.jsonl": {"examples": len(valid_lines), "sha256": sha256_lines(valid_lines)},
        "eval": eval_files,
    }
    unique_train = {e.example_id: e for e in train}
    report["gold_integrity"] = {
        "train": gold_integrity(unique_train.values()),
        "eval": gold_integrity(
            e
            for pool in ({**dev, **silver_dev}, test_pool)
            for items in pool.values()
            for e in items
        ),
    }
    report["scope"] = (
        "LOCAL_AUXILIARY_ENGINEERING_ONLY: mai validazione N-Truth, nessuna redistribuzione"
    )
    (args.out / "manifest.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    summary = {k: report[k] for k in ("tokens", "train_by_task", "train_by_source")}
    summary["contamination_removed"] = len(hits)
    summary["wlp_train_protocols_removed"] = len(leaking)
    summary["xwlp_alignment"] = xwlp_stats
    summary["gold_mentions_broken_over_2pct"] = {
        f"{part}:{key}": row
        for part, rows in report["gold_integrity"].items()
        for key, row in rows.items()
        if row["mentions"] and (row["not_in_text"] + row["cut_words"]) > 0.02 * row["mentions"]
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
