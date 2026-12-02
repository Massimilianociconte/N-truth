"""Lettura di un articolo per i controlli forensi: testo per sezioni, didascalie, tabelle.

Usa i parser del progetto e la stessa assegnazione delle sezioni del Document IR
(``parsers.registry``): titoli, didascalie come sezioni proprie, sommario,
bibliografia. Nessun progetto viene creato e nulla esce dalla macchina.

Limite noto: i blocchi PDF non portano il numero di pagina (``RawBlock`` non ha
il campo), quindi la posizione del testo e sezione + paragrafo; le tabelle PDF
portano la pagina nel nome ("pdf-page-8-table-1").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from ntruth.ingest.safety import SUPPORTED_EXTENSIONS
from ntruth.parsers.base import ParseFailure, RawBlock, RawTable
from ntruth.parsers.registry import _assemble_text, parser_for
from ntruth.schemas.document import SectionRole
from ntruth.schemas.manifest import ReleaseProfile

UnitSource = Literal["body", "caption"]

CAPTION_ROLES = frozenset({SectionRole.FIGURE_LEGEND, SectionRole.TABLE_CAPTION})

#: Didascalia di tabella o figura finita dentro un paragrafo dal layout PDF
#: ("... del gruppo Table 1. Mean values ..."). Non dopo "in", "see", "(".
_INLINE_CAPTION = re.compile(
    r"(?<![(\[])(?<!\bin )(?<!\bsee )(?<!\bof )(?<!\bto )(?<!\band )"
    r"\b(?P<label>(?:Supplementary\s+)?(?:Table|TABLE|Figure|FIGURE|Fig\.)\s+S?\d+[A-Za-z]?)"
    r"\s*[.:|]\s+(?=[A-Z])"
)
_PDF_TABLE_PAGE = re.compile(r"^pdf-page-(?P<page>\d+)-table-\d+$")
#: Titolo che in realta e una didascalia ("Figure 1. Body weight ..."): nel testo
#: semplice una riga corta che inizia con l'etichetta diventa un titolo.
_CAPTION_HEADING = re.compile(
    r"^(?:supplementary\s+)?(?:fig(?:ure)?s?\.?|tab(?:le|ella))\s+s?\d+[a-z]?\s*[.:|]",
    re.IGNORECASE,
)


class DocumentReadError(ValueError):
    """Documento non leggibile: formato non supportato o parser fallito."""


@dataclass(frozen=True, slots=True)
class TextUnit:
    """Paragrafo (o parte di paragrafo) con la sua sezione."""

    index: int
    text: str
    section_title: str
    section_role: SectionRole
    source: UnitSource
    page: int | None = None
    inline_caption: bool = False


@dataclass(slots=True)
class ParsedDocument:
    path: Path
    parser: str
    status: str
    units: list[TextUnit] = field(default_factory=list)
    tables: list[RawTable] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    read_warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(unit.text for unit in self.units)


def table_page(table: RawTable) -> int | None:
    match = _PDF_TABLE_PAGE.match(table.name)
    return int(match.group("page")) if match else None


def parse_document(
    path: Path,
    *,
    release_profile: ReleaseProfile | str = ReleaseProfile.EXTENDED_EXPERIMENTAL,
) -> ParsedDocument:
    """Legge il file con il parser del progetto e assegna le sezioni."""

    path = Path(path).expanduser()
    if not path.is_file():
        raise DocumentReadError(f"file inesistente: {path}")
    media_type = SUPPORTED_EXTENSIONS.get(path.suffix.lower(), "text/plain")
    parser = parser_for(path, media_type, release_profile)
    if parser is None:
        raise DocumentReadError(f"formato non supportato: {path.suffix or '(senza estensione)'}")
    try:
        raw = parser.parse(path)
    except ParseFailure as exc:
        raise DocumentReadError(f"lettura non riuscita: {exc}") from exc

    warnings = list(raw.warnings)
    # Una didascalia letta come titolo assorbirebbe il testo che segue: torna
    # didascalia, e il testo dopo riprende la sezione interrotta.
    raw.blocks = [_caption_block(block) for block in raw.blocks]
    # Stessa assegnazione delle sezioni del Document IR: il file_id e locale.
    sections, paragraphs, _ = _assemble_text("forensics", raw, warnings)
    by_id = {section.id: section for section in sections}
    parsed = ParsedDocument(
        path=path,
        parser=parser.name,
        status=str(getattr(raw.status, "value", raw.status)),
        tables=list(raw.tables),
        warnings=warnings,
    )
    index = 0
    opened: set[str] = set()
    for paragraph in paragraphs:
        section = by_id[paragraph.section_id]
        caption = section.role in CAPTION_ROLES
        if (
            caption
            and section.id not in opened
            and _title_carries_text(section.title, paragraph.text)
        ):
            # Nel testo semplice una didascalia corta diventa il titolo della sua
            # sezione: senza questa unita i suoi valori andrebbero persi.
            parsed.units.append(
                TextUnit(
                    index=index,
                    text=section.title,
                    section_title=section.title,
                    section_role=section.role,
                    source="caption",
                )
            )
            index += 1
        opened.add(section.id)
        pieces = [(paragraph.text, caption, False, section.title)]
        if not caption:
            pieces = _split_inline_caption(paragraph.text, section.title)
            if len(pieces) > 1:
                parsed.read_warnings.append(
                    f"didascalia '{pieces[1][3]}' riconosciuta dentro un paragrafo "
                    f"({section.title}): trattata come didascalia fino a fine paragrafo"
                )
        for text, is_caption, inline, title in pieces:
            if not text.strip():
                continue
            parsed.units.append(
                TextUnit(
                    index=index,
                    text=text,
                    section_title=title,
                    section_role=(_caption_role(title) if inline else section.role),
                    source="caption" if is_caption else "body",
                    inline_caption=inline,
                )
            )
            index += 1
    return parsed


def _caption_block(block: RawBlock) -> RawBlock:
    if (
        block.kind == "heading"
        and len(block.text.split()) > 3
        and _CAPTION_HEADING.match(block.text.strip())
    ):
        return replace(block, kind="caption")
    return block


def _title_carries_text(title: str, first_paragraph: str) -> bool:
    """Titolo di didascalia con testo proprio, oltre all'etichetta "Figure 1"."""

    words = title.split()
    if len(words) <= 3:
        return False
    return not first_paragraph.lstrip().startswith(title.strip()[:20])


def _split_inline_caption(text: str, title: str) -> list[tuple[str, bool, bool, str]]:
    match = _INLINE_CAPTION.search(text)
    if match is None:
        return [(text, False, False, title)]
    label = match.group("label")
    if match.start() == 0:
        return [(text, True, True, label)]
    return [
        (text[: match.start()].rstrip(), False, False, title),
        (text[match.start() :], True, True, label),
    ]


def _caption_role(label: str) -> SectionRole:
    return (
        SectionRole.TABLE_CAPTION
        if re.search(r"tab", label, re.IGNORECASE)
        else SectionRole.FIGURE_LEGEND
    )


__all__ = [
    "CAPTION_ROLES",
    "DocumentReadError",
    "ParsedDocument",
    "TextUnit",
    "UnitSource",
    "parse_document",
    "table_page",
]
