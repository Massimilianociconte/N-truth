"""Flusso del silver a riga di comando: controllo del lotto, contese, adjudication, finale.

Testi inventati; nessun accesso al volume dati.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SILVER = ROOT / "training" / "silver"

P1 = "Twelve mice were housed four per cage. Brains were collected from the mice."
P2 = "Cells were seeded in 24-well plates. At least 100 cells per well were counted."


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _run(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SILVER / script), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _count(quote: str, n: int, quantifier: str, unit: str) -> dict[str, Any]:
    return {
        "quote": quote,
        "n": n,
        "low": None,
        "high": None,
        "quantifier": quantifier,
        "unit": unit,
    }


def _annotation(pid: str, **tasks: Any) -> dict[str, Any]:
    base = {"units": [], "counts": [], "relations": [], "quantities": [], "skip": {}}
    return {"passage_id": pid, **base, **tasks}


def test_batch_check_disputes_adjudication_and_final(tmp_path: Path) -> None:
    passages = [
        {"passage_id": "PMC1:a", "text": P1, "split": "train", "leakage_group": "d1"},
        {"passage_id": "PMC2:b", "text": P2, "split": "validation", "leakage_group": "d2"},
    ]
    _write(tmp_path / "passages.jsonl", passages)
    _write(
        tmp_path / "batches" / "batch-001.jsonl",
        [{k: p[k] for k in ("passage_id", "text")} for p in passages],
    )
    counts_1 = [
        _count("Twelve mice", 12, "EXACT", "Animal"),
        _count("four per cage", 4, "EXACT", "Animal"),
    ]
    a = [
        _annotation(
            "PMC1:a",
            units=[["mice", "Animal"], ["cage", "Cage"]],
            counts=counts_1,
            relations=[["nested_in", "mice", "cage"], ["derived_from", "Brains", "mice"]],
        ),
        _annotation(
            "PMC2:b",
            units=[["Cells", "Cell"], ["plates", "Plate"], ["well", "Well"]],
            counts=[_count("At least 100 cells per well", 100, "LOWER_BOUND", "Cell")],
            relations=[["nested_in", "Cells", "plates"]],
        ),
    ]
    b = json.loads(json.dumps(a))
    b[1]["relations"] = [["nested_in", "Cells", "plates"], ["nested_in", "cells", "well"]]
    b[0]["skip"] = {"quantities": "unsure"}
    del b[0]["quantities"]
    _write(tmp_path / "annotations" / "pass-a" / "batch-001.jsonl", a)
    _write(tmp_path / "annotations" / "pass-b" / "batch-001.jsonl", b)

    for name in ("pass-a", "pass-b"):
        result = _run(
            "check_batch.py", "--dir", str(tmp_path), "--pass", name, "--batch", "batch-001"
        )
        assert result.returncode == 0, result.stdout
        assert result.stdout.strip().endswith("OK")

    # Un errore di copiatura viene segnalato e fa fallire il controllo.
    broken = json.loads(json.dumps(a))
    broken[0]["units"] = [["rats", "Animal"]]
    _write(tmp_path / "annotations" / "pass-c" / "batch-001.jsonl", broken)
    result = _run(
        "check_batch.py", "--dir", str(tmp_path), "--pass", "pass-c", "--batch", "batch-001"
    )
    assert result.returncode == 1 and "rats" in result.stdout

    result = _run("reconcile.py", "--dir", str(tmp_path), "--only-batch", "batch-001")
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["disputes"] == 1
    dispute = json.loads((tmp_path / "disputes" / "batch-001.jsonl").read_text())
    assert dispute["task"] == "relations" and dispute["passage_id"] == "PMC2:b"
    assert not (tmp_path / "final.jsonl").exists()

    _write(
        tmp_path / "annotations" / "adjudication" / "batch-001.jsonl",
        [{"passage_id": "PMC2:b", "relations": [["nested_in", "Cells", "plates"]], "skip": {}}],
    )
    result = _run(
        "check_batch.py",
        "--dir",
        str(tmp_path),
        "--pass",
        "adjudication",
        "--batch",
        "batch-001",
        "--partial",
    )
    assert result.returncode == 0, result.stdout

    result = _run("reconcile.py", "--dir", str(tmp_path))
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["outcome"]["relations:adjudicated"] == 1
    assert report["outcome"]["quantities:skipped"] == 1
    final = {
        r["passage_id"]: r
        for r in map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    }
    assert final["PMC2:b"]["_resolution"]["relations"] == "adjudicated"
    assert "quantities" not in final["PMC1:a"]
    assert [c["n"] for c in final["PMC1:a"]["counts"]] == [12, 4]


def test_review_corrections_override_agreed_tasks_and_can_drop_them(tmp_path: Path) -> None:
    passages = [{"passage_id": "PMC1:a", "text": P1, "split": "train", "leakage_group": "d1"}]
    _write(tmp_path / "passages.jsonl", passages)
    _write(tmp_path / "batches" / "batch-001.jsonl", [{"passage_id": "PMC1:a", "text": P1}])
    # Le due passate concordano su una relazione sbagliata e sulle quantita.
    agreed = _annotation(
        "PMC1:a",
        units=[["mice", "Animal"], ["cage", "Cage"]],
        counts=[_count("Twelve mice", 12, "EXACT", "Animal")],
        relations=[["nested_in", "cage", "mice"]],
    )
    for name in ("pass-a", "pass-b"):
        _write(tmp_path / "annotations" / name / "batch-001.jsonl", [agreed])
    _write(
        tmp_path / "annotations" / "review" / "batch-001.jsonl",
        [
            {
                "passage_id": "PMC1:a",
                "relations": [
                    ["nested_in", "mice", "cage"],
                    ["derived_from", "Brains", "mice"],
                ],
                "skip": {"counts": "four per cage is also a count"},
            }
        ],
    )
    result = _run(
        "check_batch.py",
        "--dir",
        str(tmp_path),
        "--pass",
        "review",
        "--batch",
        "batch-001",
        "--corrections",
    )
    assert result.returncode == 0, result.stdout

    result = _run("reconcile.py", "--dir", str(tmp_path))
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["outcome"]["relations:reviewed"] == 1
    assert report["outcome"]["counts:dropped_by_review"] == 1
    assert report["passes"]["review"] == 1
    (record,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert record["_resolution"] == {
        "units": "agreed",
        "relations": "reviewed",
        "quantities": "agreed",
    }
    assert record["relations"][0] == ["nested_in", "mice", "cage"]
    assert "counts" not in record


def test_invalid_review_correction_removes_the_task(tmp_path: Path) -> None:
    passages = [{"passage_id": "PMC1:a", "text": P1, "split": "train", "leakage_group": "d1"}]
    _write(tmp_path / "passages.jsonl", passages)
    _write(tmp_path / "batches" / "batch-001.jsonl", [{"passage_id": "PMC1:a", "text": P1}])
    agreed = _annotation("PMC1:a", units=[["mice", "Animal"], ["cage", "Cage"]])
    for name in ("pass-a", "pass-b"):
        _write(tmp_path / "annotations" / name / "batch-001.jsonl", [agreed])
    _write(
        tmp_path / "annotations" / "review" / "batch-001.jsonl",
        [{"passage_id": "PMC1:a", "units": [["rats", "Animal"]], "skip": {}}],
    )
    result = _run("reconcile.py", "--dir", str(tmp_path))
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["outcome"]["units:review_invalid"] == 1
    (record,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert "units" not in record


def test_normalize_and_stage_layers_in_reconcile(tmp_path: Path) -> None:
    text = "Twelve mice were housed four mice per cage. Mouse brains were collected."
    _write(
        tmp_path / "passages.jsonl",
        [{"passage_id": "PMC1:a", "text": text, "split": "train", "leakage_group": "d1"}],
    )
    row = _annotation(
        "PMC1:a",
        units=[["mice", "Animal"], ["cage", "Cage"], ["Mouse", "Animal"], ["brains", "Tissue"]],
        counts=[_count("Twelve mice", 12, "EXACT", "Animal")],
        relations=[],
    )
    _write(tmp_path / "annotations" / "pass-a" / "batch-001.jsonl", [row])
    _write(tmp_path / "annotations" / "pass-b" / "batch-001.jsonl", [row])

    result = _run("reconcile.py", "--dir", str(tmp_path), "--normalize")
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["normalization"]["changes"] == {
        "relations:per_containment": 1,
        "units:organism_modifier": 1,
    }
    (final,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert ["Mouse", "Animal"] not in final["units"]
    assert final["relations"] == [["nested_in", "mice", "cage"]]
    assert sorted(final["_normalized"]) == ["relations:per_containment", "units:organism_modifier"]

    # Fasi: ordini di lavoro, due passate discordi, contesa, adjudication.
    result = _run("stage_orders.py", "prepare", "--dir", str(tmp_path), "--parts", "1")
    assert result.returncode == 0, result.stderr
    (order,) = map(
        json.loads, (tmp_path / "stage-orders" / "part-01.jsonl").read_text().splitlines()
    )
    sha = order["counts_sha"]
    _write(
        tmp_path / "annotations" / "stage-a" / "part-01.jsonl",
        [{"passage_id": "PMC1:a", "counts_sha": sha, "stages": ["allocated"]}],
    )
    _write(
        tmp_path / "annotations" / "stage-b" / "part-01.jsonl",
        [{"passage_id": "PMC1:a", "counts_sha": sha, "stages": [""]}],
    )
    orders = str(tmp_path / "stage-orders" / "part-01.jsonl")
    for name in ("stage-a", "stage-b"):
        answers = str(tmp_path / "annotations" / name / "part-01.jsonl")
        result = _run("stage_orders.py", "check", "--orders", orders, "--file", answers)
        assert result.stdout.strip().endswith("OK"), result.stdout
    bad = tmp_path / "bad.jsonl"
    _write(bad, [{"passage_id": "PMC1:a", "counts_sha": "x", "stages": ["enrolled", ""]}])
    result = _run("stage_orders.py", "check", "--orders", orders, "--file", str(bad))
    assert result.returncode == 1 and "counts_sha" in result.stdout

    result = _run("reconcile.py", "--dir", str(tmp_path), "--normalize", "--stages")
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["stages"]["disputes_open"] == 1
    (final,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert "stage" not in final["counts"][0]
    disputes = tmp_path / "disputes" / "stage-disputes.jsonl"
    _write(
        tmp_path / "annotations" / "stage-adjudication" / "d.jsonl",
        [{"passage_id": "PMC1:a", "counts_sha": sha, "stages": ["allocated"]}],
    )
    result = _run(
        "stage_orders.py",
        "check",
        "--disputes",
        str(disputes),
        "--file",
        str(tmp_path / "annotations" / "stage-adjudication" / "d.jsonl"),
    )
    assert result.stdout.strip().endswith("OK"), result.stdout
    result = _run("reconcile.py", "--dir", str(tmp_path), "--normalize", "--stages")
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["stages"]["outcome"] == {"adjudicated": 1}
    (final,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert final["counts"][0]["stage"] == "allocated" and final["_count_stages"] is True


def test_batch_check_can_require_stages(tmp_path: Path) -> None:
    _write(tmp_path / "batches" / "batch-001.jsonl", [{"passage_id": "PMC1:a", "text": P1}])
    row = _annotation("PMC1:a", counts=[_count("Twelve mice", 12, "EXACT", "Animal")])
    _write(tmp_path / "annotations" / "pass-a" / "batch-001.jsonl", [row])
    args = ("--dir", str(tmp_path), "--pass", "pass-a", "--batch", "batch-001")
    assert _run("check_batch.py", *args).returncode == 0
    result = _run("check_batch.py", *args, "--stages")
    assert result.returncode == 1 and "senza stage" in result.stdout
    row["counts"][0]["stage"] = "analyzed"
    _write(tmp_path / "annotations" / "pass-a" / "batch-001.jsonl", [row])
    assert _run("check_batch.py", *args, "--stages").returncode == 0


def test_stage_review_overrides_agreed_stages_and_review_orders(tmp_path: Path) -> None:
    text = "Twelve mice were housed four per cage. Brains were collected from the mice."
    _write(
        tmp_path / "passages.jsonl",
        [{"passage_id": "PMC1:a", "text": text, "split": "train", "leakage_group": "d1"}],
    )
    row = _annotation("PMC1:a", counts=[_count("Twelve mice", 12, "EXACT", "Animal")])
    _write(tmp_path / "annotations" / "pass-a" / "batch-001.jsonl", [row])
    _write(tmp_path / "annotations" / "pass-b" / "batch-001.jsonl", [row])
    assert _run("reconcile.py", "--dir", str(tmp_path)).returncode == 0
    assert (
        _run("stage_orders.py", "prepare", "--dir", str(tmp_path), "--parts", "1").returncode == 0
    )
    (order,) = map(
        json.loads, (tmp_path / "stage-orders" / "part-01.jsonl").read_text().splitlines()
    )
    agreed = {"passage_id": "PMC1:a", "counts_sha": order["counts_sha"], "stages": ["treated"]}
    _write(tmp_path / "annotations" / "stage-a" / "part-01.jsonl", [agreed])
    _write(tmp_path / "annotations" / "stage-b" / "part-01.jsonl", [agreed])
    assert _run("reconcile.py", "--dir", str(tmp_path), "--stages").returncode == 0

    result = _run(
        "stage_orders.py", "review", "--dir", str(tmp_path), "--stages", "treated", "--parts", "1"
    )
    assert json.loads(result.stdout) == {"passages": 1, "parts": 1}
    (review,) = map(
        json.loads, (tmp_path / "stage-review-orders" / "part-01.jsonl").read_text().splitlines()
    )
    assert review["current_stages"] == ["treated"]

    _write(
        tmp_path / "annotations" / "stage-review" / "part-01.jsonl",
        [{**agreed, "stages": ["observed"]}],
    )
    assert _run("reconcile.py", "--dir", str(tmp_path), "--stages").returncode == 0
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["stages"]["outcome"] == {"agreed": 1, "reviewed_changed": 1}
    (final,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert final["counts"][0]["stage"] == "observed"


def test_review_rounds_add_up_and_staged_review_counts_bypass_stage_layers(
    tmp_path: Path,
) -> None:
    text = "Twelve mice were housed four per cage. Samples were run in triplicate."
    _write(
        tmp_path / "passages.jsonl",
        [{"passage_id": "PMC1:a", "text": text, "split": "train", "leakage_group": "d1"}],
    )
    row = _annotation(
        "PMC1:a",
        units=[["mice", "Animal"], ["cage", "Cage"]],
        skip={"counts": "unit of the triplicate not stated"},
    )
    for name in ("pass-a", "pass-b"):
        _write(tmp_path / "annotations" / name / "batch-001.jsonl", [row])
    # Primo giro: corregge le unita; secondo giro (v1.4): i conteggi con l'astensione.
    _write(
        tmp_path / "annotations" / "review" / "batch-001.jsonl",
        [{"passage_id": "PMC1:a", "units": [["mice", "Animal"]]}],
    )
    staged = [
        {**_count("Twelve mice", 12, "EXACT", "Animal"), "stage": ""},
        {**_count("four per cage", 4, "EXACT", "Animal"), "stage": ""},
        {**_count("in triplicate", 3, "EXACT", ""), "stage": ""},
    ]
    _write(
        tmp_path / "annotations" / "review-v14-counts" / "batch-001.jsonl",
        [{"passage_id": "PMC1:a", "counts": staged}],
    )
    result = _run("reconcile.py", "--dir", str(tmp_path), "--normalize", "--stages")
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "reconcile_report.json").read_text())
    assert report["outcome"]["units:reviewed"] == 1
    assert report["outcome"]["counts:reviewed"] == 1
    assert report["stages"]["outcome"] == {"reviewed_inline": 1}
    (final,) = map(json.loads, (tmp_path / "final.jsonl").read_text().splitlines())
    assert final["units"] == [["mice", "Animal"]]
    assert [c["unit"] for c in final["counts"]] == ["Animal", "Animal", ""]
    assert final["_count_stages"] is True and final["_guidelines"] == "1.5"


def test_relations2_second_round_reads_decided_values_and_second_pass_only_on_change(
    tmp_path: Path,
) -> None:
    texts = {
        "PMC1:a": "Five mice were housed in each cage.",
        "PMC1:b": "Brains were removed from the mice.",
        "PMC1:c": "Ten rats were assigned to cages.",
    }
    units = {
        "PMC1:a": [["mice", "Animal"], ["cage", "Cage"]],
        "PMC1:b": [["Brains", "Tissue"], ["mice", "Animal"]],
        "PMC1:c": [["rats", "Animal"], ["cages", "Cage"]],
    }
    _write(
        tmp_path / "passages.jsonl",
        [{"passage_id": pid, "text": text} for pid, text in texts.items()],
    )
    _write(
        tmp_path / "final.jsonl",
        [{"passage_id": pid, "units": units[pid], "relations": []} for pid in texts],
    )
    # Primo giro: b deciso (la relazione mancante aggiunta), c ancora in attesa.
    first_round = [
        {"passage_id": pid, "text": texts[pid], "task": "relations", "current": [], "cues": []}
        for pid in ("PMC1:b", "PMC1:c")
    ]
    _write(tmp_path / "v14-orders" / "relations" / "part-01.jsonl", first_round)
    brains = [["derived_from", "Brains", "mice"]]
    _write(
        tmp_path / "annotations" / "review-v14-relations" / "part-01.jsonl",
        [{"passage_id": "PMC1:b", "relations": brains}],
    )
    d = str(tmp_path)
    result = _run("v14_orders.py", "prepare", "--dir", d, "--kind", "relations2")
    assert result.returncode == 0, result.stderr
    orders = [
        json.loads(x)
        for x in (tmp_path / "v14-orders" / "relations2" / "part-01.jsonl").read_text().splitlines()
    ]
    assert [o["passage_id"] for o in orders] == ["PMC1:a", "PMC1:b"]
    assert orders[0]["cues"] == ["for_each: in each"]
    assert orders[1]["current"] == brains

    mice_in_cage = [["nested_in", "mice", "cage"]]
    _write(
        tmp_path / "annotations" / "v14-relations2-a" / "part-01.jsonl",
        [
            {"passage_id": "PMC1:a", "relations": mice_in_cage},
            {"passage_id": "PMC1:b", "relations": brains},
        ],
    )
    result = _run(
        "v14_orders.py", "second", "--dir", d, "--kind", "relations2", "--part", "part-01"
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "kind": "relations2",
        "part": "part-01",
        "orders": 2,
        "second": 1,
    }
    _write(
        tmp_path / "annotations" / "v14-relations2-b" / "part-01.jsonl",
        [{"passage_id": "PMC1:a", "relations": mice_in_cage}],
    )
    check = _run(
        "v14_orders.py",
        *("check", "--dir", d, "--kind", "relations2", "--pass", "v14-relations2-b"),
        *("--part", "part-01"),
    )
    assert check.stdout.strip().splitlines()[-1] == "OK", check.stdout
    merged = _run("v14_orders.py", "merge", "--dir", d, "--kind", "relations2")
    assert json.loads(merged.stdout) == {
        "kind": "relations2",
        "agreed": 1,
        "changed": 1,
        "confirmed": 1,
    }
    review = (tmp_path / "annotations" / "review-v14-relations2" / "part-01.jsonl").read_text()
    assert [json.loads(x) for x in review.splitlines()] == [
        {"passage_id": "PMC1:a", "relations": mice_in_cage}
    ]


def test_audit_orders_come_from_model_candidates_of_this_silver_and_task(tmp_path: Path) -> None:
    silver = tmp_path / "v2026-09-27"
    texts = {
        "PMC1:a": "Five mice were housed in each cage.",
        "PMC1:b": "Brains were removed from the mice.",
    }
    _write(silver / "passages.jsonl", [{"passage_id": p, "text": t} for p, t in texts.items()])
    _write(
        silver / "final.jsonl",
        [
            {
                "passage_id": "PMC1:a",
                "units": [["mice", "Animal"], ["cage", "Cage"]],
                "relations": [],
            },
            {"passage_id": "PMC1:b", "units": [["mice", "Animal"]], "relations": []},
        ],
    )
    candidates = tmp_path / "candidates.jsonl"
    _write(
        candidates,
        [
            {
                "silver": "v2026-09-27",
                "passage_id": "PMC1:a",
                "task": "relations",
                "f1": 0.0,
                "prediction": '[["nested_in", "mice", "cage"]]',
            },
            {
                "silver": "v2026-09-27",
                "passage_id": "PMC1:b",
                "task": "units",
                "f1": 0.4,
                "prediction": "[]",
            },
            {
                "silver": "v2026-09-30",
                "passage_id": "PMC1:b",
                "task": "relations",
                "f1": 0.0,
                "prediction": "[]",
            },
        ],
    )
    d = str(silver)
    result = _run(
        "v14_orders.py",
        *("prepare", "--dir", d, "--kind", "audit-relations", "--candidates", str(candidates)),
    )
    assert result.returncode == 0, result.stderr
    (order,) = [
        json.loads(x)
        for x in (silver / "v14-orders" / "audit-relations" / "part-01.jsonl")
        .read_text()
        .splitlines()
    ]
    assert order["passage_id"] == "PMC1:a" and order["current"] == []
    assert order["cues"][0].startswith("model_disagrees: F1 0.00")
    _write(
        silver / "annotations" / "v14-audit-relations-a" / "part-01.jsonl",
        [{"passage_id": "PMC1:a", "relations": []}],
    )
    second = _run(
        "v14_orders.py", "second", "--dir", d, "--kind", "audit-relations", "--part", "part-01"
    )
    assert json.loads(second.stdout)["second"] == 0
    merged = _run("v14_orders.py", "merge", "--dir", d, "--kind", "audit-relations")
    assert json.loads(merged.stdout) == {"kind": "audit-relations", "confirmed": 1}
    # L'audit entra dopo i giri v1.4 e la coerenza v1.5 (ordine di nome in reconcile.py).
    assert (silver / "annotations" / "review-v15-2-audit-relations" / "part-01.jsonl").is_file()
    assert sorted(
        ["review-v15-2-audit-counts", "review-v14-units", "review-v15-1-consistency-units"]
    ) == ["review-v14-units", "review-v15-1-consistency-units", "review-v15-2-audit-counts"]


def test_v15_consistency_candidates_become_audit_orders_with_model_hints(tmp_path: Path) -> None:
    silver = tmp_path / "v2026-10-01"
    texts = {
        "PMC2:a": "Libraries were sequenced on two lanes. RNA was reverse transcribed into cDNA.",
        "PMC2:b": "Bacterial colonies were counted on each plate. The SH-SY5Y cell line was used.",
        "PMC2:c": "Mice were housed in cages.",
    }
    _write(
        silver / "passages.jsonl",
        [{"passage_id": p, "text": t, "split": "train"} for p, t in texts.items()],
    )
    _write(
        silver / "final.jsonl",
        [
            {
                "passage_id": "PMC2:a",
                "counts": [{"quote": "two lanes", "n": 2, "unit": "", "stage": ""}],
                "relations": [],
                "units": [["Libraries", "Library"]],
            },
            {
                "passage_id": "PMC2:b",
                "units": [
                    ["colonies", "Object"],
                    ["plate", "Plate"],
                    ["SH-SY5Y", "CellLine"],
                    ["cell line", "CellLine"],
                ],
                "relations": [["nested_in", "colonies", "plate"]],
            },
            {"passage_id": "PMC2:c", "units": [["Mice", "Animal"], ["cages", "Cage"]]},
        ],
    )
    out = tmp_path / "consistency.jsonl"
    result = _run("consistency_candidates.py", "--silver", str(silver), "--out", str(out))
    assert result.returncode == 0, result.stderr
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    found = {(r["passage_id"], r["task"]) for r in rows}
    assert found == {
        ("PMC2:a", "counts"),
        ("PMC2:a", "relations"),
        ("PMC2:b", "units"),
    }
    cues = " ".join(r["cue"] for r in rows if r["passage_id"] == "PMC2:b")
    assert "microbial" in cues and "'cell line' describes the named line 'sh-sy5y'" in cues

    # Un candidato del modello sullo stesso passaggio: gli indizi si sommano.
    model = tmp_path / "model.jsonl"
    _write(
        model,
        [
            {
                "silver": "v2026-10-01",
                "passage_id": "PMC2:a",
                "task": "relations",
                "f1": 0.0,
                "prediction": "[]",
            }
        ],
    )
    d = str(silver)
    prepared = _run(
        "v14_orders.py",
        *("prepare", "--dir", d, "--kind", "consistency-relations"),
        *("--candidates", str(out), "--candidates", str(model)),
    )
    assert prepared.returncode == 0, prepared.stderr
    (order,) = [
        json.loads(x)
        for x in (silver / "v14-orders" / "consistency-relations" / "part-01.jsonl")
        .read_text()
        .splitlines()
    ]
    assert order["passage_id"] == "PMC2:a"
    assert order["cues"][0].startswith("v1.5_consistency: section 5 (v1.5): 'reverse transcribed")
    assert order["cues"][1].startswith("model_disagrees: F1 0.00")
    # La prima passata cambia il valore: la seconda legge l'ordine; accordo, poi unione.
    answer = {"passage_id": "PMC2:a", "relations": [["derived_from", "cDNA", "RNA"]]}
    for name in ("v14-consistency-relations-a", "v14-consistency-relations-b"):
        _write(silver / "annotations" / name / "part-01.jsonl", [answer])
    second = _run(
        "v14_orders.py",
        "second",
        "--dir",
        d,
        "--kind",
        "consistency-relations",
        "--part",
        "part-01",
    )
    assert json.loads(second.stdout)["second"] == 1
    merged = _run("v14_orders.py", "merge", "--dir", d, "--kind", "consistency-relations")
    assert merged.returncode == 0, merged.stderr
    review = silver / "annotations" / "review-v15-1-consistency-relations" / "part-01.jsonl"
    assert json.loads(review.read_text())["relations"] == [["derived_from", "cDNA", "RNA"]]


def test_count_unit_rule_flags_counts_whose_unit_differs_from_the_units_task(
    tmp_path: Path,
) -> None:
    silver = tmp_path / "v2026-09-27"
    texts = {
        "PMC3:a": "We imaged 62 slices from the brains.",
        "PMC3:b": "Rats were housed four per cage; five mice brains were cut.",
        "PMC3:c": "Assays were run in triplicate samples.",
    }
    _write(
        silver / "passages.jsonl",
        [{"passage_id": p, "text": t, "split": "test"} for p, t in texts.items()],
    )

    def count(quote: str, n: int, unit: str) -> dict[str, Any]:
        return {"quote": quote, "n": n, "unit": unit, "stage": ""}

    _write(
        silver / "final.jsonl",
        [
            {
                "passage_id": "PMC3:a",
                "counts": [count("62 slices", 62, "Section_")],
                "units": [["slices", "Image"], ["brains", "Tissue"]],
            },
            {
                "passage_id": "PMC3:b",
                "counts": [
                    count("four per cage", 4, "Animal"),
                    count("five mice brains", 5, "Tissue"),
                ],
                "units": [
                    ["Rats", "Animal"],
                    ["cage", "Cage"],
                    ["mice", "Animal"],
                    ["brains", "Tissue"],
                ],
            },
            {
                "passage_id": "PMC3:c",
                "counts": [count("in triplicate samples", 3, "Well")],
                "units": [["samples", "PrimarySample"]],
            },
        ],
    )
    out = tmp_path / "count-unit.jsonl"
    result = _run(
        "consistency_candidates.py",
        *("--silver", str(silver), "--rules", "count-unit", "--out", str(out)),
    )
    assert result.returncode == 0, result.stderr
    (row,) = [json.loads(x) for x in out.read_text().splitlines()]
    assert row["passage_id"] == "PMC3:a" and row["task"] == "counts"
    assert "'62 slices' has unit 'Section_'" in row["cue"] and "'Image'" in row["cue"]
