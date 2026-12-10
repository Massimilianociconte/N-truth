"""Comando CLI ``ntruth plan-in-vivo`` (hand-off: ``register(app)`` lo aggiunge).

Il piano si descrive con flag oppure con un breve file JSON/YAML (YAML solo se
PyYAML e installato); i flag espliciti prevalgono sul file. Tutto resta locale:
nessuna rete, nessun invio alla pipeline di derivazione o al compilatore D0.
"""

from __future__ import annotations

import csv
import importlib
import io
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError

from ntruth.prospective.in_vivo import (
    InVivoPlanError,
    InVivoPlanRequest,
    InVivoPlanResult,
    build_in_vivo_plan,
)

_DEFAULT_OUT = Path("./ntruth-in-vivo-plan")
_MAX_SPEC_BYTES = 1_048_576
_RANDOMISATION_COLUMNS = (
    "sequence",
    "allocation_unit_id",
    "stratum",
    "cohort_id",
    "sex",
    "factor_level",
)


def register(app: typer.Typer) -> None:
    """Aggiunge ``plan-in-vivo`` all'app Typer principale."""

    app.command("plan-in-vivo")(plan_in_vivo)


def _split(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [part.strip() for part in value.split(",") if part.strip()]


def _load_json_or_yaml(path: Path) -> Any:
    resolved = path.expanduser()
    if resolved.stat().st_size > _MAX_SPEC_BYTES:
        raise ValueError(f"{resolved} supera 1 MiB / exceeds 1 MiB")
    text = resolved.read_text(encoding="utf-8")
    if resolved.suffix.lower() in {".yaml", ".yml"}:
        try:
            yaml = importlib.import_module("yaml")
        except ModuleNotFoundError as exc:
            raise ValueError(
                "il file YAML richiede PyYAML: usare JSON / YAML needs PyYAML: use JSON"
            ) from exc
        return yaml.safe_load(text)
    return json.loads(text)


def _validation_lines(exc: ValidationError) -> list[str]:
    lines: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "plan"
        context = error.get("ctx") or {}
        message = context.get("message_it") if isinstance(context, dict) else None
        english = context.get("message_en") if isinstance(context, dict) else None
        if message and english:
            lines.append(f"{location}: {message} / {english}")
        else:
            lines.append(f"{location}: {error.get('msg', '')}")
    return lines


def _randomisation_csv(result: InVivoPlanResult) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(_RANDOMISATION_COLUMNS)
    for entry in result.randomisation.entries:
        writer.writerow(
            (
                entry.sequence,
                entry.allocation_unit_id,
                entry.stratum,
                entry.cohort_id or "",
                entry.sex.value if entry.sex is not None else "",
                entry.factor_level,
            )
        )
    return stream.getvalue()


def plan_in_vivo(
    spec: Annotated[
        Path | None,
        typer.Option("--spec", help="Piano in JSON o YAML; i flag espliciti prevalgono."),
    ] = None,
    template: Annotated[
        str | None,
        typer.Option("--template", help="animal_individual | dam_litter | cage_level"),
    ] = None,
    title: Annotated[str | None, typer.Option("--title")] = None,
    species: Annotated[str | None, typer.Option("--species", help="Specie/ceppo.")] = None,
    factor: Annotated[str | None, typer.Option("--factor")] = None,
    levels: Annotated[
        str | None, typer.Option("--levels", help="Livelli separati da virgola.")
    ] = None,
    endpoint: Annotated[str | None, typer.Option("--endpoint")] = None,
    timepoint: Annotated[str | None, typer.Option("--timepoint")] = None,
    units_per_level: Annotated[
        int | None,
        typer.Option("--units-per-level", help="Unità di allocazione per livello."),
    ] = None,
    pups_per_litter: Annotated[
        int | None, typer.Option("--pups-per-litter", help="Solo template dam_litter.")
    ] = None,
    animals_per_cage: Annotated[
        int | None, typer.Option("--animals-per-cage", help="Solo template cage_level.")
    ] = None,
    cohorts: Annotated[str | None, typer.Option("--cohorts", help="ID coorte, virgola.")] = None,
    sexes: Annotated[str | None, typer.Option("--sexes", help="F, M oppure F,M.")] = None,
    block_by: Annotated[
        str | None, typer.Option("--block-by", help="cohort, sex oppure cohort,sex.")
    ] = None,
    seed: Annotated[
        int | None, typer.Option("--seed", help="Seme; se assente lo genera secrets.")
    ] = None,
    blinding: Annotated[
        str | None, typer.Option("--blinding", help="Cecità dichiarata dal ricercatore.")
    ] = None,
    power_plan: Annotated[
        Path | None, typer.Option("--power-plan", help="PowerPlanInput JSON locale.")
    ] = None,
    subsampling: Annotated[
        Path | None, typer.Option("--subsampling", help="SubsamplingInput JSON locale.")
    ] = None,
    language: Annotated[str | None, typer.Option("--language", help="en | it")] = None,
    out: Annotated[Path, typer.Option("--out", "-o")] = _DEFAULT_OUT,
) -> None:
    """Piano in vivo: unità dichiarate, sample sheet, randomizzazione con seme, Methods.

    Template: animal_individual (a), dam_litter (b, madre trattata e cuccioli
    misurati), cage_level (c). Candidate-only e HANDOFF_ONLY; la pipeline di
    derivazione non supporta ancora profili in vivo.
    """

    try:
        data: dict[str, Any] = {}
        if spec is not None:
            loaded = _load_json_or_yaml(spec)
            if not isinstance(loaded, dict):
                raise ValueError("il file deve contenere un oggetto / the file must hold an object")
            data.update(loaded)
        overrides: dict[str, Any] = {
            "template_id": template,
            "title": title,
            "species_strain": species,
            "factor_id": factor,
            "factor_levels": _split(levels),
            "endpoint_id": endpoint,
            "timepoint_id": timepoint,
            "allocation_units_per_level": units_per_level,
            "pups_per_litter": pups_per_litter,
            "animals_per_cage": animals_per_cage,
            "cohort_ids": _split(cohorts),
            "sexes": _split(sexes),
            "block_by": _split(block_by),
            "seed": seed,
            "blinding": blinding,
            "language": language,
        }
        data.update({key: value for key, value in overrides.items() if value is not None})
        if power_plan is not None:
            data["power_plan"] = _load_json_or_yaml(power_plan)
        if subsampling is not None:
            data["subsampling"] = _load_json_or_yaml(subsampling)
        request = InVivoPlanRequest.model_validate(data)
        result = build_in_vivo_plan(request)
    except ValidationError as exc:
        typer.secho("Piano in vivo non emesso / In-vivo plan not issued:", fg="red", err=True)
        for line in _validation_lines(exc):
            typer.secho(f"  {line}", fg="red", err=True)
        raise typer.Exit(code=2) from exc
    except (InVivoPlanError, OSError, ValueError) as exc:
        typer.secho(
            f"Piano in vivo non emesso / In-vivo plan not issued: {exc}", fg="red", err=True
        )
        raise typer.Exit(code=2) from exc

    out = out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "in-vivo-plan.json": json.dumps(
            result.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
        "sample-sheet.csv": result.sample_sheet_csv,
        "randomisation-list.csv": _randomisation_csv(result),
        "methods-draft.md": result.methods_draft,
    }
    written: list[Path] = []
    for name, content in files.items():
        path = out / name
        path.write_text(content, encoding="utf-8", newline="\n")
        written.append(path)

    units = result.declared_units
    typer.secho(f"In-vivo plan {result.plan_id} — {result.template_id.value}", bold=True)
    typer.echo(
        f"  units ({units.status_label_en}): allocation={units.allocation_unit}, "
        f"measured_on={units.measured_on_unit}, nesting={units.nesting_en}"
    )
    typer.echo(
        f"  randomisation: {result.randomisation.list_id}, seed {result.randomisation.seed} "
        f"({result.randomisation.seed_source}), {result.randomisation.algorithm}"
    )
    if result.power_link is not None:
        typer.echo(
            f"  power link ({result.power_link.kind}, candidate-only): "
            f"{result.power_link.status} {result.power_link.plan_id or ''}".rstrip()
        )
    for warning in result.warnings:
        typer.secho(f"  ! {warning.message_it} / {warning.message_en}", fg="yellow")
    typer.echo(f"  scientific_validation_status: {result.scientific_validation_status}")
    typer.echo(f"  {result.derivation_lane_statement_it}")
    typer.echo(f"  {result.derivation_lane_statement_en}")
    for path in written:
        typer.echo(str(path))


__all__ = ["plan_in_vivo", "register"]
