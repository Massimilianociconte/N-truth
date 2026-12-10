"""Parser DOCX (PRD FR-003). Round-trip verificato dalle fixture."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ntruth.ingest.safety import neutralize_formula
from ntruth.parsers.base import ParseFailure, RawBlock, RawDocument, RawTable
from ntruth.parsers.sections import looks_like_heading
from ntruth.schemas.document import ParserStatus


class DocxParser:
    name = "docx"

    def supports(self, path: Path, media_type: str) -> bool:
        return path.suffix.lower() == ".docx"

    def parse(self, path: Path) -> RawDocument:
        try:
            import docx  # python-docx
        except ImportError as exc:  # pragma: no cover - dipendenza dichiarata
            raise ParseFailure(path, "python-docx non installato") from exc

        try:
            document = docx.Document(str(path))
        except Exception as exc:
            raise ParseFailure(path, f"DOCX illeggibile ({type(exc).__name__})") from exc

        doc = RawDocument(parser=self.name)
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name or "").lower() if paragraph.style else ""
            if style.startswith("heading") or style in {"title", "subtitle"}:
                level = _heading_level_from_style(style)
                doc.blocks.append(RawBlock(kind="heading", text=text, level=level))
            elif style.startswith("caption") or _CAPTION_TEXT.match(text):
                # "Table 2. ..." senza stile Caption resta una didascalia: come titolo
                # assorbirebbe il testo che segue la tabella o la figura.
                doc.blocks.append(RawBlock(kind="caption", text=text))
            elif looks_like_heading(text) and len(text.split()) <= 12:
                doc.blocks.append(RawBlock(kind="heading", text=text, level=2))
            else:
                doc.blocks.append(RawBlock(kind="paragraph", text=text))

        captions = _table_captions(document)
        for index, table in enumerate(document.tables):
            parsed = _convert_table(table, f"table-{index + 1}")
            if parsed is not None:
                parsed.caption = captions.get(index)
                doc.tables.append(parsed)

        if doc.is_empty:
            doc.status = ParserStatus.FAILED
            doc.warnings.append("DOCX senza paragrafi ne tabelle leggibili")
        return doc


def _heading_level_from_style(style: str) -> int:
    if style in {"title"}:
        return 1
    digits = "".join(ch for ch in style if ch.isdigit())
    return int(digits) if digits else 2


#: Didascalia di tabella senza stile "Caption" ("Table 2. ...", "Tabella 2 - ...").
_TABLE_CAPTION_TEXT = re.compile(
    r"^(?:supplementary\s+)?tab(?:le|ella)\s+s?\d+[a-z]?\b", re.IGNORECASE
)
#: Paragrafo che apre con l'etichetta di una figura o tabella e un separatore.
_CAPTION_TEXT = re.compile(
    r"^(?:supplementary\s+)?(?:fig(?:ure)?\.?|tab(?:le|ella))\s+s?\d+[a-z]?\s*[.:|]",
    re.IGNORECASE,
)
#: Paragrafi fra didascalia e tabella oltre i quali la didascalia non vale piu.
_CAPTION_DISTANCE = 2


def _table_captions(document: Any) -> dict[int, str]:
    """Didascalia di ogni tabella di primo livello: il paragrafo didascalia che la precede.

    Le tabelle di ``document.tables`` sono in ordine di corpo, come quelle di
    ``iter_inner_content``: l'indice le fa corrispondere.
    """

    iterate = getattr(document, "iter_inner_content", None)
    if iterate is None:  # pragma: no cover - python-docx < 1.0
        return {}
    captions: dict[int, str] = {}
    recent: list[tuple[str, bool]] = []
    table_index = 0
    for item in iterate():
        if hasattr(item, "rows"):
            for text, is_caption in reversed(recent[-_CAPTION_DISTANCE:]):
                if is_caption:
                    captions[table_index] = text
                    break
            recent = []
            table_index += 1
            continue
        text = (getattr(item, "text", "") or "").strip()
        if not text:
            continue
        style = getattr(getattr(item, "style", None), "name", "") or ""
        recent.append(
            (text, style.lower().startswith("caption") or bool(_TABLE_CAPTION_TEXT.match(text)))
        )
    return captions


def _convert_table(table: object, name: str) -> RawTable | None:
    rows = getattr(table, "rows", [])
    if not rows:
        return None
    header_cells = [_safe_cell(c.text) for c in rows[0].cells]
    # Le celle unite si ripetono in python-docx: titoli uguali farebbero
    # collassare le colonne nel dizionario della riga.
    header = _unique_headers([h or f"col_{i + 1}" for i, h in enumerate(header_cells)])
    out = RawTable(name=name, columns=header)
    for row in rows[1:]:
        cells = [_safe_cell(c.text) for c in row.cells]
        if len(cells) < len(header):
            cells.extend([""] * (len(header) - len(cells)))
        out.rows.append(dict(zip(header, cells[: len(header)], strict=True)))
    return out


def _unique_headers(header: list[str]) -> list[str]:
    """Titoli univoci: i duplicati ricevono il primo suffisso " (n)" libero."""

    reserved = set(header)
    taken: set[str] = set()
    out: list[str] = []
    for label in header:
        candidate = label
        count = 1
        while candidate in taken or (candidate != label and candidate in reserved):
            count += 1
            candidate = f"{label} ({count})"
        taken.add(candidate)
        out.append(candidate)
    return out


def _safe_cell(text: str) -> str:
    """Le celle Word non sono esportabili come formula: stessa policy dei CSV."""

    safe, _ = neutralize_formula(text.strip())
    return safe
