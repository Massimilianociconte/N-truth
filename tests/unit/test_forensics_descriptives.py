"""GRIM, percentuali e ricalcolo di t e ANOVA a una via da medie, dispersioni e n.

Dati sintetici. GRIM e percentuali: aritmetica a mano nei commenti. I p di
riferimento vengono da scipy 1.18.1 (Python di sistema, fuori dal pacchetto):
``scipy.stats.ttest_ind_from_stats`` per Student (equal_var=True) e Welch
(equal_var=False); ANOVA a una via da statistiche riassuntive con
SSB = sum n_i (m_i - m)^2, SSW = sum (n_i - 1) s_i^2 e ``scipy.stats.f.sf``.
"""

from __future__ import annotations

import pytest

from ntruth.forensics.descriptives import (
    GroupSummary,
    grim,
    integer_scale_cue,
    parse_reported,
    percentage_vs_n,
    summary_statistics_from_total,
    summary_statistics_test,
)


def _group(label: str, mean: str, spread: str, n: int | None) -> GroupSummary:
    return GroupSummary(label, parse_reported(mean), parse_reported(spread), n)


# ------------------------------------------------------------------ numeri riportati


def test_parse_reported_keeps_text_decimals_and_signs() -> None:
    number = parse_reported("5,19")
    assert number.value == pytest.approx(5.19)
    assert number.decimals == 2
    assert float(number.half_unit) == pytest.approx(0.005)
    assert parse_reported("\N{MINUS SIGN}2.50").value == pytest.approx(-2.5)
    # Marcatore anti-formula aggiunto dall'ingest e simboli di significativita.
    assert parse_reported("'-3.2").value == pytest.approx(-3.2)
    assert parse_reported("12.50*").decimals == 2


def test_parse_reported_rejects_ambiguous_thousands() -> None:
    with pytest.raises(ValueError):
        parse_reported("1,234")


# ------------------------------------------------------------------ GRIM


def test_grim_not_applicable_without_integer_data() -> None:
    result = grim("5.19", 28)
    assert result.verdict == "NOT_APPLICABLE"
    assert "integer" in result.message_en


@pytest.mark.parametrize(
    ("mean", "verdict"),
    [
        # 5.18 x 28: intervallo [5.175 x 28, 5.185 x 28] = [144.90, 145.18] contiene 145.
        ("5.18", "CONSISTENT"),
        # 5.19 x 28: intervallo [145.18, 145.46], nessun intero.
        ("5.19", "INCONSISTENT"),
    ],
)
def test_grim_hand_arithmetic(mean: str, verdict: str) -> None:
    result = grim(mean, 28, integer_data=True)
    assert result.verdict == verdict
    assert result.arithmetic
    if verdict == "INCONSISTENT":
        assert result.message_it.startswith("Incoerenza da verificare")
        assert "errore" not in result.message_it.lower()


@pytest.mark.parametrize(
    ("mean", "verdict"),
    [
        # 3 item, n = 10: granularita 30. 3.47: [103.95, 104.25] contiene 104.
        ("3.47", "CONSISTENT"),
        # 3.48: [104.25, 104.55], nessun intero.
        ("3.48", "INCONSISTENT"),
    ],
)
def test_grim_multi_item_scale(mean: str, verdict: str) -> None:
    assert grim(mean, 10, items=3, integer_data=True).verdict == verdict


def test_grim_uninformative_and_missing_n() -> None:
    # n = 100 con due decimali: passo 1/100 = precisione riportata, ogni media e possibile.
    assert grim("5.19", 100, integer_data=True).verdict == "NOT_VERIFIABLE"
    assert grim("5.19", None, integer_data=True).verdict == "NOT_VERIFIABLE"


def test_grim_integer_cue_enables_check_and_is_flagged() -> None:
    result = grim("5.19", 28, integer_cue="likert")
    assert result.verdict == "INCONSISTENT"
    assert "integer_cue:likert" in result.flags


def test_integer_scale_cues_are_conservative() -> None:
    assert integer_scale_cue("Litter size") == "litter_size"
    assert integer_scale_cue("Total number of pups") == "number_of_offspring"
    assert integer_scale_cue("Likert item 3") == "likert"
    # Un conteggio mediato su campi o sezioni non e una scala intera per unita.
    assert integer_scale_cue("Number of positive cells per field") is None


# ------------------------------------------------------------------ percentuali


@pytest.mark.parametrize(
    ("percent", "n", "verdict"),
    [
        # 2/6 = 33.33%: in [33.25, 33.35].
        ("33.3", 6, "CONSISTENT"),
        # n = 7: 2/7 = 28.57%, 3/7 = 42.86%; nessun k da 33.3%.
        ("33.3", 7, "INCONSISTENT"),
        # 3/7 = 42.857%: in [42.85, 42.95].
        ("42.9", 7, "CONSISTENT"),
        # Passo 100/150 = 0.67 <= ampiezza 1 dell'arrotondamento all'intero.
        ("50", 150, "NOT_VERIFIABLE"),
        ("120", 10, "NOT_VERIFIABLE"),
    ],
)
def test_percentage_against_n(percent: str, n: int, verdict: str) -> None:
    assert percentage_vs_n(percent, n).verdict == verdict


@pytest.mark.parametrize(
    ("percent", "count", "verdict"),
    [
        ("42.9", 3, "CONSISTENT"),  # 100 x 3 / 7 = 42.857
        ("43.9", 3, "INCONSISTENT"),
        ("42.9", 8, "INCONSISTENT"),  # conteggio oltre n
    ],
)
def test_percentage_with_count(percent: str, count: int, verdict: str) -> None:
    result = percentage_vs_n(percent, 7, count=count)
    assert result.verdict == verdict
    assert result.arithmetic


# ------------------------------------------------------------------ t e ANOVA da medie

# Student, scipy.stats.ttest_ind_from_stats(10.0, 2.0, 10, 12.5, 2.5, 10): p = 0.0237739866457965
STUDENT_P = 0.0237739866457965
# Stessi gruppi con SEM 0.63 e 0.79 (SD = SEM x sqrt(10)): p = 0.023537192328483027
SEM_P = 0.023537192328483027
# SEM 0.63 e 0.79 letti come SD: p = 3.3594892888431824e-07
SEM_READ_AS_SD_P = 3.3594892888431824e-07
# ANOVA 10.0/12.0/14.0, SD 2.0/2.5/3.0, n = 8: F(2, 21) = 4.987012987, p = 0.016897683975299744
ANOVA_P = 0.016897683975299744


def _two_groups(spread_a: str = "2.0", spread_b: str = "2.5") -> list[GroupSummary]:
    return [_group("Control", "10.0", spread_a, 10), _group("Treated", "12.5", spread_b, 10)]


def test_student_t_from_summary_matches_scipy() -> None:
    result = summary_statistics_test(_two_groups(), dispersion="SD", p_value=".024")
    assert result.verdict == "CONSISTENT"
    assert result.details["readings"]["SD"]["p_recomputed"] == pytest.approx(STUDENT_P, rel=1e-9)
    assert "n_origin:document" in result.flags


def test_student_t_statistic_alone() -> None:
    # scipy: t = 2.4693239916239738
    result = summary_statistics_test(
        _two_groups(), dispersion="SD", p_value=None, statistic="2.47", statistic_kind="t"
    )
    assert result.verdict == "CONSISTENT"


def test_wrong_p_changes_conclusion() -> None:
    result = summary_statistics_test(_two_groups(), dispersion="SD", p_value="0.20")
    assert result.verdict == "INCONSISTENT"
    assert "conclusion_changes" in result.flags
    assert result.message_it.startswith("Incoerenza da verificare")


def test_sem_label_is_converted_to_sd() -> None:
    result = summary_statistics_test(_two_groups("0.63", "0.79"), dispersion="SEM", p_value=".024")
    assert result.verdict == "CONSISTENT"
    assert result.details["readings"]["SEM"]["p_recomputed"] == pytest.approx(SEM_P, rel=1e-9)


def test_declared_sd_that_only_fits_as_sem_is_flagged() -> None:
    result = summary_statistics_test(_two_groups("0.63", "0.79"), dispersion="SD", p_value=".024")
    assert result.verdict == "INCONSISTENT"
    assert "consistent_under_alternative_dispersion" in result.flags
    assert result.details["readings"]["SD"]["p_recomputed"] == pytest.approx(
        SEM_READ_AS_SD_P, rel=1e-6
    )
    assert "SEM" in result.message_en


def test_unlabelled_dispersion_tries_both_readings() -> None:
    result = summary_statistics_test(_two_groups("0.63", "0.79"), dispersion=None, p_value=".024")
    assert result.verdict == "CONSISTENT"
    assert "dispersion_unlabelled" in result.flags
    assert "SEM" in result.message_en


def test_welch_and_student_are_both_tried() -> None:
    groups = [_group("A", "5.0", "1.0", 8), _group("B", "7.0", "3.0", 20)]
    # scipy Welch (equal_var=False): p = 0.013994870015342801
    welch = summary_statistics_test(groups, dispersion="SD", p_value=".014")
    assert welch.verdict == "CONSISTENT"
    assert "Welch" in welch.message_en
    # scipy Student (equal_var=True): p = 0.07916975921782031
    student = summary_statistics_test(groups, dispersion="SD", p_value=".079")
    assert student.verdict == "CONSISTENT"
    assert "Student" in student.message_en


def test_one_tailed_context_halves_two_group_p() -> None:
    # p a una coda = 0.02377 / 2 = 0.0119: riportato .012.
    assert (
        summary_statistics_test(_two_groups(), dispersion="SD", p_value=".012").verdict
        == "INCONSISTENT"
    )
    result = summary_statistics_test(
        _two_groups(), dispersion="SD", p_value=".012", one_tailed_context=True
    )
    assert result.verdict == "CONSISTENT"
    assert "one_tailed_context_considered" in result.flags


def _three_groups(n: int | None = 8) -> list[GroupSummary]:
    return [
        _group("Low", "10.0", "2.0", n),
        _group("Mid", "12.0", "2.5", n),
        _group("High", "14.0", "3.0", n),
    ]


def test_one_way_anova_matches_scipy() -> None:
    result = summary_statistics_test(_three_groups(), dispersion="SD", p_value=".017")
    assert result.verdict == "CONSISTENT"
    assert result.details["test"] == "one_way_anova"
    assert result.details["readings"]["SD"]["p_recomputed"] == pytest.approx(ANOVA_P, rel=1e-9)
    with_f = summary_statistics_test(
        _three_groups(), dispersion="SD", p_value=None, statistic="4.99", statistic_kind="F"
    )
    assert with_f.verdict == "CONSISTENT"
    assert (
        summary_statistics_test(_three_groups(), dispersion="SD", p_value=".17").verdict
        == "INCONSISTENT"
    )


def test_summary_statistics_not_verifiable_cases() -> None:
    assert (
        summary_statistics_test(_three_groups()[:1], dispersion="SD", p_value=".01").verdict
        == "NOT_VERIFIABLE"
    )
    assert (
        summary_statistics_test(_three_groups(None), dispersion="SD", p_value=".01").verdict
        == "NOT_VERIFIABLE"
    )
    assert (
        summary_statistics_test(_three_groups(), dispersion="SD", p_value=None).verdict
        == "NOT_VERIFIABLE"
    )


def test_total_n_from_df_balanced() -> None:
    groups = [_group("Control", "10.0", "2.0", None), _group("Treated", "12.5", "2.5", None)]
    result = summary_statistics_from_total(groups, 20, dispersion="SD", p_value=".024")
    assert result.verdict == "CONSISTENT"
    assert "n_origin:df_balanced" in result.flags
    odd = summary_statistics_from_total(groups, 21, dispersion="SD", p_value=".024")
    assert odd.verdict == "NOT_VERIFIABLE"


def test_total_n_near_balanced_allocation_is_not_an_inconsistency() -> None:
    # scipy Student: n = (5, 5) p = 0.30967752685042116; n = (4, 6) p = 0.3642562736418664.
    groups = [_group("A", "10.00", "1.00", None), _group("B", "12.00", "4.00", None)]
    balanced = summary_statistics_test(
        [_group("A", "10.00", "1.00", 5), _group("B", "12.00", "4.00", 5)],
        dispersion="SD",
        p_value=".364",
    )
    assert balanced.verdict == "INCONSISTENT"
    result = summary_statistics_from_total(groups, 10, dispersion="SD", p_value=".364")
    assert result.verdict == "NOT_VERIFIABLE"
    assert "unbalanced_allocation_fits" in result.flags
    assert "4, 6" in result.message_en
