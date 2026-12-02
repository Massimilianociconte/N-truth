"""Lettura di statistiche e gruppi da tabelle strutturate, righe appiattite e legende.

Tabelle e frasi sintetiche; i DOCX sono generati con python-docx.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ntruth.forensics.table_statistics import (
    declared_test,
    dispersion_in,
    flat_header,
    n_per_group_in,
    read_flat_rows,
    read_labelled_runs,
    read_table,
)
from ntruth.parsers.base import RawTable
from ntruth.parsers.docx import DocxParser, _unique_headers

PM = "\N{PLUS-MINUS SIGN}"


def _table(columns: list[str], *rows: list[str], caption: str | None = None) -> RawTable:
    return RawTable(
        name="table-1",
        columns=columns,
        rows=[dict(zip(columns, row, strict=True)) for row in rows],
        caption=caption,
    )


def test_separate_t_df_p_columns_with_group_columns() -> None:
    table = _table(
        ["Measure", "Control (n = 10)", "Treated (n = 10)", "t", "df", "p"],
        ["Weight", f"10.0 {PM} 2.0", f"12.5 {PM} 2.5", "2.47", "18", ".024"],
    )
    reading = read_table(table, context="mean \N{PLUS-MINUS SIGN} SD")
    [found] = reading.tests
    assert (found.test.kind, found.test.df1, found.origin) == ("t", 18, "table_columns")
    [row] = reading.rows
    assert [g.n for g in row.groups] == [10, 10]
    assert [g.label for g in row.groups] == ["Control", "Treated"]
    assert row.statistic_checked
    assert row.dispersion_hint == "SD"


def test_statistic_and_p_in_one_cell() -> None:
    table = _table(["Comparison", "Result"], ["A vs B", "t(14) = 2.50, p = .025"])
    [found] = read_table(table).tests
    assert (found.test.kind, found.row, found.column, found.origin) == (
        "t",
        0,
        "Result",
        "table_cell",
    )


def test_merged_sub_header_completes_column_titles() -> None:
    # Prima riga di dati = sotto-intestazione senza cifre ("mean +/- SEM", "p value").
    table = _table(
        ["Outcome", "Vehicle", "Drug", "Statistic", "Statistic (2)"],
        ["", f"mean {PM} SEM", f"mean {PM} SEM", "F(1, 14)", "p value"],
        ["Latency (s)", f"12.0 {PM} 1.0", f"15.0 {PM} 1.2", "3.69", "0.075"],
    )
    reading = read_table(table)
    [found] = reading.tests
    assert (found.test.kind, found.test.df1, found.test.df2) == ("F", 1, 14)
    [row] = reading.rows
    assert row.dispersion_hint == "SEM"
    assert (row.df1, row.df2) == (1, 14)
    assert [g.label for g in row.groups] == ["Vehicle", "Drug"]


def test_formula_marker_and_missing_df_warning() -> None:
    table = _table(["Measure", "t", "p"], ["Weight", "'-2.47", ".024"])
    reading = read_table(table)
    assert not reading.tests
    assert any("senza gradi di libertà" in warning for warning in reading.warnings)


def test_flat_header_and_rows() -> None:
    header = flat_header(
        f"Vehicle Low High mean {PM} SEM mean {PM} SEM mean {PM} SEM F(2, 9) p value"
    )
    assert header is not None
    assert (header.kind, header.df1, header.df2, header.groups) == ("F", 2, 9, 3)
    assert header.labels == ("Vehicle", "Low", "High")
    assert header.dispersion == "SEM"
    rows, warnings = read_flat_rows(
        f"Latency (s) 12.1 {PM} 0.8 14.3 {PM} 0.9 15.2 {PM} 1.1 2.87 0.108 "
        f"Distance (m) 30.2 {PM} 2.0 28.1 {PM} 2.2 29.9 {PM} 1.8 0.32 0.734",
        header,
    )
    assert not warnings
    assert [row.label for row in rows] == ["Latency (s)", "Distance (m)"]
    assert [(row.statistic, row.p_value) for row in rows] == [("2.87", "0.108"), ("0.32", "0.734")]
    short, warnings = read_flat_rows(f"Rearing 12.1 {PM} 0.8 14.3 {PM} 0.9 2.95 0.104", header)
    assert not short
    assert warnings


def test_flat_row_after_broken_number_is_not_read() -> None:
    header = flat_header(f"A B C mean {PM} SD mean {PM} SD mean {PM} SD F(2, 9) p value")
    assert header is not None
    rows, warnings = read_flat_rows(
        f"Weight 512. 07 {PM} 12.1 790.2 {PM} 10.3 801.0 {PM} 9.9 1.20 0.33", header
    )
    assert not rows
    assert any("spezzato" in warning for warning in warnings)


def test_labelled_groups_in_a_legend() -> None:
    [row], warnings = read_labelled_runs(
        f"Control: 21.4 {PM} 0.6 Treated: 24.0 {PM} 0.7 (p = 0.012)"
    )
    assert not warnings
    assert [(g.label, g.mean.text) for g in row.groups] == [
        ("Control", "21.4"),
        ("Treated", "24.0"),
    ]
    assert (row.p_relation, row.p_value) == ("=", "0.012")


def test_labelled_groups_stacked_columns() -> None:
    rows, _ = read_labelled_runs(
        f"Day 1 Control: 10.0 {PM} 1.0 Treated: 12.0 {PM} 1.1 "
        f"Control: 11.0 {PM} 1.0 Treated: 13.5 {PM} 1.2 (p = 0.03) (p = 0.01)"
    )
    assert [row.label for row in rows] == ["Day 1 (colonna 1)", "Day 1 (colonna 2)"]
    assert [row.groups[1].mean.text for row in rows] == ["12.0", "13.5"]


@pytest.mark.parametrize(
    "text",
    [
        f"A: 1.0 {PM} 0.1 B: 2.0 {PM} 0.2 (p = 0.01) (p = 0.02)",
        f"A: 1.0 {PM} 0.1 A: 2.0 {PM} 0.2 B: 3.0 {PM} 0.1 (p = 0.01)",
    ],
)
def test_labelled_groups_that_cannot_be_paired_are_warned(text: str) -> None:
    rows, warnings = read_labelled_runs(text)
    assert not rows
    assert warnings


def test_context_helpers() -> None:
    assert dispersion_in(f"Data are mean {PM} SEM.") == "SEM"
    assert dispersion_in("values are means and standard deviations") == "SD"
    assert dispersion_in(f"mean {PM} SD in Table 1 and mean {PM} SEM in Figure 2") is False
    assert n_per_group_in("n = 8 per group") == 8
    assert n_per_group_in("n = 6-8 per group") is None
    t_test = declared_test("compared with an unpaired t-test")
    assert t_test is not None and t_test.recomputable
    excluded = declared_test("Mann-Whitney U test")
    assert excluded is not None and not excluded.recomputable and not excluded.ambiguous
    both = declared_test("unpaired t-test or Mann-Whitney U test as appropriate")
    assert both is not None and both.ambiguous


# ------------------------------------------------------------------ parser DOCX


def test_docx_table_caption_and_merged_headers(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Introductory text.")
    document.add_paragraph(f"Table 1. Body weight, mean {PM} SD.", style="Caption")
    table = document.add_table(rows=2, cols=3)
    merged = table.rows[0].cells[1].merge(table.rows[0].cells[2])
    merged.text = "Group"
    table.rows[0].cells[0].text = "Measure"
    for cell, value in zip(table.rows[1].cells, ["Weight", "10.0", "12.0"], strict=True):
        cell.text = value
    document.add_paragraph("Uncaptioned table follows.")
    document.add_table(rows=2, cols=2)
    path = tmp_path / "synthetic.docx"
    document.save(str(path))

    parsed = DocxParser().parse(path)
    first, second = parsed.tables
    assert first.caption == f"Table 1. Body weight, mean {PM} SD."
    assert first.columns == ["Measure", "Group", "Group (2)"]
    assert second.caption is None


def test_unique_headers() -> None:
    assert _unique_headers(["x", "x", "x (2)", "y", ""]) == ["x", "x (3)", "x (2)", "y", ""]
