"""Facciata semplice, messaggi IT/EN e comandi CLI a flag.

Gli N attesi sono verificati in ``scripts/verify_power_reference.py`` con
parentesi di potenza calcolate in scipy (potenza a N - passo < target <= a N).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import pytest
import typer
from pydantic import ValidationError
from typer.testing import CliRunner

from ntruth.cli.power_tools import register
from ntruth.power import families_extra as fx
from ntruth.power import planner
from ntruth.power.messages import BLOCKED_MESSAGES, blocked_message
from ntruth.power.planner import build_power_plan
from ntruth.power.schema import (
    EndpointType,
    PowerFamily,
    PowerPlanInput,
    SesoiRecord,
    SesoiSource,
    Tail,
)
from ntruth.power.simple import (
    FAMILY_ALIASES,
    SimpleCurveRequest,
    SimplePowerRequest,
    request_digest,
    run_curve,
    run_simple,
)
from ntruth.schemas.factor_role import ContrastType, FactorRole

POWER_DIR = Path(planner.__file__).parent


def _req(**overrides: object) -> SimplePowerRequest:
    payload: dict[str, object] = {
        "family": "t2",
        "effect": 0.5,
        "treatment_assigned_independently": True,
    }
    payload.update(overrides)
    return SimplePowerRequest.model_validate(payload)


# ---------------- A priori via build_power_plan ----------------


@pytest.mark.parametrize(
    ("overrides", "expected_total"),
    # scipy power brackets from scripts/verify_power_reference.py (a_priori section)
    [
        ({"family": "t2", "effect": 0.5}, 128),
        ({"family": "ancova", "effect": 0.25, "n_groups_k": 3, "n_covariates": 1}, 159),
        (
            {"family": "rm-within", "effect": 0.25, "n_measurements_m": 3, "rm_correlation": 0.5},
            28,
        ),
        (
            {
                "family": "rm-between",
                "effect": 0.25,
                "n_groups_k": 2,
                "n_measurements_m": 3,
                "rm_correlation": 0.5,
            },
            86,
        ),
        (
            {
                "family": "rm-interaction",
                "effect": 0.25,
                "n_groups_k": 2,
                "n_measurements_m": 3,
                "rm_correlation": 0.5,
            },
            28,
        ),
        ({"family": "wmw", "effect": 0.5}, 134),
        ({"family": "signed-rank", "effect": 0.5}, 35),
        ({"family": "logrank", "effect": 0.7, "event_probability": 0.6}, 412),
        ({"family": "correlation", "effect": None, "rho1": 0.3}, 84),
    ],
)
def test_a_priori_totals(overrides: dict[str, object], expected_total: int) -> None:
    result = run_simple(_req(dropout=0.15, **overrides))
    assert result.ok, result.blocked
    assert result.required_total_eu == expected_total
    assert result.required_total_with_dropout == math.ceil(expected_total / 0.85 - 1e-9)
    assert sum(result.required_per_group) == expected_total
    assert result.plan is not None
    assert result.plan.required_total_with_dropout == result.required_total_with_dropout
    assert str(result.required_total_with_dropout) in (result.summary.it if result.summary else "")
    assert result.strategy == result.plan.strategy == "HANDOFF_ONLY"
    assert result.scientific_validation_status == "not_performed"


def test_every_family_runs_a_priori() -> None:
    minimal: dict[PowerFamily, dict[str, object]] = {
        PowerFamily.Z_TWO_PROPORTIONS: {"p_baseline": 0.3, "p_alternative": 0.5},
        PowerFamily.FISHER_OR_TWO_PROPORTIONS: {"p_baseline": 0.3, "p_alternative": 0.6},
        PowerFamily.ANOVA_ONEWAY: {"effect": 0.25, "n_groups_k": 3},
        PowerFamily.ANOVA_FACTORIAL: {"effect": 0.25, "n_groups_k": 6, "n_tested_q": 2},
        PowerFamily.ANCOVA: {"effect": 0.25, "n_groups_k": 3, "n_covariates": 1},
        PowerFamily.RM_ANOVA_WITHIN: {
            "effect": 0.25,
            "n_measurements_m": 3,
            "rm_correlation": 0.5,
        },
        PowerFamily.RM_ANOVA_BETWEEN: {
            "effect": 0.25,
            "n_groups_k": 2,
            "n_measurements_m": 3,
            "rm_correlation": 0.5,
        },
        PowerFamily.RM_ANOVA_INTERACTION: {
            "effect": 0.25,
            "n_groups_k": 2,
            "n_measurements_m": 3,
            "rm_correlation": 0.5,
        },
        PowerFamily.REGRESSION_OMNIBUS: {"effect": 0.15, "n_predictors_p": 3},
        PowerFamily.REGRESSION_INCREASE: {"effect": 0.15, "n_predictors_p": 5, "n_tested_q": 2},
        PowerFamily.CHI2_GOF: {"effect": 0.3, "chi2_df": 3},
        PowerFamily.CHI2_CONTINGENCY: {"effect": 0.3, "chi2_df": 2},
        PowerFamily.BINOMIAL_EXACT: {"p_baseline": 0.5, "p_alternative": 0.7},
        PowerFamily.MCNEMAR: {"effect": 2.0, "p_discordant": 0.3},
        PowerFamily.LOGISTIC_WALD: {"effect": 1.5, "p_baseline": 0.3},
        PowerFamily.POISSON_RATE: {"effect": 1.5, "base_rate": 1.0, "exposure": 1.0},
        PowerFamily.CORRELATION: {"rho1": 0.3},
        PowerFamily.LOGRANK: {"effect": 0.7, "event_probability": 0.6},
    }
    for family in PowerFamily:
        fields = {"effect": 0.5, **minimal.get(family, {})}
        if "effect" in fields and family in {
            PowerFamily.Z_TWO_PROPORTIONS,
            PowerFamily.FISHER_OR_TWO_PROPORTIONS,
            PowerFamily.BINOMIAL_EXACT,
            PowerFamily.CORRELATION,
        }:
            fields.pop("effect")
        result = run_simple(_req(family=family.value, **fields))
        assert result.ok, (family, result.blocked)
        assert result.required_total_with_dropout == result.required_total_eu


def test_facade_matches_family_solver_for_logrank_events() -> None:
    result = run_simple(_req(family="logrank", effect=0.6, event_probability=0.7))
    solved = fx.solve_n_logrank(0.6, 0.7, 0.05, 0.8, True)
    # verify_power_reference a_priori bracket (scipy.stats.norm): power(170) < 0.8 <= power(172)
    assert result.required_total_eu == solved.n_total == 172
    assert result.required_events == solved.required_events


# ---------------- Gate ----------------


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"mode": "POST_HOC", "n_per_group": (20, 20)},
        {"mode": "SENSITIVITY", "effect": None, "n_per_group": (8, 8)},
        {"mode": "COMPROMISE", "n_per_group": (20, 20), "q_ratio": 1.0},
    ],
)
def test_not_independent_blocks_every_mode(overrides: dict[str, object]) -> None:
    result = run_simple(_req(treatment_assigned_independently=False, **overrides))
    assert not result.ok
    assert result.blocked is not None
    assert result.blocked.code == "eu_gate_denied"
    assert result.blocked.message.it and result.blocked.message.en
    assert result.required_total_eu is None and result.required_total_with_dropout is None


def test_not_independent_blocks_curves() -> None:
    curve = run_curve(
        SimpleCurveRequest(
            family="t2",
            effect=0.5,
            n_start=5,
            n_stop=50,
            treatment_assigned_independently=False,
        )
    )
    assert not curve.ok and curve.blocked is not None
    assert curve.blocked.code == "eu_gate_denied"


def test_assignment_event_cannot_be_injected() -> None:
    with pytest.raises(ValidationError):
        SimplePowerRequest.model_validate(
            {
                "family": "t2",
                "effect": 0.5,
                "treatment_assigned_independently": False,
                "assignment_event_id": "forged",
            }
        )
    with pytest.raises(ValidationError):
        SimplePowerRequest.model_validate({"family": "t2", "effect": 0.5})


def test_non_cohen_sources_require_a_rationale() -> None:
    for source in ("DECLARED_SESOI", "PILOT", "LITERATURE"):
        blocked = run_simple(_req(effect_source=source))
        assert blocked.blocked is not None and blocked.blocked.code == "missing_rationale"
        assert blocked.blocked.missing_fields == ("effect_rationale",)
    ok = run_simple(
        _req(effect_source="PILOT", effect_rationale="Pilota interno con 6 topi per gruppo.")
    )
    assert ok.ok
    assert any("publication bias" in warning.en for warning in ok.warnings)
    codes = {assumption.code for assumption in ok.assumptions}
    assert "conventional_cohen_weak_assumption" not in codes


def test_cohen_convention_is_flagged_weak() -> None:
    result = run_simple(_req())
    assert any("Cohen" in warning.en and "weak" in warning.en for warning in result.warnings)
    assert "conventional_cohen_weak_assumption" in {item.code for item in result.assumptions}


def test_one_sided_tail_for_non_directional_family() -> None:
    result = run_simple(_req(family="anova", effect=0.25, n_groups_k=3, tail=Tail.ONE_SIDED))
    assert result.blocked is not None and result.blocked.code == "tail_not_supported"


def test_missing_inputs_are_named() -> None:
    result = run_simple(_req(family="anova", effect=0.25))
    assert result.blocked is not None and result.blocked.code == "missing_design"
    assert result.blocked.missing_fields == ("n_groups_k",)
    result = run_simple(_req(mode="POST_HOC"))
    assert result.blocked is not None and result.blocked.code == "missing_sample_size"
    result = run_simple(_req(mode="COMPROMISE", n_per_group=(10, 10)))
    assert result.blocked is not None and result.blocked.code == "missing_q_ratio"


# ---------------- Altre modalita ----------------


def test_sensitivity_mode_reports_enrolment() -> None:
    result = run_simple(_req(mode="SENSITIVITY", effect=None, n_per_group=(8, 8), dropout=0.2))
    assert result.ok
    # brentq on scipy.stats.nct power, n = 8/8
    assert result.effect == pytest.approx(1.5066342278766858, abs=1e-6)
    assert result.required_total_eu == 16
    assert result.required_total_with_dropout == 20
    assert [round(row.power, 2) for row in result.sensitivity_table] == [0.8, 0.9, 0.95]
    assert result.mode_result is not None and result.mode_result.attainable


def test_post_hoc_and_compromise_modes() -> None:
    post = run_simple(_req(mode="POST_HOC", n_per_group=(20, 20)))
    # scipy.stats.nct, d = 0.5, n = 20/20
    assert post.achieved_power == pytest.approx(0.33793902892504113, abs=1e-8)
    assert any("post hoc" in warning.en.lower() for warning in post.warnings)
    comp = run_simple(_req(mode="COMPROMISE", n_per_group=(20, 20), q_ratio=1.0))
    # brentq on beta(alpha) = alpha, scipy.stats.nct
    assert comp.alpha == pytest.approx(0.2956960301379888, abs=1e-7)
    assert comp.mode_result is not None
    assert comp.mode_result.strategy == "HANDOFF_ONLY"


def test_curve_request() -> None:
    curve = run_curve(
        SimpleCurveRequest(
            family="t2",
            effect=0.5,
            n_start=20,
            n_stop=20,
            points=2,
            treatment_assigned_independently=True,
        )
    )
    assert curve.ok and curve.curve is not None
    # scipy.stats.nct, d = 0.5, n = 20/20
    assert curve.curve.points[0].power == pytest.approx(0.33793902892504113, abs=1e-8)
    assert curve.strategy == "HANDOFF_ONLY"


# ---------------- Identita, alias, messaggi ----------------


def test_aliases_and_digest() -> None:
    assert FAMILY_ALIASES["t2"] is PowerFamily.T_TWO_SAMPLE
    assert _req(family="WMW").family is PowerFamily.WILCOXON_MANN_WHITNEY
    assert _req(family="logrank").family is PowerFamily.LOGRANK
    first = request_digest(_req(language="it"))
    assert first == request_digest(_req(language="en"))
    assert first != request_digest(_req(effect=0.6))
    assert len(first) == 64


def test_every_block_code_has_both_languages() -> None:
    for code, message in BLOCKED_MESSAGES.items():
        assert message.it.strip() and message.en.strip(), code
        assert message.it != message.en, code
    generic = blocked_message("no_such_code")
    assert generic.it and generic.en
    assert generic not in BLOCKED_MESSAGES.values()


def test_every_emitted_block_code_is_translated() -> None:
    pattern = re.compile(r'(?:PowerBlockedError|_blocked)\(\s*"([a-z0-9_]+)"')
    emitted: set[str] = set()
    for path in POWER_DIR.glob("*.py"):
        if path.name == "simulation.py":  # only reachable via /v1/power/plan-simulated
            continue
        emitted.update(pattern.findall(path.read_text(encoding="utf-8")))
    assert emitted, "pattern found no codes"
    assert emitted <= set(BLOCKED_MESSAGES), emitted - set(BLOCKED_MESSAGES)


# ---------------- Checksum del planner ----------------


def _legacy_input(**overrides: object) -> PowerPlanInput:
    """Stesso input di ``_base()`` in tests/unit/test_power_planner.py."""

    payload: dict[str, object] = {
        "query_id": "IQ-1",
        "factor_id": "treatment",
        "contrast_id": "control_vs_treated",
        "endpoint_id": "viability",
        "endpoint_type": EndpointType.CONTINUOUS,
        "family": PowerFamily.T_TWO_SAMPLE,
        "tail": Tail.TWO_SIDED,
        "alpha": 0.05,
        "target_power": 0.8,
        "factor_role": FactorRole.ASSIGNED_INTERVENTION,
        "contrast_type": ContrastType.ASSIGNED_INTERVENTION_EFFECT,
        "assignment_event_id": "ASSIGN-1",
        "experimental_unit_type": "independent culture",
        "sesoi": SesoiRecord(
            source=SesoiSource.DECLARED_SESOI,
            value=0.5,
            effect_scale="d",
            endpoint_id="viability",
            contrast_id="control_vs_treated",
            rationale="SESOI dichiarata dal team su prior biologico documentato.",
            evidence_ids=("EV-1",),
        ),
        "cohen_d": 0.5,
    }
    payload.update(overrides)
    return PowerPlanInput.model_validate(payload)


def test_new_optional_fields_do_not_enter_legacy_checksums() -> None:
    payload = _legacy_input()
    dumped = payload.model_dump(mode="json")
    new_fields = {
        "rho1",
        "rho0",
        "n_covariates",
        "n_measurements_m",
        "rm_correlation",
        "nonsphericity_epsilon",
        "parent_distribution",
        "hazard_ratio",
        "event_probability",
    }
    legacy = {key: value for key, value in dumped.items() if key not in new_fields}
    canonical = json.dumps(
        legacy, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert build_power_plan(payload).input_checksum == expected
    # Values captured on this branch (forward stability of the canonical form).
    assert expected == "fb0ecccc29efc2e10f607296c6cf41ac1bed5bd5bbc6faba494223618f7a64d5"
    other = _legacy_input(dropout_rate=0.1, multiplicity_m=3, cohen_d=0.8)
    assert build_power_plan(other).input_checksum == (
        "995f23fcd4ab07fda48aa56bd00bf58a93c307de056d32b1fd4e64ce2e30ebaf"
    )


# ---------------- CLI ----------------


@pytest.fixture()
def cli() -> tuple[CliRunner, typer.Typer]:
    app = typer.Typer()
    power_app = typer.Typer()
    register(power_app)
    app.add_typer(power_app, name="power")
    return CliRunner(), app


def test_cli_calc_prints_enrolment(cli: tuple[CliRunner, typer.Typer]) -> None:
    runner, app = cli
    args = [
        "power",
        "calc",
        "--family",
        "t2",
        "--d",
        "0.5",
        "--power",
        "0.8",
        "--dropout",
        "0.1",
        "--independent",
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Da arruolare con dropout 10%: 143" in result.output
    assert "(N): 128" in result.output
    english = runner.invoke(app, [*args, "--lang", "en"])
    assert "To enrol with 10% dropout: 143" in english.output


def test_cli_sensitivity(cli: tuple[CliRunner, typer.Typer]) -> None:
    runner, app = cli
    result = runner.invoke(
        app, ["power", "sensitivity", "--family", "t2", "--n", "8", "--independent"]
    )
    assert result.exit_code == 0, result.output
    assert "d = 1.50663" in result.output
    assert "Da arruolare con dropout 0%: 16" in result.output


def test_cli_blocks_cleanly(cli: tuple[CliRunner, typer.Typer]) -> None:
    runner, app = cli
    denied = runner.invoke(
        app, ["power", "calc", "--family", "t2", "--d", "0.5", "--not-independent"]
    )
    assert denied.exit_code == 2
    assert "eu_gate_denied" in denied.output
    forged = runner.invoke(
        app,
        [
            "power",
            "calc",
            "--family",
            "t2",
            "--d",
            "0.5",
            "--independent",
            "--param",
            "assignment_event_id=x",
        ],
    )
    assert forged.exit_code == 2
    for args in (
        ["power", "calc", "--family", "bogus", "--d", "0.5", "--independent"],
        [
            "power",
            "curve",
            "--family",
            "bogus",
            "--d",
            "0.5",
            "--from",
            "5",
            "--to",
            "9",
            "--independent",
        ],
        [
            "power",
            "posthoc",
            "--family",
            "t2",
            "--d",
            "0.5",
            "--n-per-group",
            "x,y",
            "--independent",
        ],
    ):
        bad = runner.invoke(app, args)
        assert bad.exit_code == 2, args
        assert bad.exception is None or isinstance(bad.exception, SystemExit), args


def test_cli_justification_curve_and_effect_size(cli: tuple[CliRunner, typer.Typer]) -> None:
    runner, app = cli
    text = runner.invoke(
        app,
        [
            "power",
            "calc",
            "--family",
            "correlation",
            "--rho1",
            "0.3",
            "--independent",
            "--source",
            "cohen",
            "--justify",
            "md",
            "--lang",
            "en",
        ],
    )
    assert text.exit_code == 0, text.output
    assert "# Sample size justification" in text.output
    curve = runner.invoke(
        app,
        [
            "power",
            "curve",
            "--family",
            "t2",
            "--d",
            "0.5",
            "--from",
            "5",
            "--to",
            "60",
            "--independent",
        ],
    )
    assert curve.exit_code == 0, curve.output
    assert curve.output.splitlines()[0].startswith("n_per_group")
    size = runner.invoke(
        app,
        [
            "power",
            "effect-size",
            "d_from_means",
            "--mean1",
            "10",
            "--mean2",
            "8",
            "--sd1",
            "2",
            "--sd2",
            "2.5",
            "--n1",
            "8",
            "--n2",
            "8",
        ],
    )
    assert size.exit_code == 0, size.output
    # numpy pooled SD reference: 0.8834522085987723
    assert "d = 0.883452" in size.output


def test_cli_requires_explicit_declarations(cli: tuple[CliRunner, typer.Typer]) -> None:
    """Indipendenza e fonte dell'effetto (per il testo) non sono mai presunte."""

    runner, app = cli
    missing = runner.invoke(app, ["power", "calc", "--family", "t2", "--d", "0.5"])
    assert missing.exit_code == 2
    assert "--independent" in missing.output
    no_source = runner.invoke(
        app,
        ["power", "calc", "--family", "t2", "--d", "0.5", "--independent", "--justify", "md"],
    )
    assert no_source.exit_code == 2
    assert "--source" in no_source.output
    curve = runner.invoke(
        app, ["power", "curve", "--family", "t2", "--d", "0.5", "--from", "5", "--to", "9"]
    )
    assert curve.exit_code == 2
    assert "--independent" in curve.output
