"""``ntruth plan-in-vivo`` registrato su un'app Typer propria (non ancora cablato)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import typer
from typer.testing import CliRunner

from ntruth.cli.in_vivo_tools import register


def _app() -> typer.Typer:
    app = typer.Typer()

    @app.callback()
    def _root() -> None:
        """Gruppo radice: forza la modalita a sotto-comandi."""

    register(app)
    return app


def test_flags_write_the_four_files(tmp_path: Path) -> None:
    out = tmp_path / "plan"
    result = CliRunner().invoke(
        _app(),
        [
            "plan-in-vivo",
            "--template",
            "cage_level",
            "--title",
            "Housing study",
            "--factor",
            "diet",
            "--levels",
            "chow, high_fat",
            "--endpoint",
            "glucose",
            "--timepoint",
            "W12",
            "--units-per-level",
            "3",
            "--animals-per-cage",
            "4",
            "--seed",
            "5",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert {path.name for path in out.iterdir()} == {
        "in-vivo-plan.json",
        "sample-sheet.csv",
        "randomisation-list.csv",
        "methods-draft.md",
    }
    plan = json.loads((out / "in-vivo-plan.json").read_text(encoding="utf-8"))
    assert plan["scientific_validation_status"] == "not_performed"
    assert plan["randomisation"]["seed"] == 5
    rows = list(csv.DictReader((out / "randomisation-list.csv").open(encoding="utf-8")))
    assert [row["allocation_unit_id"] for row in rows] == [f"CAGE-{i:02d}" for i in range(1, 7)]
    sheet = (out / "sample-sheet.csv").read_text(encoding="utf-8").splitlines()
    assert len(sheet) == 1 + 6 * 4
    assert "not_performed" in result.output
    assert "declared by the researcher, not derived" in result.output


def test_spec_file_with_flag_override(tmp_path: Path) -> None:
    spec = tmp_path / "spec.json"
    spec.write_text(
        json.dumps(
            {
                "template_id": "animal_individual",
                "title": "Spec plan",
                "factor_id": "treatment",
                "factor_levels": ["vehicle", "drug"],
                "endpoint_id": "body_weight",
                "timepoint_id": "D7",
                "allocation_units_per_level": 2,
                "seed": 1,
                "language": "it",
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    result = CliRunner().invoke(
        _app(), ["plan-in-vivo", "--spec", str(spec), "--seed", "99", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    plan = json.loads((out / "in-vivo-plan.json").read_text(encoding="utf-8"))
    assert plan["randomisation"]["seed"] == 99
    methods = (out / "methods-draft.md").read_text(encoding="utf-8")
    assert methods.startswith("# Bozza prospettica dei Metodi")


def test_invalid_plan_exits_2_with_bilingual_message(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        _app(),
        [
            "plan-in-vivo",
            "--template",
            "dam_litter",
            "--title",
            "Bad",
            "--factor",
            "treatment",
            "--levels",
            "vehicle,drug",
            "--endpoint",
            "weight",
            "--timepoint",
            "P21",
            "--units-per-level",
            "4",
            "--out",
            str(tmp_path / "never"),
        ],
    )
    assert result.exit_code == 2
    assert "pups_per_litter" in result.output
    assert "template (b) dam_litter" in result.output
    assert not (tmp_path / "never").exists()
