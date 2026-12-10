"""Ricostruzione del testo PDF dal layout: colonne, paragrafi e intestazioni.

pypdf restituisce righe senza separazione fra paragrafi e senza stile: su 120
PDF preclinici reali ogni articolo diventava un'unica sezione, trattata come
Methods per ripiego, con Introduzione, Discussione e Bibliografia comprese
(misura del 2026-09-29, `docs/pdf-layout.md`).

Qui le parole di pdfplumber, con coordinate e font, diventano:

1. righe per colonna, con le colonne ricavate dai bordi sinistri allineati;
2. ordine di lettura a bande (colonna sinistra, poi destra, fra due elementi a
   tutta larghezza);
3. testatine e piedi ripetuti rimossi, filigrane e note di margine scartate;
4. paragrafi separati da spazio verticale, rientro, riga corta finale, cambio
   di corpo;
5. intestazioni riconosciute dallo stile (grassetto, corpo maggiore, maiuscolo)
   o dal vocabolario delle sezioni, con livelli coerenti per l'ereditarieta del
   ruolo; intestazioni in linea ("Animals. Male mice ...") separate dal testo.

Tutto e deterministico e lavora solo su dizionari di parole: i test non
richiedono PDF reali.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from statistics import median
from typing import Any

from ntruth.parsers.base import RawBlock
from ntruth.parsers.sections import classify_heading, normalize_heading
from ntruth.schemas.document import SectionRole

_BOLD_FONT = re.compile(
    r"(bold|black|heavy|semibold|demibold|extrabold|ultrabold|cmbx|cmb\d|sfbx|"
    r"[.\-_,]b$|[.\-_,]bd$|-bdmt$)",
    re.IGNORECASE,
)
_ITALIC_FONT = re.compile(
    r"(italic|oblique|cmti|cmsl|sfti|[.\-_,]i$|[.\-_,]it$|-itmt$|-ital)",
    re.IGNORECASE,
)
_CAPTION_START = re.compile(
    r"^(?:supplement(?:ary|al)\s+)?(?:fig(?:ure)?s?|tab(?:le)?|scheme|plate)\.?\s*"
    r"(?:s?\d+|[ivxlc]+\b)",
    re.IGNORECASE,
)
#: Punteggiatura dopo l'etichetta di una didascalia ("Fig. 3.", "Figure 3:", "FIGURE 3 |").
#: Un trattino dopo la lettera del pannello e un intervallo ("Figure 1A-1C").
_CAPTION_LABEL_END = re.compile(
    r"^[a-z]?\s*(?:[.:|](?=\s|$)|[\N{EM DASH}\N{EN DASH}]\s*(?=[A-Z][a-z]))", re.IGNORECASE
)
_NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+){0,4})\.?\s*(?:\|\s*)?(?=[A-Za-z])")
_SENTENCE_END = (".", "!", "?", ":")
_ONLY_NUMBER = re.compile(r"^[\divxlcIVXLC\s.\-\N{EN DASH}|/]+$")
_DIGITS = re.compile(r"\d+")
_NON_LETTERS = re.compile(r"[^a-z]+")
_DOI_LINE = re.compile(
    r"^(?:doi\s*:?\s*|https?://(?:dx\.)?doi\.org/)10\.\d{4,}/\S+$", re.IGNORECASE
)
_PUBLISHER = re.compile(r"\b(?:inc|ltd|llc|gmbh|plc)\.?$", re.IGNORECASE)
#: Diciture editoriali dei margini: copyright, DOI, indirizzi web, date di ricezione.
_BOILERPLATE = re.compile(
    r"(\N{COPYRIGHT SIGN}|\bcopyright\b|\bdoi\s*:|doi\.org|https?://|www\.|\bissn\b|"
    r"creative\s*commons|all\s+rights\s+reserved|\breceived\b.*\baccepted\b|"
    r"published\s+online|downloaded\s+from)",
    re.IGNORECASE,
)
_EXPONENT = re.compile(r"[-\N{MINUS SIGN}\N{EN DASH}]?\d{1,3}")
_SPACED = re.compile(r"^(?:\w {1,2}){2,}\w$")
#: Righe senza lettere ne cifre (barre, filetti, simboli isolati di impaginazione).
_DECORATION = re.compile(r"^[^\w]{1,3}$")
#: Etichetta iniziale di un titolo: numero ("2.1", "II.") e/o barra ("2 | METHODS").
_HEADING_LABEL = re.compile(r"^(?:(?:\d+(?:\.\d+){0,4}\.?|[IVX]+\.)\s*)?(?:\|\s*)?")

#: Massimo di parole per un'intestazione su riga propria.
_MAX_HEADING_WORDS = 14
#: Massimo di parole per un'intestazione in linea ("Animals. Mice were ...").
_MAX_RUN_IN_WORDS = 10
#: Livello delle intestazioni in linea: sempre sotto ogni intestazione a blocco.
RUN_IN_LEVEL = 6

#: Ruoli delle grandi sezioni che fissano lo stile di primo livello.
_MAJOR_ROLES = frozenset(
    {
        SectionRole.ABSTRACT,
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
        SectionRole.RESULTS,
        SectionRole.DISCUSSION,
        SectionRole.REFERENCES,
    }
)


@dataclass(slots=True, frozen=True)
class Word:
    """Parola con coordinate di pagina (origine in alto a sinistra) e stile."""

    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    bold: bool = False
    italic: bool = False


@dataclass(slots=True, frozen=True)
class PageWords:
    number: int
    width: float
    height: float
    words: tuple[Word, ...]


@dataclass(slots=True)
class _Line:
    """Riga di una colonna; gli attributi derivati sono calcolati una volta."""

    page: int
    column: int  # -1 = a tutta larghezza
    words: list[Word]
    #: Indici delle parole che aprono un frammento separato da spazio ampio.
    fragment_starts: tuple[int, ...] = (0,)
    col_x0: float = 0.0
    col_x1: float = 0.0
    text: str = ""
    x0: float = 0.0
    x1: float = 0.0
    top: float = 0.0
    bottom: float = 0.0
    size: float = 0.0
    bold: bool = False
    italic: bool = False

    def __post_init__(self) -> None:
        self.text = " ".join(word.text for word in self.words)
        self.x0 = self.words[0].x0
        self.x1 = max(word.x1 for word in self.words)
        self.top = min(word.top for word in self.words)
        self.bottom = max(word.bottom for word in self.words)
        weights: Counter[float] = Counter()
        letters = bold = italic = 0
        for word in self.words:
            weights[round(word.size, 1)] += len(word.text)
            count = _letters(word.text)
            letters += count
            bold += count if word.bold else 0
            italic += count if word.italic else 0
        self.size = weights.most_common(1)[0][0]
        self.bold = letters > 0 and bold >= 0.8 * letters
        self.italic = letters > 0 and italic >= 0.8 * letters


def _line(page: int, column: int, parts: list[list[Word]]) -> _Line:
    words = [word for part in parts for word in part]
    starts: list[int] = []
    count = 0
    for part in parts:
        starts.append(count)
        count += len(part)
    return _Line(page, column, words, tuple(starts))


@dataclass(slots=True)
class LayoutResult:
    blocks: list[RawBlock] = field(default_factory=list)
    multi_column_pages: list[int] = field(default_factory=list)
    removed_repeated_lines: int = 0


def _letters(text: str) -> int:
    return len(text) if text.isalpha() else sum(ch.isalpha() for ch in text)


def font_style(fontname: str) -> tuple[bool, bool]:
    """Grassetto e corsivo dal nome del font, senza il prefisso di subset."""

    base = fontname.split("+", 1)[-1]
    return bool(_BOLD_FONT.search(base)), bool(_ITALIC_FONT.search(base))


def words_from_pdfplumber(page: Any, number: int) -> PageWords:
    """Adatta le parole di una pagina pdfplumber, scartando testo ruotato."""

    raw = page.extract_words(
        x_tolerance_ratio=0.15,
        y_tolerance=2,
        keep_blank_chars=False,
        use_text_flow=False,
        extra_attrs=["fontname", "size", "upright"],
    )
    words: list[Word] = []
    for item in raw:
        text = str(item.get("text", "")).strip()
        if not text or not item.get("upright", True):
            continue
        bold, italic = font_style(str(item.get("fontname", "")))
        word = Word(
            text=text,
            x0=float(item["x0"]),
            x1=float(item["x1"]),
            top=float(item["top"]),
            bottom=float(item["bottom"]),
            size=float(item.get("size", 0.0)),
            bold=bold,
            italic=italic,
        )
        merged = _merge_adjacent(words[-1], word) if words else None
        if merged is not None:
            words[-1] = merged
        else:
            words.append(word)
    return PageWords(number, float(page.width), float(page.height), tuple(words))


def _merge_adjacent(previous: Word, word: Word) -> Word | None:
    """Riunisce le parole spezzate dal cambio di corpo senza spazio fra loro.

    pdfplumber separa i caratteri di corpo diverso: il maiuscoletto diventa
    "I NTRODUCTION" e l'esponente di "10^4" una parola a parte, letta come "10 4".
    Stessa linea di base e distanza nulla: maiuscoletto riunito. Cifre rialzate e
    piu piccole dopo "10": esponente scritto con "^", come nel testo del silver.
    """

    gap = word.x0 - previous.x1
    if gap > 0.12 * max(previous.size, word.size) or gap < -0.5 * word.size:
        return None
    same_baseline = abs(word.bottom - previous.bottom) <= 0.2 * max(previous.size, word.size)
    if same_baseline:
        text = previous.text + word.text
    elif (
        previous.text.endswith("10")
        and _EXPONENT.fullmatch(word.text)
        and word.size < 0.85 * previous.size
        and word.bottom < previous.bottom - 0.15 * previous.size
    ):
        text = previous.text + "^" + word.text
    else:
        return None
    heavier = previous if len(previous.text) >= len(word.text) else word
    return Word(
        text=text,
        x0=previous.x0,
        x1=max(previous.x1, word.x1),
        top=min(previous.top, word.top),
        bottom=max(previous.bottom, word.bottom),
        size=heavier.size,
        bold=previous.bold and word.bold,
        italic=previous.italic and word.italic,
    )


def rotated_page_words(text: str, number: int, size: float = 10.0) -> PageWords:
    """Pagina ruotata (tabella in orizzontale) come righe di testo senza stile.

    Le coordinate sono sintetiche: una riga per riga di pypdf, allineata a
    sinistra. Il contenuto entra nel flusso nell'ordine delle pagine invece di
    sparire con il testo non verticale.
    """

    words: list[Word] = []
    lines = [line for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        top = 40.0 + index * 1.2 * size
        cursor = 40.0
        for token in line.split():
            width = 0.5 * size * len(token)
            words.append(Word(token, cursor, cursor + width, top, top + size, size))
            cursor += width + 0.3 * size
    height = 80.0 + 1.2 * size * max(1, len(lines))
    return PageWords(number, 612.0, height, tuple(words))


def reconstruct(pages: list[PageWords]) -> LayoutResult:
    """Blocchi in ordine di lettura da parole con coordinate."""

    result = LayoutResult()
    body = _body_size(pages)
    if body is None:
        return result
    kept = [_filter_page(page, body) for page in pages]
    fragments = [_page_fragments(page, body) for page in kept]
    document_columns = _document_columns(kept, fragments, body)
    page_lines: list[list[_Line]] = []
    for page, page_fragments in zip(kept, fragments, strict=True):
        lines, multi = _page_lines(page, page_fragments, body, document_columns)
        if multi:
            result.multi_column_pages.append(page.number)
        page_lines.append(lines)
    page_lines, removed = _drop_running_heads(page_lines, pages, body)
    result.removed_repeated_lines = removed
    stream = [line for lines in page_lines for line in lines]
    if not stream:
        return result
    result.blocks = _blocks(stream, body)
    return result


# --- dimensioni e filtri -------------------------------------------------------


def _body_size(pages: list[PageWords]) -> float | None:
    weights: Counter[float] = Counter()
    for page in pages:
        for word in page.words:
            weights[round(word.size, 1)] += len(word.text)
    if not weights:
        return None
    return weights.most_common(1)[0][0]


def _texty(size: float, body: float) -> bool:
    """Corpo da testo corrente: alcune riviste usano corpi diversi per sezione."""

    return 0.75 * body <= size <= 1.35 * body


def _filter_page(page: PageWords, body: float) -> PageWords:
    """Scarta filigrane minuscole e testo nei margini esterni al blocco di testo.

    Nel margine restano le parole in grassetto o in corpo maggiore: i
    manoscritti degli autori (NIH, PMC) spostano "Results" e i sottotitoli a
    sinistra del testo, e il filtro li cancellava come note di margine.
    """

    floor = max(4.0, 0.5 * body)
    words = [word for word in page.words if word.size >= floor]
    body_words = [word for word in words if _texty(word.size, body)]
    if len(body_words) >= 40:
        lefts = sorted(word.x0 for word in body_words)
        rights = sorted(word.x1 for word in body_words)
        lo = lefts[int(0.02 * (len(lefts) - 1))] - 1.5 * body
        hi = rights[int(0.98 * (len(rights) - 1))] + 1.5 * body
        words = [
            word
            for word in words
            if (word.x1 >= lo and word.x0 <= hi)
            or (word.x0 >= lo - 8 * body and (word.bold or word.size >= body + 0.9))
        ]
    return PageWords(page.number, page.width, page.height, tuple(words))


# --- righe e colonne -------------------------------------------------------------


def _rows(words: tuple[Word, ...]) -> list[list[Word]]:
    """Raggruppa le parole in righe per centro verticale."""

    rows: list[list[Word]] = []
    centers: list[float] = []
    for word in sorted(words, key=lambda item: (item.top, item.x0)):
        center = (word.top + word.bottom) / 2
        tolerance = 0.45 * max(word.size, 1.0)
        for index in range(len(rows) - 1, max(-1, len(rows) - 4), -1):
            if abs(centers[index] - center) <= tolerance:
                rows[index].append(word)
                count = len(rows[index])
                centers[index] = (centers[index] * (count - 1) + center) / count
                break
        else:
            rows.append([word])
            centers.append(center)
    order = sorted(range(len(rows)), key=lambda index: centers[index])
    ordered = _attach_scripts([rows[index] for index in order])
    for row in ordered:
        row.sort(key=lambda item: item.x0)
    return ordered


def _attach_scripts(rows: list[list[Word]]) -> list[list[Word]]:
    """Apici e pedici rimasti su una riga propria tornano nella riga del testo.

    Le citazioni in apice ("stroke.^15,16,18") e i pedici ("Pde6b_rd10") hanno il
    centro spostato oltre la tolleranza: diventavano righe a parte che
    spezzavano la frase in due paragrafi e lasciavano numeri isolati nel testo.
    Ogni parola della riga deve toccare una parola piu grande accanto, alla sua
    altezza: una testatina in corpo minore sopra un titolo resta separata.
    """

    out: list[list[Word]] = []
    for index, row in enumerate(rows):
        neighbours = [out[-1]] if out else []
        if index + 1 < len(rows):
            neighbours.append(rows[index + 1])
        host = next((other for other in neighbours if _scripts_of(row, other)), None)
        if host is None:
            out.append(row)
        else:
            host.extend(row)
    return out


def _scripts_of(row: list[Word], other: list[Word]) -> bool:
    for word in row:
        center = (word.top + word.bottom) / 2
        if not any(
            word.size <= 0.8 * host.size
            and host.top <= center <= host.bottom
            and (
                -1.0 <= word.x0 - host.x1 <= 0.5 * host.size
                or -1.0 <= host.x0 - word.x1 <= 0.5 * host.size
            )
            for host in other
        ):
            return False
    return True


def _fragments(row: list[Word], body: float) -> list[list[Word]]:
    """Spezza una riga dove lo spazio orizzontale supera quello fra parole."""

    gap_limit = 0.8 * body
    parts: list[list[Word]] = [[row[0]]]
    for word in row[1:]:
        if word.x0 - parts[-1][-1].x1 > gap_limit:
            parts.append([word])
        else:
            parts[-1].append(word)
    return parts


def _start_counts(fragments: list[list[Word]], body: float) -> Counter[int]:
    starts: Counter[int] = Counter()
    for fragment in fragments:
        if len(fragment) >= 3 and _texty(fragment[0].size, body):
            starts[round(fragment[0].x0 / 3)] += 1
    return starts


def _column_candidates(starts: Counter[int], width: float, minimum: int) -> list[float]:
    """Posizioni di inizio riga ricorrenti lontano dal margine sinistro."""

    if not starts:
        return []
    leftmost = min(starts) * 3
    candidates: list[tuple[float, int]] = []
    for key, count in sorted(starts.items()):
        x = key * 3
        near = count + starts.get(key - 1, 0) + starts.get(key + 1, 0)
        if near < minimum or starts.get(key - 1, 0) > count or starts.get(key + 1, 0) > count:
            continue
        if x - leftmost < 0.2 * width or x > 0.85 * width:
            continue
        if candidates and x - candidates[-1][0] < 8:
            if count > candidates[-1][1]:
                candidates[-1] = (float(x), count)
            continue
        candidates.append((float(x), count))
    return [x for x, _ in candidates]


def _page_fragments(page: PageWords, body: float) -> list[list[list[Word]]]:
    return [_fragments(row, body) for row in _rows(page.words)] if page.words else []


def _document_columns(
    pages: list[PageWords], fragments: list[list[list[list[Word]]]], body: float
) -> list[float]:
    """Colonne ricorrenti nel documento, per le pagine con poco testo (figure)."""

    widths = Counter(round(page.width) for page in pages)
    if not widths:
        return []
    width = float(widths.most_common(1)[0][0])
    starts: Counter[int] = Counter()
    for page, rows in zip(pages, fragments, strict=True):
        if round(page.width) == round(width):
            starts.update(_start_counts([fragment for row in rows for fragment in row], body))
    return _column_candidates(starts, width, minimum=10)


def _x1(fragment: list[Word]) -> float:
    return max(word.x1 for word in fragment)


def _active_boundaries(
    row_fragments: list[list[list[Word]]], candidates: list[float], width: float
) -> list[frozenset[float]]:
    """Per ogni riga, i bordi di colonna validi nella sua regione della pagina.

    Un bordo e valido in una sequenza di righe che non lo attraversano, se in
    quella sequenza almeno due righe larghe cominciano sul bordo e almeno due
    finiscono prima. Cosi una prima pagina con "article info" stretto e abstract
    largo, sopra due colonne uguali, ha regioni con bordi diversi; le tabelle,
    fatte di celle strette, non creano colonne.
    """

    wide = 0.2 * width
    active: list[set[float]] = [set() for _ in row_fragments]
    for boundary in candidates:
        marks: list[tuple[bool, bool, bool]] = []
        for fragments in row_fragments:
            crossing = any(f[0].x0 < boundary - 3 and _x1(f) > boundary + 3 for f in fragments)
            begins = any(
                abs(f[0].x0 - boundary) <= 4 and _x1(f) - f[0].x0 >= wide for f in fragments
            )
            before = any(_x1(f) <= boundary - 2 and _x1(f) - f[0].x0 >= wide / 2 for f in fragments)
            marks.append((crossing, begins, before))
        index = 0
        while index < len(marks):
            if marks[index][0]:
                index += 1
                continue
            end = index
            while end < len(marks) and not marks[end][0]:
                end += 1
            run = range(index, end)
            if sum(marks[k][1] for k in run) >= 2 and sum(marks[k][2] for k in run) >= 2:
                for k in run:
                    active[k].add(boundary)
            index = end
    return [frozenset(item) for item in active]


def _page_lines(
    page: PageWords,
    row_fragments: list[list[list[Word]]],
    body: float,
    document_columns: list[float],
) -> tuple[list[_Line], bool]:
    if not row_fragments:
        return [], False
    flat = [fragment for fragments in row_fragments for fragment in fragments]
    candidates = sorted(
        set(_column_candidates(_start_counts(flat, body), page.width, minimum=3))
        | set(document_columns)
    )
    active = _active_boundaries(row_fragments, candidates, page.width)

    # Ordine di lettura a bande: righe consecutive con gli stessi bordi attivi
    # formano una banda letta colonna per colonna; una riga senza bordi (titolo,
    # abstract a tutta larghezza, figura) chiude la banda.
    out: list[_Line] = []
    band: list[_Line] = []
    band_key: frozenset[float] | None = None
    band_index = 0

    def flush() -> None:
        out.extend(sorted(band, key=lambda line: (line.column, line.top)))
        band.clear()

    for fragments, boundaries in zip(row_fragments, active, strict=True):
        if not boundaries:
            flush()
            band_key = None
            out.extend(
                _line(page.number, -1, parts) for parts in _split_side_heading(fragments, body)
            )
            continue
        if boundaries != band_key:
            flush()
            band_key = boundaries
            band_index += 1
        per_column: dict[int, list[list[Word]]] = defaultdict(list)
        for fragment in fragments:
            column = sum(1 for boundary in boundaries if fragment[0].x0 >= boundary - 4)
            per_column[band_index * 10 + column].append(fragment)
        band.extend(_line(page.number, column, parts) for column, parts in per_column.items())
    flush()
    _set_column_bounds(out)
    return out, any(active)


def _split_side_heading(fragments: list[list[Word]], body: float) -> list[list[list[Word]]]:
    """Titoli affiancati in colonne non riconosciute ("ABSTRACT" | "ARTICLE HISTORY").

    Se il primo frammento, staccato dal resto, e esattamente un titolo di sezione,
    diventa una riga propria: unito agli altri non era piu un titolo e il sommario
    restava senza intestazione.
    """

    if len(fragments) < 2 or fragments[1][0].x0 - _x1(fragments[0]) <= 2 * body:
        return [fragments]
    first = " ".join(word.text for word in fragments[0])
    if _vocabulary_role(_strip_number(first)) is None:
        return [fragments]
    return [[fragments[0]], fragments[1:]]


def _set_column_bounds(lines: list[_Line]) -> None:
    by_column: dict[int, list[_Line]] = defaultdict(list)
    for line in lines:
        by_column[line.column].append(line)
    for column_lines in by_column.values():
        lefts = sorted(line.x0 for line in column_lines)
        rights = sorted(line.x1 for line in column_lines)
        x0 = lefts[int(0.1 * (len(lefts) - 1))]
        x1 = rights[int(0.9 * (len(rights) - 1))]
        for line in column_lines:
            line.col_x0 = x0
            line.col_x1 = x1


def _drop_running_heads(
    page_lines: list[list[_Line]], pages: list[PageWords], body: float
) -> tuple[list[list[_Line]], int]:
    """Rimuove testatine, piedi, numeri di pagina e diciture editoriali nei margini.

    Una testatina si riconosce dalle lettere, non da cifre e punteggiatura: le
    pagine pari e dispari ("292 R.F. Schinazi / Antiviral Research") e l'OCR
    ("R,F. Schinazi") cambiano solo quelle. Copyright, DOI e indirizzi web in
    corpo minore o staccati dal testo cadono anche se compaiono una volta sola
    (piede della prima pagina): spezzavano la frase fra due pagine.
    """

    heights = {page.number: page.height for page in pages}

    def marginal(line: _Line) -> bool:
        height = heights.get(line.page, 0.0)
        return height > 0 and (line.top < 0.1 * height or line.bottom > 0.92 * height)

    def footer_zone(line: _Line) -> bool:
        # Piedi ripetuti un po' piu in alto (NIH: "Author manuscript; available
        # in PMC ..." a 0.90 dell'altezza): valgono solo se ripetuti.
        height = heights.get(line.page, 0.0)
        return height > 0 and line.bottom > 0.88 * height

    def key(line: _Line) -> str:
        letters = _NON_LETTERS.sub("", line.text.lower())
        return letters or _DIGITS.sub("#", line.text).replace(" ", "")

    seen: Counter[str] = Counter()
    for lines in page_lines:
        seen.update({key(line) for line in lines if marginal(line) or footer_zone(line)})
    threshold = max(3, int(0.3 * len(page_lines))) if len(page_lines) >= 3 else None
    removed = 0
    out: list[list[_Line]] = []
    for lines in page_lines:
        kept: list[_Line] = []
        for index, line in enumerate(lines):
            if _DECORATION.match(line.text) or _DOI_LINE.match(line.text):
                # Righe di sola decorazione o di solo DOI ("doi:10.1371/...g001"
                # in coda alle legende PLoS) spezzano il testo che le circonda.
                removed += 1
                continue
            if (
                footer_zone(line)
                and not marginal(line)
                and threshold is not None
                and seen[key(line)] >= threshold
                and len(key(line)) >= 12
            ):
                removed += 1
                continue
            if marginal(line) and (
                (threshold is not None and seen[key(line)] >= threshold)
                or _ONLY_NUMBER.match(line.text) is not None
                or (_BOILERPLATE.search(line.text) and _set_apart(lines, index, body))
            ):
                removed += 1
                continue
            kept.append(line)
        out.append(kept)
    return out, removed


def _set_apart(lines: list[_Line], index: int, body: float) -> bool:
    """Riga in corpo minore o separata da spazio dalle righe che si sovrappongono."""

    line = lines[index]
    if line.size <= body - 0.4:
        return True
    gaps = [
        max(other.top - line.bottom, line.top - other.bottom)
        for position, other in enumerate(lines)
        if position != index and other.x0 < line.x1 and line.x0 < other.x1
    ]
    return not gaps or min(gaps) > 1.5 * body


# --- intestazioni e paragrafi ------------------------------------------------------


def _is_caps(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 4 and sum(ch.isupper() for ch in letters) / len(letters) >= 0.9


def _style(line: _Line, body: float) -> tuple[float, bool, bool, bool]:
    size = round(line.size * 2) / 2
    return size, _is_caps(line.text), line.bold, line.italic


def _emphasis(style: tuple[float, bool, bool, bool]) -> tuple[float, int, int, int]:
    size, caps, bold, italic = style
    return size, int(caps), int(bold), -int(italic)


def _vocabulary_role(text: str) -> SectionRole | None:
    """Ruolo di un titolo che e il termine di sezione, non una frase che lo contiene."""

    normalized = normalize_heading(text)
    if not normalized or len(normalized.split()) > 6:
        return None
    # Un titolo non contiene frasi: "Statistical Analysis. Data were ..." e un
    # titolo in linea seguito dal testo, non un titolo su riga propria.
    if re.search(r"[.:;]\s+\S", normalized):
        return None
    # "Methods 53(1):55-63" e una voce di bibliografia, non un titolo.
    if any(ch.isdigit() or ch in "():;,/" for ch in normalized):
        return None
    first = next((ch for ch in normalized if ch.isalpha()), "")
    if first.islower() and not _SPACED.match(_strip_number(text)):
        return None
    role, confidence, _ = classify_heading(text)
    if role is SectionRole.OTHER or confidence < 0.9:
        return None
    return role


def _heading_candidate(line: _Line, body: float) -> bool:
    text = line.text.strip()
    words = text.split()
    if not words or len(words) > _MAX_HEADING_WORDS or len(text) > 160:
        return False
    if _CAPTION_START.match(text) or _ONLY_NUMBER.match(text):
        return False
    # Piu cifre e simboli che lettere: DOI, codici, righe di tabella ("1385/ENDO:29:2").
    visible = [ch for ch in _strip_number(text) if not ch.isspace()]
    if visible and sum(ch.isalpha() for ch in visible) < 0.5 * len(visible):
        return False
    # Diciture editoriali ("(c) 2010 WILEY-LISS, INC.") non sono titoli.
    if _BOILERPLATE.search(text) or _PUBLISHER.search(text):
        return False
    # Parentesi sbilanciate: coda o pezzo di una frase ("CA, USA).").
    if text.count("(") != text.count(")") or text.count("[") != text.count("]"):
        return False
    vocabulary_line = _vocabulary_role(_strip_number(text)) is not None
    # Solo l'etichetta iniziale ("2", "2.1 |") puo stare in un frammento a parte:
    # piu frammenti indicano righe di tabella o testo a colonne affiancate. Un
    # titolo del vocabolario a lettere larghe (scansioni) resta un titolo; due
    # titoli affiancati a distanza ("ABSTRACT" e "ARTICLE HISTORY") no.
    widely_spaced = vocabulary_line and all(
        line.words[start].x0 - line.words[start - 1].x1 < 2 * body
        for start in line.fragment_starts[1:]
    )
    for start in line.fragment_starts[1:]:
        label = " ".join(word.text for word in line.words[:start])
        if (
            not widely_spaced
            and _HEADING_LABEL.fullmatch(label + " ") is None
            and not re.fullmatch(r"[\d.|IVX\s]+", label)
        ):
            return False
    if text.endswith((",", ";")) or sum(ch.isalpha() for ch in text) < 3:
        return False
    # Una riga che comincia in minuscolo continua una frase (tranne i titoli a
    # lettere spaziate, "a b s t r a c t").
    label_free = _strip_number(text)
    first = next((ch for ch in label_free if ch.isalpha()), "")
    if (
        first.islower()
        and not _SPACED.match(label_free)
        and not (_emphasized(line, body) and _vocabulary_role(label_free.capitalize()))
    ):
        # Tranne un titolo di sezione tutto minuscolo ma in grassetto o in corpo
        # maggiore ("data analyses", "statistical analysis").
        return False
    emphasized = _emphasized(line, body)
    numbered = _NUMBERED_HEADING.match(text) is not None
    vocabulary = vocabulary_line and len(words) <= 8
    if text.endswith(".") and not (numbered or vocabulary) and len(words) > 6:
        return False
    if emphasized:
        return True
    short = line.col_x1 - line.x1 > 3 * body
    # "1. Introduction" in tondo (Elsevier), anche da solo nella sua banda,
    # dove la colonna coincide con la riga e "corta" non si misura.
    if vocabulary and (short or len(words) <= 5):
        return True
    return numbered and short and len(words) <= 10 and not text.endswith(".")


def _emphasized(line: _Line, body: float) -> bool:
    return line.bold or line.size >= body + 0.9 or _is_caps(line.text)


def _strip_number(text: str) -> str:
    return _HEADING_LABEL.sub("", text).strip()


def _blocks(stream: list[_Line], body: float) -> list[RawBlock]:
    gaps: list[float] = []
    for previous, line in pairwise(stream):
        same_flow = previous.page == line.page and previous.column == line.column
        if same_flow and abs(previous.size - body) <= 0.6 and abs(line.size - body) <= 0.6:
            gap = line.top - previous.bottom
            if 0 <= gap <= 2 * body:
                gaps.append(gap)
    leading = median(gaps) if gaps else 0.3 * body

    candidates = [_heading_candidate(line, body) for line in stream]
    headings = _heading_lines(stream, candidates, body, leading)

    levels = _levels(stream, headings, body)
    units = _arrange_captions(_units(stream, headings, body, leading), body, leading)
    blocks: list[RawBlock] = []
    for unit in units:
        if unit.heading:
            text = _join([line.text for line in unit.lines])
            blocks.append(
                RawBlock(
                    kind="heading",
                    text=text,
                    level=levels[id(unit.lines[0])],
                    page=unit.lines[0].page,
                )
            )
        else:
            blocks.extend(_paragraph_blocks(unit.lines, caption=unit.caption))
    return blocks


@dataclass(slots=True)
class _Unit:
    """Titolo o paragrafo come sequenza di righe, prima di diventare blocco."""

    heading: bool
    lines: list[_Line]
    caption: bool = False


def _units(stream: list[_Line], headings: list[bool], body: float, leading: float) -> list[_Unit]:
    units: list[_Unit] = []
    for index, line in enumerate(stream):
        last = units[-1] if units else None
        if headings[index]:
            if (
                last is not None
                and last.heading
                and _continues_heading(last.lines[-1], line, body, leading)
            ):
                last.lines.append(line)
            else:
                units.append(_Unit(True, [line]))
            continue
        if (
            last is not None
            and not last.heading
            and not _breaks(last.lines[-1], line, body, leading)
            and not (
                _CAPTION_START.match(last.lines[0].text) and _ends_caption(last.lines[-1], line)
            )
        ):
            last.lines.append(line)
        else:
            units.append(_Unit(False, [line]))
    for unit in units:
        unit.caption = not unit.heading and _caption_like(unit.lines, body)
    return units


def _ends_caption(previous: _Line, line: _Line) -> bool:
    """Confine di una didascalia: pagina, corpo o colonna cambiano.

    Senza questo limite una didascalia in corpo 7.5 a fondo pagina inglobava il
    testo dei Metodi in corpo 8 della pagina dopo.
    """

    if previous.page != line.page or abs(previous.size - line.size) >= 0.4:
        return True
    ended = previous.text.rstrip().endswith(_SENTENCE_END)
    if previous.column != line.column:
        # Da tutta larghezza a colonna (o viceversa) riprende il testo corrente;
        # fra due colonne la didascalia continua solo a frase aperta.
        return ended or -1 in (previous.column, line.column)
    return ended and line.text[:1].islower()


def _caption_like(lines: list[_Line], body: float) -> bool:
    """Didascalia vera, non un paragrafo che comincia citando una figura.

    "Fig. 3. Effect of ...", "FIGURE 3 | ...", "Table 1" in grassetto o in corpo
    minore sono didascalie; "Figure 3 shows that ..." in tondo e testo corrente.
    """

    first = lines[0]
    match = _CAPTION_START.match(first.text)
    if match is None:
        return False
    rest = first.text[match.end() :]
    if not rest.strip() or _CAPTION_LABEL_END.match(rest):
        return True
    # Dopo l'etichetta (e la lettera del pannello) il titolo comincia in maiuscolo:
    # "Figure 1 The percentage ..." si, "Figure 4C represents ..." no, anche
    # quando la rivista mette in grassetto i rimandi alle figure nel testo.
    title = re.sub(r"^[A-Za-z]?\s+", "", rest, count=1)
    if not title[:1].isupper():
        return False
    label_words = len(match.group(0).split())
    if all(word.bold for word in first.words[:label_words]):
        return True
    if first.words[0].text.isupper() and len(first.words[0].text) >= 3:
        return True
    return first.size <= body - 0.5


def _arrange_captions(units: list[_Unit], body: float, leading: float) -> list[_Unit]:
    """Didascalie complete e fuori dalle frasi del testo corrente.

    - L'etichetta su riga propria ("Fig. 1") si unisce al testo della didascalia.
    - Una didascalia in corpo minore continua nei paragrafi successivi dello
      stesso corpo, attaccati sotto di essa ("(A) ...", "(B) ...").
    - Una figura fra due pagine o colonne spezza la frase del testo corrente: la
      frase si ricompone e la didascalia, con il testo interno alla figura, viene
      dopo. Su 444 articoli di sviluppo 1.672 didascalie su 2.711 interrompevano
      una frase ("between the contusion-only (9.9 mm3) and dural allo-" | "Fig. 6"
      | "graft (6.8 mm3) groups (p = 0.101)").
    """

    merged: list[_Unit] = []
    for unit in units:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.caption
            and not unit.heading
            and not unit.caption
            and (
                (_label_only(previous) and previous.lines[-1].page == unit.lines[0].page)
                or _legend_continues(previous, unit, body, leading)
            )
        ):
            previous.lines.extend(unit.lines)
            continue
        merged.append(unit)

    out: list[_Unit] = []
    held: list[_Unit] = []
    for unit in merged:
        if held:
            if unit.caption or (
                _figure_text(unit) and unit.lines[0].page == held[-1].lines[-1].page
            ):
                held.append(unit)
                continue
            anchor = out[-1]
            if _continues_after_figure(anchor, unit):
                anchor.lines.extend(unit.lines)
                if not _open_sentence(anchor):
                    out.extend(held)
                    held = []
                continue
            out.extend(held)
            held = []
            out.append(unit)
            continue
        if unit.caption:
            start = len(out)
            while (
                start > 0
                and _figure_text(out[start - 1])
                and out[start - 1].lines[0].page == unit.lines[0].page
            ):
                start -= 1
            if start > 0 and _open_sentence(out[start - 1]):
                held = [*out[start:], unit]
                del out[start:]
                continue
        out.append(unit)
    out.extend(held)
    return out


def _label_only(unit: _Unit) -> bool:
    text = _join([line.text for line in unit.lines])
    match = _CAPTION_START.match(text)
    return match is not None and not text[match.end() :].strip(" .:|\N{EM DASH}\N{EN DASH}")


def _legend_continues(caption: _Unit, unit: _Unit, body: float, leading: float) -> bool:
    last, first = caption.lines[-1], unit.lines[0]
    return (
        first.page == last.page
        and first.column == last.column
        and last.size <= body - 0.5
        and abs(first.size - last.size) <= 0.2
        and -0.5 * body <= first.top - last.bottom <= leading + 0.6 * body
        and _CAPTION_START.match(first.text) is None
    )


def _open_sentence(unit: _Unit) -> bool:
    """Paragrafo interrotto a fine colonna: ultima riga piena e frase non chiusa."""

    if unit.heading or unit.caption:
        return False
    last = unit.lines[-1]
    if last.text.rstrip().endswith(_SENTENCE_END):
        return False
    return last.col_x1 - last.x1 <= 2.5 * last.size


def _figure_text(unit: _Unit) -> bool:
    """Etichette interne a una figura o celle di tabella: righe brevi senza frasi."""

    if unit.heading or unit.caption:
        return False
    if unit.lines[-1].text.rstrip().endswith(_SENTENCE_END):
        return False
    return all(len(line.words) <= 6 or len(line.fragment_starts) >= 3 for line in unit.lines)


def _continues_after_figure(anchor: _Unit, unit: _Unit) -> bool:
    if unit.heading or unit.caption or _figure_text(unit):
        return False
    return abs(unit.lines[0].size - anchor.lines[-1].size) <= 0.6


def _heading_lines(
    stream: list[_Line], candidates: list[bool], body: float, leading: float
) -> list[bool]:
    """Righe che formano un titolo: al massimo quattro righe dello stesso stile.

    Una riga enfatizzata e un titolo solo se sta da sola: dopo il gruppo cambia
    lo stile o c'e spazio verticale. Un paragrafo intero in grassetto non lo e,
    nemmeno nelle ultime righe. La seconda riga di un titolo puo cominciare in
    minuscolo ("2.3 Model of focal cerebral ischemia/" + "reperfusion").
    """

    def attached(previous: _Line, line: _Line) -> bool:
        return (
            previous.page == line.page
            and previous.column == line.column
            and _style(previous, body) == _style(line, body)
            and line.top - previous.bottom <= leading + 0.5 * body
        )

    headings = [False] * len(stream)
    index = 0
    while index < len(stream):
        if not candidates[index]:
            index += 1
            continue
        if index and _completes_sentence(stream[index - 1], stream[index], candidates[index - 1]):
            index += 1
            continue
        if not _emphasized(stream[index], body):
            # Titolo in tondo riconosciuto dal vocabolario o dalla numerazione, su
            # riga breve: e un titolo da solo, anche senza spazio attorno.
            headings[index] = True
            index += 1
            continue
        if _vocabulary_role(_strip_number(stream[index].text)) is not None:
            # "Results" e un titolo completo: la riga dopo, anche se nello stesso
            # stile, apre un altro titolo o il testo.
            headings[index] = True
            index += 1
            continue
        end = index + 1
        while end < len(stream) and attached(stream[end - 1], stream[end]):
            if candidates[end] and (
                _NUMBERED_HEADING.match(stream[end].text)
                or _vocabulary_role(stream[end].text) is not None
            ):
                break
            end += 1
        words = sum(len(line.text.split()) for line in stream[index:end])
        if end - index <= 4 and words <= 36:
            for position in range(index, end):
                headings[position] = True
        index = end
    return headings


def _completes_sentence(previous: _Line, line: _Line, previous_candidate: bool) -> bool:
    """La riga chiude una frase lasciata aperta dalla riga piena sopra di essa.

    "...(Molecular Devices, Sunnyvale," + "CA, USA)." oppure "... as described in"
    + "Methods." non sono titoli, anche se brevi, in maiuscolo o nel vocabolario.
    """

    if previous_candidate or previous.page != line.page or previous.column != line.column:
        return False
    if previous.text.rstrip().endswith(_SENTENCE_END):
        return False
    if previous.size != line.size or previous.bold != line.bold:
        return False
    return previous.col_x1 - previous.x1 <= 2.5 * previous.size


def _continues_heading(previous: _Line, line: _Line, body: float, leading: float) -> bool:
    if previous.page != line.page or previous.column != line.column:
        return False
    if _style(previous, body) != _style(line, body):
        return False
    if _NUMBERED_HEADING.match(line.text) or _vocabulary_role(line.text) is not None:
        return False
    # "Results" e un titolo completo: il sottotitolo sotto, anche nello stesso
    # stile, e un titolo a parte ("Results" + "ICH model preparation").
    if _vocabulary_role(_strip_number(previous.text)) is not None:
        return False
    return line.top - previous.bottom <= leading + 0.3 * body


def _levels(stream: list[_Line], headings: list[bool], body: float) -> dict[int, int]:
    styles: dict[int, tuple[float, bool, bool, bool]] = {}
    major: Counter[tuple[float, bool, bool, bool]] = Counter()
    for line, is_heading in zip(stream, headings, strict=True):
        if not is_heading:
            continue
        style = _style(line, body)
        styles[id(line)] = style
        role = _vocabulary_role(_strip_number(line.text))
        if role in _MAJOR_ROLES:
            major[style] += 1
    ranked = sorted(set(styles.values()), key=_emphasis, reverse=True)
    top = major.most_common(1)[0][0] if major else (ranked[0] if ranked else None)
    level_of: dict[tuple[float, bool, bool, bool], int] = {}
    below = 1
    for style in ranked:
        if top is not None and _emphasis(style) >= _emphasis(top):
            level_of[style] = 1
        else:
            below += 1
            level_of[style] = min(below, 5)
    levels: dict[int, int] = {}
    for line, is_heading in zip(stream, headings, strict=True):
        if not is_heading:
            continue
        numbered = _NUMBERED_HEADING.match(line.text)
        if numbered:
            levels[id(line)] = min(numbered.group(1).count(".") + 1, 5)
        elif _vocabulary_role(_strip_number(line.text)) in _MAJOR_ROLES:
            # "Materials and Methods" in corpo minore (Cell Death Differ.) resta
            # una grande sezione, non una sottosezione della Discussione.
            levels[id(line)] = 1
        else:
            levels[id(line)] = level_of[styles[id(line)]]
    return levels


def _breaks(previous: _Line, line: _Line, body: float, leading: float) -> bool:
    """Vero quando ``line`` apre un nuovo paragrafo."""

    text = line.text
    ended = previous.text.rstrip().endswith(_SENTENCE_END)
    starts_upper = text[:1].isupper() or text[:1].isdigit() or text[:1] in "([“\"'"
    if _CAPTION_START.match(text) and (ended or previous.size != line.size):
        return True
    if abs(previous.size - line.size) >= 1.0:
        return True
    if starts_upper:
        run_in = _run_in_heading(line)
        # "Statistical analysis. Data were ..." apre una sottosezione anche in
        # cima a una colonna senza rientro; un titolo del vocabolario anche dopo
        # un frammento isolato (un numero di citazione su riga propria).
        stray = len(previous.words) <= 2 and not previous.text.rstrip().endswith(",")
        if run_in is not None and (ended or (stray and _vocabulary_role(run_in[0]) is not None)):
            return True
    if previous.page != line.page or previous.column != line.column:
        # Il paragrafo continua fra colonne e pagine se la frase non e finita.
        return ended and starts_upper and _indented(line, body)
    gap = line.top - previous.bottom
    if gap > leading + 0.6 * body:
        return True
    if not ended or not starts_upper:
        return False
    if _indented(line, body) and not _indented(previous, body):
        return True
    return previous.col_x1 - previous.x1 > 2.5 * body


def _indented(line: _Line, body: float) -> bool:
    return line.x0 - line.col_x0 > 0.8 * body


def _paragraph_blocks(lines: list[_Line], *, caption: bool) -> list[RawBlock]:
    text = _join([line.text for line in lines])
    if not text:
        return []
    # Pagina della prima riga: un paragrafo che continua sulla pagina dopo (frase
    # aperta a fine colonna) resta attribuito alla pagina in cui comincia.
    page = lines[0].page
    if caption:
        return [RawBlock(kind="caption", text=text, page=page)]
    run_in = _run_in_heading(lines[0])
    if run_in is not None:
        heading, rest_start = run_in
        rest = _join(
            [" ".join(w.text for w in lines[0].words[rest_start:])]
            + [line.text for line in lines[1:]]
        )
        blocks = [RawBlock(kind="heading", text=heading, level=RUN_IN_LEVEL, page=page)]
        if rest:
            blocks.append(RawBlock(kind="paragraph", text=rest, page=page))
        return blocks
    return [RawBlock(kind="paragraph", text=text, page=page)]


def _run_in_heading(line: _Line) -> tuple[str, int] | None:
    """Intestazione in grassetto (o corsivo di sezione) all'inizio del paragrafo."""

    words = line.words
    if len(words) < 2:
        return None
    for style in ("bold", "italic"):
        count = 0
        while count < len(words) and getattr(words[count], style):
            count += 1
        if count == 0 or count == len(words) or count > _MAX_RUN_IN_WORDS:
            continue
        prefix = " ".join(word.text for word in words[:count])
        if not prefix.rstrip().endswith((".", ":", "\N{EM DASH}", "\N{EN DASH}")) and not (
            # "Statistical analysis The investigators were ...": titolo del
            # vocabolario in grassetto senza punteggiatura, testo in maiuscolo.
            style == "bold"
            and _vocabulary_role(prefix) in _RUN_IN_VOCABULARY
            and words[count].text[:1].isupper()
        ):
            continue
        label = prefix.rstrip(" .:\N{EM DASH}\N{EN DASH}")
        if _CAPTION_START.match(label) or len(label) < 3 or _LEGEND_NOTE.match(label):
            continue
        if style == "italic":
            # Solo titoli di sezione veri: in bibliografia le riviste sono in
            # corsivo ("Drug Des., Dev. Ther.") e l'indizio lessicale non basta.
            role, confidence, _ = classify_heading(label)
            if role is SectionRole.OTHER or confidence < 0.9:
                continue
        return label, count
    return _vocabulary_run_in(words) or _spaced_run_in(line)


def _spaced_run_in(line: _Line) -> tuple[str, int] | None:
    """ "Statistical Analysis    Results are presented as ...": separato da spazio."""

    if len(line.fragment_starts) < 2:
        return None
    count = line.fragment_starts[1]
    label = " ".join(word.text for word in line.words[:count]).rstrip(" .:")
    if _vocabulary_role(label) in _RUN_IN_VOCABULARY:
        return label, count
    return None


#: Note in coda alle legende ("Abbreviations: TEM, ..."): non aprono una sezione.
_LEGEND_NOTE = re.compile(r"^(abbreviations?|notes?|key)$", re.IGNORECASE)

#: Sottosezioni dei Metodi riconoscibili in linea anche senza grassetto.
_RUN_IN_VOCABULARY = frozenset(
    {SectionRole.STATISTICS, SectionRole.SAMPLE_DESCRIPTION, SectionRole.EXCLUSION}
)


def _vocabulary_run_in(words: list[Word]) -> tuple[str, int] | None:
    """ "Statistical Analysis. Data were ..." senza stile riconoscibile.

    Alcune riviste (ACS) usano un grassetto che il nome del font non dichiara,
    altre mettono in grassetto solo la prima parola: la frase iniziale che e
    esattamente un titolo di sottosezione dei Metodi basta.
    """

    # La numerazione iniziale ("2.10.") non chiude il titolo.
    first = 0
    while first < len(words) - 1 and _ONLY_NUMBER.match(words[first].text):
        first += 1
    for count in range(first + 1, min(len(words), first + _MAX_RUN_IN_WORDS + 1)):
        if not words[count - 1].text.endswith((".", ":")):
            continue
        label = " ".join(word.text for word in words[:count]).rstrip(" .:")
        role = _vocabulary_role(label)
        return (label, count) if role in _RUN_IN_VOCABULARY else None
    return None


def _join(parts: list[str]) -> str:
    """Unisce righe: sillabazione rimossa solo fra lettere minuscole."""

    out = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not out:
            out = part
        elif out.endswith("-") and len(out) >= 2 and out[-2].isalpha() and out[-2].islower():
            out = out[:-1] + part if part[:1].islower() else out + part
        elif out.endswith(("-", "/")):
            out += part
        else:
            out += " " + part
    return out
