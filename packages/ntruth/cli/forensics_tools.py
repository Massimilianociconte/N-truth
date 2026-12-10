"""Comando ``check-stats`` esteso: testo, didascalie, tabelle, descrittive e ARRIVE.

Sostituisce il corpo di ``check-stats`` in ``cli/main.py`` (da collegare a mano):

    from ntruth.cli.forensics_tools import register as register_forensics_cli
    register_forensics_cli(app)

Codice di uscita 1 solo quando una statistica riportata (t, F, chi2, r, z con p)
cambia la conclusione a 0.05, come prima. I ricalcoli da medie e dispersioni
dipendono da n, etichetta SD/SEM e test assunti: si contano a parte e non
cambiano il codice di uscita.

Le incoerenze sono sempre "da verificare", mai "errori": un p che non torna puo
dipendere da un refuso, da un'etichetta SD/SEM o da un'unita esclusa.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

_LABELS: dict[str, dict[str, str]] = {
    "it": {
        "consistent": "coerente",
        "inconsistent": "INCOERENZA DA VERIFICARE",
        "decision_error": "INCOERENZA DA VERIFICARE, cambia la conclusione a 0.05",
        "not_checkable": "non verificabile",
        "CONSISTENT": "coerente",
        "INCONSISTENT": "INCOERENZA DA VERIFICARE",
        "NOT_APPLICABLE": "non applicabile",
        "NOT_VERIFIABLE": "non verificabile",
        "FOUND": "trovato",
        "UNCLEAR": "poco chiaro",
        "NOT_FOUND": "non trovato",
    },
    "en": {
        "consistent": "consistent",
        "inconsistent": "INCONSISTENCY TO CHECK",
        "decision_error": "INCONSISTENCY TO CHECK, the conclusion at 0.05 changes",
        "not_checkable": "not verifiable",
        "CONSISTENT": "consistent",
        "INCONSISTENT": "INCONSISTENCY TO CHECK",
        "NOT_APPLICABLE": "not applicable",
        "NOT_VERIFIABLE": "not verifiable",
        "FOUND": "found",
        "UNCLEAR": "unclear",
        "NOT_FOUND": "not found",
    },
}
_SOURCES = {
    "it": {
        "body": "testo",
        "caption": "didascalie",
        "table": "tabelle",
        "table_text": "righe di tabella nel testo",
    },
    "en": {
        "body": "text",
        "caption": "captions",
        "table": "tables",
        "table_text": "table rows in text",
    },
}


def check_stats(
    source: Annotated[Path, typer.Argument(help="PDF, DOCX, Markdown o testo dell'articolo")],
    show_all: Annotated[
        bool,
        typer.Option(
            "--all", help="Mostra anche esiti coerenti, non verificabili e avvisi di lettura"
        ),
    ] = False,
    tables: Annotated[
        bool,
        typer.Option(
            "--tables/--no-tables",
            help="Legge tabelle e righe di tabella (statistiche e medie +/- dispersione)",
        ),
    ] = True,
    integer_data: Annotated[
        bool,
        typer.Option(
            "--integer-data",
            help="Dati interi per unità (conteggi, Likert, punteggi): attiva GRIM su tutte le medie",
        ),
    ] = False,
    n_per_group: Annotated[
        int | None,
        typer.Option(
            "--n-per-group",
            min=2,
            help="n per gruppo dichiarato da te, usato solo dove il documento non lo dice",
        ),
    ] = None,
    arrive: Annotated[
        bool,
        typer.Option("--arrive", help="Ausilio ARRIVE 2.0 Essential 10 (non un giudizio)"),
    ] = False,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Scrive il report completo in JSON")
    ] = None,
    lang: Annotated[str, typer.Option("--lang", help="Lingua dei messaggi: it o en")] = "it",
) -> None:
    """Ricalcola p e statistiche riportate in testo, didascalie e tabelle (come statcheck).

    Legge il file in locale, senza rete e senza creare un progetto. Oltre a t, F,
    chi2, r e z nel testo legge le tabelle, ricalcola t e ANOVA a una via da medie,
    dispersioni e n, e su richiesta applica GRIM e l'ausilio ARRIVE.
    """

    from ntruth.forensics.document import check_document
    from ntruth.forensics.reading import DocumentReadError

    language: Literal["it", "en"] = "en" if lang.lower().startswith("en") else "it"
    labels = _LABELS[language]
    path = source.expanduser()
    if not path.is_file():
        typer.secho(f"File inesistente: {path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    try:
        report = check_document(
            path,
            tables=tables,
            integer_data=integer_data,
            n_per_group=n_per_group,
            arrive=arrive,
        )
    except DocumentReadError as exc:
        typer.secho(f"Lettura non riuscita: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    for finding in report.statistics:
        status = finding.check.status
        if not show_all and status not in ("inconsistent", "decision_error"):
            continue
        colour = {"decision_error": typer.colors.RED, "inconsistent": typer.colors.YELLOW}.get(
            status
        )
        typer.secho(f"[{labels[status]}] {finding.check.test.raw.strip()}", fg=colour, bold=True)
        typer.echo(f"    {finding.location.describe()}")
        if finding.check.computed_p is not None:
            typer.echo(f"    p ricalcolato {finding.check.computed_p:.4g}; {finding.check.note}")
        elif finding.note:
            typer.echo(f"    {finding.note}")
        if finding.check.implied_n:
            implied = " o ".join(str(value) for value in finding.check.implied_n)
            typer.echo(f"    unità analizzate implicite nei gradi di libertà: {implied}")

    not_applicable = 0
    for item in report.descriptives:
        verdict = item.result.verdict
        if verdict == "NOT_APPLICABLE":
            not_applicable += 1
            if not show_all:
                continue
        if not show_all and verdict != "INCONSISTENT":
            continue
        colour = typer.colors.YELLOW if verdict == "INCONSISTENT" else None
        message = item.result.message_it if language == "it" else item.result.message_en
        typer.secho(
            f"[{labels[verdict]}] {item.result.check}: {message}",
            fg=colour,
            bold=colour is not None,
        )
        typer.echo(f"    {item.location.describe()}")
        for line in item.result.arithmetic:
            typer.echo(f"    {line}")
        for note in item.context:
            typer.echo(f"    - {note}")

    _print_counts(report.counts(), language, labels)
    _print_means_conclusions(report, language)
    if not_applicable and not show_all:
        typer.echo(
            f"GRIM e altri controlli non applicabili a {not_applicable} righe "
            "(dati non dichiarati interi: usare --integer-data solo per conteggi o punteggi)."
            if language == "it"
            else f"GRIM and other checks not applicable to {not_applicable} rows "
            "(data not stated as integer: use --integer-data only for counts or scores)."
        )
    warnings = report.read_warnings + report.parser_warnings
    if warnings:
        typer.echo(f"Avvisi di lettura: {len(warnings)}")
        if show_all:
            for warning in warnings:
                typer.echo(f"  - {warning}")
    if report.arrive is not None:
        _print_arrive(report.arrive, language, labels)
    if json_out is not None:
        json_out.expanduser().write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        typer.echo(str(json_out.expanduser()))
    if report.conclusion_changes:
        raise typer.Exit(code=1)


def _print_counts(counts: dict[str, Any], language: str, labels: dict[str, str]) -> None:
    by_source = counts["statistics_by_source"]
    sources = _SOURCES[language]
    parts = [
        f"{sources.get(source, source)} {sum(values.values())}"
        for source, values in by_source.items()
    ]
    totals: dict[str, int] = {}
    for values in by_source.values():
        for verdict, number in values.items():
            totals[verdict] = totals.get(verdict, 0) + number
    if language == "it":
        typer.echo(
            f"{counts['statistics_total']} statistiche lette"
            + (f" ({', '.join(parts)})" if parts else "")
            + f": {totals.get('CONSISTENT', 0)} coerenti, "
            f"{totals.get('INCONSISTENT', 0)} incoerenze da verificare "
            f"({counts['statistics_conclusion_changes']} cambiano la conclusione a 0.05), "
            f"{totals.get('NOT_VERIFIABLE', 0)} non verificabili."
        )
    else:
        typer.echo(
            f"{counts['statistics_total']} statistics read"
            + (f" ({', '.join(parts)})" if parts else "")
            + f": {totals.get('CONSISTENT', 0)} consistent, "
            f"{totals.get('INCONSISTENT', 0)} inconsistencies to check "
            f"({counts['statistics_conclusion_changes']} change the conclusion at 0.05), "
            f"{totals.get('NOT_VERIFIABLE', 0)} not verifiable."
        )
    for check, values in counts["descriptives_by_check"].items():
        listed = ", ".join(f"{labels[verdict]} {number}" for verdict, number in values.items())
        typer.echo(f"  {check}: {listed}")


def _print_means_conclusions(report: Any, language: str) -> None:
    changed = sum(
        "conclusion_changes" in item.result.flags
        for item in report.descriptives
        if item.result.verdict == "INCONSISTENT"
    )
    if not changed:
        return
    typer.echo(
        f"  {changed} ricalcoli da medie cambierebbero la conclusione a 0.05: dipendono da n, "
        "SD/SEM e test assunti, non cambiano il codice di uscita."
        if language == "it"
        else f"  {changed} recomputations from means would change the conclusion at 0.05: they "
        "rest on assumed n, SD/SEM and test, and do not change the exit code."
    )


def _print_arrive(arrive: Any, language: str, labels: dict[str, str]) -> None:
    typer.echo("")
    typer.secho("ARRIVE 2.0 Essential 10", bold=True)
    typer.echo(arrive.disclaimer_it if language == "it" else arrive.disclaimer_en)
    typer.echo(
        f"scientific_validation_status: {arrive.scientific_validation_status} · {arrive.reference}"
    )
    for item in arrive.items:
        title = item.title_it if language == "it" else item.title_en
        typer.echo(f"  {item.number:>2}. {title}: {labels[item.status]}")
        note = item.note_it if language == "it" else item.note_en
        if item.status != "FOUND":
            typer.echo(f"      {note}")
        for quote in item.quotes[:1]:
            typer.echo(f'      "{quote.text}" ({quote.section}, paragrafo {quote.paragraph + 1})')
    if arrive.conformity_statements:
        typer.echo(
            "  Dichiarazione di conformità ARRIVE trovata: non prova nessun item."
            if language == "it"
            else "  ARRIVE conformity statement found: it proves no item."
        )


def register(app: typer.Typer, *, name: str = "check-stats") -> None:
    """Registra il comando su ``app`` (rimuovere prima il vecchio ``check-stats``)."""

    app.command(name)(check_stats)


__all__ = ["check_stats", "register"]
