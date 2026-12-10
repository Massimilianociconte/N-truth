"""Statistiche dentro le tabelle: celle, colonne e righe di tabella appiattite nel testo.

Tre letture, tutte deterministiche:

1. **Tabelle strutturate** (DOCX, fogli, griglie PDF estratte da pdfplumber):
   - statistica e p nella stessa cella ("t(18) = 2.10, p = .05"), letta con
     ``find_reported_tests``;
   - statistica, gradi di liberta e p in colonne separate (intestazioni "t",
     "F(2, 27)", "df", "p"): la riga diventa la forma canonica e passa dallo
     stesso lettore;
   - colonne di gruppo con "media +/- dispersione" e, se ci sono, colonne di
     statistica e p: righe per il ricalcolo da medie (``descriptives``).
2. **Righe appiattite**: il layout PDF lascia spesso il corpo di una tabella in un
   paragrafo ("Etichetta 7+/-0.3 8.6+/-0.6 8.6+/-0.5 1.83 0.718 ..."). Si leggono
   solo sotto un'intestazione riconosciuta che nomina la statistica e il p
   ("... F(2, 9) p value"); senza intestazione nessuna riga e interpretata.
3. **Gruppi etichettati**: sequenze "A: m+/-s B: m+/-s (p = x)", anche con piu
   colonne impilate ("A: .. A: .. B: .. B: .. (p=..) (p=..)"), accoppiate per
   posizione solo se ogni etichetta compare lo stesso numero di volte dei p.

Un numero spezzato dall'estrazione ("512. 07") o una sequenza non
accoppiabile diventa un avviso di lettura: niente viene riparato.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from ntruth.forensics.descriptives import (
    Dispersion,
    GroupSummary,
    StatisticKind,
    integer_scale_cue,
    parse_reported,
)
from ntruth.forensics.reported_statistics import ReportedTest, find_reported_tests
from ntruth.parsers.base import RawTable

_PM = r"(?:\N{PLUS-MINUS SIGN}|\+/-|\+-)"
_NUM = r"[-\N{MINUS SIGN}]?\d+(?:[.,]\d+)?"
_PNUM = r"(?:\d(?:[.,]\d+)?\s*[eE][-\N{MINUS SIGN}]?\d+|0?[.,]\d+|1(?:[.,]0+)?|0)"
_REL = r"(?:<=|>=|[<>=\N{LESS-THAN OR EQUAL TO}\N{GREATER-THAN OR EQUAL TO}])"
_MEAN_SPREAD = re.compile(rf"(?P<m>{_NUM})\s*{_PM}\s*(?P<s>\d+(?:[.,]\d+)?)(?P<pct>\s*%)?")
_MEAN_SPREAD_CELL = re.compile(
    rf"^\s*(?P<m>{_NUM})\s*{_PM}\s*(?P<s>\d+(?:[.,]\d+)?)\s*%?\s*"
    r"(?:\(\s*n\s*=\s*(?P<n>\d+)\s*\))?\s*[*\N{DAGGER}\N{DOUBLE DAGGER}a-d]?\s*$"
)
_MS_INLINE = rf"{_NUM}\s*{_PM}\s*\d+(?:[.,]\d+)?(?:\s*%)?"
#: Numero spezzato in due dall'estrazione prima di un +/- ("512. 07+/-9.4").
_BROKEN_NUMBER = re.compile(rf"\d+[.,]\s+\d+\s*{_PM}")

#: Testo che finisce con cifre e separatore decimale: la media dopo e un frammento.
_BROKEN_BEFORE = re.compile(r"\d[.,]\s*$")

#: Massimo di gruppi in una riga di tabella.
MAX_ROW_GROUPS = 8

_DISPERSION_SEM = re.compile(
    rf"(?:{_PM}|\bplus\s+or\s+minus)\s*(?:the\s+)?(?:s\.?\s?e\.?\s?m\.?|sem|s\.?e\.?(?![a-z])|"
    r"standard\s+errors?(?:\s+of\s+(?:the\s+)?means?)?)|\bstandard\s+errors?\s+of\s+(?:the\s+)?means?\b",
    re.IGNORECASE,
)
_DISPERSION_SD = re.compile(
    rf"(?:{_PM}|\bplus\s+or\s+minus)\s*(?:the\s+)?(?:s\.?d\.?(?![a-z])|standard\s+deviations?)|"
    r"\bstandard\s+deviations?\b",
    re.IGNORECASE,
)
_TEST_T = re.compile(
    r"\b(?:unpaired\s+|independent[- ]samples?\s+|two[- ]samples?\s+|student'?s?\s+)?t[- ]?tests?\b|"
    r"\bstudent'?s?\s+t\b|\bwelch\b",
    re.IGNORECASE,
)
_TEST_ANOVA1 = re.compile(
    r"\bone[- ]?way\s+(?:analysis\s+of\s+variance|anova)\b|\boneway\s+anova\b", re.IGNORECASE
)
#: Test i cui p non si ricalcolano da medie e dispersioni di gruppi indipendenti.
_TEST_EXCLUDED = re.compile(
    r"mann[- ]?whitney|wilcoxon|kruskal|non[- ]?parametric|\btwo[- ]?way\b|\bthree[- ]?way\b|"
    r"\bfactorial\b|repeated[- ]measures?|mixed[- ]effects?|mixed\s+models?|\bancova\b|"
    r"\bfriedman\b|\bdunn'?s?\b|\bpaired\s+(?:samples?\s+)?t\b|\blinear\s+models?\b|"
    r"\bregression\b|\bgee\b",
    re.IGNORECASE,
)
_N_PER_GROUP = re.compile(
    r"\b[nN]\s*=\s*(?P<n>\d+)\s*(?:per\s+group|/\s*group|in\s+each\s+group|each\s+group|"
    r"(?:mice|rats|animals|dams|litters|subjects|participants)\s+per\s+group)\b",
)
_N_RANGE_PER_GROUP = re.compile(
    r"\b[nN]\s*=\s*\d+\s*[-\N{EN DASH}]\s*\d+\s*(?:per\s+group|/\s*group)", re.IGNORECASE
)
_N_IN_HEADER = re.compile(r"\(\s*[nN]\s*=\s*(?P<n>\d+)\s*\)|\b[nN]\s*=\s*(?P<n2>\d+)\b")

_STAT_HEADER = re.compile(
    r"^(?P<kind>t|F|\N{GREEK SMALL LETTER CHI}\s*2|\N{GREEK SMALL LETTER CHI}\N{SUPERSCRIPT TWO}|"
    r"chi[- ]?(?:square[d]?|2)|r|z)\s*"
    r"(?:\(\s*(?P<df1>\d+(?:[.,]\d+)?)\s*(?:[,;/]\s*(?P<df2>\d+(?:[.,]\d+)?))?\s*\))?"
    r"(?:\s*[- ]?(?:values?|statistics?|ratio|stat))?\s*$",
    re.IGNORECASE,
)
_DF_HEADER = re.compile(
    r"^(?:d\.?\s?f\.?|degrees?\s+of\s+freedom)\s*(?P<which>1|2)?$", re.IGNORECASE
)
_P_HEADER = re.compile(
    r"^(?:p|p[- ]?values?|p[- ]?val\.?|sig\.?|significance|"
    r"(?:p|sig\.?)\s*\((?:two|2)[- ]?(?:tailed|sided)\))$",
    re.IGNORECASE,
)
_N_HEADER = re.compile(r"^(?:n|sample\s+size|n\s+per\s+group)$", re.IGNORECASE)
_P_CELL = re.compile(
    rf"^\s*(?P<rel>{_REL})?\s*(?P<p>{_PNUM})\s*[*\N{{DAGGER}}\N{{DOUBLE DAGGER}}]*\s*$"
)
_DF_CELL = re.compile(r"^\s*(?P<df1>\d+(?:[.,]\d+)?)\s*(?:[,;/]\s*(?P<df2>\d+(?:[.,]\d+)?))?\s*$")
_NUM_CELL = re.compile(rf"^\s*(?P<v>{_NUM})\s*[*\N{{DAGGER}}\N{{DOUBLE DAGGER}}]*\s*$")
_FORMULA_MARK = re.compile(r"^'(?=[-+=@])")

#: Intestazione di una tabella appiattita: nomina statistica (facoltativa) e p in fondo.
_FLAT_HEADER = re.compile(
    r"(?:(?<![\w.])(?P<kind>[tF])\s*(?:\(\s*(?P<df1>\d+)\s*(?:,\s*(?P<df2>\d+))?\s*\))?\s+)?"
    r"\bp[- ]?values?\b",
)
_HEADER_DISPERSION = re.compile(
    rf"\bmeans?\s*{_PM}\s*(?P<label>s\.?e\.?m\.?|sem|s\.?e\.?|s\.?d\.?)(?![a-z])", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class SummaryRow:
    """Riga con gruppi (media +/- dispersione) e, se riportati, statistica e p."""

    label: str
    groups: tuple[GroupSummary, ...]
    statistic_kind: StatisticKind | None
    statistic: str | None
    df1: int | None
    df2: int | None
    p_relation: str | None
    p_value: str | None
    excerpt: str
    row: int | None = None
    origin: str = "table_text"
    dispersion_hint: Dispersion | None = None
    percent_values: bool = False
    #: Statistica e p gia controllati come test della tabella (niente doppio conteggio).
    statistic_checked: bool = False

    @property
    def integer_cue(self) -> str | None:
        return integer_scale_cue(self.label)


@dataclass(frozen=True, slots=True)
class TableTest:
    """Statistica letta da una tabella strutturata, con riga e colonna."""

    test: ReportedTest
    row: int
    column: str | None
    origin: str
    df_missing: bool = False


@dataclass(slots=True)
class TableReading:
    tests: list[TableTest] = field(default_factory=list)
    rows: list[SummaryRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ contesto


def dispersion_in(text: str) -> Dispersion | bool | None:
    """Etichetta della dispersione nel testo: "SD", "SEM", None se assente, False se entrambe."""

    sem = bool(_DISPERSION_SEM.search(text))
    sd = bool(_DISPERSION_SD.search(text))
    if sem and sd:
        return False
    if sem:
        return "SEM"
    if sd:
        return "SD"
    return None


@dataclass(frozen=True, slots=True)
class DeclaredTest:
    """Test dichiarato nel contesto: ricalcolabile da medie oppure no."""

    recomputable: bool
    family: str | None
    reason: str
    #: Test ricalcolabili ed esclusi nominati insieme: quale valga non e chiaro.
    ambiguous: bool = False


def declared_test(text: str) -> DeclaredTest | None:
    """Test nominato nel testo; None se il testo non ne nomina."""

    excluded = _TEST_EXCLUDED.search(text)
    t_test = _TEST_T.search(text)
    anova = _TEST_ANOVA1.search(text)
    recomputable = t_test or anova
    if excluded and recomputable is not None:
        return DeclaredTest(
            False,
            None,
            f"test diversi nominati ({recomputable.group(0)}, {excluded.group(0)}): "
            "quale valga non è chiaro",
            ambiguous=True,
        )
    if excluded:
        return DeclaredTest(False, None, f"test non ricalcolabile da medie ({excluded.group(0)})")
    if anova and t_test:
        return DeclaredTest(True, "t_or_one_way_anova", "t e ANOVA a una via")
    if anova:
        return DeclaredTest(True, "one_way_anova", "ANOVA a una via")
    if t_test:
        return DeclaredTest(True, "two_group_t", "test t")
    return None


def n_per_group_in(text: str) -> int | None:
    """n per gruppo dichiarato esplicitamente ("n = 8 per group"); None se assente o ambiguo."""

    if _N_RANGE_PER_GROUP.search(text):
        return None
    values = {int(match.group("n")) for match in _N_PER_GROUP.finditer(text)}
    return values.pop() if len(values) == 1 else None


# ------------------------------------------------------------------ tabelle strutturate


def _clean(cell: str | None) -> str:
    text = (cell or "").strip()
    return _FORMULA_MARK.sub("", text)


def _group_from_cell(label: str, cell: str, header_n: int | None) -> GroupSummary | None:
    match = _MEAN_SPREAD_CELL.match(_clean(cell))
    if match is None:
        return None
    try:
        mean = parse_reported(match.group("m"))
        spread = parse_reported(match.group("s"))
    except ValueError:
        return None
    n = int(match.group("n")) if match.group("n") else header_n
    return GroupSummary(label, mean, spread, n)


def _header_n(header: str) -> int | None:
    match = _N_IN_HEADER.search(header)
    if match is None:
        return None
    return int(match.group("n") or match.group("n2"))


def _canonical_test(
    kind: str, statistic: str, df1: str | None, df2: str | None, relation: str, p_value: str
) -> ReportedTest | None:
    """Forma canonica "F(2, 27) = 4.35, p = .023" letta dal lettore del testo."""

    kind_token = {"t": "t", "f": "F", "r": "r", "z": "z"}.get(kind.lower(), "chi2")
    if kind_token == "z":
        text = f"z = {statistic}, p {relation} {p_value}"
    elif kind_token == "F":
        if df1 is None or df2 is None:
            return None
        text = f"F({df1}, {df2}) = {statistic}, p {relation} {p_value}"
    else:
        if df1 is None:
            return None
        text = f"{kind_token}({df1}) = {statistic}, p {relation} {p_value}"
    found = find_reported_tests(text)
    return found[0] if len(found) == 1 else None


def _subheader(row: dict[str, str], columns: list[str]) -> bool:
    """Riga di sotto-intestazione: nessuna cifra, con etichette di dispersione o di test."""

    cells = [_clean(row.get(column)) for column in columns]
    if any(re.search(r"\d", cell) and not _STAT_HEADER.match(cell) for cell in cells if cell):
        return False
    joined = " ".join(cells)
    return bool(
        _HEADER_DISPERSION.search(joined)
        or any(_STAT_HEADER.match(cell) or _P_HEADER.match(cell) for cell in cells if cell)
    )


def read_table(table: RawTable, *, context: str = "") -> TableReading:
    """Statistiche e righe di gruppi di una tabella strutturata."""

    reading = TableReading()
    columns = list(table.columns)
    rows = [dict(row) for row in table.rows]
    if not columns or not rows:
        return reading
    headers = {column: column for column in columns}
    start = 0
    # Le sotto-intestazioni ("mean +/- SEM", "F", "p value") completano il titolo.
    while start < len(rows) and start < 2 and _subheader(rows[start], columns):
        for column in columns:
            extra = _clean(rows[start].get(column))
            if extra:
                headers[column] = f"{headers[column]} {extra}".strip()
        start += 1

    def role(column: str) -> str | None:
        for candidate in _header_candidates(headers[column], headers):
            if _P_HEADER.match(candidate):
                return "p"
            if _DF_HEADER.match(candidate):
                return "df"
            if _N_HEADER.match(candidate):
                return "n"
            if _STAT_HEADER.match(candidate):
                return "stat"
        return None

    roles = {column: role(column) for column in columns}
    stat_columns = [c for c in columns if roles[c] == "stat"]
    p_columns = [c for c in columns if roles[c] == "p"]
    df_columns = [c for c in columns if roles[c] == "df"]
    n_columns = [c for c in columns if roles[c] == "n"]
    data = rows[start:]
    group_columns = [
        c
        for c in columns
        if roles[c] is None
        and sum(bool(_MEAN_SPREAD_CELL.match(_clean(r.get(c)))) for r in data)
        >= max(1, (sum(bool(_clean(r.get(c))) for r in data) + 1) // 2)
    ]
    label_columns = [c for c in columns if c not in group_columns and roles[c] is None]
    dispersion = _table_dispersion(" ".join(headers[c] for c in group_columns) + " " + context)
    seen_cells: set[tuple[int, str]] = set()

    for index, row in enumerate(data, start=start):
        # 1. statistica e p nella stessa cella
        cell_tests: list[ReportedTest] = []
        for column in columns:
            cell = _clean(row.get(column))
            if not cell or _MEAN_SPREAD_CELL.match(cell):
                continue
            for test in find_reported_tests(cell):
                reading.tests.append(TableTest(test, index, column, "table_cell"))
                seen_cells.add((index, column))
                cell_tests.append(test)
        label = " ".join(_clean(row.get(c)) for c in label_columns if _clean(row.get(c))).strip()
        # 2. colonne separate
        stat_value = p_value = relation = None
        kind = None
        df1 = df2 = None
        for column in stat_columns:
            if (index, column) in seen_cells:
                continue
            match = _NUM_CELL.match(_clean(row.get(column)))
            header = next(
                (
                    found
                    for candidate in _header_candidates(headers[column], headers)
                    if (found := _STAT_HEADER.match(candidate))
                ),
                None,
            )
            if match and header:
                stat_value, kind = match.group("v"), header.group("kind")
                df1, df2 = header.group("df1"), header.group("df2")
                break
        for column in p_columns:
            match = _P_CELL.match(_clean(row.get(column)))
            if match:
                p_value, relation = match.group("p"), _relation(match.group("rel"))
                break
        for column in df_columns:
            match = _DF_CELL.match(_clean(row.get(column)))
            if match:
                which = next(
                    (
                        found
                        for candidate in _header_candidates(headers[column], headers)
                        if (found := _DF_HEADER.match(candidate))
                    ),
                    None,
                )
                if which and which.group("which") == "2":
                    df2 = match.group("df1")
                elif match.group("df2"):
                    df1, df2 = match.group("df1"), match.group("df2")
                elif kind is not None and kind.upper() == "F" and df1 is not None:
                    df2 = match.group("df1")
                else:
                    df1 = match.group("df1")
        row_n = None
        for column in n_columns:
            match = re.match(r"^\s*(\d+)\s*$", _clean(row.get(column)))
            if match:
                row_n = int(match.group(1))
        groups = tuple(
            group
            for column in group_columns
            if (
                group := _group_from_cell(
                    _column_label(column), row.get(column, ""), _header_n(headers[column]) or row_n
                )
            )
            is not None
        )
        checked = False
        if stat_value is not None and kind is not None and p_value is not None:
            canonical = _canonical_test(kind, stat_value, df1, df2, relation or "=", p_value)
            if canonical is not None:
                reading.tests.append(TableTest(canonical, index, None, "table_columns"))
                checked = True
            elif kind.upper() in ("F", "T") and len(groups) < 2:
                reading.warnings.append(
                    f"{table.name}, riga {index + 1}: {kind} = {stat_value} senza gradi di "
                    "libertà, non verificabile"
                )
        elif stat_value is None and len(cell_tests) == 1 and cell_tests[0].kind in ("t", "F"):
            # Statistica e p nella stessa cella: valgono anche per la riga dei gruppi.
            from_cell = _row_values_from_test(cell_tests[0])
            if from_cell is not None:
                kind, stat_value, df1, df2, relation, p_value = from_cell
                checked = True
        if len(groups) >= 2:
            stat_kind: StatisticKind | None = None
            if kind is not None and kind.upper() == "F":
                stat_kind = "F"
            elif kind is not None and kind.lower() == "t":
                stat_kind = "t"
            reading.rows.append(
                SummaryRow(
                    label=label,
                    groups=groups,
                    statistic_kind=stat_kind,
                    statistic=stat_value if stat_kind else None,
                    df1=_int_or_none(df1) if stat_kind else None,
                    df2=_int_or_none(df2) if stat_kind else None,
                    p_relation=relation,
                    p_value=p_value,
                    excerpt=" | ".join(_clean(row.get(c)) for c in columns),
                    row=index,
                    origin="table",
                    dispersion_hint=dispersion,
                    percent_values=any("%" in _clean(row.get(c)) for c in group_columns),
                    statistic_checked=checked,
                )
            )
    return reading


def _row_values_from_test(
    test: ReportedTest,
) -> tuple[str, str, str | None, str | None, str, str] | None:
    """Statistica, gradi di liberta e p di un test letto in cella, come testo della riga."""

    if test.p_value is None or test.p_decimals is None:
        return None
    p_text = f"{test.p_value:.{test.p_decimals}f}"
    stat_text = f"{abs(test.statistic):.{test.statistic_decimals}f}"
    try:
        same_p = abs(parse_reported(p_text).value - test.p_value) < 1e-12
    except ValueError:
        return None
    if not same_p:
        return None

    def as_text(value: float | None) -> str | None:
        return None if value is None else f"{value:g}"

    return (
        test.kind,
        stat_text,
        as_text(test.df1),
        as_text(test.df2),
        test.p_relation or "=",
        p_text,
    )


def _header_candidates(header: str, headers: dict[str, str]) -> list[str]:
    """Titolo intero e sue code di 1-3 parole ("Vehicle mean +/- SEM", "One-way ANOVA F").

    Il suffisso " (2)" dei titoli duplicati resi univoci cade solo se il titolo
    base esiste: "t (18)" resta una statistica con i suoi gradi di liberta.
    """

    base = re.sub(r"\s+\(\d+\)$", "", header).strip()
    if base != header and base in headers.values():
        header = base
    words = header.split()
    return [header] + [" ".join(words[-size:]) for size in (1, 2, 3) if len(words) > size]


def _table_dispersion(text: str) -> Dispersion | None:
    found = dispersion_in(text)
    return found if isinstance(found, str) else None


def _column_label(column: str) -> str:
    label = re.sub(r"\s*\(\s*[nN]\s*=\s*\d+\s*\)", "", column)
    label = _HEADER_DISPERSION.sub("", label).strip()
    return label or column


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        number = float(value.replace(",", "."))
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def _relation(raw: str | None) -> str:
    if not raw:
        return "="
    return {"\N{LESS-THAN OR EQUAL TO}": "<=", "\N{GREATER-THAN OR EQUAL TO}": ">="}.get(
        raw.strip(), raw.strip()
    )


# ------------------------------------------------------------------ righe appiattite


@dataclass(frozen=True, slots=True)
class FlatHeader:
    """Intestazione di una tabella appiattita."""

    kind: StatisticKind | None
    df1: int | None
    df2: int | None
    groups: int | None
    labels: tuple[str, ...]
    dispersion: Dispersion | None
    text: str


def flat_header(text: str) -> FlatHeader | None:
    """Intestazione "A B C mean+/-SEM mean+/-SEM mean+/-SEM F(2, 9) p value", se c'e."""

    match = None
    for candidate in _FLAT_HEADER.finditer(text):
        match = candidate
    if match is None:
        return None
    # L'intestazione e corta e non e una frase: niente punto fermo prima del p.
    prefix = text[: match.start()]
    labels_found = list(_HEADER_DISPERSION.finditer(prefix))
    if not labels_found and match.group("kind") is None:
        return None
    if len(text.split()) > 40:
        return None
    kinds: set[Dispersion] = {
        "SEM" if label.group("label").lower().replace(".", "").startswith("se") else "SD"
        for label in labels_found
    }
    dispersion: Dispersion | None = kinds.pop() if len(kinds) == 1 else None
    groups = len(labels_found) or None
    labels: tuple[str, ...] = ()
    if labels_found:
        names = _TEST_ANOVA1.sub(" ", prefix[: labels_found[0].start()])
        names = re.sub(r"\b(?:anova|t[- ]?test|mean|group|groups)\b", " ", names, flags=re.I)
        tokens = names.split()
        if groups and len(tokens) == groups:
            labels = tuple(tokens)
    kind = match.group("kind")
    return FlatHeader(
        kind="F" if kind == "F" else ("t" if kind == "t" else None),
        df1=int(match.group("df1")) if match.group("df1") else None,
        df2=int(match.group("df2")) if match.group("df2") else None,
        groups=groups,
        labels=labels,
        dispersion=dispersion,
        text=text,
    )


def read_flat_rows(text: str, header: FlatHeader) -> tuple[list[SummaryRow], list[str]]:
    """Righe "etichetta m+/-s ... [statistica] p" sotto un'intestazione riconosciuta."""

    warnings: list[str] = []
    minimum = 2
    stat_part = r"(?P<stat>\d+(?:[.,]\d+)?)\s+" if header.kind else ""
    pattern = re.compile(
        rf"(?P<cells>(?:{_MS_INLINE}\s+){{{minimum},{MAX_ROW_GROUPS}}}){stat_part}"
        rf"(?P<rel>{_REL}\s*)?(?P<p>{_PNUM})[*\N{{DAGGER}}]*(?=\s|$)"
    )
    rows: list[SummaryRow] = []
    cursor = 0
    for match in pattern.finditer(text):
        before = text[cursor : match.start()]
        label = _row_label(before)
        cursor = match.end()
        cells = list(_MEAN_SPREAD.finditer(match.group("cells")))
        if _BROKEN_BEFORE.search(before) and cells and cells[0].group("m").isdigit():
            # "512. 07 +/- 9.4": la prima media e la coda di un numero spezzato.
            warnings.append(
                f"riga '{_short(label)}': numero spezzato dall'estrazione prima della prima "
                "media, non letta"
            )
            continue
        if header.groups is not None and len(cells) != header.groups:
            warnings.append(
                f"riga '{_short(label)}': {len(cells)} gruppi contro {header.groups} "
                "nell'intestazione, non letta"
            )
            continue
        try:
            groups = tuple(
                GroupSummary(
                    header.labels[i] if header.labels else f"gruppo {i + 1}",
                    parse_reported(cell.group("m")),
                    parse_reported(cell.group("s")),
                )
                for i, cell in enumerate(cells)
            )
        except ValueError as exc:
            warnings.append(f"riga '{_short(label)}': {exc}")
            continue
        df1, df2 = header.df1, header.df2
        if header.kind == "F" and df1 is not None and df1 != len(groups) - 1:
            warnings.append(
                f"riga '{_short(label)}': df1 = {df1} non corrisponde a {len(groups)} gruppi"
            )
            df1 = df2 = None
        rows.append(
            SummaryRow(
                label=label,
                groups=groups,
                statistic_kind=header.kind,
                statistic=match.group("stat") if header.kind else None,
                df1=df1,
                df2=df2,
                p_relation=_relation(match.group("rel")),
                p_value=match.group("p"),
                excerpt=match.group(0).strip(),
                origin="table_text",
                dispersion_hint=header.dispersion,
                percent_values="%" in match.group("cells"),
            )
        )
    remainder = text[cursor:]
    if _MEAN_SPREAD.search(remainder) and _BROKEN_NUMBER.search(text):
        warnings.append("numero spezzato dall'estrazione in una riga di tabella: riga non letta")
    return rows, warnings


#: Valori di una riga senza gruppi (es. "0 0 41.7 - -") prima dell'etichetta successiva.
_LEFTOVER_VALUES = re.compile(
    r"(?:(?:^|\s+)(?:[-\N{EN DASH}\N{EM DASH}]|\d+(?:[.,]\d+)?%?)){2,}\s+"
)


def _row_label(text: str) -> str:
    """Etichetta di riga: l'ultimo tratto di testo dopo eventuali valori di una riga non letta."""

    return _LEFTOVER_VALUES.split(text.strip(" ;,"))[-1].strip(" ;,")


# ------------------------------------------------------------------ gruppi etichettati

_LABELLED = re.compile(
    rf"(?P<label>[A-Za-z][\w+/.\-]*(?:[ \t]+[\w+/.\-]+){{0,2}}?)\s*:\s*"
    rf"(?P<m>{_NUM})\s*{_PM}\s*(?P<s>\d+(?:[.,]\d+)?)(?P<pct>\s*%)?"
)
_P_TOKEN = re.compile(
    rf"\(\s*[pP]\s*(?P<rel>{_REL})\s*(?P<p>{_PNUM})\s*\)\s*[*\N{{DAGGER}}]*|"
    rf"(?<![\w.])[pP]\s*(?P<rel2>{_REL})\s*(?P<p2>{_PNUM})(?![\d.])\s*[*\N{{DAGGER}}]*"
)
_TRIVIAL_GAP = re.compile(r"^[\s*,;\-\N{EN DASH}\N{DAGGER}]*(?:\b(?:vs\.?|versus|and)\b)?[\s*,;]*$")


def read_labelled_runs(text: str) -> tuple[list[SummaryRow], list[str]]:
    """Sequenze "A: m+/-s B: m+/-s (p = x)", anche con piu colonne impilate."""

    tokens: list[tuple[str, re.Match[str]]] = [("lab", m) for m in _LABELLED.finditer(text)]
    tokens += [("p", m) for m in _P_TOKEN.finditer(text)]
    tokens.sort(key=lambda item: item[1].start())
    runs: list[list[tuple[str, re.Match[str]]]] = []
    current: list[tuple[str, re.Match[str]]] = []
    for kind, match in tokens:
        if current:
            gap = text[current[-1][1].end() : match.start()]
            restart = (kind == "lab" and current[-1][0] == "p") or not _TRIVIAL_GAP.match(gap)
            if restart:
                runs.append(current)
                current = []
        if kind == "p" and not current:
            continue  # p senza gruppi prima: prosa
        current.append((kind, match))
    if current:
        runs.append(current)

    rows: list[SummaryRow] = []
    warnings: list[str] = []
    for run in runs:
        labs = [m for kind, m in run if kind == "lab"]
        ps = [m for kind, m in run if kind == "p"]
        if not ps or len(labs) < 2:
            continue
        excerpt = text[run[0][1].start() : run[-1][1].end()]
        names = _group_names(labs)
        if names is None:
            warnings.append(f"gruppi etichettati non accoppiabili ai p: '{_short(excerpt)}'")
            continue
        distinct = list(dict.fromkeys(names))
        per_label = len(names) // len(distinct)
        if per_label != len(ps):
            warnings.append(
                f"{len(ps)} p per {per_label} colonne di gruppi: '{_short(excerpt)}', non letta"
            )
            continue
        occurrences: dict[str, list[re.Match[str]]] = {name: [] for name in distinct}
        for name, match in zip(names, labs, strict=True):
            occurrences[name].append(match)
        first_words = labs[0].group("label").split()
        prefix = " ".join(first_words[: len(first_words) - len(names[0].split())])
        row_label = " ".join(
            part for part in (_preceding_label(text, run[0][1].start()), prefix) if part
        )
        for column, p_match in enumerate(ps):
            try:
                groups = tuple(
                    GroupSummary(
                        name,
                        parse_reported(occurrences[name][column].group("m")),
                        parse_reported(occurrences[name][column].group("s")),
                    )
                    for name in distinct
                )
            except ValueError as exc:
                warnings.append(f"'{_short(excerpt)}': {exc}")
                continue
            relation = p_match.group("rel") or p_match.group("rel2")
            value = p_match.group("p") or p_match.group("p2")
            rows.append(
                SummaryRow(
                    label=(
                        f"{row_label} (colonna {column + 1})".strip() if len(ps) > 1 else row_label
                    ),
                    groups=groups,
                    statistic_kind=None,
                    statistic=None,
                    df1=None,
                    df2=None,
                    p_relation=_relation(relation),
                    p_value=value,
                    excerpt=excerpt.strip(),
                    origin="labelled_groups",
                    percent_values=any(occurrences[name][column].group("pct") for name in distinct),
                )
            )
    if _BROKEN_NUMBER.search(text) and _LABELLED.search(text):
        warnings.append("numero spezzato dall'estrazione vicino a un gruppo etichettato")
    return rows, warnings


def _group_names(labs: list[re.Match[str]]) -> list[str] | None:
    """Nomi dei gruppi: il suffisso piu corto (1-3 parole) che li ripartisce in parti uguali."""

    words = [match.group("label").split() for match in labs]
    for size in (1, 2, 3):
        names = [" ".join(w[-size:]) for w in words]
        counts = Counter(names)
        if len(counts) >= 2 and len(set(counts.values())) == 1:
            return names
    return None


def _preceding_label(text: str, start: int) -> str:
    before = text[max(0, start - 80) : start]
    before = re.split(r"[.;)]\s+|\(\s*p\s*[=<>][^)]*\)", before)[-1]
    return before.strip(" ,;-")


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


__all__ = [
    "MAX_ROW_GROUPS",
    "DeclaredTest",
    "FlatHeader",
    "SummaryRow",
    "TableReading",
    "TableTest",
    "declared_test",
    "dispersion_in",
    "flat_header",
    "n_per_group_in",
    "read_flat_rows",
    "read_labelled_runs",
    "read_table",
]
