"""CLI locale di N-Truth (PRD FR-029: CLI e API oltre alla GUI).

Il core gira senza rete. Nessun comando invia file fuori dal workspace.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import typer
from pydantic import ValidationError

from ntruth import DISCLAIMER, SCHEMA_VERSION, __version__
from ntruth.application import (
    DistributionGovernanceBundle,
    DomainAcknowledgementRequired,
    NoUsableFilesError,
    V8ApplicationInputReviewRequired,
    evaluate_distribution_readiness,
    execute_analysis,
    execute_analysis_v7_adapter,
)
from ntruth.cli.forensics_tools import register as register_forensics_cli
from ntruth.cli.in_vivo_tools import register as register_in_vivo_cli
from ntruth.cli.power_tools import register as register_power_cli
from ntruth.governance import GovernanceDenied, PrivacyBlocked
from ntruth.ingest.project import Project
from ntruth.ingest.safety import SafetyError
from ntruth.pipeline import AnalysisResult, severity_order
from ntruth.reporting import PrivacyAudit, ShareReadiness
from ntruth.rules.loader import (
    DEFAULT_RULESET_ID,
    DEFAULT_RULESET_VERSION,
    available_rulesets,
    load_ruleset,
)
from ntruth.sample_sheet import generate_sample_sheet, validate_sample_sheet
from ntruth.schemas.core import Severity
from ntruth.schemas.manifest import ReleaseProfile
from ntruth.schemas.report import DomainTransparency

app = typer.Typer(
    add_completion=False,
    help="N-Truth — ricostruzione verificabile di unita sperimentali e n indipendente.",
    no_args_is_help=True,
)
rules_app = typer.Typer(add_completion=False, help="Ispezione dei ruleset versionati.")
quick_design_app = typer.Typer(
    add_completion=False,
    help="Quick Design Session PRD v8; the historical v7 adapter is explicitly named.",
)
sample_sheet_app = typer.Typer(
    add_completion=False,
    help="Generazione e validazione del SampleSheetSpec v6.",
)
power_app = typer.Typer(
    add_completion=False,
    help="Piano a priori di EU indipendenti (candidate-only, HANDOFF_ONLY).",
)
register_power_cli(power_app)
app.add_typer(rules_app, name="rules")
app.add_typer(sample_sheet_app, name="sample-sheet")
app.add_typer(power_app, name="power")
app.add_typer(quick_design_app, name="quick-design")
register_in_vivo_cli(app)

_SEVERITY_MARK = {
    Severity.CRITICAL: "CRITICO",
    Severity.HIGH: "ALTO",
    Severity.MEDIUM: "MEDIO",
    Severity.INSUFFICIENT: "INSUFF.",
    Severity.INFO: "INFO",
}


@app.command()
def analyze(
    source: Path = typer.Argument(..., help="File o cartella con input candidato."),
    out: Path = typer.Option(Path("./ntruth-out"), "--out", "-o", help="Cartella di output."),
) -> None:
    """Blocca input grezzi finche il contratto scientifico v8 non e revisionato."""

    try:
        execute_analysis(source, out=out)
    except V8ApplicationInputReviewRequired as exc:
        review = exc.review_requirement
        typer.secho(
            f"{review.status.value}: {review.issue_id}",
            fg=typer.colors.RED,
            err=True,
        )
        typer.secho(
            f"{review.rationale} Per il contratto storico usare esplicitamente analyze-v7.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2) from exc

    raise typer.Exit(code=2)  # pragma: no cover - raw Path inputs are blocked by contract


@app.command("analyze-v7")
def analyze_v7(
    source: Path = typer.Argument(..., help="File o cartella con Methods, legend e sample sheet."),
    out: Path = typer.Option(Path("./ntruth-out"), "--out", "-o", help="Cartella di output."),
    project_dir: Path | None = typer.Option(
        None,
        "--project",
        "-p",
        help=(
            "Workspace da riusare esplicitamente "
            "(default: nuovo progetto in <out>/runs/<run-id>/project)."
        ),
    ),
    lang: Literal["it", "en"] = typer.Option(
        "it", "--lang", "-l", help="Lingua dei messaggi: it o en."
    ),
    domain: str = typer.Option(
        "quantitative_microscopy", "--domain", help="Dominio sperimentale dichiarato."
    ),
    acknowledge_unvalidated_domain: bool = typer.Option(
        False,
        "--acknowledge-unvalidated-domain",
        help="Dichiara di aver letto l'avviso sul dominio non validato.",
    ),
    ruleset_id: str = typer.Option(DEFAULT_RULESET_ID, "--ruleset", help="ID del ruleset."),
    ruleset_version: str = typer.Option(
        DEFAULT_RULESET_VERSION, "--ruleset-version", help="Versione del ruleset."
    ),
    release_profile: ReleaseProfile = typer.Option(
        ReleaseProfile.D0_CORE,
        "--release-profile",
        help=(
            "d0_core oppure extended_experimental per abilitare esplicitamente "
            "DOCX/XLSX/PDF/JATS e codice read-only."
        ),
    ),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Stampa solo i percorsi di output."),
) -> None:
    """Esegue l'adapter scientifico v7 deprecato su documenti locali."""
    typer.secho(
        "DEPRECATED_V7_ADAPTER: contratto scientifico v7 esplicitamente selezionato.",
        fg=typer.colors.YELLOW,
        err=True,
    )
    source = source.expanduser()
    if not source.exists():
        typer.secho(f"Percorso inesistente: {source}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    def show_preflight(notice: DomainTransparency) -> None:
        if notice.warning and not acknowledge_unvalidated_domain:
            typer.secho("ATTENZIONE DOMINIO: " + notice.warning, fg=typer.colors.YELLOW, err=True)

    try:
        execution = execute_analysis_v7_adapter(
            source,
            out=out,
            project_dir=project_dir,
            language=lang,
            domain=domain,
            ruleset_id=ruleset_id,
            ruleset_version=ruleset_version,
            release_profile=release_profile,
            on_preflight=show_preflight,
            require_domain_acknowledgement=True,
            acknowledged_unvalidated_domain=acknowledge_unvalidated_domain,
        )
    except DomainAcknowledgementRequired as exc:
        typer.secho(
            "Analisi sospesa: confermare esplicitamente il dominio con "
            "--acknowledge-unvalidated-domain. " + str(exc),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2) from exc
    except (NoUsableFilesError, SafetyError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    result = execution.result
    ingest = execution.ingest
    written = execution.written

    if quiet:
        for path in written.values():
            typer.echo(str(path))
        raise typer.Exit(code=0)

    _print_summary(result, ingest.summary())
    typer.echo(f"\nRun locale: {execution.run_id} · revisione {execution.revision}")
    if execution.privacy_audit.finding_count:
        typer.secho(
            f"Privacy: {execution.privacy_audit.finding_count} finding stand-off; "
            "share/redistribute richiedono policy esplicita.",
            fg=typer.colors.YELLOW,
        )
    else:
        typer.echo("Privacy: nessun identificatore rilevato dallo scanner locale.")
    typer.echo("Distribuzione: non autorizzata; eseguire distribution-check con governance.")
    typer.echo("")
    for label, path in written.items():
        typer.echo(f"  {label:8} {path}")
    typer.echo("")
    typer.secho(DISCLAIMER, fg=typer.colors.BRIGHT_BLACK)


def _print_summary(result: AnalysisResult, ingest_summary: str) -> None:
    report = result.report
    typer.secho(f"\nProgetto: {report.project_name}", bold=True)
    typer.echo(f"  {ingest_summary}")
    typer.echo(
        f"  ruleset {report.versions.ruleset_id}@{report.versions.ruleset_version} "
        f"· schema {report.versions.schema_version}"
    )
    typer.echo(f"  ExperimentBlock: {len(report.blocks)}")

    for index, analysis in enumerate(result.block_analyses, start=1):
        block = analysis.block
        typer.secho(f"\nBlocco {index}/{len(report.blocks)}: {block.title}", bold=True)
        typer.secho("Unita e n per scope", bold=True)
        for assessment in block.unit_assessments:
            factor = (
                block.factor(assessment.scope.factor_id) if assessment.scope.factor_id else None
            )
            endpoint = (
                block.endpoint(assessment.scope.endpoint_id)
                if assessment.scope.endpoint_id
                else None
            )
            scope = factor.name if factor else "nessun fattore"
            if endpoint:
                scope += f" / {endpoint.name}"
            independent = (
                str(assessment.n_independent)
                if assessment.n_independent is not None
                else "non determinabile"
            )
            typer.echo(
                f"  {scope}\n"
                f"    unita sperimentale : {assessment.experimental_unit or 'non determinata'}\n"
                f"    n dichiarato       : {assessment.n_declared if assessment.n_declared is not None else 'non riportato'}\n"
                f"    n osservazionale   : {assessment.n_observational if assessment.n_observational is not None else 'non determinato'}\n"
                f"    n indipendente     : {independent}  ({assessment.inferability.value})"
            )

        if block.alerts:
            typer.secho("\nAlert", bold=True)
            for alert in sorted(block.alerts, key=lambda item: severity_order(item.severity)):
                colour = {
                    Severity.CRITICAL: typer.colors.RED,
                    Severity.HIGH: typer.colors.YELLOW,
                    Severity.MEDIUM: typer.colors.BRIGHT_YELLOW,
                    Severity.INSUFFICIENT: typer.colors.BLUE,
                    Severity.INFO: typer.colors.CYAN,
                }[alert.severity]
                typer.secho(
                    f"  [{_SEVERITY_MARK[alert.severity]}] {alert.rule_id}",
                    fg=colour,
                    nl=False,
                )
                typer.echo(f" {alert.message}")

        if block.questions:
            typer.secho("\nDomande aperte", bold=True)
            for question in block.questions:
                typer.echo(f"  - {question.text}")

        if analysis.abstention.abstained:
            typer.secho(f"\n{analysis.abstention.describe()}", fg=typer.colors.BLUE)


@app.command("distribution-check")
def distribution_check(
    revision_dir: Path = typer.Argument(
        ...,
        help="Directory di revisione contenente privacy-scan.json e share-readiness.json.",
    ),
    governance_bundle: Path = typer.Option(
        ...,
        "--governance",
        help=(
            "JSON locale con governance_records, license_manifests, redaction_manifests "
            "e, per redacted_copy, redacted_derivatives verificabili."
        ),
    ),
    action: str = typer.Option("share", "--action", help="share oppure redistribute."),
    privacy_policy: str = typer.Option(
        "blocked",
        "--privacy-policy",
        help="blocked, acknowledged oppure redacted_copy.",
    ),
    acknowledgement_reference: str | None = typer.Option(
        None,
        "--acknowledgement-reference",
        help="Riferimento locale alla revisione privacy esplicita.",
    ),
) -> None:
    """Valuta i gate di distribuzione; non copia e non invia alcun file."""

    revision_dir = revision_dir.expanduser()
    try:
        readiness = ShareReadiness.model_validate_json(
            (revision_dir / "share-readiness.json").read_text(encoding="utf-8")
        )
        audit = PrivacyAudit.model_validate_json(
            (revision_dir / "privacy-scan.json").read_text(encoding="utf-8")
        )
        governance = DistributionGovernanceBundle.model_validate_json(
            governance_bundle.expanduser().read_text(encoding="utf-8")
        )
        evaluation = evaluate_distribution_readiness(
            readiness,
            audit,
            governance,
            action=action,
            privacy_policy=privacy_policy,
            acknowledgement_reference=acknowledgement_reference,
        )
    except (OSError, ValidationError, ValueError, GovernanceDenied, PrivacyBlocked) as exc:
        typer.secho(f"Distribuzione non autorizzata: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.secho(
        f"Gate {evaluation.action.value}: autorizzato per {evaluation.artifact_scope}.",
        fg=typer.colors.GREEN,
    )
    typer.echo("Nessun trasferimento eseguito.")


@app.command()
def verify(
    project_dir: Path = typer.Argument(..., help="Cartella del progetto da verificare."),
    migrate_legacy_manifest: bool = typer.Option(
        False,
        "--migrate-legacy-manifest",
        help=(
            "Migra esplicitamente un vero manifest pre-v6, soltanto dopo aver "
            "verificato tutte le copie sorgente."
        ),
    ),
    legacy_manifest_sha256: str | None = typer.Option(
        None,
        "--legacy-manifest-sha256",
        help=(
            "SHA-256 esatto di manifest.json, obbligatorio per un legacy privo "
            "del vecchio checksum."
        ),
    ),
) -> None:
    """Verifica i checksum dei file registrati nel progetto (PRD FR-007)."""
    try:
        project = Project.open(
            project_dir.expanduser(),
            migrate_legacy_manifest=migrate_legacy_manifest,
            legacy_manifest_sha256=legacy_manifest_sha256,
        )
    except (OSError, ValidationError, SafetyError) as exc:
        typer.secho(f"Workspace non verificabile: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    problems = project.verify_integrity()
    if problems:
        for problem in problems:
            typer.secho(f"  {problem}", fg=typer.colors.RED)
        raise typer.Exit(code=1)
    typer.secho(
        f"Integrita verificata: {len(project.manifest.files)} file, "
        f"checksum manifest {project.manifest.checksum()[:16]}",
        fg=typer.colors.GREEN,
    )


@sample_sheet_app.command("init")
def sample_sheet_init(
    destination: Path = typer.Argument(..., help="Percorso del nuovo template CSV."),
    factor: list[str] | None = typer.Option(
        None,
        "--factor",
        "-f",
        help="Nome di un fattore; ripetere l'opzione per piu fattori.",
    ),
    force: bool = typer.Option(False, "--force", help="Sovrascrive soltanto il file indicato."),
) -> None:
    """Crea il template canonico; non compila allocation o indipendenza."""

    try:
        written = generate_sample_sheet(
            destination.expanduser(),
            factor_names=tuple(factor or ("treatment",)),
            overwrite=force,
        )
    except (OSError, ValueError) as exc:
        typer.secho(f"Template non creato: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    typer.secho(f"Sample sheet v6 creato: {written}", fg=typer.colors.GREEN)
    typer.echo("Gli identificatori e i livelli dei fattori non provano allocation o indipendenza.")


@sample_sheet_app.command("validate")
def sample_sheet_validate(
    source: Path = typer.Argument(..., help="Sample sheet CSV da controllare."),
) -> None:
    """Valida struttura, lifecycle, identificatori e valori senza modificare il CSV."""

    validation = validate_sample_sheet(source.expanduser())
    for issue in validation.issues:
        location = f" riga={issue.row}" if issue.row is not None else ""
        location += f" colonna={issue.column}" if issue.column is not None else ""
        message = f"[{issue.severity.value}] {issue.code}{location}: {issue.message}"
        colour = typer.colors.RED if issue.severity.value == "error" else typer.colors.YELLOW
        typer.secho(message, fg=colour)
    if not validation.valid or validation.spec is None:
        typer.secho("Sample sheet non valido.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    typer.secho(
        f"Sample sheet valido: {len(validation.spec.rows)} righe, "
        f"{len(validation.spec.factor_columns)} fattori, schema "
        f"{validation.spec.schema_version}.",
        fg=typer.colors.GREEN,
    )


@rules_app.command("list")
def rules_list(
    ruleset_id: str = typer.Option(DEFAULT_RULESET_ID, "--ruleset"),
    ruleset_version: str = typer.Option(DEFAULT_RULESET_VERSION, "--ruleset-version"),
    domain: str | None = typer.Option(None, "--domain", "-d", help="Filtra per dominio."),
) -> None:
    """Elenca le regole attive con severita e dominio."""
    ruleset = load_ruleset(ruleset_id, ruleset_version)
    rules = ruleset.by_domain(domain) if domain else list(ruleset.rules)
    typer.secho(
        f"{ruleset.ruleset_id}@{ruleset.version} — {len(rules)} regole "
        f"(checksum {ruleset.checksum()[:16]})",
        bold=True,
    )
    for rule in rules:
        typer.echo(f"  {rule.rule_id:9} [{rule.severity.value:12}] {rule.domain:22} {rule.title}")


@rules_app.command("show")
def rules_show(
    rule_id: str = typer.Argument(..., help="ID della regola, es. MIC-004."),
    ruleset_id: str = typer.Option(DEFAULT_RULESET_ID, "--ruleset"),
    ruleset_version: str = typer.Option(DEFAULT_RULESET_VERSION, "--ruleset-version"),
) -> None:
    """Mostra precondizioni, eccezioni e condizioni di astensione di una regola."""
    ruleset = load_ruleset(ruleset_id, ruleset_version)
    rule = ruleset.rule(rule_id.upper())
    if rule is None:
        typer.secho(f"Regola '{rule_id}' non trovata in {ruleset.ruleset_id}", fg=typer.colors.RED)
        raise typer.Exit(code=2)
    typer.secho(f"{rule.rule_id}@{rule.version} — {rule.title}", bold=True)
    typer.echo(f"  dominio     : {rule.domain}")
    typer.echo(f"  severita    : {rule.severity.value}")
    typer.echo("  precondizioni:")
    for expression, normalized in zip(
        rule.preconditions, rule.normalized_preconditions(), strict=True
    ):
        suffix = f"   ->  {normalized}" if expression != normalized else ""
        typer.echo(f"    - {expression}{suffix}")
    if rule.exceptions:
        typer.echo("  eccezioni:")
        for expression in rule.normalized_exceptions():
            typer.echo(f"    - {expression}")
    if rule.abstain_if:
        typer.echo("  astensione se:")
        for expression in rule.normalized_abstentions():
            typer.echo(f"    - {expression}")
    if rule.questions:
        typer.echo("  domande:")
        for question in rule.questions:
            typer.echo(f"    - {question}")
    if rule.references:
        typer.echo(f"  riferimenti : {', '.join(rule.references)}")
    typer.echo(f"  messaggio   : {rule.message('it')}")


@rules_app.command("predicates")
def rules_predicates() -> None:
    """Elenca i predicati disponibili per scrivere nuove regole."""
    from ntruth.rules.predicates import REGISTRY

    typer.secho(f"{len(REGISTRY)} predicati disponibili", bold=True)
    for name in sorted(REGISTRY):
        typer.echo(f"  {name}")


@rules_app.command("paths")
def rules_paths() -> None:
    """Mostra dove vengono cercati i ruleset."""
    for path in available_rulesets():
        typer.echo(f"  {path}")


@quick_design_app.command("run")
@quick_design_app.command("run-v8")
def quick_design_run_v8(
    submission: Path = typer.Argument(..., help="QuickDesignV8Submission JSON locale."),
    out: Path = typer.Option(Path("./ntruth-quick-design-v8"), "--out", "-o"),
) -> None:
    """Esegue la Quick Design v8 esclusivamente tramite il pipeline verificato."""

    import json

    from ntruth.derivation_theory.runtime import load_runtime_bundle
    from ntruth.quick_design.v8 import (
        QuickDesignV8Submission,
        run_quick_design_v8,
        validate_raw_wizard_submission,
    )
    from ntruth.reporting.v8 import (
        write_report_bundle_html,
        write_report_bundle_json,
        write_report_bundle_yaml,
    )

    try:
        parsed = QuickDesignV8Submission.model_validate_json(
            submission.expanduser().read_text(encoding="utf-8")
        )
        validate_raw_wizard_submission(parsed)
        result = run_quick_design_v8(
            parsed,
            conformance_bundle=load_runtime_bundle(),
        )
    except (OSError, ValidationError, ValueError) as exc:
        typer.secho(f"Quick Design PRD v8 non eseguibile: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    out = out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    plan_path = out / "planned-design-v8.json"
    plan_path.write_text(
        json.dumps(
            result.planned_design.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    report_json = write_report_bundle_json(result.report_bundle, out / "report-v8.json")
    report_yaml = write_report_bundle_yaml(result.report_bundle, out / "report-v8.yaml")
    report_html = write_report_bundle_html(result.report_bundle, out / "report-v8.html")
    artifact_names = {
        "SAMPLE_SHEET": "sample-sheet-v8.csv",
        "METHODS_DRAFT": "methods-draft-v8.md",
        "ID_CONVENTION": "id-convention-v8.txt",
        "EXECUTION_LOG": "execution-log-v8.txt",
    }
    artifact_paths: list[Path] = []
    for artifact in result.artifacts:
        artifact_path = out / artifact_names[artifact.kind.value]
        artifact_path.write_text(artifact.content, encoding="utf-8", newline="\n")
        artifact_paths.append(artifact_path)
    artifact_manifest = out / "quick-design-artifacts-v8.json"
    artifact_manifest.write_text(
        json.dumps(
            tuple(artifact.model_dump(mode="json") for artifact in result.artifacts),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    typer.echo("PRD_V8 Quick Design completed through the verified deterministic pipeline.")
    typer.echo(f"Strategy module: {result.report_bundle.strategy_module_status.value}")
    for path in (
        plan_path,
        report_json,
        report_yaml,
        report_html,
        *artifact_paths,
        artifact_manifest,
    ):
        typer.echo(str(path))


@quick_design_app.command("run-v7")
def quick_design_run_v7(
    source: str = typer.Option(..., "--source", help="Descrizione della sorgente biologica."),
    factor: str = typer.Option("treatment", "--factor"),
    levels: str = typer.Option(
        "control,treated", "--levels", help="Due livelli separati da virgola."
    ),
    endpoint: str = typer.Option("viability", "--endpoint"),
    allocation: str = typer.Option("unknown", "--allocation", help="well|culture|plate|unknown"),
    application: str = typer.Option(
        "unknown", "--application", help="application level or unknown"
    ),
    timing: str = typer.Option("unknown", "--timing", help="before|after|same_event|unknown"),
    assignment_method: str = typer.Option(
        "unknown",
        "--assignment-method",
        help="random|blocked_random|manual|matched|convenience|unknown",
    ),
    independently_assigned: str = typer.Option(
        "UNKNOWN", "--independently-assigned", help="TRUE|FALSE|UNKNOWN"
    ),
    biological_source_independence: str = typer.Option(
        "UNKNOWN", "--bio-source-independence", help="TRUE|FALSE|UNKNOWN"
    ),
    interference: str = typer.Option(
        "UNKNOWN", "--interference", help="UNKNOWN|POSSIBLE|DOCUMENTED|NO_KNOWN_PATH"
    ),
    planned_unit_type: str = typer.Option("unknown", "--planned-unit-type"),
    n_per_level: int | None = typer.Option(None, "--n-per-level", help="Planned units per level."),
    freeze: bool = typer.Option(False, "--freeze", help="Congela il piano e stampa export JSON."),
    output: Path | None = typer.Option(None, "--output", help="Scrivi export JSON su file."),
) -> None:
    """Adapter storico v7 esplicito; non e il contratto scientifico corrente."""
    import json

    from ntruth.quick_design import (
        QuickDesignV7Answers,
        export_v7_for_biostatistician,
        freeze_v7_plan,
        run_quick_design_v7_session,
    )

    typer.secho(
        "DEPRECATED_V7_ADAPTER: Quick Design contract v7 explicitly selected.",
        fg=typer.colors.YELLOW,
        err=True,
    )
    level_parts = tuple(part.strip() for part in levels.split(",") if part.strip())
    if len(level_parts) != 2:
        typer.secho(
            "Servono esattamente due livelli (PROVISIONAL simple_cell_culture).",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=2)
    answers = QuickDesignV7Answers(
        source_description=source,
        factor_id=factor,
        levels=(level_parts[0], level_parts[1]),
        endpoint_id=endpoint,
        allocation_level=allocation,
        application_level=application,
        assignment_timing=timing,
        assignment_method=assignment_method,
        independently_assigned=independently_assigned,
        biological_source_independence=biological_source_independence,
        interference_status=interference,
        planned_unit_type=planned_unit_type,
        planned_units_per_level=n_per_level,
    )
    result = run_quick_design_v7_session(answers)
    if freeze:
        result = freeze_v7_plan(result)
        payload = result.export_payload or export_v7_for_biostatistician(result)
    else:
        payload = export_v7_for_biostatistician(result)

    typer.secho("Quick Design Session — simple_cell_culture", bold=True)
    typer.echo(f"  determinability : {result.determinability.value}")
    typer.echo(f"  primary question: {result.primary_question or '(none)'}")
    typer.echo(f"  plan frozen     : {result.plan_frozen}")
    typer.echo("")
    typer.echo("Methods draft:")
    typer.echo(result.methods_draft)
    typer.echo("")
    typer.echo("ID convention:")
    typer.echo(result.id_convention)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if output is not None:
        output.write_text(rendered, encoding="utf-8", newline="\n")
        typer.echo(f"Export scritto: {output}")
    else:
        typer.echo(rendered)


@quick_design_app.command("reality-gate")
def quick_design_reality_gate() -> None:
    """Stampa il confine canonico v8, che resta HOLD senza trust esterno."""
    from ntruth.reality_gate import (
        SUBSTANTIVE_TRAINING_PREDICATES,
        ReadinessDimensionV8,
    )

    typer.echo("Reality Gate 8.0.0 — HOLD")
    typer.echo("status: SCIENTIFIC_REVIEW_REQUIRED")
    typer.echo("authorized_for_training: false")
    typer.echo("reason: production trust root and real reviewed evidence are unavailable")
    typer.echo("readiness_dimensions:")
    for dimension in ReadinessDimensionV8:
        typer.echo(f"  {dimension.value}: SCIENTIFIC_REVIEW_REQUIRED")
    typer.echo("substantive_training_predicates:")
    for predicate in SUBSTANTIVE_TRAINING_PREDICATES:
        typer.echo(f"  {predicate.value}: UNKNOWN")


@quick_design_app.command("reality-gate-v9")
def quick_design_reality_gate_v9() -> None:
    """Compone il Reality Gate v9 (PRD v9 §0.8) sul assessment v8 canonico.

    Stampa la composizione content-addressed dei 23 flag v9 sopra il gate v8
    pinnato: resta HOLD finche non arrivano evidenze reali registrate. Non e
    una autorizzazione e non modifica alcun gate esistente.
    """
    from ntruth.reality_gate.v9 import compose_default_hold_gate_v9

    composition = compose_default_hold_gate_v9()
    typer.echo(f"Reality Gate v9 — {composition.effective_state.value}")
    typer.echo(f"composition_id: {composition.composition_id}")
    typer.echo(f"content_checksum: {composition.content_checksum}")
    typer.echo(
        f"authorized_for_training: {str(composition.authorizes_substantive_training).lower()}"
    )
    typer.echo("v8_readiness_dimensions:")
    for dimension in composition.v8_assessment.dimensions:
        typer.echo(f"  {dimension.dimension.value}: {dimension.status.knowledge_state.value}")
    typer.echo("v9_predicates:")
    for predicate in composition.v9_evidence_ledger.predicate_assessments:
        typer.echo(f"  {predicate.name.value}: {predicate.value.knowledge_state.value}")
    typer.echo(
        "unsatisfied_v9_predicates: "
        + ", ".join(
            name.value for name in composition.v9_evidence_ledger.unsatisfied_predicate_names()
        )
    )


@quick_design_app.command("reality-gate-v7")
def quick_design_reality_gate_v7() -> None:
    """Stampa il report storico v7 attraverso un adapter deprecato esplicito."""
    from ntruth.reality_gate.v7 import (
        EXPECTED_CURRENT_STATE_V7,
        GatePredicateNameV7,
        GatePurposeV7,
        GateValueV7,
        PredicateEvidenceV7,
        RealityGatePredicateV7,
        ScientificValidationEvidenceV7,
        ScientificValidationV7,
        evaluate_reality_gate_v7,
        human_blocker_report_v7,
        predicate_for_mvt_a_v7,
    )

    preds = (
        RealityGatePredicateV7(
            name=GatePredicateNameV7.SCHEMA_STABLE_ON_REAL_CASES,
            value=GateValueV7.UNKNOWN,
            evidence=PredicateEvidenceV7(basis="no real-case pilot closed in clean checkout"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.NO_BLOCKING_SCHEMA_GAPS,
            value=GateValueV7.UNKNOWN,
            evidence=PredicateEvidenceV7(basis="schema contracts exist; real-case gaps unmeasured"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.REAL_ANCHOR_AVAILABLE,
            value=GateValueV7.FALSE,
            evidence=PredicateEvidenceV7(basis="no real anchor corpus in clean checkout"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.LICENCE_SCOPE_VERIFIED,
            value=GateValueV7.UNKNOWN,
            evidence=PredicateEvidenceV7(basis="BLK-DATA-001 open"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.PROTECTED_SPLIT_FROZEN,
            value=GateValueV7.FALSE,
            evidence=PredicateEvidenceV7(basis="no protected real split frozen"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.HUMAN_SECOND_REVIEW_COMPLETED,
            value=GateValueV7.FALSE,
            evidence=PredicateEvidenceV7(basis="not started"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.DECISIVE_FIELDS_REVIEWED,
            value=GateValueV7.FALSE,
            evidence=PredicateEvidenceV7(basis="not started"),
        ),
        RealityGatePredicateV7(
            name=GatePredicateNameV7.REAL_BASELINE_EXECUTED,
            value=GateValueV7.FALSE,
            evidence=PredicateEvidenceV7(basis="not started"),
        ),
        predicate_for_mvt_a_v7(
            GatePredicateNameV7.SYNTHETIC_FACTORY_HUMAN_CALIBRATED,
            PredicateEvidenceV7(basis="N/A for MVT-A before synthetic promotion (E-14)"),
        ),
    )
    result = evaluate_reality_gate_v7(
        preds,
        purpose=GatePurposeV7.MVT_A_EXPLORATORY,
        scientific_validation=ScientificValidationEvidenceV7(
            status=ScientificValidationV7.NOT_STARTED,
            evidence_basis="scientific validation not started",
        ),
    )
    typer.echo("DEPRECATED_V7_ADAPTER")
    typer.echo(human_blocker_report_v7(result))
    typer.echo("")
    typer.echo("EXPECTED_CURRENT_STATE:")
    for key, value in EXPECTED_CURRENT_STATE_V7.items():
        typer.echo(f"  {key}: {value}")


@power_app.command("plan")
def power_plan(
    submission: Path = typer.Argument(..., help="PowerPlanInput JSON locale."),
    out: Path = typer.Option(Path("./ntruth-power-plan"), "--out", "-o"),
) -> None:
    """Piano a priori candidate-only: EU indipendenti + assunzioni + sensitivity.

    Il calcolo avviene solo dopo EU-gate, SESOI e applicability gate. Nessun
    test o modello viene raccomandato (HANDOFF_ONLY); il piano richiede
    conferma umana/biostatistica prima dell'esecuzione.
    """

    import json

    from ntruth.power.planner import PowerBlockedError, build_power_plan
    from ntruth.power.schema import PowerPlanInput

    try:
        parsed = PowerPlanInput.model_validate_json(
            submission.expanduser().read_text(encoding="utf-8")
        )
        plan = build_power_plan(parsed)
    except (OSError, ValidationError, PowerBlockedError) as exc:
        typer.secho(f"Piano di potenza non emesso: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    out = out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    plan_path = out / "power-plan-candidate.json"
    plan_path.write_text(
        json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    typer.echo(
        f"EU indipendenti richieste: {plan.required_total_eu} totale "
        f"({', '.join(str(item) for item in plan.required_per_group)} per gruppo)"
    )
    typer.echo(f"Da arruolare con dropout: {plan.required_total_with_dropout}")
    typer.echo(
        f"Potenza raggiunta: {plan.achieved_power:.4f} "
        f"(target {plan.target_power:g}, metodo {plan.method.value})"
    )
    typer.echo(f"Strategy: {plan.strategy} · validazione: {plan.scientific_validation_status}")
    typer.echo(str(plan_path))


@power_app.command("false-positive")
def power_false_positive(
    units: int = typer.Option(..., "--units", min=2, help="Unita sperimentali totali."),
    obs_per_unit: float = typer.Option(
        ..., "--obs-per-unit", min=1.0, help="Osservazioni per unita analizzate come n."
    ),
    groups: int = typer.Option(2, "--groups", min=2),
    alpha: float = typer.Option(0.05, "--alpha"),
    icc: float | None = typer.Option(None, "--icc", help="ICC dichiarata (opzionale)."),
    one_sided: bool = typer.Option(False, "--one-sided"),
) -> None:
    """Alpha effettiva se le osservazioni annidate sono analizzate come indipendenti.

    Esempio: 6 animali x 50 cellule analizzate come n = 300. Senza ``--icc``
    riporta la sensitivity sulla griglia di ICC (mai ICC = 0 implicita).
    """

    from ntruth.power.calculator import PowerComputationError
    from ntruth.power.pseudoreplication import pseudoreplication_risk
    from ntruth.power.schema import PseudoreplicationRiskInput, Tail

    try:
        result = pseudoreplication_risk(
            PseudoreplicationRiskInput(
                total_units=units,
                mean_obs_per_unit=obs_per_unit,
                groups=groups,
                alpha=alpha,
                tail=Tail.ONE_SIDED if one_sided else Tail.TWO_SIDED,
                icc=icc,
            )
        )
    except (ValidationError, PowerComputationError) as exc:
        typer.secho(f"Diagnostica non emessa: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(
        f"Analisi naive su {units * obs_per_unit:g} osservazioni da {units} unita "
        f"({groups} gruppi, alpha nominale {alpha:g}, df naive {result.naive_df:g})"
    )
    for row in result.sensitivity:
        marker = "  <- ICC dichiarata" if result.declared and row.icc == result.declared.icc else ""
        typer.echo(
            f"  ICC {row.icc:<5g} -> falsi positivi {row.alpha_actual:.3f} "
            f"(x{row.alpha_actual / alpha:.1f}){marker}"
        )
    typer.echo(f"Metodo: {result.method}")
    for caveat in result.caveats:
        typer.echo(f"  - {caveat}")


@power_app.command("subsampling")
def power_subsampling(
    effect_size_d: float = typer.Option(..., "--d", help="Effetto standardizzato (SD totale)."),
    icc: float = typer.Option(..., "--icc", help="Quota di varianza tra unita."),
    alpha: float = typer.Option(0.05, "--alpha"),
    target_power: float = typer.Option(0.8, "--power"),
    cost_per_unit: float | None = typer.Option(None, "--cost-unit"),
    cost_per_observation: float | None = typer.Option(None, "--cost-obs"),
) -> None:
    """Quante unita e quante osservazioni per unita servono per la potenza voluta.

    Le osservazioni aggiuntive non sostituiscono le unita: il pavimento indica le
    unita per gruppo sotto cui non si scende con nessun numero di cellule/campi.
    """

    from ntruth.power.calculator import PowerComputationError
    from ntruth.power.schema import SubsamplingInput
    from ntruth.power.subsampling import subsampling_plan

    try:
        result = subsampling_plan(
            SubsamplingInput(
                effect_size_d=effect_size_d,
                icc=icc,
                alpha=alpha,
                target_power=target_power,
                cost_per_unit=cost_per_unit,
                cost_per_observation=cost_per_observation,
            )
        )
    except (ValidationError, PowerComputationError) as exc:
        typer.secho(f"Piano non emesso: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    typer.echo(
        f"d = {effect_size_d:g}, ICC = {icc:g}, alpha = {alpha:g}, potenza = {target_power:g}"
    )
    typer.echo("  oss/unita  unita/gruppo  osservazioni  costo")
    for row in result.rows:
        cost = f"{row.total_cost:g}" if row.total_cost is not None else "-"
        marker = "  <- costo minimo" if row.obs_per_unit == result.cheapest_obs_per_unit else ""
        typer.echo(
            f"  {row.obs_per_unit:>9}  {row.units_per_group:>12}  {row.total_observations:>12}  "
            f"{cost}{marker}"
        )
    if result.units_floor_per_group is not None:
        typer.echo(
            f"Pavimento: almeno {result.units_floor_per_group} unita per gruppo con qualunque "
            "numero di osservazioni per unita."
        )
    if result.cost_optimal_obs_per_unit is not None:
        typer.echo(
            f"Minimo analitico del costo: ~{result.cost_optimal_obs_per_unit:.1f} oss/unita."
        )
    for caveat in result.caveats:
        typer.echo(f"  - {caveat}")


@power_app.command("plan-sim")
def power_plan_sim(
    submission: Path = typer.Argument(..., help="SimulatedPowerRequest JSON locale."),
    out: Path = typer.Option(Path("./ntruth-power-sim"), "--out", "-o"),
) -> None:
    """Piano via simulazione gerarchica sul modello dichiarato (candidate-only).

    Da usare quando `power plan` risponde simulation_required. Frequenza Monte
    Carlo ±MCSE, mai probabilita calibrata; richiede conferma umana.
    """

    import json

    from ntruth.power.planner import PowerBlockedError, build_power_plan
    from ntruth.power.schema import PowerMethod
    from ntruth.power.simulation import SimulatedPowerRequest

    try:
        parsed = SimulatedPowerRequest.model_validate_json(
            submission.expanduser().read_text(encoding="utf-8")
        )
        plan = build_power_plan(parsed.plan, simulation=parsed.simulation)
    except (OSError, ValidationError, PowerBlockedError) as exc:
        typer.secho(f"Piano simulato non emesso: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    if plan.method is not PowerMethod.MONTE_CARLO_HIERARCHICAL:
        typer.secho(
            "La formula chiusa e applicabile: usare `power plan`.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)

    out = out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    plan_path = out / "power-plan-simulated.json"
    plan_path.write_text(
        json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    typer.echo(
        f"EU indipendenti richieste: {plan.required_total_eu} totale "
        f"({', '.join(str(item) for item in plan.required_per_group)} per gruppo)"
    )
    typer.echo(f"Da arruolare con dropout: {plan.required_total_with_dropout}")
    typer.echo(
        f"Potenza simulata: {plan.achieved_power:.4f} ±{plan.simulation_mcse or 0:.4f} "
        f"(N_sim={plan.simulation_n}, seed {plan.simulation_seed_root})"
    )
    typer.echo(f"Strategy: {plan.strategy} · validazione: {plan.scientific_validation_status}")
    typer.echo(str(plan_path))


# check-stats: testo, didascalie, tabelle, coerenza dei descrittivi e ausilio ARRIVE.
register_forensics_cli(app)


@app.command()
def version() -> None:
    """Versioni di software e contratti."""
    typer.echo(f"N-Truth {__version__} · schema {SCHEMA_VERSION}")


if __name__ == "__main__":  # pragma: no cover
    app()
