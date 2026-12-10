"""Assemblaggio del Document IR: dai file del progetto a sezioni, paragrafi e tabelle.

Il Document IR risultante e immutabile e conserva per ogni paragrafo gli offset
assoluti nel testo del file e per ogni cella le coordinate (PRD 11.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ntruth import PARSER_VERSION
from ntruth.ingest.project import Project
from ntruth.ingest.safety import detect_injection, extension_allowed
from ntruth.parsers.base import ParseFailure, Parser, RawBlock, RawDocument, RawTable
from ntruth.parsers.code import CodeParser
from ntruth.parsers.docx import DocxParser
from ntruth.parsers.jats import JatsParser
from ntruth.parsers.pdf import PdfParser
from ntruth.parsers.sections import classify_heading, normalize_heading
from ntruth.parsers.tabular import CsvParser, XlsxParser
from ntruth.parsers.text import TextParser
from ntruth.schemas.core import stable_id
from ntruth.schemas.document import (
    DESIGN_RELEVANT_SECTIONS,
    DocumentIR,
    Paragraph,
    ParserStatus,
    Section,
    SectionRole,
    SourceFile,
    StatisticalCodeArtifact,
    StatisticalCodeCandidate,
    StatisticalCodeLanguage,
    Table,
    make_paragraph_id,
    make_section_id,
    make_table_id,
)
from ntruth.schemas.manifest import ProjectFile, ReleaseProfile

PARSERS: tuple[Parser, ...] = (
    CodeParser(),
    TextParser(),
    DocxParser(),
    JatsParser(),
    PdfParser(),
    CsvParser(),
    XlsxParser(),
)


def parser_for(
    path: Path,
    media_type: str,
    release_profile: ReleaseProfile | str = ReleaseProfile.D0_CORE,
) -> Parser | None:
    if not extension_allowed(path.suffix, release_profile):
        return None
    return next((p for p in PARSERS if p.supports(path, media_type)), None)


def build_document_ir(project: Project) -> DocumentIR:
    """Costruisce il Document IR di tutto il progetto."""
    files: list[SourceFile] = []
    sections: list[Section] = []
    paragraphs: list[Paragraph] = []
    tables: list[Table] = []
    statistical_code: list[StatisticalCodeArtifact] = []
    texts: dict[str, str] = {}

    for project_file in project.manifest.files:
        path = project.path_of(project_file)
        source, file_sections, file_paragraphs, file_tables, file_code, text = _process_file(
            path, project_file, project.manifest.release_profile
        )
        files.append(source)
        sections.extend(file_sections)
        paragraphs.extend(file_paragraphs)
        tables.extend(file_tables)
        statistical_code.extend(file_code)
        texts[source.id] = text

    document_id = stable_id("doc", project.manifest.project_id, *(f.sha256 for f in files))
    return DocumentIR(
        id=document_id,
        files=tuple(files),
        sections=tuple(sections),
        paragraphs=tuple(paragraphs),
        tables=tuple(tables),
        statistical_code=tuple(statistical_code),
        texts=texts,
        parser_version=PARSER_VERSION,
    )


def _process_file(
    path: Path,
    project_file: ProjectFile,
    release_profile: ReleaseProfile,
) -> tuple[
    SourceFile,
    list[Section],
    list[Paragraph],
    list[Table],
    list[StatisticalCodeArtifact],
    str,
]:
    file_id = project_file.file_id
    parser = parser_for(path, project_file.media_type, release_profile)
    warnings: list[str] = []

    if parser is None:
        source = SourceFile(
            id=file_id,
            filename=project_file.filename,
            relative_path=project_file.relative_path,
            media_type=project_file.media_type,
            size_bytes=project_file.size_bytes,
            sha256=project_file.sha256,
            parser="none",
            parser_version=PARSER_VERSION,
            status=ParserStatus.IGNORED,
            ignored_reason=(
                f"formato fuori dal release_profile={release_profile.value}"
                if not extension_allowed(path.suffix, release_profile)
                else "nessun parser disponibile per questo tipo"
            ),
        )
        return source, [], [], [], [], ""

    try:
        raw = parser.parse(path)
    except ParseFailure as exc:
        source = SourceFile(
            id=file_id,
            filename=project_file.filename,
            relative_path=project_file.relative_path,
            media_type=project_file.media_type,
            size_bytes=project_file.size_bytes,
            sha256=project_file.sha256,
            parser=parser.name,
            parser_version=PARSER_VERSION,
            status=ParserStatus.FAILED,
            warnings=(exc.detail,),
        )
        return source, [], [], [], [], ""

    warnings.extend(raw.warnings)
    sections, paragraphs, text = _assemble_text(file_id, raw, warnings)
    tables = _assemble_tables(file_id, raw)
    code = _assemble_statistical_code(file_id, raw)
    if code and not text:
        # Il testo resta citabile nel Document IR, ma non diventa un paragrafo
        # Methods e quindi non alimenta gli estrattori deterministici esistenti.
        text = code[0].text

    warnings.extend(detect_injection(text))

    source = SourceFile(
        id=file_id,
        filename=project_file.filename,
        relative_path=project_file.relative_path,
        media_type=project_file.media_type,
        size_bytes=project_file.size_bytes,
        sha256=project_file.sha256,
        parser=parser.name,
        parser_version=PARSER_VERSION,
        status=raw.status,
        license_manifest_id=(
            project_file.license_manifest.asset_id if project_file.license_manifest else None
        ),
        warnings=tuple(warnings),
    )
    return source, sections, paragraphs, tables, code, text


def _assemble_statistical_code(file_id: str, raw: RawDocument) -> list[StatisticalCodeArtifact]:
    artifacts: list[StatisticalCodeArtifact] = []
    for item in raw.statistical_code:
        artifact_id = stable_id("code", file_id, item.sha256, item.language)
        candidates = tuple(
            StatisticalCodeCandidate(
                id=stable_id(
                    "code-candidate",
                    artifact_id,
                    candidate.cluster_expression,
                    candidate.start,
                    candidate.end,
                ),
                artifact_id=artifact_id,
                cluster_expression=candidate.cluster_expression,
                declaration=candidate.declaration,
                start=candidate.start,
                end=candidate.end,
                line_start=candidate.line_start,
                line_end=candidate.line_end,
            )
            for candidate in item.candidates
        )
        artifacts.append(
            StatisticalCodeArtifact(
                id=artifact_id,
                file_id=file_id,
                language=StatisticalCodeLanguage(item.language),
                text=item.text,
                sha256=item.sha256,
                start=item.start,
                end=item.end,
                line_start=item.line_start,
                line_end=item.line_end,
                candidates=candidates,
            )
        )
    return artifacts


def _assemble_text(
    file_id: str, raw: RawDocument, warnings: list[str]
) -> tuple[list[Section], list[Paragraph], str]:
    """Concatena i blocchi in un testo unico e assegna sezioni con offset reali.

    Una didascalia diventa una sezione propria (legenda di figura o di tabella):
    nei PDF cade dove la figura e impaginata, spesso dentro Discussione o
    Bibliografia, e i suoi n per gruppo andavano persi. Il testo che segue
    riprende la sezione interrotta, con lo stesso ruolo.
    """
    groups: list[_Group] = []
    current = _Group("", 0, [])
    for block in raw.blocks:
        if block.kind == "heading":
            if current.has_content():
                groups.append(current)
            current = _Group(block.text, max(block.level, 1), [])
        elif block.kind == "caption" and not current.holds_captions():
            if current.has_content():
                groups.append(current)
            groups.append(_Group(caption_label(block.text), current.level, [block], kind="caption"))
            current = _Group(current.title, current.level, [], kind="continued")
        else:
            current.blocks.append(block)
    if current.has_content():
        groups.append(current)
    groups = _cap_abstracts(_split_reference_lists(groups))
    abstract_parts = _structured_abstract(groups)
    if not abstract_parts and not any(
        group.kind == "section" and classify_heading(group.title)[0] is SectionRole.ABSTRACT
        for group in groups
        if group.title
    ):
        groups = _infer_abstract(groups)

    sections: list[Section] = []
    paragraphs: list[Paragraph] = []
    pieces: list[str] = []
    cursor = 0
    # Stack dei ruoli aperti: una sottosezione senza titolo riconoscibile eredita
    # il ruolo della sezione che la contiene ("Diet" dentro "Materials and Methods").
    open_roles: list[tuple[int, SectionRole]] = []
    # Ultima grande sezione riconosciuta dal vocabolario. Molti PDF impaginano
    # "Methods" e le sue sottosezioni con lo stesso stile: un titolo ignoto dopo
    # "Methods" e allo stesso livello resta nei Metodi fino alla grande sezione
    # successiva o a una parte finale (ringraziamenti, finanziamenti).
    major: SectionRole | None = None
    # Prima grande sezione dell'articolo: prima di essa (titolo, autori, sommario)
    # un titolo con indizi da Metodi e il titolo del lavoro, non una procedura.
    first_major = next(
        (
            position
            for position, group in enumerate(groups)
            if group.kind == "section"
            and group.title
            and classify_heading(group.title)[2] == "heading_match"
            and classify_heading(group.title)[0] in _MAJOR_SECTIONS
        ),
        None,
    )
    # Sottosezioni dei Metodi prima del sommario, dell'Introduzione o del titolo
    # "Methods" stanno nel sommario strutturato ("Subjects: Eighteen piglets").
    abstract_words = 0
    before_introduction = first_major is not None and classify_heading(groups[first_major].title)[
        0
    ] in (SectionRole.ABSTRACT, SectionRole.INTRODUCTION, SectionRole.METHODS)
    # Ruolo della sezione in corso, ripreso dopo una didascalia.
    resumed: tuple[SectionRole, float, str] = (SectionRole.OTHER, 0.2, "no_heading")

    for index, group in enumerate(groups):
        title, level, blocks = group.title, group.level, group.blocks
        section_title = title or "(senza titolo)"
        section_id = make_section_id(file_id, index, section_title)
        section_start = cursor
        if group.kind == "caption":
            role, confidence, origin = caption_role(title), 0.9, "caption_block"
        elif group.kind == "continued":
            role, confidence, origin = resumed
        elif group.kind == "abstract":
            role, confidence, origin = SectionRole.ABSTRACT, 0.6, "front_matter_paragraph"
        elif group.kind == "references":
            role, confidence, origin = SectionRole.REFERENCES, 0.8, "reference_list"
        elif group.kind == "after_abstract":
            role, confidence, origin = SectionRole.OTHER, 0.4, "after_abstract"
            abstract_words = _ABSTRACT_MAX_WORDS
        else:
            role, confidence, origin = (
                classify_heading(title) if title else (SectionRole.OTHER, 0.2, "no_heading")
            )
            if index in abstract_parts:
                # "Methods:", "Results:" di un sommario strutturato: parti del
                # sommario, non le sezioni dell'articolo che vengono dopo.
                role, confidence, origin = SectionRole.ABSTRACT, 0.8, "abstract_subsection"
            elif (
                index > 0
                and origin in ("back_matter_heading", "no_match")
                and _empty_abstract_heading(groups[index - 1])
            ):
                # "Abstract" e "Keywords" affiancati sulla stessa riga: il testo
                # sotto i due titoli e il sommario.
                role, confidence, origin = SectionRole.ABSTRACT, 0.6, "beside_abstract_heading"
            front_matter = first_major is not None and index < first_major
            if (
                _yields_to_context(role, origin, major)
                or (front_matter and origin == "methods_hint")
                or (
                    front_matter
                    and role in _METHODS_SUBSECTIONS
                    and (before_introduction or len(title.split()) > 6)
                )
            ):
                # "Subjects: Eighteen piglets" nel sommario, o il titolo del lavoro
                # ("Experimental Model of Cryptococcal Meningitis ..."), non aprono
                # i Metodi.
                # "Treatment of DHA reduces pain" dentro Risultati resta Risultati:
                # l'indizio lessicale dei Metodi non vale fuori dai Metodi.
                role, confidence, origin = SectionRole.OTHER, 0.3, "no_match"
            if role is SectionRole.OTHER and origin == "no_match":
                inherited = next(
                    (
                        r
                        for lvl, r in reversed(open_roles)
                        if lvl < level and r is not SectionRole.OTHER
                    ),
                    None,
                )
                if inherited is not None:
                    role, confidence, origin = inherited, 0.7, "inherited_from_parent_section"
                elif major is not None and not (
                    major is SectionRole.ABSTRACT and abstract_words >= _ABSTRACT_MAX_WORDS
                ):
                    # Dopo un sommario gia completo un titolo ignoto apre altro
                    # (introduzione senza titolo, affiliazioni), non il sommario.
                    role, confidence, origin = major, 0.55, "inherited_from_preceding_section"
            if origin in ("heading_match", "abstract_subsection", "beside_abstract_heading"):
                major = _major_context(role, major)
            elif origin == "back_matter_heading":
                major = None
            open_roles = [(lvl, r) for lvl, r in open_roles if lvl < level]
            open_roles.append((level, role))
            resumed = (role, confidence, origin)
            if title:
                pieces.append(title)
                cursor += len(title) + 2  # titolo + separatore "\n\n"

        paragraph_ids: list[str] = []
        for p_index, block in enumerate(blocks):
            start = cursor
            end = start + len(block.text)
            paragraph_id = make_paragraph_id(section_id, p_index, start)
            paragraphs.append(
                Paragraph(
                    id=paragraph_id,
                    file_id=file_id,
                    section_id=section_id,
                    index=p_index,
                    text=block.text,
                    start=start,
                    end=end,
                )
            )
            paragraph_ids.append(paragraph_id)
            pieces.append(block.text)
            cursor = end + 2

        if role is SectionRole.ABSTRACT:
            abstract_words += sum(len(block.text.split()) for block in blocks)
        sections.append(
            Section(
                id=section_id,
                file_id=file_id,
                role=role,
                title=section_title,
                index=index,
                start=section_start,
                end=max(section_start, cursor - 2),
                paragraph_ids=tuple(paragraph_ids),
                role_confidence=confidence,
                role_origin=origin,
            )
        )

    text = "\n\n".join(pieces)
    sections = _apply_fallback_roles(sections, warnings)
    return sections, paragraphs, text


@dataclass(slots=True)
class _Group:
    """Blocchi sotto un titolo; ``caption`` e una didascalia, ``continued`` riprende
    la sezione interrotta senza ripeterne il titolo nel testo, ``abstract`` e il
    sommario senza titolo riconosciuto nella parte iniziale."""

    title: str
    level: int
    blocks: list[RawBlock]
    kind: Literal["section", "caption", "continued", "abstract", "references", "after_abstract"] = (
        "section"
    )

    def has_content(self) -> bool:
        return bool(self.blocks) or (self.kind == "section" and bool(self.title))

    def holds_captions(self) -> bool:
        # "Figure legends" o l'etichetta "Figure 1" del JATS: le didascalie sono
        # gia il contenuto della sezione.
        return (
            self.kind == "section"
            and bool(self.title)
            and classify_heading(self.title)[0] in _CAPTION_ROLES
        )


_CAPTION_ROLES = frozenset({SectionRole.FIGURE_LEGEND, SectionRole.TABLE_CAPTION})
_CAPTION_LABEL = re.compile(
    r"^(?:supplement(?:ary|al)\s+)?(?:fig(?:ure)?s?|tab(?:le)?|scheme|plate)\.?\s*"
    r"(?:s?\d+[a-z]?|[ivxlc]+\b)",
    re.IGNORECASE,
)


def caption_label(text: str) -> str:
    """Etichetta della didascalia ("Fig. 3", "Table S1"), titolo della sua sezione."""

    match = _CAPTION_LABEL.match(text.strip())
    return match.group(0) if match else "Didascalia"


def caption_role(label: str) -> SectionRole:
    if re.match(r"^(?:supplement(?:ary|al)\s+)?tab", label, re.IGNORECASE):
        return SectionRole.TABLE_CAPTION
    return SectionRole.FIGURE_LEGEND


_SIGNIFICANCE = re.compile(r"^(significance(\s+statement)?|importance)$", re.IGNORECASE)
_ABSTRACT_TITLE = re.compile(r"^(abstract|summary|riassunto|sommario)\b", re.IGNORECASE)

#: Parti di un sommario strutturato ("Background", "Methods", "Results", "Conclusions").
_ABSTRACT_PART_ROLES = frozenset(
    {
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
        SectionRole.RESULTS,
        SectionRole.DISCUSSION,
    }
)
#: Una parte di sommario e breve: le sezioni vere dell'articolo superano questa soglia.
_ABSTRACT_PART_MAX_WORDS = 300


#: Oltre questa lunghezza il sommario continua nell'introduzione senza titolo
#: (i sommari curati di PreClinIE: mediana 224 parole, 98 percentile 356).
_ABSTRACT_MAX_WORDS = 400
_AFTER_ABSTRACT_MIN_WORDS = 150


def _cap_abstracts(groups: list[_Group]) -> list[_Group]:
    """Un sommario intitolato non assorbe l'introduzione che non ha titolo.

    Si tengono i paragrafi finche il sommario resta entro la lunghezza di un
    sommario; il resto e testo dopo il sommario, senza ruolo.
    """

    out: list[_Group] = []
    for group in groups:
        if _heading_role(group) is not SectionRole.ABSTRACT or len(group.blocks) < 2:
            out.append(group)
            continue
        words = 0
        cut = len(group.blocks)
        for position, block in enumerate(group.blocks):
            size = len(block.text.split())
            if position and words + size > _ABSTRACT_MAX_WORDS:
                cut = position
                break
            words += size
        # Un paragrafo che comincia in minuscolo continua il precedente.
        while cut < len(group.blocks) and group.blocks[cut].text[:1].islower():
            cut += 1
        rest = sum(len(block.text.split()) for block in group.blocks[cut:])
        if rest < _AFTER_ABSTRACT_MIN_WORDS:
            # Un sommario un po' piu lungo, non un'introduzione.
            out.append(group)
            continue
        out.append(_Group(group.title, group.level, group.blocks[:cut]))
        out.append(_Group(group.title, group.level, group.blocks[cut:], "after_abstract"))
    return out


def _empty_abstract_heading(group: _Group) -> bool:
    return not group.blocks and _heading_role(group) is SectionRole.ABSTRACT


def _heading_role(group: _Group) -> SectionRole | None:
    if group.kind != "section" or not group.title:
        return None
    role, _, origin = classify_heading(group.title)
    return role if origin == "heading_match" else None


def _structured_abstract(groups: list[_Group]) -> set[int]:
    """Titoli di un sommario strutturato, riconosciuti perche si ripetono dopo.

    Il sommario strutturato ha "Background", "Methods", "Results",
    "Conclusions"; l'articolo ripete Metodi, Risultati e Discussione piu avanti,
    in sezioni lunghe. Trattati come sezioni vere, i Metodi del sommario
    entravano nell'estrazione e i Risultati aprivano il contesto sbagliato (17
    articoli su 444 di sviluppo). Ogni parte si misura fino al titolo di grande
    sezione successivo, sottosezioni comprese.
    """

    entries = [
        (index, role)
        for index, group in enumerate(groups)
        if (role := _heading_role(group)) is not None
        and (role in _ABSTRACT_PART_ROLES or role is SectionRole.ABSTRACT)
    ]
    words = [sum(len(block.text.split()) for block in group.blocks) for group in groups]
    parts: list[int] = []
    repeated = 0
    # "Background" breve seguito subito da "Introduction": e il sommario.
    if (
        len(entries) >= 2
        and entries[0][1] is SectionRole.INTRODUCTION
        and entries[1][1] is SectionRole.INTRODUCTION
        and sum(words[entries[0][0] : entries[1][0]]) < _ABSTRACT_PART_MAX_WORDS
    ):
        return {entries[0][0]}
    for position, (index, role) in enumerate(entries):
        if role is SectionRole.ABSTRACT:
            if not _ABSTRACT_TITLE.match(normalize_heading(groups[index].title)):
                # "Objective", "Key results": parte del sommario anche senza ripetersi.
                parts.append(index)
                continue
            if parts:
                break
            continue
        end = entries[position + 1][0] if position + 1 < len(entries) else len(groups)
        if sum(words[index:end]) >= _ABSTRACT_PART_MAX_WORDS:
            break
        if role is SectionRole.INTRODUCTION:
            # "Background" apre il sommario; dopo le altre parti e l'Introduzione.
            if repeated:
                break
        elif role in {other for _, other in entries[position + 1 :]}:
            repeated += 1
        else:
            break
        parts.append(index)
    return set(parts) if repeated >= 2 else set()


_SENTENCE_BREAK = re.compile(r"[.!?]\s+[A-Z]")
_AFFILIATION = re.compile(
    r"\b(universit\w*|department|dept\.|institut\w*|hospital|laborator\w*|faculty|"
    r"school|college|cent(?:er|re)|e-?mail|correspond\w*)\b",
    re.IGNORECASE,
)


def _abstract_like(text: str) -> bool:
    """Paragrafo da sommario: lungo, in frasi, senza nomi e indirizzi."""

    words = text.split()
    if len(words) < 80 or "@" in text:
        return False
    if len(_SENTENCE_BREAK.findall(text)) < 2 or len(_AFFILIATION.findall(text)) > 1:
        return False
    capitalized = sum(1 for word in words if word[:1].isupper())
    return capitalized / len(words) < 0.35


def _infer_abstract(groups: list[_Group]) -> list[_Group]:
    """Sommario senza titolo: il primo paragrafo lungo prima delle grandi sezioni.

    Molte riviste non intitolano il sommario: finiva nel blocco di titolo e
    autori, senza ruolo, e senza intestazioni nel resto veniva trattato come
    Metodi per ripiego.
    """

    first_major = next(
        (
            index
            for index, group in enumerate(groups)
            if (role := _heading_role(group)) is not None and role in _MAJOR_SECTIONS
        ),
        None,
    )
    if first_major is None:
        return groups
    for index in range(first_major):
        group = groups[index]
        if group.kind != "section":
            continue
        # "Significance" (PNAS, J Neurosci): il primo paragrafo e il riquadro
        # accanto al sommario, non il sommario.
        first = 1 if group.title and _SIGNIFICANCE.match(normalize_heading(group.title)) else 0
        for position, block in enumerate(group.blocks):
            if position < first:
                continue
            if block.kind != "paragraph" or not _abstract_like(block.text):
                continue
            before, after = group.blocks[:position], group.blocks[position + 1 :]
            replacement: list[_Group] = []
            if before or group.title:
                replacement.append(_Group(group.title, group.level, before))
            replacement.append(_Group("Abstract", group.level, [block], kind="abstract"))
            if after:
                replacement.append(_Group(group.title, group.level, after, kind="continued"))
            return [*groups[:index], *replacement, *groups[index + 1 :]]
    return groups


#: Voce di bibliografia: numero o autore con iniziali all'inizio e un anno.
_REFERENCE_START = re.compile(
    r"^(?:\[?\d{1,3}[\].)]?\s*)?"
    r"(?:[A-Z][A-Za-z'\-]+,?\s+(?:[A-Z]\.?){1,3}(?:[,;.]|\s+et\s+al)|"
    r"[A-Z][A-Za-z'\-]+,\s+(?:[A-Z]\.\s?){1,3})"
)
_YEAR = re.compile(r"\b(?:19|20)\d\d[a-z]?\b")
_MIN_REFERENCE_RUN = 3


def _reference_entry(block: RawBlock) -> bool:
    text = block.text
    return (
        block.kind == "paragraph"
        and _REFERENCE_START.match(text) is not None
        and _YEAR.search(text) is not None
        and len(text.split()) <= 400
    )


def _split_reference_lists(groups: list[_Group]) -> list[_Group]:
    """Bibliografie senza titolo riconosciuto diventano sezione Bibliografia.

    Tre o piu voci consecutive ("5. Vaccaro AR, Daugherty RJ, ... 2004;29:...")
    dentro un'altra sezione: senza titolo "References" le voci finivano nella
    sezione precedente (Appendice, Metodi a fine articolo) ed erano estratte.
    """

    out: list[_Group] = []
    for group in groups:
        if group.kind not in ("section", "continued") or _heading_role(group) is (
            SectionRole.REFERENCES
        ):
            out.append(group)
            continue
        blocks = group.blocks
        start = 0
        pieces: list[_Group] = []
        index = 0
        while index < len(blocks):
            if not _reference_entry(blocks[index]):
                index += 1
                continue
            end = index
            while end < len(blocks) and _reference_entry(blocks[end]):
                end += 1
            if end - index >= _MIN_REFERENCE_RUN:
                head = blocks[start:index]
                if head or not pieces:
                    kind = group.kind if not pieces else "continued"
                    pieces.append(_Group(group.title, group.level, head, kind=kind))
                pieces.append(_Group("References", group.level, blocks[index:end], "references"))
                start = end
            index = end
        if not pieces:
            out.append(group)
            continue
        if start < len(blocks):
            pieces.append(_Group(group.title, group.level, blocks[start:], kind="continued"))
        out.extend(pieces)
    return out


#: Grandi sezioni che aprono un contesto per i titoli successivi non riconosciuti.
_MAJOR_SECTIONS = frozenset(
    {
        SectionRole.ABSTRACT,
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
        SectionRole.RESULTS,
        SectionRole.DISCUSSION,
        SectionRole.REFERENCES,
        SectionRole.SUPPLEMENT,
    }
)
#: Sottosezioni tipiche dei Metodi: senza grande sezione aperta avviano i Metodi.
_METHODS_SUBSECTIONS = frozenset(
    {SectionRole.SAMPLE_DESCRIPTION, SectionRole.STATISTICS, SectionRole.EXCLUSION}
)


#: Contesti in cui un titolo con indizi da Metodi descrive un risultato o uno
#: studio citato, non una procedura.
_NON_METHODS_CONTEXT = frozenset(
    {
        SectionRole.ABSTRACT,
        SectionRole.INTRODUCTION,
        SectionRole.RESULTS,
        SectionRole.DISCUSSION,
    }
)


def _yields_to_context(role: SectionRole, origin: str, major: SectionRole | None) -> bool:
    if major is SectionRole.REFERENCES:
        # "Animals: Routes of Administration ..." e il titolo di un lavoro citato.
        return origin == "methods_hint" or role in _METHODS_SUBSECTIONS
    if major not in _NON_METHODS_CONTEXT:
        return False
    return origin == "methods_hint" or role is SectionRole.SAMPLE_DESCRIPTION


def _major_context(role: SectionRole, current: SectionRole | None) -> SectionRole | None:
    if role in _MAJOR_SECTIONS:
        return role
    if role in _METHODS_SUBSECTIONS and current in (None, SectionRole.METHODS):
        return SectionRole.METHODS
    return current


def _apply_fallback_roles(sections: list[Section], warnings: list[str]) -> list[Section]:
    """Se nessuna sezione di disegno e riconosciuta, il file viene trattato come
    Methods a bassa confidenza. La scelta e dichiarata, non silenziosa (FR-006).
    Le sole didascalie non bastano: il testo attorno resterebbe senza ruolo."""
    if any(
        s.role in DESIGN_RELEVANT_SECTIONS and s.role_origin != "caption_block" for s in sections
    ):
        return sections
    if not sections:
        return sections
    warnings.append(
        "nessuna intestazione di sezione riconosciuta: il contenuto e trattato come "
        "Methods con confidenza 0.4"
    )
    return [
        s.model_copy(
            update={
                "role": SectionRole.METHODS,
                "role_confidence": 0.4,
                "role_origin": "fallback_no_headings",
            }
        )
        if s.role is SectionRole.OTHER
        else s
        for s in sections
    ]


def _assemble_tables(file_id: str, raw: RawDocument) -> list[Table]:
    tables: list[Table] = []
    for raw_table in raw.tables:
        tables.append(_convert(file_id, raw_table))
    return tables


def _convert(file_id: str, raw_table: RawTable) -> Table:
    table_id = make_table_id(file_id, raw_table.name, raw_table.sheet)
    return Table(
        id=table_id,
        file_id=file_id,
        name=raw_table.name,
        sheet=raw_table.sheet,
        columns=tuple(raw_table.columns),
        rows=tuple(dict(r) for r in raw_table.rows),
        caption=raw_table.caption,
        warnings=tuple(raw_table.warnings),
    )
