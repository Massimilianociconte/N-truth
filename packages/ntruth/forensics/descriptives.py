"""Coerenza delle statistiche descrittive riportate: GRIM, percentuali, test da medie.

Ogni controllo restituisce un verdetto con i passaggi aritmetici in chiaro:

- ``CONSISTENT``: i numeri riportati possono stare insieme;
- ``INCONSISTENT``: nessun valore compatibile con l'arrotondamento li riproduce,
  quindi e un'incoerenza da verificare (mai un "errore" o una "frode": puo
  dipendere da un refuso, da un'etichetta sbagliata o da un dato escluso);
- ``NOT_APPLICABLE``: il controllo non vale per quel tipo di dato;
- ``NOT_VERIFIABLE``: manca un'informazione (n, test, etichetta) o il controllo
  non discrimina con quella precisione.

Controlli:

1. **GRIM** (Brown & Heathers 2017, Soc Psychol Personal Sci 8(4):363-369): con
   dati interi la somma delle osservazioni e intera, quindi una media riportata a
   k decimali con n unita e possibile solo se esiste un intero T con T/n che
   arrotonda alla media. Il test discrimina solo se n * item < 10^k. Vale SOLO per
   dati interi per unita (conteggi, item Likert, punteggi): mai per peso,
   concentrazioni o conteggi mediati su sezioni o campi.
2. **Percentuale e n**: una percentuale di n unita e possibile solo se esiste un
   intero k in [0, n] con 100 k / n compatibile con l'arrotondamento. Vale per
   proporzioni k/n, non per medie di percentuali.
3. **Test da medie, dispersioni e n**: ricalcola il test t a due campioni
   (Student e Welch) o l'ANOVA a una via (che per due gruppi coincide con lo
   Student, F = t^2) e confronta il p e la statistica riportati, con gli
   intervalli di arrotondamento di medie e dispersioni.

GRIMMER (Anaya 2016) non e implementato: l'algoritmo andrebbe verificato sugli
esempi pubblicati, non consultabili offline in questo lavoro.

Politica SEM/SD: con etichetta dichiarata si calcola anche la lettura alternativa.
Se torna solo l'alternativa il verdetto e ``INCONSISTENT`` con il flag
``consistent_under_alternative_dispersion`` e il messaggio dice quale lettura
torna. Senza etichetta il verdetto e ``CONSISTENT`` se almeno una lettura torna
(flag ``dispersion_unlabelled``), ``INCONSISTENT`` se nessuna.

Solo libreria standard piu le distribuzioni di ``ntruth.power.distributions``.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Literal

from ntruth.power.distributions import beta_inc

Verdict = Literal["CONSISTENT", "INCONSISTENT", "NOT_APPLICABLE", "NOT_VERIFIABLE"]
Dispersion = Literal["SD", "SEM"]
StatisticKind = Literal["t", "F"]

#: Soglia convenzionale per dire che la conclusione cambia (come statcheck).
ALPHA = 0.05

#: Massimo numero di gruppi per l'enumerazione dei vertici (2^k).
MAX_GROUPS = 12

GRIM_REFERENCE = "Brown & Heathers 2017, Soc Psychol Personal Sci 8(4):363-369"

_PLAIN_NUMBER = re.compile(r"^[-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+)$")
_TRAILING_MARKS = "*%\N{DAGGER}\N{DOUBLE DAGGER}\N{SECTION SIGN}#\N{PRIME}'"


@dataclass(frozen=True, slots=True)
class ReportedNumber:
    """Numero come stampato: valore, decimali e frazione esatta del testo."""

    text: str
    value: float
    decimals: int
    exact: Fraction

    @property
    def half_unit(self) -> Fraction:
        """Meta dell'ultima cifra riportata: l'ampiezza dell'arrotondamento."""

        return Fraction(1, 2 * 10**self.decimals)

    @property
    def low(self) -> float:
        return float(self.exact - self.half_unit)

    @property
    def high(self) -> float:
        return float(self.exact + self.half_unit)


def parse_reported(value: str | int | float | ReportedNumber) -> ReportedNumber:
    """Legge un numero riportato conservandone i decimali.

    Accetta il segno meno tipografico, la virgola decimale ("0,457") e i segni
    di nota finali ("0.058*"). Rifiuta con ``ValueError`` i numeri spezzati
    dall'estrazione ("512. 07") e le virgole ambigue ("1,234"): un numero
    incerto diventa un avviso di lettura, non viene riparato.
    """

    if isinstance(value, ReportedNumber):
        return value
    if isinstance(value, bool):
        raise ValueError("valore booleano non numerico")
    text = repr(value) if isinstance(value, float) else str(value)
    cleaned = text.strip()
    # Marcatore anti-formula dei parser tabellari ("'-1.2"): non fa parte del numero.
    if cleaned.startswith("'") and cleaned[1:2] in ("-", "+", "=", "@"):
        cleaned = cleaned[1:]
    cleaned = (
        cleaned.replace("\N{MINUS SIGN}", "-")
        .replace("\N{EN DASH}", "-")
        .replace("\N{EM DASH}", "-")
    )
    cleaned = cleaned.rstrip(_TRAILING_MARKS).strip()
    if not _PLAIN_NUMBER.match(cleaned):
        raise ValueError(f"numero non leggibile: {text!r}")
    if "," in cleaned:
        integer, _, fraction_digits = cleaned.lstrip("+-").partition(",")
        # "0,457" o "2,10" sono decimali; "1,234" potrebbe essere un separatore
        # delle migliaia e resta ambiguo.
        if integer.strip("0") and len(fraction_digits) == 3:
            raise ValueError(f"virgola ambigua (decimale o migliaia): {text!r}")
        cleaned = cleaned.replace(",", ".")
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    decimals = len(cleaned.split(".", 1)[1]) if "." in cleaned else 0
    exact = Fraction(cleaned)
    return ReportedNumber(text=text.strip(), value=float(exact), decimals=decimals, exact=exact)


@dataclass(frozen=True, slots=True)
class DescriptiveCheck:
    """Esito di un controllo descrittivo, con i passaggi mostrati."""

    check: Literal["grim", "percentage", "summary_statistics"]
    verdict: Verdict
    arithmetic: tuple[str, ...]
    message_it: str
    message_en: str
    flags: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "verdict": self.verdict,
            "arithmetic": list(self.arithmetic),
            "message_it": self.message_it,
            "message_en": self.message_en,
            "flags": list(self.flags),
            "details": dict(self.details),
        }


# ------------------------------------------------------------------ GRIM

#: Indizi conservativi di una scala intera per unita. Un conteggio mediato su
#: sezioni o campi ("number of positive cells") NON e una scala intera: qui
#: restano solo diciture che indicano un intero per soggetto o per cucciolata.
INTEGER_SCALE_CUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("likert", re.compile(r"\blikert\b", re.IGNORECASE)),
    ("total_score", re.compile(r"\b(?:total|sum)\s+score\b", re.IGNORECASE)),
    ("litter_size", re.compile(r"\blitter\s+size\b", re.IGNORECASE)),
    (
        "number_of_offspring",
        re.compile(
            r"\b(?:total\s+)?number\s+of\s+(?:live\s+)?(?:pups|offspring|births|newborns)\b",
            re.IGNORECASE,
        ),
    ),
)


def integer_scale_cue(label: str) -> str | None:
    """Nome dell'indizio di scala intera presente nell'etichetta, se c'e."""

    for name, pattern in INTEGER_SCALE_CUES:
        if pattern.search(label):
            return name
    return None


def grim(
    mean: str | int | float | ReportedNumber,
    n: int | None,
    *,
    items: int = 1,
    integer_data: bool = False,
    integer_cue: str | None = None,
) -> DescriptiveCheck:
    """GRIM: la media di n interi (per ``items`` item) e un multiplo di 1/(n*items).

    Senza ``integer_data=True`` o un indizio esplicito di scala intera il
    verdetto e ``NOT_APPLICABLE``: su misure continue il test non ha senso.
    """

    if not integer_data and integer_cue is None:
        return DescriptiveCheck(
            "grim",
            "NOT_APPLICABLE",
            (),
            "GRIM non applicabile: vale solo per dati interi per unità (conteggi, item "
            "Likert, punteggi); attivarlo con integer_data se il dato lo è.",
            "GRIM not applicable: it only holds for integer data per unit (counts, Likert "
            "items, scores); enable it with integer_data when the data are integer.",
            details={"reference": GRIM_REFERENCE},
        )
    try:
        reported = parse_reported(mean)
    except ValueError as exc:
        return _not_verifiable("grim", f"media non leggibile ({exc})", f"unreadable mean ({exc})")
    if n is None or n < 1 or items < 1:
        return _not_verifiable(
            "grim", "n non disponibile o non valido", "n not available or not valid"
        )
    flags = ("integer_cue:" + integer_cue,) if integer_cue and not integer_data else ()
    granularity = n * items
    details: dict[str, Any] = {
        "mean": reported.text,
        "n": n,
        "items": items,
        "decimals": reported.decimals,
        "reference": GRIM_REFERENCE,
    }
    if granularity >= 10**reported.decimals:
        return DescriptiveCheck(
            "grim",
            "NOT_VERIFIABLE",
            (
                f"n x item = {granularity} >= 10^{reported.decimals}: ogni media a "
                f"{reported.decimals} decimali è ottenibile",
            ),
            "GRIM non informativo: con questi n e decimali ogni media è possibile.",
            "GRIM uninformative: with this n and number of decimals every mean is possible.",
            flags,
            details,
        )
    low = (reported.exact - reported.half_unit) * granularity
    high = (reported.exact + reported.half_unit) * granularity
    first, last = math.ceil(low), math.floor(high)
    steps = [
        f"media {reported.text} (+/- {float(reported.half_unit):g}) x {granularity} = "
        f"{float(reported.exact * granularity):.6g}, intervallo [{float(low):.6g}, {float(high):.6g}]",
    ]
    if first <= last:
        steps.append(f"somma intera possibile: {first}" + (f"..{last}" if last > first else ""))
        return DescriptiveCheck(
            "grim",
            "CONSISTENT",
            tuple(steps),
            "Media compatibile con dati interi e n (GRIM).",
            "Mean compatible with integer data and n (GRIM).",
            flags,
            details,
        )
    below, above = math.floor(low), math.ceil(high)
    nearest = (
        f"{below / granularity:.{reported.decimals}f} o {above / granularity:.{reported.decimals}f}"
    )
    steps.append(f"nessun intero nell'intervallo; medie possibili vicine: {nearest}")
    return DescriptiveCheck(
        "grim",
        "INCONSISTENT",
        tuple(steps),
        "Incoerenza da verificare (GRIM): nessuna somma di interi su n unità da questa "
        f"media; medie possibili vicine {nearest}.",
        "Inconsistency to check (GRIM): no sum of integers over n units gives this mean; "
        f"nearby possible means {nearest.replace(' o ', ' or ')}.",
        flags,
        details,
    )


# ------------------------------------------------------------------ percentuali


def percentage_vs_n(
    percent: str | int | float | ReportedNumber,
    n: int | None,
    *,
    count: int | None = None,
) -> DescriptiveCheck:
    """Percentuale di n unita: serve un intero k con 100 k / n nell'arrotondamento."""

    try:
        reported = parse_reported(percent)
    except ValueError as exc:
        return _not_verifiable(
            "percentage", f"percentuale non leggibile ({exc})", f"unreadable percentage ({exc})"
        )
    if n is None or n < 1:
        return _not_verifiable("percentage", "n non disponibile", "n not available")
    if not 0 <= reported.value <= 100:
        return _not_verifiable(
            "percentage", "percentuale fuori da 0-100", "percentage outside 0-100"
        )
    low = reported.exact - reported.half_unit
    high = reported.exact + reported.half_unit
    details: dict[str, Any] = {"percent": reported.text, "n": n, "count": count}
    if count is not None:
        if not 0 <= count <= n:
            return DescriptiveCheck(
                "percentage",
                "INCONSISTENT",
                (f"conteggio {count} fuori da 0..{n}",),
                "Incoerenza da verificare: il conteggio supera n.",
                "Inconsistency to check: the count exceeds n.",
                details=details,
            )
        share = Fraction(100 * count, n)
        step = (
            f"100 x {count} / {n} = {float(share):.6g}%, riportato {reported.text}% "
            f"(intervallo {float(low):.6g}-{float(high):.6g})"
        )
        if low <= share <= high:
            return DescriptiveCheck(
                "percentage",
                "CONSISTENT",
                (step,),
                "Percentuale coerente con conteggio e n.",
                "Percentage consistent with count and n.",
                details=details,
            )
        return DescriptiveCheck(
            "percentage",
            "INCONSISTENT",
            (step,),
            f"Incoerenza da verificare: {count}/{n} da {float(share):.4g}%, non {reported.text}%.",
            f"Inconsistency to check: {count}/{n} gives {float(share):.4g}%, not {reported.text}%.",
            details=details,
        )
    if Fraction(100, n) <= 2 * reported.half_unit:
        return DescriptiveCheck(
            "percentage",
            "NOT_VERIFIABLE",
            (f"passo 100/{n} = {100 / n:.4g} <= precisione riportata",),
            "Controllo non informativo: con questo n ogni percentuale è ottenibile.",
            "Uninformative check: with this n every percentage is attainable.",
            details=details,
        )
    first = max(0, math.ceil(low * n / 100))
    last = min(n, math.floor(high * n / 100))
    step = (
        f"{reported.text}% di {n} = {float(reported.exact) * n / 100:.6g} unità, "
        f"intervallo [{float(low * n / 100):.6g}, {float(high * n / 100):.6g}]"
    )
    if first <= last:
        return DescriptiveCheck(
            "percentage",
            "CONSISTENT",
            (step, f"k possibile: {first}" + (f"..{last}" if last > first else "")),
            "Percentuale compatibile con un conteggio intero su n.",
            "Percentage compatible with an integer count out of n.",
            details=details,
        )
    nearby = sorted({max(0, min(n, first - 1)), max(0, min(n, first))})
    options = ", ".join(f"{k}/{n} = {100 * k / n:.{reported.decimals}f}%" for k in nearby)
    return DescriptiveCheck(
        "percentage",
        "INCONSISTENT",
        (step, f"nessun intero nell'intervallo; vicini: {options}"),
        f"Incoerenza da verificare: nessun k/{n} da {reported.text}% ({options}).",
        f"Inconsistency to check: no k/{n} gives {reported.text}% ({options}).",
        details=details,
    )


# ------------------------------------------------------------------ test da medie


@dataclass(frozen=True, slots=True)
class GroupSummary:
    """Gruppo riportato come media +/- dispersione, con n se noto."""

    label: str
    mean: ReportedNumber
    spread: ReportedNumber
    n: int | None = None


@dataclass(frozen=True, slots=True)
class _Reading:
    """Esito di una lettura (SD o SEM) della dispersione."""

    dispersion: Dispersion
    fits: bool
    student_fits: bool
    welch_fits: bool | None
    lines: tuple[str, ...]
    p_point: float
    p_range: tuple[float, float]
    welch_p_range: tuple[float, float] | None


def f_upper_tail(df1: float, df2: float, value: float) -> float:
    """P(F > value) con la beta incompleta, stabile anche per p piccoli."""

    if math.isinf(value):
        return 0.0
    if value <= 0.0:
        return 1.0
    return beta_inc(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * value))


def t_two_sided(df: float, value: float) -> float:
    """p a due code del t di Student."""

    if math.isinf(value):
        return 0.0
    return beta_inc(df / 2.0, 0.5, df / (df + value * value))


def p_compatible(low: float, high: float, relation: str, reported: ReportedNumber) -> bool:
    """Intervallo di p ricalcolati contro il p riportato (stessa logica di ``check_test``)."""

    value = reported.value
    rounding = float(reported.half_unit) if reported.decimals < 20 else 0.0
    if relation == "=" and value == 0.0:
        # "p = 0.000" nei software statistici significa p < 0.0005.
        relation, value, rounding = "<", 0.5 * 10 ** (-(reported.decimals or 3)), 0.0
    if relation == "=":
        return high >= value - rounding - 1e-12 and low <= value + rounding + 1e-12
    if relation in ("<", "<="):
        return low < value + (1e-12 if relation == "<=" else 0.0)
    if relation in (">", ">="):
        return high > value - (1e-12 if relation == ">=" else 0.0)
    return True


def _reported_significant(relation: str, reported: ReportedNumber) -> bool:
    return (relation in ("<", "<=") and reported.value <= ALPHA) or (
        relation == "=" and reported.value < ALPHA
    )


def _between_ss(means: Sequence[float], sizes: Sequence[int]) -> float:
    total = sum(sizes)
    grand = sum(m * n for m, n in zip(means, sizes, strict=True)) / total
    return sum(n * (m - grand) ** 2 for m, n in zip(means, sizes, strict=True))


def _between_ss_bounds(
    lows: Sequence[float], highs: Sequence[float], sizes: Sequence[int]
) -> tuple[float, float]:
    """Minimo e massimo esatti della devianza fra gruppi sulle medie arrotondate.

    Massimo: funzione convessa, quindi su un vertice del box. Minimo: la devianza
    pesata e il minimo su c di sum n_i (m_i - c)^2, quindi il minimo sul box e
    min_c sum n_i dist(c, [lo_i, hi_i])^2, funzione convessa in una variabile.
    """

    maximum = max(
        _between_ss(vertex, sizes) for vertex in itertools.product(*zip(lows, highs, strict=True))
    )

    def distance(c: float) -> float:
        return sum(
            n * (max(lo - c, 0.0, c - hi)) ** 2
            for lo, hi, n in zip(lows, highs, sizes, strict=True)
        )

    left, right = min(lows), max(highs)
    for _ in range(200):
        a = left + (right - left) / 3.0
        b = right - (right - left) / 3.0
        if distance(a) <= distance(b):
            right = b
        else:
            left = a
    return max(0.0, distance((left + right) / 2.0)), maximum


def _evaluate_reading(
    groups: Sequence[GroupSummary],
    sizes: Sequence[int],
    dispersion: Dispersion,
    *,
    p_value: ReportedNumber | None,
    p_relation: str | None,
    statistic: ReportedNumber | None,
    statistic_kind: StatisticKind | None,
    one_tailed_context: bool,
) -> _Reading | None:
    k = len(groups)
    total = sum(sizes)
    df1, df2 = k - 1, total - k
    factor = [math.sqrt(n) if dispersion == "SEM" else 1.0 for n in sizes]
    sd = [g.spread.value * f for g, f in zip(groups, factor, strict=True)]
    sd_low = [max(0.0, g.spread.low) * f for g, f in zip(groups, factor, strict=True)]
    sd_high = [g.spread.high * f for g, f in zip(groups, factor, strict=True)]
    means = [g.mean.value for g in groups]
    ssw = sum((n - 1) * s * s for n, s in zip(sizes, sd, strict=True))
    ssw_low = sum((n - 1) * s * s for n, s in zip(sizes, sd_low, strict=True))
    ssw_high = sum((n - 1) * s * s for n, s in zip(sizes, sd_high, strict=True))
    if ssw_high <= 0.0:
        return None
    ssb = _between_ss(means, sizes)
    ssb_low, ssb_high = _between_ss_bounds(
        [g.mean.low for g in groups], [g.mean.high for g in groups], sizes
    )
    f_point = (ssb / df1) / (ssw / df2) if ssw > 0 else math.inf
    f_low = (ssb_low / df1) / (ssw_high / df2)
    f_high = (ssb_high / df1) / (ssw_low / df2) if ssw_low > 0 else math.inf
    p_point = f_upper_tail(df1, df2, f_point)
    p_range = (f_upper_tail(df1, df2, f_high), f_upper_tail(df1, df2, f_low))

    lines: list[str] = []
    if dispersion == "SEM":
        conversions = ", ".join(
            f"{g.label}: {g.spread.text} x \N{SQUARE ROOT}{n} = {s:.4g}"
            for g, n, s in zip(groups, sizes, sd, strict=True)
        )
        lines.append(f"lettura SEM, SD = SEM x \N{SQUARE ROOT}n ({conversions})")
    else:
        lines.append("lettura SD (dispersione usata come deviazione standard)")
    test_name = "t di Student" if k == 2 else "ANOVA a una via"
    if k == 2:
        lines.append(
            f"{test_name}: t({df2}) = {math.sqrt(f_point):.4g} "
            f"[{math.sqrt(f_low):.4g}-{math.sqrt(f_high):.4g}] -> p = {p_point:.4g} "
            f"[{p_range[0]:.4g}-{p_range[1]:.4g}]"
        )
    else:
        lines.append(
            f"{test_name}: F({df1}, {df2}) = {f_point:.4g} [{f_low:.4g}-{f_high:.4g}] "
            f"-> p = {p_point:.4g} [{p_range[0]:.4g}-{p_range[1]:.4g}]"
        )

    def p_fits(low: float, high: float) -> bool:
        if p_value is None or p_relation is None:
            return True
        candidates = [(low, high)]
        if k == 2 and one_tailed_context:
            candidates.append((low / 2.0, high / 2.0))
        return any(p_compatible(lo, hi, p_relation, p_value) for lo, hi in candidates)

    def stat_fits(low: float, high: float) -> bool:
        if statistic is None:
            return True
        value_low = max(0.0, abs(statistic.value) - float(statistic.half_unit))
        value_high = abs(statistic.value) + float(statistic.half_unit)
        return value_high >= low - 1e-12 and value_low <= high + 1e-12

    if statistic_kind == "t":
        student_stat = stat_fits(math.sqrt(f_low), math.sqrt(f_high))
    else:
        student_stat = stat_fits(f_low, f_high)
    student_fits = p_fits(*p_range) and student_stat

    welch_fits: bool | None = None
    welch_range: tuple[float, float] | None = None
    if k == 2 and statistic_kind != "F":
        welch = _welch_bounds(groups, sizes, factor)
        if welch is not None:
            (w_t, w_df, w_p), (t_low, t_high), welch_range = welch
            lines.append(
                f"t di Welch: t({w_df:.4g}) = {w_t:.4g} [{t_low:.4g}-{t_high:.4g}] -> "
                f"p = {w_p:.4g} [{welch_range[0]:.4g}-{welch_range[1]:.4g}] "
                "(estremi ai vertici del box di arrotondamento)"
            )
            welch_fits = p_fits(*welch_range) and stat_fits(t_low, t_high)
    return _Reading(
        dispersion=dispersion,
        fits=student_fits or bool(welch_fits),
        student_fits=student_fits,
        welch_fits=welch_fits,
        lines=tuple(lines),
        p_point=p_point,
        p_range=p_range,
        welch_p_range=welch_range,
    )


def _welch_bounds(
    groups: Sequence[GroupSummary], sizes: Sequence[int], factor: Sequence[float]
) -> tuple[tuple[float, float, float], tuple[float, float], tuple[float, float]] | None:
    """Welch: punto e intervalli valutati ai vertici del box di arrotondamento."""

    (a, b), (n1, n2) = groups, sizes
    if n1 < 2 or n2 < 2:
        return None
    difference = abs(a.mean.value - b.mean.value)
    slack = float(a.mean.half_unit + b.mean.half_unit)

    def evaluate(d: float, s1: float, s2: float) -> tuple[float, float, float] | None:
        v1, v2 = s1 * s1 / n1, s2 * s2 / n2
        if v1 + v2 <= 0.0:
            return None
        t = d / math.sqrt(v1 + v2)
        df = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
        return t, df, t_two_sided(df, t)

    point = evaluate(difference, a.spread.value * factor[0], b.spread.value * factor[1])
    if point is None:
        return None
    corners = []
    for d in (max(0.0, difference - slack), difference + slack):
        for s1 in (max(0.0, a.spread.low) * factor[0], a.spread.high * factor[0]):
            for s2 in (max(0.0, b.spread.low) * factor[1], b.spread.high * factor[1]):
                result = evaluate(d, s1, s2)
                if result is not None:
                    corners.append(result)
    if not corners:
        return None
    t_values = [c[0] for c in corners]
    p_values = [c[2] for c in corners]
    return point, (min(t_values), max(t_values)), (min(p_values), max(p_values))


def summary_statistics_test(
    groups: Sequence[GroupSummary],
    *,
    dispersion: Dispersion | None,
    p_value: str | float | ReportedNumber | None,
    p_relation: str | None = "=",
    statistic: str | float | ReportedNumber | None = None,
    statistic_kind: StatisticKind | None = None,
    one_tailed_context: bool = False,
    n_origin: str = "document",
) -> DescriptiveCheck:
    """Ricalcola t (Student e Welch) o ANOVA a una via da medie, dispersioni e n.

    ``dispersion`` e l'etichetta dichiarata ("SD" o "SEM"); ``None`` se manca.
    ``n_origin`` dice da dove vengono gli n (``document``, ``df_balanced``,
    ``user``) e finisce nei flag.
    """

    flags: list[str] = [f"n_origin:{n_origin}"]
    k = len(groups)
    if k < 2:
        return _not_verifiable(
            "summary_statistics", "servono almeno due gruppi", "at least two groups are needed"
        )
    if k > MAX_GROUPS:
        return _not_verifiable(
            "summary_statistics", "troppi gruppi per il controllo", "too many groups for the check"
        )
    sizes = [g.n for g in groups]
    if any(n is None for n in sizes):
        return _not_verifiable(
            "summary_statistics",
            "n per gruppo non disponibile (non dichiarato in tabella, didascalia o gradi di libertà)",
            "per-group n not available (not stated in table, caption or degrees of freedom)",
        )
    counts = [int(n) for n in sizes if n is not None]
    if any(n < 2 for n in counts):
        return _not_verifiable(
            "summary_statistics", "n per gruppo inferiore a 2", "per-group n below 2"
        )
    try:
        reported_p = parse_reported(p_value) if p_value is not None else None
        reported_stat = parse_reported(statistic) if statistic is not None else None
    except ValueError as exc:
        return _not_verifiable(
            "summary_statistics", f"valore non leggibile ({exc})", f"unreadable value ({exc})"
        )
    if reported_p is None and reported_stat is None:
        return _not_verifiable(
            "summary_statistics",
            "né p né statistica riportati da confrontare",
            "neither p nor statistic reported to compare",
        )
    relation = (
        (p_relation or "=")
        .replace("\N{LESS-THAN OR EQUAL TO}", "<=")
        .replace("\N{GREATER-THAN OR EQUAL TO}", ">=")
    )
    readings_order: list[Dispersion] = (
        [dispersion, "SEM" if dispersion == "SD" else "SD"] if dispersion else ["SD", "SEM"]
    )
    readings: list[_Reading] = []
    for reading in readings_order:
        evaluated = _evaluate_reading(
            groups,
            counts,
            reading,
            p_value=reported_p,
            p_relation=relation if reported_p is not None else None,
            statistic=reported_stat,
            statistic_kind=statistic_kind,
            one_tailed_context=one_tailed_context,
        )
        if evaluated is not None:
            readings.append(evaluated)
    if not readings:
        return _not_verifiable(
            "summary_statistics",
            "dispersioni nulle: statistica non definita",
            "zero dispersions: statistic undefined",
        )

    lines: list[str] = []
    for evaluated_reading in readings:
        lines.extend(evaluated_reading.lines)
    reported_parts = []
    if reported_stat is not None:
        reported_parts.append(f"{statistic_kind or 'statistica'} riportato = {reported_stat.text}")
    if reported_p is not None:
        reported_parts.append(f"p riportato {relation} {reported_p.text}")
    lines.append("; ".join(reported_parts))
    details: dict[str, Any] = {
        "groups": [
            {"label": g.label, "mean": g.mean.text, "spread": g.spread.text, "n": n}
            for g, n in zip(groups, counts, strict=True)
        ],
        "declared_dispersion": dispersion,
        "test": "two_group_t" if k == 2 else "one_way_anova",
        "readings": {
            r.dispersion: {
                "fits": r.fits,
                "student_or_anova_fits": r.student_fits,
                "welch_fits": r.welch_fits,
                "p_recomputed": r.p_point,
                "p_range": list(r.p_range),
                "welch_p_range": list(r.welch_p_range) if r.welch_p_range else None,
            }
            for r in readings
        },
    }
    if one_tailed_context and k == 2:
        flags.append("one_tailed_context_considered")
    primary = readings[0]
    fitting = [r for r in readings if r.fits]
    if dispersion is None:
        flags.append("dispersion_unlabelled")

    if dispersion is not None and primary.dispersion == dispersion and primary.fits:
        which = _which_test(primary)
        return DescriptiveCheck(
            "summary_statistics",
            "CONSISTENT",
            tuple(lines),
            f"Valori riportati coerenti con medie, {dispersion} e n ({which[0]}).",
            f"Reported values consistent with means, {dispersion} and n ({which[1]}).",
            tuple(flags),
            details,
        )
    if dispersion is None and fitting:
        names = "/".join(r.dispersion for r in fitting)
        return DescriptiveCheck(
            "summary_statistics",
            "CONSISTENT",
            tuple(lines),
            f"Valori coerenti se la dispersione è {names}: l'etichetta non è dichiarata.",
            f"Values consistent if the dispersion is {names}: the label is not stated.",
            tuple(flags),
            details,
        )
    if reported_p is not None and _conclusion_changes(primary, relation, reported_p):
        flags.append("conclusion_changes")
    if dispersion is not None and fitting:
        alternative = fitting[0].dispersion
        flags.append("consistent_under_alternative_dispersion")
        return DescriptiveCheck(
            "summary_statistics",
            "INCONSISTENT",
            tuple(lines),
            f"Incoerenza da verificare: i valori tornano se la dispersione è {alternative}, "
            f"non {dispersion} come dichiarato. Possibile etichetta SD/SEM da controllare.",
            f"Inconsistency to check: the values fit if the dispersion is {alternative}, "
            f"not {dispersion} as stated. Possible SD/SEM label to check.",
            tuple(flags),
            details,
        )
    tried = " e ".join(r.dispersion for r in readings)
    suffix_it = (
        "; la conclusione rispetto a 0.05 cambierebbe" if "conclusion_changes" in flags else ""
    )
    suffix_en = "; the conclusion at 0.05 would change" if "conclusion_changes" in flags else ""
    return DescriptiveCheck(
        "summary_statistics",
        "INCONSISTENT",
        tuple(lines),
        f"Incoerenza da verificare: nessuna lettura ({tried}) riproduce i valori riportati"
        f"{suffix_it}.",
        f"Inconsistency to check: no reading ({tried.replace(' e ', ' and ')}) reproduces the "
        f"reported values{suffix_en}.",
        tuple(flags),
        details,
    )


def summary_statistics_from_total(
    groups: Sequence[GroupSummary], total_n: int, **kwargs: Any
) -> DescriptiveCheck:
    """Come ``summary_statistics_test`` quando si conosce solo l'N totale (dai df).

    Assume gruppi bilanciati (N divisibile per k). Se cosi i valori non tornano
    ma tornano con allocazioni quasi bilanciate (n_i entro +/-1), il verdetto e
    ``NOT_VERIFIABLE``: l'incoerenza potrebbe dipendere solo dall'assunzione.
    """

    k = len(groups)
    if k < 2 or total_n < 2 * k or total_n % k:
        return _not_verifiable(
            "summary_statistics",
            f"N totale {total_n} non divisibile in {k} gruppi bilanciati: n per gruppo ignoto",
            f"total N {total_n} not divisible into {k} balanced groups: per-group n unknown",
        )
    base = total_n // k
    kwargs = {**kwargs, "n_origin": "df_balanced"}
    balanced = [GroupSummary(g.label, g.mean, g.spread, base) for g in groups]
    result = summary_statistics_test(balanced, **kwargs)
    if result.verdict != "INCONSISTENT" or k > 6:
        return result
    for allocation in itertools.product((base - 1, base, base + 1), repeat=k):
        if sum(allocation) != total_n or min(allocation) < 2 or len(set(allocation)) == 1:
            continue
        trial = [
            GroupSummary(g.label, g.mean, g.spread, n)
            for g, n in zip(groups, allocation, strict=True)
        ]
        if summary_statistics_test(trial, **kwargs).verdict == "CONSISTENT":
            listed = ", ".join(str(n) for n in allocation)
            return DescriptiveCheck(
                "summary_statistics",
                "NOT_VERIFIABLE",
                (*result.arithmetic, f"con n = ({listed}) i valori tornano"),
                "Non verificabile: incoerente con gruppi bilanciati ma coerente con gruppi "
                f"quasi bilanciati (n = {listed}); n per gruppo non dichiarato.",
                "Not verifiable: inconsistent with balanced groups but consistent with nearly "
                f"balanced groups (n = {listed}); per-group n not stated.",
                (*result.flags, "unbalanced_allocation_fits"),
                result.details,
            )
    return result


def _which_test(reading: _Reading) -> tuple[str, str]:
    if reading.welch_fits is None:
        return "ANOVA a una via", "one-way ANOVA"
    if reading.student_fits and reading.welch_fits:
        return "Student e Welch", "Student and Welch"
    if reading.student_fits:
        return "Student o ANOVA a una via", "Student or one-way ANOVA"
    return "Welch", "Welch"


def _conclusion_changes(reading: _Reading, relation: str, reported: ReportedNumber) -> bool:
    low, high = reading.p_range
    if reading.welch_p_range is not None:
        low, high = min(low, reading.welch_p_range[0]), max(high, reading.welch_p_range[1])
    if _reported_significant(relation, reported):
        return low >= ALPHA
    return relation in ("=", ">", ">=") and high < ALPHA


def _not_verifiable(
    check: Literal["grim", "percentage", "summary_statistics"], reason_it: str, reason_en: str
) -> DescriptiveCheck:
    return DescriptiveCheck(
        check,
        "NOT_VERIFIABLE",
        (),
        f"Non verificabile: {reason_it}.",
        f"Not verifiable: {reason_en}.",
    )


__all__ = [
    "ALPHA",
    "GRIM_REFERENCE",
    "INTEGER_SCALE_CUES",
    "DescriptiveCheck",
    "Dispersion",
    "GroupSummary",
    "ReportedNumber",
    "Verdict",
    "f_upper_tail",
    "grim",
    "integer_scale_cue",
    "p_compatible",
    "parse_reported",
    "percentage_vs_n",
    "summary_statistics_from_total",
    "summary_statistics_test",
    "t_two_sided",
]
