"""Parser PDF testuale con estrazione tabelle (PRD FR-004, audit 2026-09-05).

L'OCR e solo un fallback esplicito e non e incluso nel core: un PDF senza testo
estraibile viene dichiarato `degraded` e le sue evidenze restano a bassa
confidenza. Le regole non possono generare alert critical basati solo su span
low-confidence (PRD 11.4).

Le tabelle vengono estratte da pdfplumber (deterministico, nessuna rete) quando
la dipendenza e installata; in sua assenza il testo resta disponibile con un
avviso esplicito, mai un fallimento silenzioso del dato tabellare.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ntruth.parsers.base import ParseFailure, RawBlock, RawDocument, RawTable
from ntruth.parsers.pdf_layout import (
    PageWords,
    reconstruct,
    rotated_page_words,
    words_from_pdfplumber,
)
from ntruth.parsers.sections import looks_like_heading
from ntruth.schemas.document import ParserStatus

# pypdf e pdfminer segnalano su stderr ogni irregolarita di sintassi dei PDF reali
# ("Multiple definitions in dictionary", colori non standard): rumore per chi usa
# la UI, mentre i problemi che toccano il testo sono gia avvisi del documento.
for _noisy in ("pypdf", "pdfminer"):
    logging.getLogger(_noisy).setLevel(logging.ERROR)

#: Sotto questa densita di caratteri per pagina il PDF e verosimilmente scansionato.
MIN_CHARS_PER_PAGE = 200

MAX_PDF_TABLES_PER_PAGE = 10
MAX_PDF_TABLE_ROWS = 2000
MAX_PDF_TABLE_COLUMNS = 128

#: Sotto questa parola per meta-pagina un gutter verticale non e significativo.
_MULTI_COLUMN_MIN_WORDS_PER_SIDE = 12
#: Numero minimo di rettangoli/linee per sospettare una griglia non estratta.
_MIN_GRID_EDGES = 8

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_MULTI_WS = re.compile(r"[ \t]+")


def _load_pdfplumber() -> Any:
    """Import differito di pdfplumber; None quando la dipendenza non c'e."""

    try:
        import pdfplumber
    except ImportError:
        return None
    return pdfplumber


class PdfParser:
    name = "pdf"

    def supports(self, path: Path, media_type: str) -> bool:
        return path.suffix.lower() == ".pdf"

    def parse(self, path: Path) -> RawDocument:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - dipendenza dichiarata
            raise ParseFailure(path, "pypdf non installato") from exc

        try:
            reader = PdfReader(str(path))
        except Exception as exc:
            raise ParseFailure(path, f"PDF illeggibile ({type(exc).__name__})") from exc

        doc = RawDocument(parser=self.name)
        if getattr(reader, "is_encrypted", False):
            doc.status = ParserStatus.FAILED
            doc.warnings.append("PDF cifrato: nessuna estrazione")
            return doc

        plumber = _load_pdfplumber()
        scan: _LayoutScan | None = None
        if plumber is None:
            doc.warnings.append("estrazione tabelle PDF non disponibile: pdfplumber non installato")
        else:
            scan = _extract_layout(plumber, path, reader, doc)

        layout = reconstruct(scan.pages) if scan is not None and scan.pages else None
        if layout is not None and layout.blocks and scan is not None:
            # Il conteggio dei glifi di pdfplumber sostituisce il testo di pypdf
            # nei controlli di densita: una sola lettura del PDF.
            page_chars = scan.char_counts
            fallback_text = ""
        else:
            pages_text = _pypdf_pages(reader, doc)
            page_chars = [len(text.strip()) for text in pages_text]
            fallback_text = "\n".join(pages_text)

        if not _declare_text_quality(doc, page_chars):
            return doc

        multi_column = sorted(
            set(scan.gutter_pages if scan else [])
            | set(layout.multi_column_pages if layout else [])
        )
        if multi_column:
            doc.warnings.append(
                f"pagine {_page_list(multi_column)}: layout a due colonne o piu; ordine di "
                "lettura ricostruito dalle coordinate, da verificare sulle evidenze"
            )
        if layout is not None and layout.blocks:
            doc.blocks.extend(layout.blocks)
        else:
            if plumber is not None:
                doc.warnings.append(
                    "layout PDF non ricostruito: testo per righe senza stile, "
                    "sezioni riconosciute solo dalle intestazioni testuali"
                )
            doc.blocks.extend(_text_blocks(fallback_text))

        if doc.is_empty and not doc.tables:
            doc.status = ParserStatus.FAILED
            doc.warnings.append("nessun blocco testuale ricostruito")
        return doc


def _pypdf_pages(reader: Any, doc: RawDocument) -> list[str]:
    pages_text: list[str] = []
    for index, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            doc.warnings.append(f"pagina {index + 1} non estratta ({type(exc).__name__})")
            text = ""
        pages_text.append(text)
    return pages_text


def _declare_text_quality(doc: RawDocument, page_chars: list[int]) -> bool:
    """Dichiara PDF scansionati, densita bassa e pagine vuote; False se non c'e testo."""

    total_chars = sum(page_chars)
    density = total_chars / max(len(page_chars), 1)
    if total_chars == 0:
        doc.status = ParserStatus.FAILED
        doc.tables.clear()
        doc.warnings.append(
            "nessun testo estraibile: PDF probabilmente scansionato, serve OCR esplicito"
        )
        return False
    if density < MIN_CHARS_PER_PAGE:
        doc.status = ParserStatus.DEGRADED
        doc.warnings.append(
            f"densita testuale bassa ({density:.0f} caratteri/pagina): "
            "estrazione incerta, evidenze a bassa confidenza"
        )
    # La densita media puo nascondere una singola pagina scansionata: ogni
    # pagina senza testo e dichiarata, mai interpretata come assenza di
    # contenuto scientifico (pagina bianca oppure immagine da ispezionare).
    empty_pages = [index + 1 for index, count in enumerate(page_chars) if count == 0]
    if empty_pages:
        listed = ", ".join(str(number) for number in empty_pages[:20])
        more = " ..." if len(empty_pages) > 20 else ""
        doc.warnings.append(
            f"pagine senza testo estraibile: {listed}{more} "
            f"({len(empty_pages)}/{len(page_chars)}); pagina bianca o scansione: "
            "ispezionare o eseguire OCR esplicito, il contenuto non e da ritenersi assente"
        )
        if doc.status is ParserStatus.OK:
            doc.status = ParserStatus.PARTIAL
    return True


def _text_blocks(joined: str) -> list[RawBlock]:
    """Blocchi dal solo testo di pypdf, quando il layout non e disponibile.

    pypdf non separa i paragrafi: oltre alle righe vuote, ogni riga breve che
    corrisponde a un'intestazione nota apre una sezione.
    """

    blocks: list[RawBlock] = []
    cleaned = _HYPHEN_BREAK.sub(r"\1\2", joined)
    for chunk in re.split(r"\n\s*\n", cleaned):
        buffer: list[str] = []
        for raw_line in chunk.split("\n"):
            line = _MULTI_WS.sub(" ", raw_line).strip()
            if not line:
                continue
            if len(line.split()) <= 12 and looks_like_heading(line):
                if buffer:
                    blocks.append(RawBlock(kind="paragraph", text=" ".join(buffer)))
                    buffer = []
                blocks.append(RawBlock(kind="heading", text=line, level=2))
            else:
                buffer.append(line)
        if buffer:
            blocks.append(RawBlock(kind="paragraph", text=" ".join(buffer)))
    return blocks


def _page_list(numbers: list[int]) -> str:
    listed = ", ".join(str(number) for number in numbers[:20])
    return listed + (" ..." if len(numbers) > 20 else "")


@dataclass(slots=True)
class _LayoutScan:
    pages: list[PageWords] = field(default_factory=list)
    char_counts: list[int] = field(default_factory=list)
    gutter_pages: list[int] = field(default_factory=list)


def _extract_layout(plumber: Any, path: Path, reader: Any, doc: RawDocument) -> _LayoutScan | None:
    """Una sola lettura con pdfplumber: parole con stile, tabelle e note di layout.

    Fallisce come avviso, mai come crash; ``None`` lascia il posto a pypdf.
    """

    scan = _LayoutScan()
    rotated: list[int] = []
    try:
        with plumber.open(str(path)) as pdf:
            for page_index, page in enumerate(pdf.pages, start=1):
                chars = page.chars
                scan.char_counts.append(sum(1 for char in chars if str(char["text"]).strip()))
                sideways = sum(1 for char in chars if not char.get("upright", True))
                if len(chars) >= 50 and sideways > 0.5 * len(chars):
                    # Tabelle in orizzontale: il testo ruotato resta, letto da pypdf.
                    rotated.append(page_index)
                    words = rotated_page_words(_pypdf_page_text(reader, page_index), page_index)
                else:
                    try:
                        words = words_from_pdfplumber(page, page_index)
                    except Exception as exc:
                        doc.warnings.append(
                            f"pagina {page_index}: layout non letto ({type(exc).__name__})"
                        )
                        words = PageWords(page_index, float(page.width), float(page.height), ())
                scan.pages.append(words)
                tables_found = _extract_page_tables(page, page_index, doc)
                if _multi_column_note(words):
                    scan.gutter_pages.append(page_index)
                grid_note = _unextracted_grid_note(page, page_index, tables_found)
                if grid_note:
                    doc.warnings.append(grid_note)
                # Libera la cache di caratteri e oggetti della pagina: su articoli
                # lunghi la memoria cresceva con il numero di pagine.
                page.flush_cache()
    except Exception as exc:
        doc.warnings.append(f"estrazione tabelle non riuscita ({type(exc).__name__})")
        return None
    if rotated:
        doc.warnings.append(
            f"pagine {_page_list(rotated)}: testo ruotato letto senza coordinate; "
            "verificare le tabelle in orizzontale"
        )
    return scan


def _pypdf_page_text(reader: Any, page_number: int) -> str:
    try:
        return str(reader.pages[page_number - 1].extract_text() or "")
    except Exception:
        return ""


def _extract_page_tables(page: Any, page_number: int, doc: RawDocument) -> int | None:
    """Tabelle della pagina nel documento; numero di griglie trovate o None se fallisce."""

    try:
        grids = page.extract_tables() or []
    except Exception as exc:
        doc.warnings.append(
            f"pagina {page_number}: estrazione tabelle fallita ({type(exc).__name__})"
        )
        return None
    if len(grids) > MAX_PDF_TABLES_PER_PAGE:
        doc.warnings.append(
            f"pagina {page_number}: oltre {MAX_PDF_TABLES_PER_PAGE} tabelle, "
            "le restanti sono ignorate"
        )
    for table_index, grid in enumerate(grids[:MAX_PDF_TABLES_PER_PAGE], start=1):
        table = _grid_to_table(grid, f"pdf-page-{page_number}-table-{table_index}")
        if table is None:
            continue
        if table.warnings:
            doc.warnings.extend(f"{table.name}: {warning}" for warning in table.warnings)
            if doc.status is ParserStatus.OK:
                doc.status = ParserStatus.PARTIAL
        doc.tables.append(table)
    return len(grids)


def _grid_to_table(grid: list[list[str | None]], name: str) -> RawTable | None:
    """Normalizza la griglia pdfplumber in RawTable; scarta i falsi positivi.

    I limiti di righe/colonne troncano l'output con un warning esplicito che
    riporta le dimensioni originali: una tabella parziale non deve sembrare
    completa (audit 2026-09-12, A09).
    """

    rows = [[("" if cell is None else str(cell)).strip() for cell in row] for row in grid if row]
    rows = [row for row in rows if any(row)]
    if len(rows) < 2 or max(len(row) for row in rows) < 2:
        return None
    original_width = max(len(row) for row in rows)
    original_data_rows = len(rows) - 1
    width = min(original_width, MAX_PDF_TABLE_COLUMNS)
    rows = [row[:width] + [""] * (width - len(row[:width])) for row in rows]
    header = _unique_headers(rows[0])
    if not header:
        return None
    table = RawTable(name=name, columns=header)
    for row in rows[1 : MAX_PDF_TABLE_ROWS + 1]:
        table.rows.append(dict(zip(header, row, strict=True)))
    if original_data_rows > MAX_PDF_TABLE_ROWS:
        table.warnings.append(
            f"tabella troncata: {original_data_rows} righe, conservate le prime "
            f"{MAX_PDF_TABLE_ROWS}"
        )
    if original_width > MAX_PDF_TABLE_COLUMNS:
        table.warnings.append(
            f"tabella troncata: {original_width} colonne, conservate le prime "
            f"{MAX_PDF_TABLE_COLUMNS}"
        )
    return table


def _unique_headers(header: list[str]) -> list[str]:
    """Colonne univoche senza collisioni fra etichette originali e generate.

    La prima occorrenza conserva l'etichetta; duplicati e celle vuote ricevono
    il primo suffisso ``(n)`` libero anche rispetto alle etichette originali
    (``x, x, x (2)`` -> ``x, x (3), x (2)``).
    """

    reserved = {value for value in header if value}
    taken: set[str] = set()
    out: list[str] = []
    for index, value in enumerate(header):
        label = value or f"colonna {index + 1}"
        free = label not in taken and (bool(value) or label not in reserved)
        candidate = label
        count = 1
        while not free:
            count += 1
            candidate = f"{label} ({count})"
            free = candidate not in taken and candidate not in reserved
        taken.add(candidate)
        out.append(candidate)
    return out


def _multi_column_note(page: PageWords) -> bool:
    """Rileva un gutter verticale pieno: due colonne senza parola a cavallo."""

    words = page.words
    if len(words) < 2 * _MULTI_COLUMN_MIN_WORDS_PER_SIDE:
        return False
    mid = page.width / 2
    left = [word for word in words if word.x1 <= mid]
    right = [word for word in words if word.x0 >= mid]
    if len(words) - len(left) - len(right) > 0:
        return False
    if len(left) < _MULTI_COLUMN_MIN_WORDS_PER_SIDE:
        return False
    if len(right) < _MULTI_COLUMN_MIN_WORDS_PER_SIDE:
        return False
    gutter = min(word.x0 for word in right) - max(word.x1 for word in left)
    return gutter > 0


def _unextracted_grid_note(page: Any, page_number: int, tables_found: int | None) -> str | None:
    """Avvisa quando la pagina ha griglie di righe ma nessuna tabella estratta."""

    if tables_found:
        return None
    try:
        edges = len(page.rects) + len(page.lines)
    except Exception:
        return None
    if edges < _MIN_GRID_EDGES:
        return None
    return (
        f"pagina {page_number}: rilevate {edges} linee/rettangoli di griglia ma "
        "nessuna tabella estratta; il dato tabellare potrebbe essere incompleto"
    )
