"""Coerenza delle statistiche riportate nel testo (t, F, chi2, r, z con p).

Ricalcola il p-value dal valore della statistica e dai gradi di liberta, come
statcheck (Nuijten et al. 2016), tenendo conto dell'arrotondamento di statistica
e p. Un p riportato che nessun valore compatibile con l'arrotondamento puo
produrre e un'incoerenza; se l'incoerenza sposta la conclusione rispetto a 0.05
e un errore di decisione.

I gradi di liberta dicono anche quante unita sono entrate nell'analisi: in un
confronto fra due gruppi indipendenti N = df + 2, in un'ANOVA a una via
N = df1 + df2 + 1. Se questo N supera di molto le unita allocate dichiarate
(20 madri, df2 = 100) le unita analizzate sono subordinate: cuccioli, cellule,
misure ripetute. E un segnale di pseudoreplicazione che il testo non dichiara.

Il modulo non decide nulla sul disegno: produce controlli con evidenza e nota.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal

from ntruth.power.distributions import beta_inc, chi2_cdf, norm_cdf
from ntruth.power.errors import PowerComputationError

TestKind = Literal["t", "F", "chi2", "r", "z"]
CheckStatus = Literal["consistent", "inconsistent", "decision_error", "not_checkable"]

#: Soglia convenzionale per l'errore di decisione (statcheck usa 0.05).
ALPHA = 0.05

_NUMBER = r"[-\N{MINUS SIGN}\N{EN DASH}]?\s*(?:\d+(?:[.,]\d+)?|[.,]\d+)"
_DF = r"\d+(?:[.,]\d+)?"
_SEP = r"\s*[,;/]\s*"
# Parentesi tonde, quadre o nessuna ("F1,18"), con spazi tollerati come nei PDF.
_OPEN = r"\s*[(\[]?\s*"
_CLOSE = r"\s*[)\]]?\s*"
_EQUALS = r"\s*(?:=|:)\s*"

_T = re.compile(
    rf"(?<![\w.])t{_OPEN}(?P<df>{_DF}){_CLOSE}{_EQUALS}(?P<stat>{_NUMBER})",
)
_T_DF_AFTER = re.compile(
    rf"(?<![\w.])t{_EQUALS}(?P<stat>{_NUMBER})\s*,\s*d\.?f\.?{_EQUALS}(?P<df>{_DF})",
)
_F = re.compile(
    rf"(?<![\w.])F{_OPEN}(?P<df1>{_DF}){_SEP}(?P<df2>{_DF}){_CLOSE}{_EQUALS}(?P<stat>{_NUMBER})",
)
_CHI2 = re.compile(
    rf"(?:χ\s*2|χ²|X\s*2|X²|chi[- ]?(?:square[d]?|sq\.?|2|²))"
    rf"{_OPEN}(?P<df>{_DF})(?:\s*,\s*[Nn]\s*=\s*(?P<n>\d+))?{_CLOSE}{_EQUALS}(?P<stat>{_NUMBER})",
    re.IGNORECASE,
)
_R = re.compile(
    rf"(?<![\w.])r{_OPEN}(?P<df>{_DF}){_CLOSE}{_EQUALS}(?P<stat>{_NUMBER})",
)
_Z = re.compile(rf"(?<![\w.])[zZ]{_EQUALS}(?P<stat>{_NUMBER})")
_P = re.compile(
    r"\s*[,;]?\s*(?:and\s+|with\s+)?[pP](?:\s*-?\s*value)?\s*(?P<rel>[<>=≤≥]|&lt;|&gt;|<=|>=)\s*"
    # Prima la notazione scientifica: "1.2 x 10^-5" non deve fermarsi a "1".
    r"(?P<value>\d(?:[.,]\d+)?\s*[x\N{MULTIPLICATION SIGN}]\s*10\s*\^?\s*"
    r"[-\N{MINUS SIGN}\N{EN DASH}]\s*\d+|\d(?:[.,]\d+)?[eE][-\N{MINUS SIGN}\N{EN DASH}]\d+|"
    r"0?[.,]\d+|1(?:[.,]0+)?|0)",
)
_ONE_TAILED = re.compile(r"\bone[- ](?:tailed|sided)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ReportedTest:
    """Statistica trovata nel testo, con la posizione per l'evidenza."""

    kind: TestKind
    statistic: float
    statistic_decimals: int
    df1: float | None
    df2: float | None
    p_relation: str | None
    p_value: float | None
    p_decimals: int | None
    start: int
    end: int
    raw: str
    sample_size: int | None = None


@dataclass(frozen=True, slots=True)
class ConsistencyCheck:
    test: ReportedTest
    status: CheckStatus
    computed_p: float | None
    computed_range: tuple[float, float] | None
    one_tailed_considered: bool
    implied_n: tuple[int, ...] = ()
    note: str = ""


@dataclass(slots=True)
class UnitsCheck:
    """Unita analizzate implicite nei gradi di liberta contro unita dichiarate."""

    test: ReportedTest
    implied_min_n: int
    declared_units: int
    unit_label: str
    note: str = ""


@dataclass(slots=True)
class ForensicsReport:
    checks: list[ConsistencyCheck] = field(default_factory=list)
    units: list[UnitsCheck] = field(default_factory=list)

    @property
    def inconsistent(self) -> list[ConsistencyCheck]:
        return [c for c in self.checks if c.status in ("inconsistent", "decision_error")]


# ------------------------------------------------------------------ lettura


def _to_float(token: str) -> float:
    cleaned = (
        token.replace("\N{MINUS SIGN}", "-")
        .replace("\N{EN DASH}", "-")
        .replace(" ", "")
        .replace(",", ".")
    )
    exponent = re.fullmatch(
        r"(-?\d*\.?\d+)(?:[x\N{MULTIPLICATION SIGN}]10\^?|[eE]|[x\N{MULTIPLICATION SIGN}]10?\^?)(-\d+)",
        cleaned,
    )
    if exponent:
        return float(exponent.group(1)) * 10 ** int(exponent.group(2))
    return float(cleaned)


def _decimals(token: str) -> int:
    cleaned = token.replace(",", ".").strip()
    if re.search(r"[x\N{MULTIPLICATION SIGN}eE]", cleaned):
        return 99  # notazione scientifica: nessun arrotondamento significativo
    return len(cleaned.split(".", 1)[1]) if "." in cleaned else 0


def _relation(raw: str) -> str:
    return {"&lt;": "<", "&gt;": ">", "≤": "<=", "≥": ">="}.get(raw, raw)


def find_reported_tests(text: str) -> list[ReportedTest]:
    """Statistiche con p riportato (o senza, se la forma e completa)."""

    found: list[ReportedTest] = []
    taken: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < b and a < end for a, b in taken)

    patterns: list[tuple[TestKind, re.Pattern[str]]] = [
        ("F", _F),
        ("chi2", _CHI2),
        ("t", _T_DF_AFTER),
        ("t", _T),
        ("r", _R),
        ("z", _Z),
    ]
    for kind, pattern in patterns:
        for match in pattern.finditer(text):
            if overlaps(match.start(), match.end()):
                continue
            p_match = _P.match(text, match.end())
            if p_match is None and kind == "z":
                continue  # "z = 3" senza p e spesso una coordinata o un punteggio
            groups = match.groupdict()
            try:
                statistic = _to_float(groups["stat"])
                df1 = float(groups["df1"].replace(",", ".")) if groups.get("df1") else None
                df2 = float(groups["df2"].replace(",", ".")) if groups.get("df2") else None
                df = float(groups["df"].replace(",", ".")) if groups.get("df") else None
                p_value = _to_float(p_match.group("value")) if p_match else None
            except ValueError:
                continue
            if kind in ("t", "chi2", "r"):
                df1 = df
            if (df1 is not None and df1 <= 0) or (df2 is not None and df2 <= 0):
                continue
            if kind == "r" and abs(statistic) > 1:
                continue
            end = p_match.end() if p_match else match.end()
            taken.append((match.start(), end))
            found.append(
                ReportedTest(
                    kind=kind,
                    statistic=statistic,
                    statistic_decimals=_decimals(groups["stat"]),
                    df1=df1,
                    df2=df2,
                    p_relation=_relation(p_match.group("rel")) if p_match else None,
                    p_value=p_value,
                    p_decimals=_decimals(p_match.group("value")) if p_match else None,
                    start=match.start(),
                    end=end,
                    raw=text[match.start() : end],
                    sample_size=int(groups["n"]) if groups.get("n") else None,
                )
            )
    return sorted(found, key=lambda item: item.start)


# ------------------------------------------------------------------ calcolo


def _upper_tail(kind: TestKind, statistic: float, df1: float | None, df2: float | None) -> float:
    """p a due code per t, z, r; coda superiore per F e chi2."""

    value = abs(statistic)
    if kind == "t" and df1:
        return beta_inc(df1 / 2.0, 0.5, df1 / (df1 + value * value))
    if kind == "r" and df1:
        if value >= 1.0:
            return 0.0
        t = value * math.sqrt(df1 / (1.0 - value * value))
        return beta_inc(df1 / 2.0, 0.5, df1 / (df1 + t * t))
    if kind == "z":
        return 2.0 * (1.0 - norm_cdf(value))
    if kind == "F" and df1 and df2:
        if value <= 0.0:
            return 1.0
        return beta_inc(df2 / 2.0, df1 / 2.0, df2 / (df1 * value + df2))
    if kind == "chi2" and df1:
        return 1.0 - chi2_cdf(df1, value)
    raise PowerComputationError(f"test {kind} senza gradi di liberta")


def _implied_n(test: ReportedTest) -> tuple[int, ...]:
    """Unita analizzate compatibili con i gradi di liberta nei disegni semplici."""

    if test.kind == "t" and test.df1 is not None and float(test.df1).is_integer():
        return (int(test.df1) + 1, int(test.df1) + 2)  # appaiato o a un campione; due gruppi
    if test.kind == "r" and test.df1 is not None and float(test.df1).is_integer():
        return (int(test.df1) + 2,)
    if test.kind == "F" and test.df1 and test.df2 and float(test.df2).is_integer():
        return (int(test.df1) + int(test.df2) + 1,)  # ANOVA a una via fra soggetti
    if test.kind == "chi2" and test.sample_size is not None:
        return (test.sample_size,)
    return ()


def check_test(test: ReportedTest, *, one_tailed_context: bool = False) -> ConsistencyCheck:
    """Confronta il p riportato con quello ricalcolato, tolleranze di arrotondamento incluse."""

    implied = _implied_n(test)
    if test.p_value is None or test.p_relation is None:
        return ConsistencyCheck(
            test, "not_checkable", None, None, False, implied, "p non riportato"
        )
    try:
        computed = _upper_tail(test.kind, test.statistic, test.df1, test.df2)
        half = 0.5 * 10 ** (-test.statistic_decimals) if test.statistic_decimals < 20 else 0.0
        low_stat = max(0.0, abs(test.statistic) - half)
        high_stat = abs(test.statistic) + half
        if test.kind == "r":
            high_stat = min(high_stat, 0.999999)
        p_high = _upper_tail(test.kind, low_stat, test.df1, test.df2)
        p_low = _upper_tail(test.kind, high_stat, test.df1, test.df2)
    except (PowerComputationError, ValueError, ZeroDivisionError, OverflowError):
        return ConsistencyCheck(
            test, "not_checkable", None, None, False, implied, "calcolo non stabile"
        )

    two_sided = test.kind in ("t", "z", "r")
    candidates = [(p_low, p_high, False)]
    if two_sided and one_tailed_context:
        candidates.append((p_low / 2.0, p_high / 2.0, True))

    reported = test.p_value
    rounding = 0.5 * 10 ** (-test.p_decimals) if test.p_decimals and test.p_decimals < 20 else 0.0
    relation = test.p_relation
    if relation == "=" and reported == 0.0:
        # "p = 0.000" nei software statistici significa p < 0.0005.
        relation, reported, rounding = "<", 0.5 * 10 ** (-(test.p_decimals or 3)), 0.0

    def compatible(lo: float, hi: float) -> bool:
        if relation == "=":
            return hi >= reported - rounding - 1e-12 and lo <= reported + rounding + 1e-12
        if relation in ("<", "<="):
            return lo < reported + (1e-12 if relation == "<=" else 0.0)
        if relation in (">", ">="):
            return hi > reported - (1e-12 if relation == ">=" else 0.0)
        return True

    for lo, hi, one_tailed in candidates:
        if compatible(lo, hi):
            return ConsistencyCheck(
                test, "consistent", computed, (lo, hi), one_tailed, implied, "p coerente"
            )

    reported_significant = (relation in ("<", "<=") and reported <= ALPHA) or (
        relation == "=" and reported < ALPHA
    )
    computed_significant = p_high < ALPHA
    computed_not_significant = p_low >= ALPHA
    decision = (reported_significant and computed_not_significant) or (
        not reported_significant and relation in ("=", ">", ">=") and computed_significant
    )
    status: CheckStatus = "decision_error" if decision else "inconsistent"
    note = (
        f"p riportato {relation} {test.p_value:g}, ricalcolato {computed:.4g} "
        f"(intervallo per arrotondamento {p_low:.4g}-{p_high:.4g})"
    )
    if decision:
        note += "; la conclusione rispetto a 0.05 cambia"
    return ConsistencyCheck(test, status, computed, (p_low, p_high), False, implied, note)


def check_text(text: str) -> ForensicsReport:
    """Tutti i controlli di coerenza di un testo."""

    one_tailed = bool(_ONE_TAILED.search(text))
    return ForensicsReport(
        checks=[
            check_test(test, one_tailed_context=one_tailed) for test in find_reported_tests(text)
        ]
    )


def compare_with_units(
    report: ForensicsReport, declared_units: int, unit_label: str, *, ratio: float = 1.5
) -> list[UnitsCheck]:
    """Test i cui gradi di liberta implicano molte piu unita di quelle dichiarate.

    Il minimo N implicito e quello del disegno piu favorevole (per t appaiato df+1).
    Un'ANOVA con piu fattori ha df2 minore, quindi l'N implicito resta un minimo:
    se supera ``ratio`` volte le unita dichiarate, l'analisi ha usato unita
    subordinate o unita non dichiarate.
    """

    flagged: list[UnitsCheck] = []
    if declared_units <= 0:
        return flagged
    for check in report.checks:
        test = check.test
        if test.kind == "F" and test.df2 is not None:
            minimum = int(test.df2) + 2
        elif check.implied_n:
            minimum = min(check.implied_n)
        else:
            continue
        if minimum > ratio * declared_units:
            flagged.append(
                UnitsCheck(
                    test=test,
                    implied_min_n=minimum,
                    declared_units=declared_units,
                    unit_label=unit_label,
                    note=(
                        f"{test.raw.strip()}: i gradi di liberta richiedono almeno {minimum} "
                        f"osservazioni indipendenti, ma le unita dichiarate ({unit_label}) sono "
                        f"{declared_units}. L'analisi usa unita subordinate o non dichiarate."
                    ),
                )
            )
    report.units.extend(flagged)
    return flagged


__all__ = [
    "ALPHA",
    "ConsistencyCheck",
    "ForensicsReport",
    "ReportedTest",
    "UnitsCheck",
    "check_test",
    "check_text",
    "compare_with_units",
    "find_reported_tests",
]
