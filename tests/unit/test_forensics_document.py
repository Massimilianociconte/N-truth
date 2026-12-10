"""``check_document`` su DOCX, Markdown e testo sintetici: testo, didascalie e tabelle.

Riferimenti scipy 1.18.1 (Python di sistema):
- t(18) = 2.47: 2 * scipy.stats.t.sf(2.47, 18) = 0.023740726661290824
- t(14) = 2.50: 2 * scipy.stats.t.sf(2.50, 14) = 0.025466664614062162
- 10.0/12.5, SD 2.0/2.5, n = 10: ttest_ind_from_stats p = 0.0237739866457965
- ANOVA 10.0/12.0/14.0, SD 2.0/2.5/3.0, n = 8: f.sf(4.987, 2, 21) = 0.016897683975299744
- 21.4/24.0, SEM 0.6/0.7, n = 10: Student p = 0.01133741614303402, Welch p = 0.011518669037633298
- 5.2/6.4, SD 1.1/1.3, n = 12: Student p = 0.023153284786047522, Welch p = 0.023403514660058054
- F(2, 9) = 2.87: f.sf = 0.10860569937654227; F(2, 9) = 0.32: f.sf = 0.7340821095236832
- 12.1/14.3/15.2, SEM 0.8/0.9/1.1, n = 4: ANOVA p = 0.10871046558055125
- 30.2/28.1/29.9, SEM 2.0/2.2/1.8, n = 4: ANOVA p = 0.7338325319195639
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from ntruth.forensics.document import check_document
from ntruth.forensics.reading import DocumentReadError, parse_document

PM = "\N{PLUS-MINUS SIGN}"


def _verdicts(report: object, check: str) -> Counter[str]:
    return Counter(
        item.verdict
        for item in report.descriptives  # type: ignore[attr-defined]
        if item.result.check == check
    )


def _docx(path: Path) -> Path:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("Methods", level=1)
    document.add_heading("Statistical analysis", level=2)
    document.add_paragraph(
        f"Data are presented as mean {PM} SD. Two groups were compared with an unpaired "
        "t-test and three groups with one-way ANOVA."
    )
    document.add_heading("Results", level=1)
    document.add_paragraph(
        "Treated animals gained more weight, t(18) = 2.47, p = .024. Seven of ten animals "
        "responded: 7/10 (70.0%). A second count was 3/7 (43.9%)."
    )
    document.add_paragraph(
        f"Table 1. Body weight (g), mean {PM} SD, n = 10 per group.", style="Caption"
    )
    weights = document.add_table(rows=3, cols=6)
    rows = [
        ["Measure", "Control", "Treated", "t", "df", "p"],
        ["Weight", f"10.0 {PM} 2.0", f"12.5 {PM} 2.5", "2.47", "18", ".024"],
        ["Length", f"10.0 {PM} 2.0", f"12.5 {PM} 2.5", "2.47", "18", ".20"],
    ]
    for table_row, values in zip(weights.rows, rows, strict=True):
        for cell, value in zip(table_row.cells, values, strict=True):
            cell.text = value
    document.add_paragraph("Table 2. Pairwise comparison.")
    combined = document.add_table(rows=2, cols=2)
    for table_row, values in zip(
        combined.rows, [["Comparison", "Result"], ["A vs B", "t(14) = 2.50, p = .025"]], strict=True
    ):
        for cell, value in zip(table_row.cells, values, strict=True):
            cell.text = value
    document.add_paragraph(f"Table 3. Scores (n = 8 per group), mean {PM} SD, one-way ANOVA.")
    anova = document.add_table(rows=2, cols=5)
    for table_row, values in zip(
        anova.rows,
        [
            ["Outcome", "Low", "Mid", "High", "F(2, 21)"],
            ["Score", f"10.0 {PM} 2.0", f"12.0 {PM} 2.5", f"14.0 {PM} 3.0", "4.99"],
        ],
        strict=True,
    ):
        for cell, value in zip(table_row.cells, values, strict=True):
            cell.text = value
    document.add_paragraph(
        "Weights differed between groups. "
        f"Figure 2. Weight by group. Control: 21.4 {PM} 0.6 Treated: 24.0 {PM} 0.7 (p = 0.011). "
        f"Data are mean {PM} SEM, n = 10 per group; unpaired t-test."
    )
    target = path / "synthetic.docx"
    document.save(str(target))
    return target


def test_docx_text_tables_and_captions(tmp_path: Path) -> None:
    report = check_document(_docx(tmp_path))

    by_origin = Counter((f.origin, f.verdict) for f in report.statistics)
    assert by_origin == {
        ("text", "CONSISTENT"): 1,
        ("table_columns", "CONSISTENT"): 1,
        ("table_columns", "INCONSISTENT"): 1,
        ("table_cell", "CONSISTENT"): 1,
    }
    [changed] = report.conclusion_changes
    assert (changed.location.table, changed.location.row) == ("table-1", 1)
    cell = next(f for f in report.statistics if f.origin == "table_cell")
    assert (cell.location.table, cell.location.column) == ("table-2", "Result")

    summary = [d for d in report.descriptives if d.result.check == "summary_statistics"]
    assert [(d.location.label, d.verdict) for d in summary] == [
        ("Weight", "CONSISTENT"),
        ("Length", "INCONSISTENT"),
        ("Score", "CONSISTENT"),
        ("Weight by group.", "CONSISTENT"),
    ]
    assert "conclusion_changes" in summary[1].result.flags
    assert _verdicts(report, "percentage") == {"CONSISTENT": 1, "INCONSISTENT": 1}
    assert set(_verdicts(report, "grim")) == {"NOT_APPLICABLE"}
    # Didascalia dentro un paragrafo: separata e segnalata.
    assert any("didascalia" in warning for warning in report.read_warnings)
    json.dumps(report.to_dict(), allow_nan=False)


def test_docx_without_tables(tmp_path: Path) -> None:
    report = check_document(_docx(tmp_path), tables=False)
    assert [f.origin for f in report.statistics] == ["text"]
    assert any("tabelle non lette" in warning for warning in report.read_warnings)


def test_integer_data_enables_grim_with_known_n(tmp_path: Path) -> None:
    report = check_document(_docx(tmp_path), integer_data=True)
    # n = 10 con un decimale: passo 1/10 = precisione riportata, GRIM non informativo
    # (2 righe x 2 gruppi in tabella 1, 2 gruppi in figura 2). n = 8 in tabella 3:
    # 10.0 x 8 = 80, 12.0 x 8 = 96, 14.0 x 8 = 112, tutte somme intere.
    assert _verdicts(report, "grim") == {"NOT_VERIFIABLE": 6, "CONSISTENT": 3}


def _markdown(path: Path, statistics: str, *, table: bool = True) -> Path:
    lines = [
        "# Synthetic study",
        "",
        "## Methods",
        "",
        "### Statistical analysis",
        "",
        statistics,
        "",
        "## Results",
        "",
        "Scores are shown below.",
        "",
    ]
    if table:
        lines += [
            "| Outcome | Control | Treated | p |",
            "|---|---|---|---|",
            f"| Score | 5.2 {PM} 1.1 | 6.4 {PM} 1.3 | 0.023 |",
            "",
        ]
    target = path / "synthetic.md"
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def test_markdown_table_needs_n(tmp_path: Path) -> None:
    source = _markdown(tmp_path, f"Data are mean {PM} SD; groups were compared by unpaired t-test.")
    unknown = check_document(source)
    [summary] = [d for d in unknown.descriptives if d.result.check == "summary_statistics"]
    assert summary.verdict == "NOT_VERIFIABLE"
    stated = check_document(source, n_per_group=12)
    [summary] = [d for d in stated.descriptives if d.result.check == "summary_statistics"]
    assert summary.verdict == "CONSISTENT"
    assert "n_origin:user" in summary.result.flags
    with pytest.raises(ValueError):
        check_document(source, n_per_group=1)


@pytest.mark.parametrize(
    ("statistics", "verdict"),
    [
        ("Groups were compared by Mann-Whitney U test.", "NOT_APPLICABLE"),
        ("Groups were compared by unpaired t-test or Mann-Whitney U test.", "NOT_VERIFIABLE"),
        ("Values are means.", "NOT_VERIFIABLE"),
    ],
)
def test_test_named_in_statistics_section_gates_recomputation(
    tmp_path: Path, statistics: str, verdict: str
) -> None:
    report = check_document(_markdown(tmp_path, statistics), n_per_group=12)
    [summary] = [d for d in report.descriptives if d.result.check == "summary_statistics"]
    assert summary.verdict == verdict


def test_plain_text_flattened_table(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.txt"
    source.write_text(
        "\n\n".join(
            [
                "Statistical analysis",
                f"Data are mean {PM} SEM; groups were compared by between-subjects one-way ANOVA.",
                "Results",
                f"Between-subjects one-way ANOVA: Vehicle Low High mean {PM} SEM mean {PM} SEM mean {PM} SEM F(2, 9) p value",
                f"Latency (s) 12.1 {PM} 0.8 14.3 {PM} 0.9 15.2 {PM} 1.1 2.87 0.108 "
                f"Distance (m) 30.2 {PM} 2.0 28.1 {PM} 2.2 29.9 {PM} 1.8 0.32 0.734",
            ]
        ),
        encoding="utf-8",
    )
    report = check_document(source)
    assert Counter((f.location.source, f.verdict) for f in report.statistics) == {
        ("table_text", "CONSISTENT"): 2
    }
    summary = [d for d in report.descriptives if d.result.check == "summary_statistics"]
    assert [d.verdict for d in summary] == ["CONSISTENT", "CONSISTENT"]
    assert all("n_origin:df_balanced" in d.result.flags for d in summary)
    assert [d.location.label for d in summary] == ["Latency (s)", "Distance (m)"]


def test_one_tailed_context_is_not_document_wide(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.txt"
    # Una coda: scipy.stats.t.sf(2.50, 14) = 0.012733332307031081.
    source.write_text(
        "All tests were one-tailed.\n\nThe effect was t(14) = 2.50, p = .013.", encoding="utf-8"
    )
    [finding] = check_document(source).statistics
    assert finding.verdict == "NOT_VERIFIABLE"
    assert not finding.check.one_tailed_considered


def test_markdown_caption_line_is_read(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.md"
    source.write_text(
        "## Results\n\n"
        f"Figure 1. Weight. Control: 21.4 {PM} 0.6 Treated: 24.0 {PM} 0.7 (p = 0.011). "
        f"Mean {PM} SEM, n = 10 per group; unpaired t-test.\n\n"
        "Weight rose in treated animals.\n",
        encoding="utf-8",
    )
    document = parse_document(source)
    # La riga della didascalia non assorbe il paragrafo che segue.
    assert [(unit.source, unit.section_title) for unit in document.units] == [
        ("caption", "Figure 1"),
        ("body", "Results"),
    ]
    [summary] = [
        d for d in check_document(document).descriptives if d.result.check == "summary_statistics"
    ]
    assert summary.verdict == "CONSISTENT"


def test_statistic_without_df_stays_json_safe(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.md"
    source.write_text(
        "## Statistical analysis\n\nData are mean and SD; unpaired t-test.\n\n## Results\n\n"
        "| Outcome | Control | Treated | t | p |\n|---|---|---|---|---|\n"
        f"| Score | 10.0 {PM} 2.0 | 12.5 {PM} 2.5 | \N{MINUS SIGN}2.47 | .024 |\n",
        encoding="utf-8",
    )
    report = check_document(source)
    [finding] = report.statistics
    assert finding.verdict == "NOT_VERIFIABLE"
    assert finding.check.test.statistic == pytest.approx(-2.47)
    json.dumps(report.to_dict(), allow_nan=False)


def test_missing_file_is_a_read_error(tmp_path: Path) -> None:
    with pytest.raises(DocumentReadError):
        check_document(tmp_path / "absent.pdf")
