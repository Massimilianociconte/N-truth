"""Controlli dopo la scrittura su un intero articolo: testo, didascalie e tabelle.

``check_document(path)`` legge il file con i parser del progetto e raccoglie:

1. le statistiche t, F, chi2, r, z con p nel testo e nelle didascalie (stesso
   ``check_test`` di ``ntruth check-stats``; la coda va attribuita al singolo test);
2. le statistiche nelle tabelle: celle e colonne delle tabelle strutturate
   (DOCX, griglie PDF), righe di tabella appiattite nel testo dal layout PDF e
   gruppi etichettati "A: m+/-s B: m+/-s (p = x)";
3. i controlli descrittivi (``descriptives``): ricalcolo di t o ANOVA a una via da
   medie, dispersioni e n; GRIM solo con dati interi; percentuali k/n.

Ogni esito porta la posizione (fonte, sezione, paragrafo, tabella, pagina se
nota, riga) e ogni cosa saltata diventa un avviso di lettura.

Da dove vengono gli n, in ordine: n esplicito in tabella o nel contesto della
tabella ("n = 8 per group"), gradi di liberta riportati (gruppi bilanciati
assunti e dichiarati), n dichiarato dall'utente. Mai dagli n generici dei Metodi:
analisi diverse dello stesso lavoro usano spesso n diversi.

Il p si ricalcola dalle medie solo se il contesto della tabella, o in mancanza
la sezione statistica, nomina un test t o un'ANOVA a una via e nessun test non
ricalcolabile (non parametrici, misure ripetute, ANOVA a due vie, modelli misti).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ntruth.forensics.arrive import ArriveReport, check_arrive
from ntruth.forensics.descriptives import (
    DescriptiveCheck,
    Dispersion,
    GroupSummary,
    Verdict,
    grim,
    percentage_vs_n,
    summary_statistics_from_total,
    summary_statistics_test,
)
from ntruth.forensics.reading import (
    DocumentReadError,
    ParsedDocument,
    TextUnit,
    parse_document,
    table_page,
)
from ntruth.forensics.reported_statistics import (
    ConsistencyCheck,
    ReportedTest,
    check_test,
    find_reported_tests,
    simple_between_anova,
    tail_evidence,
)
from ntruth.forensics.table_statistics import (
    DeclaredTest,
    FlatHeader,
    SummaryRow,
    declared_test,
    dispersion_in,
    flat_header,
    n_per_group_in,
    read_flat_rows,
    read_labelled_runs,
    read_table,
)
from ntruth.schemas.document import SectionRole
from ntruth.schemas.manifest import ReleaseProfile

SourceKind = Literal["body", "caption", "table", "table_text"]

#: Paragrafi prima e dopo una riga di tabella appiattita letti come suo contesto.
_CONTEXT_BEFORE = 3
_CONTEXT_AFTER = 2

_PERCENT_OF_COUNT = (
    re.compile(
        r"(?<![\w./])(?P<k>\d{1,5})\s*/\s*(?P<n>\d{1,5})\s*\(\s*(?P<p>\d{1,3}(?:[.,]\d+)?)\s*%\s*\)"
    ),
    re.compile(
        r"(?<![\w.])(?P<p>\d{1,3}(?:[.,]\d+)?)\s*%\s*\(\s*(?P<k>\d{1,5})\s*(?:/|of|out\s+of)\s*"
        r"(?P<n>\d{1,5})\s*\)"
    ),
    re.compile(
        r"(?<![\w.])(?P<k>\d{1,5})\s+(?:of|out\s+of)\s+(?P<n>\d{1,5})\s*\(\s*"
        r"(?P<p>\d{1,3}(?:[.,]\d+)?)\s*%\s*\)"
    ),
)
_STATISTICS_HINT = re.compile(r"\bstatistic|\banalys[ie]s\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Location:
    """Dove sta un esito nel documento."""

    source: SourceKind
    section: str | None = None
    section_role: str | None = None
    paragraph: int | None = None
    table: str | None = None
    page: int | None = None
    row: int | None = None
    column: str | None = None
    label: str | None = None

    def describe(self) -> str:
        parts: list[str] = []
        if self.page is not None:
            parts.append(f"p. {self.page}")
        if self.table:
            parts.append(f"tabella {self.table}")
        elif self.section:
            parts.append(f"{self.section}")
        if self.paragraph is not None:
            parts.append(f"paragrafo {self.paragraph + 1}")
        if self.row is not None:
            parts.append(f"riga {self.row + 1}")
        if self.label:
            parts.append(f"'{_short(self.label, 50)}'")
        return ", ".join(parts) or self.source

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "section": self.section,
            "section_role": self.section_role,
            "paragraph": self.paragraph,
            "table": self.table,
            "page": self.page,
            "row": self.row,
            "column": self.column,
            "label": self.label,
        }


@dataclass(frozen=True, slots=True)
class StatisticFinding:
    """Statistica con p (t, F, chi2, r, z) e il suo controllo di coerenza."""

    check: ConsistencyCheck
    location: Location
    origin: str
    note: str = ""

    @property
    def verdict(self) -> Verdict:
        return _verdict(self.check)

    def to_dict(self) -> dict[str, Any]:
        test = self.check.test
        computed_range = self.check.computed_range
        return {
            "verdict": self.verdict,
            "status": self.check.status,
            "conclusion_changes": self.check.status == "decision_error",
            "kind": test.kind,
            "statistic": _finite(test.statistic),
            "df1": _finite(test.df1),
            "df2": _finite(test.df2),
            "p_relation": test.p_relation,
            "p_value": _finite(test.p_value),
            "raw": test.raw.strip(),
            "computed_p": _finite(self.check.computed_p),
            "computed_range": [_finite(value) for value in computed_range]
            if computed_range
            else None,
            "one_tailed_considered": self.check.one_tailed_considered,
            "implied_n": list(self.check.implied_n),
            "note": self.check.note,
            "origin": self.origin,
            "origin_note": self.note,
            "location": self.location.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class DescriptiveFinding:
    """Controllo descrittivo con il contesto che ha deciso test, dispersione e n."""

    result: DescriptiveCheck
    location: Location
    excerpt: str
    context: tuple[str, ...] = ()

    @property
    def verdict(self) -> Verdict:
        return self.result.verdict

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.result.to_dict(),
            "location": self.location.to_dict(),
            "excerpt": self.excerpt,
            "context": list(self.context),
        }


@dataclass(slots=True)
class DocumentForensicsReport:
    source: str
    parser: str
    parser_status: str
    statistics: list[StatisticFinding] = field(default_factory=list)
    descriptives: list[DescriptiveFinding] = field(default_factory=list)
    read_warnings: list[str] = field(default_factory=list)
    parser_warnings: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    arrive: ArriveReport | None = None

    @property
    def conclusion_changes(self) -> list[StatisticFinding]:
        return [f for f in self.statistics if f.check.status == "decision_error"]

    def counts(self) -> dict[str, Any]:
        by_source: dict[str, Counter[str]] = {}
        for finding in self.statistics:
            by_source.setdefault(finding.location.source, Counter())[finding.verdict] += 1
        by_check: dict[str, Counter[str]] = {}
        for item in self.descriptives:
            by_check.setdefault(item.result.check, Counter())[item.verdict] += 1
        return {
            "statistics_total": len(self.statistics),
            "statistics_by_source": {k: dict(v) for k, v in sorted(by_source.items())},
            "statistics_conclusion_changes": len(self.conclusion_changes),
            "descriptives_by_check": {k: dict(v) for k, v in sorted(by_check.items())},
            "read_warnings": len(self.read_warnings),
            "arrive": self.arrive.counts() if self.arrive else None,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "parser": self.parser,
            "parser_status": self.parser_status,
            "options": dict(self.options),
            "counts": self.counts(),
            "statistics": [finding.to_dict() for finding in self.statistics],
            "descriptives": [finding.to_dict() for finding in self.descriptives],
            "read_warnings": list(self.read_warnings),
            "parser_warnings": list(self.parser_warnings),
            "arrive": self.arrive.to_dict() if self.arrive else None,
            "wording_policy": "inconsistencies are reported as 'to check', never as errors",
        }


def check_document(
    source: Path | str | ParsedDocument,
    *,
    tables: bool = True,
    integer_data: bool = False,
    n_per_group: int | None = None,
    arrive: bool = False,
    release_profile: ReleaseProfile | str = ReleaseProfile.EXTENDED_EXPERIMENTAL,
) -> DocumentForensicsReport:
    """Controlli di coerenza su testo, didascalie e tabelle di un articolo.

    ``integer_data`` attiva GRIM su tutte le medie (solo se i dati sono interi
    per unita); ``n_per_group`` e un n dichiarato dall'utente, usato solo se il
    documento non dice gli n della tabella; ``arrive`` aggiunge l'ausilio ARRIVE.
    """

    if n_per_group is not None and n_per_group < 2:
        raise ValueError("n_per_group deve essere almeno 2")
    document = (
        source
        if isinstance(source, ParsedDocument)
        else parse_document(Path(source), release_profile=release_profile)
    )
    report = DocumentForensicsReport(
        source=str(document.path),
        parser=document.parser,
        parser_status=document.status,
        read_warnings=list(document.read_warnings),
        parser_warnings=list(document.warnings),
        options={
            "tables": tables,
            "integer_data": integer_data,
            "n_per_group": n_per_group,
            "arrive": arrive,
        },
    )
    statistics_text = _statistics_text(document.units)

    for unit in document.units:
        for test in find_reported_tests(unit.text):
            report.statistics.append(
                StatisticFinding(
                    check_test(test),
                    _unit_location(unit, unit.source),
                    "text",
                )
            )
        _percentages(report, unit)

    table_texts: list[str] = []
    if tables:
        context = _Context(document, statistics_text, integer_data, n_per_group)
        for table in document.tables:
            _structured_table(report, context, table)
            table_texts.append(
                " ".join(
                    [table.caption or "", *table.columns]
                    + [" ".join(row.values()) for row in table.rows]
                )
            )
        _flattened_tables(report, context)
        _labelled_groups(report, context)
        if document.parser == "pdf":
            _dedupe_pdf(report)
    elif document.tables:
        report.read_warnings.append(f"{len(document.tables)} tabelle non lette (--no-tables)")
    if arrive:
        report.arrive = check_arrive(document, table_texts=tuple(table_texts))
    return report


# ------------------------------------------------------------------ contesto


@dataclass(slots=True)
class _Context:
    document: ParsedDocument
    statistics_text: str
    integer_data: bool
    n_per_group: int | None


def _statistics_text(units: list[TextUnit]) -> str:
    stats = [u.text for u in units if u.section_role is SectionRole.STATISTICS]
    if not stats:
        stats = [
            u.text
            for u in units
            if u.section_role is SectionRole.METHODS and _STATISTICS_HINT.search(u.text)
        ]
    return "\n".join(stats)


def _unit_location(unit: TextUnit, source: SourceKind, label: str | None = None) -> Location:
    return Location(
        source=source,
        section=unit.section_title,
        section_role=unit.section_role.value,
        paragraph=unit.index,
        page=unit.page,
        label=label,
    )


def _local_text(document: ParsedDocument, position: int) -> str:
    units = document.units
    unit = units[position]
    if unit.source == "caption":
        # Una didascalia vale per se: il contesto e la didascalia intera.
        return "\n".join(
            other.text
            for other in units
            if other.source == "caption" and other.section_title == unit.section_title
        )
    start = max(0, position - _CONTEXT_BEFORE)
    stop = min(len(units), position + _CONTEXT_AFTER + 1)
    return "\n".join(unit.text for unit in units[start:stop])


def _resolve_test(local: str, statistics_text: str) -> tuple[DeclaredTest | None, str]:
    found = declared_test(local)
    if found is not None:
        return found, "contesto della tabella"
    found = declared_test(statistics_text)
    if found is not None:
        return found, "sezione statistica"
    return None, ""


def _resolve_dispersion(
    row: SummaryRow, local: str, statistics_text: str
) -> tuple[Dispersion | None, str]:
    if row.dispersion_hint is not None:
        return row.dispersion_hint, "intestazione della tabella"
    found = dispersion_in(local)
    if isinstance(found, str):
        return found, "contesto della tabella"
    if found is False:
        return None, "SD e SEM entrambe nel contesto: etichetta ambigua"
    found = dispersion_in(statistics_text)
    if isinstance(found, str):
        return found, "sezione statistica"
    return None, "etichetta della dispersione non trovata"


# ------------------------------------------------------------------ righe con gruppi


def _summary_findings(
    report: DocumentForensicsReport,
    context: _Context,
    row: SummaryRow,
    location: Location,
    local: str,
    design_scope: str,
) -> None:
    notes: list[str] = []
    simple_f = simple_between_anova(design_scope)
    test, test_origin = _resolve_test(local, context.statistics_text)
    dispersion, dispersion_origin = _resolve_dispersion(row, local, context.statistics_text)
    notes.append(f"dispersione: {dispersion or 'non dichiarata'} ({dispersion_origin})")
    k = len(row.groups)

    # n: dalla tabella, dal contesto, dai gradi di liberta, dall'utente.
    groups = list(row.groups)
    n_origin = ""
    total_from_df: int | None = None
    if all(g.n is not None for g in groups):
        n_origin = "document"
        notes.append("n: dalla tabella")
    else:
        explicit = n_per_group_in(local)
        if explicit is not None:
            groups = [GroupSummary(g.label, g.mean, g.spread, explicit) for g in groups]
            n_origin = "document"
            notes.append(f"n: {explicit} per gruppo dal contesto della tabella")
        elif row.statistic_kind == "F" and row.df1 == k - 1 and row.df2 is not None and simple_f:
            total_from_df = row.df1 + row.df2 + 1
            notes.append(f"n: N = df1 + df2 + 1 = {total_from_df}, gruppi bilanciati assunti")
        elif row.statistic_kind == "t" and k == 2 and (t_df := _t_df(row)) is not None:
            total_from_df = t_df + 2
            notes.append(f"n: N = df + 2 = {total_from_df}, gruppi bilanciati assunti")
        elif context.n_per_group is not None:
            groups = [GroupSummary(g.label, g.mean, g.spread, context.n_per_group) for g in groups]
            n_origin = "user"
            notes.append(f"n: {context.n_per_group} per gruppo dichiarato dall'utente")
        else:
            notes.append("n: non disponibile")

    # Statistica e p della riga: coerenza fra loro (gradi di liberta noti o dagli n).
    if (
        row.statistic is not None
        and row.statistic_kind is not None
        and row.p_value
        and not row.statistic_checked
    ):
        _row_statistic(report, row, groups, location, simple_f)

    if test is None:
        result = DescriptiveCheck(
            "summary_statistics",
            "NOT_VERIFIABLE",
            (),
            "Non verificabile: il test che ha prodotto il p non è dichiarato.",
            "Not verifiable: the test that produced the p is not stated.",
        )
    elif test.ambiguous:
        result = DescriptiveCheck(
            "summary_statistics",
            "NOT_VERIFIABLE",
            (),
            f"Non verificabile: {test.reason}.",
            "Not verifiable: tests that can and cannot be recomputed from means are both "
            "named; which one produced this p is unclear.",
        )
    elif not test.recomputable:
        result = DescriptiveCheck(
            "summary_statistics",
            "NOT_APPLICABLE",
            (),
            f"Non applicabile: {test.reason}; il p non si ricalcola da medie e dispersioni.",
            "Not applicable: the stated test cannot be recomputed from means and dispersions.",
        )
    elif k == 2 and tail_evidence(row.excerpt + " " + design_scope) in (
        "ambiguous",
        "greater",
        "less",
    ):
        # Summary means do not establish the order of the author's directional contrast.
        result = DescriptiveCheck(
            "summary_statistics",
            "NOT_VERIFIABLE",
            (),
            "Direzione del contrasto non ricostruibile dalle sole medie.",
            "The direction of the contrast cannot be reconstructed from group means alone.",
        )
    elif test.family == "two_group_t" and k != 2:
        result = DescriptiveCheck(
            "summary_statistics",
            "NOT_VERIFIABLE",
            (),
            f"Non verificabile: test t dichiarato ma {k} gruppi nella riga.",
            f"Not verifiable: t test stated but {k} groups in the row.",
        )
    else:
        notes.append(f"test: {test.reason} ({test_origin})")
        options: dict[str, Any] = {
            "dispersion": dispersion,
            "p_value": row.p_value,
            "p_relation": row.p_relation,
            "statistic": row.statistic,
            "statistic_kind": row.statistic_kind,
        }
        if total_from_df is not None:
            result = summary_statistics_from_total(groups, total_from_df, **options)
        else:
            result = summary_statistics_test(groups, n_origin=n_origin or "document", **options)
    report.descriptives.append(DescriptiveFinding(result, location, row.excerpt, tuple(notes)))
    _grim_findings(report, context, row, groups, total_from_df, location)


def _row_statistic(
    report: DocumentForensicsReport,
    row: SummaryRow,
    groups: list[GroupSummary],
    location: Location,
    simple_f: bool,
) -> None:
    kind = row.statistic_kind
    note = "gradi di libertà dall'intestazione"
    sizes = [g.n for g in groups]
    total = sum(n for n in sizes if n is not None) if all(n is not None for n in sizes) else None
    tail = f"= {row.statistic}, p {row.p_relation or '='} {row.p_value}"
    text: str | None = None
    if kind == "t":
        df = _t_df(row)
        if df is None and total is not None:
            df, note = total - len(groups), "gradi di libertà dagli n per gruppo"
        text = f"t({df}) {tail}" if df is not None else None
    else:
        df1, df2 = row.df1, row.df2
        if df2 is None and total is not None and simple_f:
            df1, df2 = len(groups) - 1, total - len(groups)
            note = "gradi di libertà dagli n per gruppo"
        text = f"F({df1}, {df2}) {tail}" if df1 is not None and df2 is not None else None
    tests = find_reported_tests(text) if text is not None else []
    if len(tests) == 1:
        check = check_test(tests[0])
    else:
        placeholder = ReportedTest(
            kind=kind or "F",
            statistic=_float(row.statistic),
            statistic_decimals=0,
            df1=None,
            df2=None,
            p_relation=row.p_relation,
            p_value=_float(row.p_value),
            p_decimals=None,
            start=0,
            end=0,
            raw=f"{kind} = {row.statistic}, p {row.p_relation or '='} {row.p_value}",
        )
        check = ConsistencyCheck(
            placeholder, "not_checkable", None, None, False, (), "gradi di libertà non riportati"
        )
        note = "gradi di libertà non riportati né ricavabili"
    report.statistics.append(StatisticFinding(check, location, row.origin, note))


def _t_df(row: SummaryRow) -> int | None:
    """Gradi di liberta di un t: nel primo campo, come in ``ReportedTest``."""

    return row.df1 if row.df1 is not None else row.df2


def _grim_findings(
    report: DocumentForensicsReport,
    context: _Context,
    row: SummaryRow,
    groups: list[GroupSummary],
    total_from_df: int | None,
    location: Location,
) -> None:
    cue = row.integer_cue
    if not context.integer_data and cue is None:
        report.descriptives.append(
            DescriptiveFinding(grim(groups[0].mean, None), location, row.excerpt)
        )
        return
    if row.percent_values:
        return
    balanced = (
        total_from_df // len(groups)
        if total_from_df is not None and total_from_df % len(groups) == 0
        else None
    )
    for group in groups:
        n = group.n if group.n is not None else balanced
        result = grim(group.mean, n, integer_data=context.integer_data, integer_cue=cue)
        notes: tuple[str, ...] = (f"gruppo {group.label}",)
        if group.n is None and balanced is not None:
            notes += ("n dai gradi di libertà, gruppi bilanciati assunti",)
        report.descriptives.append(DescriptiveFinding(result, location, row.excerpt, notes))


# ------------------------------------------------------------------ lettori


def _structured_table(report: DocumentForensicsReport, context: _Context, table: Any) -> None:
    reading = read_table(table, context=table.caption or "")
    page = table_page(table)
    report.read_warnings.extend(f"{table.name}: {warning}" for warning in reading.warnings)
    for item in reading.tests:
        report.statistics.append(
            StatisticFinding(
                check_test(item.test),
                Location("table", table=table.name, page=page, row=item.row, column=item.column),
                item.origin,
            )
        )
    local = " ".join([table.caption or "", *table.columns])
    for row in reading.rows:
        location = Location("table", table=table.name, page=page, row=row.row, label=row.label)
        _summary_findings(report, context, row, location, local, local)


def _flattened_tables(report: DocumentForensicsReport, context: _Context) -> None:
    header: FlatHeader | None = None
    for position, unit in enumerate(context.document.units):
        found = flat_header(unit.text)
        if found is not None and len(unit.text.split()) <= 40:
            header = found
            continue
        if header is None:
            continue
        rows, warnings = read_flat_rows(unit.text, header)
        report.read_warnings.extend(
            f"{unit.section_title}, paragrafo {unit.index + 1}: {w}" for w in warnings
        )
        if not rows:
            header = None
            continue
        local = header.text + "\n" + _local_text(context.document, position)
        for row in rows:
            location = _unit_location(unit, "table_text", row.label)
            _summary_findings(report, context, row, location, local, header.text)


def _labelled_groups(report: DocumentForensicsReport, context: _Context) -> None:
    for position, unit in enumerate(context.document.units):
        rows, warnings = read_labelled_runs(unit.text)
        report.read_warnings.extend(
            f"{unit.section_title}, paragrafo {unit.index + 1}: {w}" for w in warnings
        )
        if not rows:
            continue
        local = _local_text(context.document, position)
        for row in rows:
            location = _unit_location(unit, "table_text", row.label)
            _summary_findings(report, context, row, location, local, unit.text)


def _percentages(report: DocumentForensicsReport, unit: TextUnit) -> None:
    taken: list[tuple[int, int]] = []
    for pattern in _PERCENT_OF_COUNT:
        for match in pattern.finditer(unit.text):
            if any(match.start() < b and a < match.end() for a, b in taken):
                continue
            count, total = int(match.group("k")), int(match.group("n"))
            if total == 0 or count > total:
                continue
            taken.append((match.start(), match.end()))
            report.descriptives.append(
                DescriptiveFinding(
                    percentage_vs_n(match.group("p"), total, count=count),
                    _unit_location(unit, unit.source),
                    match.group(0),
                )
            )


def _dedupe_pdf(report: DocumentForensicsReport) -> None:
    """Nei PDF il testo delle griglie estratte compare anche nei paragrafi: tiene la tabella."""

    def key(finding: StatisticFinding) -> tuple[Any, ...]:
        test = finding.check.test
        return (test.kind, test.statistic, test.df1, test.df2, test.p_relation, test.p_value)

    in_tables = {key(f) for f in report.statistics if f.location.source == "table"}
    if not in_tables:
        return
    report.statistics = [
        f for f in report.statistics if f.location.source == "table" or key(f) not in in_tables
    ]


def _verdict(check: ConsistencyCheck) -> Verdict:
    if check.status == "consistent":
        return "CONSISTENT"
    if check.status in ("inconsistent", "decision_error"):
        return "INCONSISTENT"
    return "NOT_VERIFIABLE"


def _float(text: str | None) -> float:
    cleaned = (text or "nan").replace(",", ".").replace("\N{MINUS SIGN}", "-").lstrip("'")
    try:
        return float(cleaned)
    except ValueError:
        return float("nan")


def _finite(value: float | None) -> float | None:
    """Numero per il JSON: NaN e infiniti diventano null (JSON non li ammette)."""

    return value if value is not None and math.isfinite(value) else None


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


__all__ = [
    "DescriptiveFinding",
    "DocumentForensicsReport",
    "DocumentReadError",
    "Location",
    "SourceKind",
    "StatisticFinding",
    "check_document",
]
