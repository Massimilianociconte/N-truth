"""Comandi ``ntruth power`` a flag: calc, sensitivity, posthoc, compromise, curve, effect-size.

Da collegare a mano in ``cli/main.py`` (dopo la definizione di ``power_app``):

    from ntruth.cli.power_tools import register as register_power_tools
    register_power_tools(power_app)

Esempi:

    ntruth power calc --family t2 --d 0.5 --power 0.8 --dropout 0.1
    ntruth power sensitivity --family t2 --n 8
    ntruth power posthoc --family anova --k 3 --f 0.25 --n 20
    ntruth power curve --family t2 --d 0.5 --axis n --from 5 --to 60
    ntruth power effect-size d_from_means --mean1 10 --mean2 8 --sd1 2 --sd2 2.5 --n1 8 --n2 8

``--n`` e per gruppo nelle famiglie con gruppi (due gruppi: n2 = ceil(ratio n))
e totale nelle altre. Ogni risultato stampa il numero da arruolare con il
dropout dichiarato. I calcoli passano dagli stessi gate dell'API: se il
trattamento non e assegnato in modo indipendente a ciascuna unita, usare
``--not-independent`` e il calcolo viene bloccato con un messaggio semplice.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from pydantic import ValidationError

from ntruth.power.curves import CurveAxis
from ntruth.power.effect_sizes import EffectSizeKind, EffectSizeRequest, compute_effect_size
from ntruth.power.errors import PowerBlockedError, PowerComputationError
from ntruth.power.justification import build_justification
from ntruth.power.modes import AnalysisMode, uses_groups
from ntruth.power.simple import (
    SimpleCurveRequest,
    SimplePowerRequest,
    SimplePowerResult,
    run_curve,
    run_simple,
)

Lang = Literal["it", "en"]

_LABELS: dict[str, dict[str, str]] = {
    "it": {
        "blocked": "Calcolo non emesso",
        "missing": "Campi mancanti",
        "total": "Unità sperimentali indipendenti analizzabili (N)",
        "per_group": "Per gruppo",
        "enrol": "Da arruolare con dropout {dropout}",
        "power": "Potenza",
        "effect": "Effetto",
        "alpha": "Alpha (per confronto)",
        "events": "Eventi richiesti",
        "declared": (
            "Dichiarazione: il trattamento è assegnato in modo indipendente a ciascuna unità "
            "({unit}). Se non è così usa --not-independent."
        ),
        "warnings": "Avvisi",
        "sensitivity": "Sensibilità",
        "saved": "Giustificazione salvata in",
        "invalid": "Input non valido",
        "enrol_short": "da_arruolare",
    },
    "en": {
        "blocked": "No result",
        "missing": "Missing fields",
        "total": "Independent analysable experimental units (N)",
        "per_group": "Per group",
        "enrol": "To enrol with {dropout} dropout",
        "power": "Power",
        "effect": "Effect",
        "alpha": "Alpha (per comparison)",
        "events": "Required events",
        "declared": (
            "Declaration: the treatment is assigned independently to each unit ({unit}). "
            "If not, use --not-independent."
        ),
        "warnings": "Warnings",
        "sensitivity": "Sensitivity",
        "saved": "Justification saved to",
        "invalid": "Invalid input",
        "enrol_short": "to_enrol",
    },
}

# ---------------- Opzioni condivise ----------------

FamilyOpt = Annotated[
    str,
    typer.Option(
        "--family",
        help=(
            "Famiglia di calcolo dichiarata: t1, paired, t2, props, fisher, anova, factorial, "
            "ancova, rm-within, rm-between, rm-interaction, regression, r2-increase, chi2-gof, "
            "chi2-table, binomial, mcnemar, logistic, poisson, correlation, wmw, signed-rank, "
            "logrank (o il nome canonico)."
        ),
    ),
]
EffectOpt = Annotated[
    float | None,
    typer.Option(
        "--effect",
        "--d",
        "--dz",
        "--f",
        "--f2",
        "--w",
        "--or",
        "--hr",
        "--rr",
        help="Effetto sulla scala della famiglia (d, dz, f, f2, w, OR, HR, rapporto di tassi).",
    ),
]
AlphaOpt = Annotated[float, typer.Option("--alpha", help="Alpha nominale.")]
PowerOpt = Annotated[float, typer.Option("--power", help="Potenza richiesta (1 - beta).")]
TailOpt = Annotated[str, typer.Option("--tail", help="two (bilaterale) o one (unilaterale).")]
SourceOpt = Annotated[
    str | None,
    typer.Option(
        "--source",
        help=(
            "Fonte dell'effetto: sesoi, pilot, literature, cohen. Senza --source vale cohen "
            "(assunzione debole); con --justify va dichiarata."
        ),
    ),
]
RationaleOpt = Annotated[
    str | None, typer.Option("--rationale", help="Motivazione dell'effetto (testo).")
]
DropoutOpt = Annotated[float, typer.Option("--dropout", help="Dropout atteso, in [0, 1).")]
MultOpt = Annotated[
    int, typer.Option("--m", "--comparisons", help="Numero di confronti (Bonferroni).")
]
UnitOpt = Annotated[str, typer.Option("--unit", help="Unità sperimentale (es. topo, gabbia).")]
IndependentOpt = Annotated[
    bool | None,
    typer.Option(
        "--independent/--not-independent",
        help=(
            "Obbligatorio: il trattamento è assegnato in modo indipendente a ciascuna unità? "
            "Nessun valore predefinito."
        ),
    ),
]
NOpt = Annotated[
    int | None,
    typer.Option("--n", help="N per gruppo (famiglie con gruppi) o N totale (altre)."),
]
NTotalOpt = Annotated[int | None, typer.Option("--n-total", help="N totale.")]
NPerGroupOpt = Annotated[
    str | None, typer.Option("--n-per-group", help="N per gruppo separati da virgola, es. 8,10.")
]
KOpt = Annotated[int | None, typer.Option("--k", "--groups", help="Numero di gruppi.")]
RatioOpt = Annotated[float, typer.Option("--ratio", help="Allocazione n2/n1.")]
P0Opt = Annotated[float | None, typer.Option("--p0", help="Proporzione di riferimento.")]
P1Opt = Annotated[float | None, typer.Option("--p1", help="Proporzione alternativa.")]
Rho0Opt = Annotated[float, typer.Option("--rho0", help="Correlazione sotto H0.")]
Rho1Opt = Annotated[float | None, typer.Option("--rho1", help="Correlazione sotto H1.")]
MeasOpt = Annotated[
    int | None, typer.Option("--measurements", help="Misure ripetute per unità (m).")
]
RmCorrOpt = Annotated[
    float | None, typer.Option("--rm-corr", help="Correlazione tra misure ripetute.")
]
CovOpt = Annotated[int | None, typer.Option("--covariates", help="Covariate (ANCOVA).")]
PredOpt = Annotated[int | None, typer.Option("--predictors", help="Predittori totali.")]
TestedOpt = Annotated[
    int | None, typer.Option("--tested", help="df del numeratore o predittori testati.")
]
DfOpt = Annotated[int | None, typer.Option("--df", help="Gradi di libertà del chi quadrato.")]
EventOpt = Annotated[
    float | None, typer.Option("--event-prob", help="Probabilità di evento (log-rank).")
]
DirectionOpt = Annotated[
    str | None, typer.Option("--direction", help="increase o decrease (famiglie direzionali).")
]
ParamOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--param",
        help=(
            "Altro campo della richiesta come nome=valore (ripetibile), es. "
            "nonsphericity_epsilon=0.8, parent_distribution=MIN_ARE, p_discordant=0.3."
        ),
    ),
]
QOpt = Annotated[float | None, typer.Option("--q", help="Rapporto beta/alpha (compromesso).")]
LangOpt = Annotated[str, typer.Option("--lang", help="Lingua dell'output: it o en.")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Stampa il risultato completo in JSON.")]
JustifyOpt = Annotated[
    str | None,
    typer.Option("--justify", help="Aggiunge la giustificazione: md (Markdown) o text."),
]
QuestionOpt = Annotated[
    str | None, typer.Option("--question", help="Domanda di ricerca per la giustificazione.")
]
OutOpt = Annotated[
    Path | None, typer.Option("--out", "-o", help="File in cui salvare la giustificazione.")
]

_SOURCES = {
    "sesoi": "DECLARED_SESOI",
    "pilot": "PILOT",
    "literature": "LITERATURE",
    "cohen": "COHEN_CONVENTION",
}


def _lang(value: str) -> Lang:
    return "en" if value.strip().lower() == "en" else "it"


def _tail(value: str) -> str:
    lowered = value.strip().lower()
    if lowered in {"one", "one-sided", "one_sided", "1"}:
        return "ONE_SIDED"
    if lowered in {"two", "two-sided", "two_sided", "2"}:
        return "TWO_SIDED"
    return value.upper()


def _int_tuple(value: str | None) -> tuple[int, ...] | None:
    if value is None:
        return None
    return tuple(int(item) for item in value.replace(";", ",").split(",") if item.strip())


def _params(values: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in values or []:
        if "=" not in item:
            raise typer.BadParameter(f"--param attende nome=valore, ricevuto {item!r}")
        key, raw = item.split("=", 1)
        out[key.strip()] = raw.strip()
    return out


def _sizes(
    family: str, n: int | None, n_total: int | None, n_per_group: str | None
) -> dict[str, Any]:
    explicit = _int_tuple(n_per_group)
    if explicit is not None or n_total is not None:
        return {"n_total": n_total, "n_per_group": explicit}
    if n is None:
        return {}
    probe = SimplePowerRequest.model_validate(
        {"family": family, "treatment_assigned_independently": True}
    )
    if uses_groups(probe.family):
        return {"n_per_group": (n,)}
    return {"n_total": n}


def _fail(message: str, *, code: int = 2) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code=code)


def _build_payload(values: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "family": values["family"],
        "mode": values["mode"],
        "tail": _tail(values["tail"]),
        "alpha": values["alpha"],
        "power": values["power"],
        "effect": values["effect"],
        "effect_source": _SOURCES.get(
            (values["source"] or "cohen").lower(), (values["source"] or "cohen").upper()
        ),
        "effect_rationale": values["rationale"],
        "dropout": values["dropout"],
        "multiplicity_m": values["m"],
        "experimental_unit": values["unit"],
        "treatment_assigned_independently": values["independent"],
        "n_groups_k": values["k"],
        "allocation_ratio": values["ratio"],
        "p_baseline": values["p0"],
        "p_alternative": values["p1"],
        "rho0": values["rho0"],
        "rho1": values["rho1"],
        "n_measurements_m": values["measurements"],
        "rm_correlation": values["rm_corr"],
        "n_covariates": values["covariates"],
        "n_predictors_p": values["predictors"],
        "n_tested_q": values["tested"],
        "chi2_df": values["df"],
        "event_probability": values["event_prob"],
        "direction": values["direction"].upper() if values["direction"] else None,
        "q_ratio": values.get("q"),
        "question": values.get("question"),
        "language": _lang(values["lang"]),
    }
    payload.update(_sizes(values["family"], values["n"], values["n_total"], values["n_per_group"]))
    payload.update(_params(values["param"]))
    return {key: value for key, value in payload.items() if value is not None}


def _print_result(result: SimplePowerResult, request: SimplePowerRequest, lang: Lang) -> None:
    labels = _LABELS[lang]
    if not result.ok:
        assert result.blocked is not None
        typer.secho(
            f"{labels['blocked']} [{result.blocked.code}]: {result.blocked.message.get(lang)}",
            fg=typer.colors.RED,
            err=True,
        )
        if result.blocked.missing_fields:
            typer.secho(
                f"{labels['missing']}: {', '.join(result.blocked.missing_fields)}",
                fg=typer.colors.RED,
                err=True,
            )
        raise typer.Exit(code=2)
    typer.echo(labels["declared"].format(unit=request.experimental_unit))
    if result.summary is not None:
        typer.echo(result.summary.get(lang))
    per_group = ", ".join(str(item) for item in result.required_per_group) or "-"
    typer.echo(f"{labels['total']}: {result.required_total_eu}")
    if uses_groups(request.family):
        typer.echo(f"{labels['per_group']}: {per_group}")
    dropout = f"{request.dropout * 100:.4g}%"
    typer.secho(
        f"{labels['enrol'].format(dropout=dropout)}: {result.required_total_with_dropout}",
        bold=True,
    )
    if result.achieved_power is not None:
        typer.echo(f"{labels['power']}: {result.achieved_power:.4f}")
    if result.effect is not None:
        typer.echo(f"{labels['effect']}: {result.effect_scale} = {result.effect:.6g}")
    if result.alpha_effective is not None:
        typer.echo(f"{labels['alpha']}: {result.alpha_effective:.6g}")
    if result.required_events is not None:
        typer.echo(f"{labels['events']}: {result.required_events}")
    if result.sensitivity_table:
        typer.echo(f"{labels['sensitivity']}:")
        for row in result.sensitivity_table:
            typer.echo(
                f"  {result.effect_scale} = {row.effect:.4g}  {labels['power'].lower()} "
                f"{row.power:.3f}  N = {row.n_total}  -> {row.n_with_dropout}"
            )
    if result.warnings:
        typer.echo(f"{labels['warnings']}:")
        for warning in result.warnings:
            typer.echo(f"  - {warning.get(lang)}")


def _require_declarations(values: dict[str, Any], lang: Lang) -> None:
    """Le due dichiarazioni che il calcolo non deve mai presumere."""

    if values.get("independent") is None:
        _fail(
            "Dichiara se il trattamento è assegnato in modo indipendente a ogni unità: "
            "--independent oppure --not-independent."
            if lang == "it"
            else "State whether the treatment is assigned independently to each unit: "
            "--independent or --not-independent."
        )
    if values.get("justify") and values.get("source") is None:
        _fail(
            "Per il testo di giustificazione indica da dove viene l'effetto: "
            "--source sesoi|pilot|literature|cohen."
            if lang == "it"
            else "For the justification text, state where the effect comes from: "
            "--source sesoi|pilot|literature|cohen."
        )


def _run_mode(mode: AnalysisMode, values: dict[str, Any]) -> None:
    lang = _lang(values["lang"])
    _require_declarations(values, lang)
    try:
        request = SimplePowerRequest.model_validate(_build_payload({**values, "mode": mode}))
    except (ValidationError, ValueError) as exc:
        _fail(f"{_LABELS[lang]['invalid']}: {exc}")
        return
    result = run_simple(request)
    if values["json"]:
        typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
        if not result.ok:
            raise typer.Exit(code=2)
    else:
        _print_result(result, request, lang)
    if values.get("justify"):
        fmt = "text" if values["justify"].lower() in {"text", "txt"} else "markdown"
        try:
            text = build_justification(request, result, question=values.get("question"))
        except PowerBlockedError as exc:
            _fail(f"{_LABELS[lang]['blocked']} [{exc.code}]")
            return
        rendered = text.render(lang, "text" if fmt == "text" else "markdown")
        out: Path | None = values.get("out")
        if out is not None:
            out = out.expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(rendered, encoding="utf-8", newline="\n")
            typer.echo(f"{_LABELS[lang]['saved']} {out}")
        else:
            typer.echo("")
            typer.echo(rendered)


def _mode_command(mode: AnalysisMode) -> Callable[..., None]:
    def command(
        family: FamilyOpt,
        effect: EffectOpt = None,
        alpha: AlphaOpt = 0.05,
        power: PowerOpt = 0.8,
        tail: TailOpt = "two",
        source: SourceOpt = None,
        rationale: RationaleOpt = None,
        dropout: DropoutOpt = 0.0,
        m: MultOpt = 1,
        unit: UnitOpt = "experimental unit",
        independent: IndependentOpt = None,
        n: NOpt = None,
        n_total: NTotalOpt = None,
        n_per_group: NPerGroupOpt = None,
        k: KOpt = None,
        ratio: RatioOpt = 1.0,
        p0: P0Opt = None,
        p1: P1Opt = None,
        rho0: Rho0Opt = 0.0,
        rho1: Rho1Opt = None,
        measurements: MeasOpt = None,
        rm_corr: RmCorrOpt = None,
        covariates: CovOpt = None,
        predictors: PredOpt = None,
        tested: TestedOpt = None,
        df: DfOpt = None,
        event_prob: EventOpt = None,
        direction: DirectionOpt = None,
        param: ParamOpt = None,
        q: QOpt = None,
        lang: LangOpt = "it",
        json_output: JsonOpt = False,
        justify: JustifyOpt = None,
        question: QuestionOpt = None,
        out: OutOpt = None,
    ) -> None:
        values = dict(locals())
        values["json"] = values.pop("json_output")
        _run_mode(mode, values)

    return command


def _curve(
    family: FamilyOpt,
    axis: Annotated[str, typer.Option("--axis", help="n (N sull'asse x) o effect.")] = "n",
    start: Annotated[float | None, typer.Option("--from", help="Inizio della griglia.")] = None,
    stop: Annotated[float | None, typer.Option("--to", help="Fine della griglia.")] = None,
    points: Annotated[int, typer.Option("--points", help="Punti (2-200).")] = 25,
    effect: EffectOpt = None,
    alpha: AlphaOpt = 0.05,
    power: PowerOpt = 0.8,
    tail: TailOpt = "two",
    source: SourceOpt = None,
    rationale: RationaleOpt = None,
    dropout: DropoutOpt = 0.0,
    m: MultOpt = 1,
    unit: UnitOpt = "experimental unit",
    independent: IndependentOpt = None,
    n: NOpt = None,
    n_total: NTotalOpt = None,
    n_per_group: NPerGroupOpt = None,
    k: KOpt = None,
    ratio: RatioOpt = 1.0,
    p0: P0Opt = None,
    p1: P1Opt = None,
    rho0: Rho0Opt = 0.0,
    rho1: Rho1Opt = None,
    measurements: MeasOpt = None,
    rm_corr: RmCorrOpt = None,
    covariates: CovOpt = None,
    predictors: PredOpt = None,
    tested: TestedOpt = None,
    df: DfOpt = None,
    event_prob: EventOpt = None,
    direction: DirectionOpt = None,
    param: ParamOpt = None,
    lang: LangOpt = "it",
    json_output: JsonOpt = False,
) -> None:
    """Curva di potenza: (N, potenza) o (effetto, potenza), griglia limitata."""

    values = dict(locals())
    language = _lang(lang)
    _require_declarations(values, language)
    labels = _LABELS[language]
    by_n = axis.strip().lower() in {"n", "sample_size", "size"}
    try:
        payload = _build_payload({**values, "mode": AnalysisMode.POST_HOC})
        payload["axis"] = CurveAxis.SAMPLE_SIZE if by_n else CurveAxis.EFFECT
        payload["points"] = points
        if by_n:
            if start is not None:
                payload["n_start"] = int(start)
            if stop is not None:
                payload["n_stop"] = int(stop)
        else:
            if start is not None:
                payload["effect_start"] = start
            if stop is not None:
                payload["effect_stop"] = stop
        request = SimpleCurveRequest.model_validate(payload)
    except (ValidationError, ValueError) as exc:
        _fail(f"{labels['invalid']}: {exc}")
        return
    result = run_curve(request)
    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
        if not result.ok:
            raise typer.Exit(code=2)
        return
    if not result.ok or result.curve is None:
        assert result.blocked is not None
        _fail(
            f"{labels['blocked']} [{result.blocked.code}]: {result.blocked.message.get(language)}"
        )
        return
    curve = result.curve
    typer.echo(f"{curve.x_label}\t{labels['power'].lower()}\tN\t{labels['enrol_short']}")
    for point in curve.points:
        shown = "-" if point.power is None else f"{point.power:.4f}"
        x = f"{point.x:g}"
        enrol = _enrol(point.n_total, request.dropout)
        typer.echo(f"{x}\t{shown}\t{point.n_total}\t{enrol}")
    for warning in result.warnings:
        typer.echo(f"- {warning.get(language)}")


def _enrol(n_total: int, dropout: float) -> int:
    from ntruth.power.calculator import apply_dropout

    return apply_dropout(n_total, dropout)


def _float_tuple(value: str | None) -> tuple[float, ...] | None:
    if value is None:
        return None
    return tuple(float(item) for item in value.split(",") if item.strip())


def _table(value: str | None) -> tuple[tuple[float, ...], ...] | None:
    if value is None:
        return None
    rows = [row for row in value.split(";") if row.strip()]
    return tuple(tuple(float(item) for item in row.split(",") if item.strip()) for row in rows)


def _effect_size(
    kind: Annotated[
        str,
        typer.Argument(help="Tipo: " + ", ".join(item.value for item in EffectSizeKind)),
    ],
    mean1: Annotated[float | None, typer.Option("--mean1")] = None,
    mean2: Annotated[float | None, typer.Option("--mean2")] = None,
    sd1: Annotated[float | None, typer.Option("--sd1")] = None,
    sd2: Annotated[float | None, typer.Option("--sd2")] = None,
    sd: Annotated[float | None, typer.Option("--sd")] = None,
    n1: Annotated[int | None, typer.Option("--n1")] = None,
    n2: Annotated[int | None, typer.Option("--n2")] = None,
    n: Annotated[int | None, typer.Option("--n")] = None,
    t: Annotated[float | None, typer.Option("--t")] = None,
    d: Annotated[float | None, typer.Option("--d")] = None,
    r: Annotated[float | None, typer.Option("--r")] = None,
    mean_difference: Annotated[float | None, typer.Option("--mean-diff")] = None,
    sd_difference: Annotated[float | None, typer.Option("--sd-diff")] = None,
    raw_difference: Annotated[float | None, typer.Option("--raw-diff")] = None,
    means: Annotated[str | None, typer.Option("--means", help="Medie separate da virgola.")] = None,
    ns: Annotated[
        str | None, typer.Option("--ns", help="N per gruppo separati da virgola.")
    ] = None,
    eta_squared: Annotated[float | None, typer.Option("--eta2")] = None,
    r_squared: Annotated[float | None, typer.Option("--r2")] = None,
    r_squared_full: Annotated[float | None, typer.Option("--r2-full")] = None,
    r_squared_reduced: Annotated[float | None, typer.Option("--r2-reduced")] = None,
    expected: Annotated[str | None, typer.Option("--expected")] = None,
    null: Annotated[str | None, typer.Option("--null")] = None,
    table: Annotated[
        str | None, typer.Option("--table", help="Tabella: righe con ';', celle con ','.")
    ] = None,
    confidence: Annotated[float | None, typer.Option("--confidence")] = None,
    lang: LangOpt = "it",
    json_output: JsonOpt = False,
) -> None:
    """Effect size con formula, metodo e avvisi (incluso il bias di pubblicazione)."""

    language = _lang(lang)
    try:
        request = EffectSizeRequest(
            kind=EffectSizeKind(kind),
            mean1=mean1,
            mean2=mean2,
            sd1=sd1,
            sd2=sd2,
            sd=sd,
            n1=n1,
            n2=n2,
            n=n,
            t=t,
            d=d,
            r=r,
            mean_difference=mean_difference,
            sd_difference=sd_difference,
            raw_difference=raw_difference,
            means=_float_tuple(means),
            ns=_int_tuple(ns),
            eta_squared=eta_squared,
            r_squared=r_squared,
            r_squared_full=r_squared_full,
            r_squared_reduced=r_squared_reduced,
            expected=_float_tuple(expected),
            null=_float_tuple(null),
            table=_table(table),
            confidence=confidence,
        )
        result = compute_effect_size(request)
    except (ValidationError, ValueError, PowerComputationError) as exc:
        _fail(f"{_LABELS[language]['invalid']}: {exc}")
        return
    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return
    typer.echo(f"{result.scale} = {result.value:.6g}")
    typer.echo(f"{result.formula_name.get(language)}: {result.formula}")
    for key, value in result.details.items():
        typer.echo(f"  {key} = {value:.6g}")
    for warning in result.warnings:
        typer.echo(f"- {warning.get(language)}")


_MODE_HELP: dict[AnalysisMode, str] = {
    AnalysisMode.A_PRIORI: (
        "N richiesto (a priori) via build_power_plan, con gate EU e SESOI; stampa il numero da "
        "arruolare con il dropout."
    ),
    AnalysisMode.SENSITIVITY: "Effetto minimo rilevabile con N dato (sensibilità).",
    AnalysisMode.POST_HOC: "Potenza con N ed effetto dati (post hoc, effetto dichiarato).",
    AnalysisMode.COMPROMISE: "Alpha e beta dal rapporto q = beta/alpha con N dato.",
}


def register(power_app: typer.Typer) -> None:
    """Registra i comandi a flag sul sotto-comando ``power``."""

    names = {
        AnalysisMode.A_PRIORI: "calc",
        AnalysisMode.SENSITIVITY: "sensitivity",
        AnalysisMode.POST_HOC: "posthoc",
        AnalysisMode.COMPROMISE: "compromise",
    }
    for mode, name in names.items():
        power_app.command(name, help=_MODE_HELP[mode])(_mode_command(mode))
    power_app.command("curve")(_curve)
    power_app.command("effect-size")(_effect_size)


__all__ = ["register"]
