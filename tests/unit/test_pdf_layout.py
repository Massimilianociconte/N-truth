"""Ricostruzione del layout PDF: colonne, ordine di lettura, paragrafi, titoli.

Le pagine sono costruite parola per parola con coordinate e stile espliciti: i
casi riproducono le impaginazioni misurate sui PDF preclinici reali (due
colonne, prima pagina con "article info" stretto, maiuscoletto, esponenti,
titoli in linea, testatine ripetute) senza dipendere da file esterni.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ntruth.parsers.pdf import PdfParser, _load_pdfplumber
from ntruth.parsers.pdf_layout import (
    RUN_IN_LEVEL,
    PageWords,
    Word,
    _attach_scripts,
    _join,
    _merge_adjacent,
    font_style,
    reconstruct,
)

BODY = 10.0
LEADING = 12.0
PAGE_WIDTH = 612.0
PAGE_HEIGHT = 792.0


def _words(
    text: str,
    x: float,
    top: float,
    *,
    size: float = BODY,
    bold: bool = False,
    italic: bool = False,
) -> list[Word]:
    out: list[Word] = []
    cursor = x
    for token in text.split():
        width = 0.5 * size * len(token)
        out.append(
            Word(token, cursor, cursor + width, top, top + size, size, bold=bold, italic=italic)
        )
        cursor += width + 0.3 * size
    return out


def _column(lines: list[str], x: float, top: float, **style: object) -> list[Word]:
    words: list[Word] = []
    for index, line in enumerate(lines):
        words += _words(line, x, top + index * LEADING, **style)  # type: ignore[arg-type]
    return words


def _page(number: int, words: list[Word]) -> PageWords:
    return PageWords(number, PAGE_WIDTH, PAGE_HEIGHT, tuple(words))


def _texts(pages: list[PageWords]) -> list[tuple[str, str, int]]:
    return [(block.kind, block.text, block.level) for block in reconstruct(pages).blocks]


LEFT = [
    "Mice were housed in groups of four per",
    "cage with food and water ad libitum and",
    "a twelve hour light dark cycle in the",
    "animal facility of the institute today.",
    "Each dam received the vehicle or the",
    "compound by oral gavage every morning.",
]
RIGHT = [
    "Brains were fixed and sectioned at forty",
    "micrometres on a cryostat and stained for",
    "the marker with a standard protocol and",
    "imaged with the same settings for all.",
    "Counts were made by a blinded observer",
    "on three sections per animal in total.",
]


def test_two_columns_are_read_left_then_right() -> None:
    words = _words("Materials and methods", 60, 80, bold=True)
    words += _column(LEFT, 60, 100) + _column(RIGHT, 320, 100)
    blocks = _texts([_page(1, words)])
    assert blocks[0] == ("heading", "Materials and methods", 1)
    body = " ".join(text for kind, text, _ in blocks if kind == "paragraph")
    assert body.index("ad libitum") < body.index("oral gavage") < body.index("cryostat")
    assert "libitum micrometres" not in body


def test_first_page_regions_keep_their_own_columns() -> None:
    # In alto: "article info" stretto a sinistra e abstract largo a destra;
    # sotto: due colonne uguali. Bordi diversi per regione.
    info = ["Article history received", "Keywords mice dams", "litters and pups"]
    abstract = [
        "We tested whether maternal exposure changes the behaviour",
        "of the offspring in a randomised design with dams as the",
        "unit of treatment and pups nested within each litter here.",
    ]
    words = _column(info, 40, 80) + _column(abstract, 200, 80)
    words += _words("Wide rule line crossing both halves of the page body", 40, 125)
    words += _column(LEFT, 40, 140) + _column(RIGHT, 320, 140)
    body = " ".join(text for _, text, _ in _texts([_page(1, words)]))
    assert body.index("Article history") < body.index("litters and pups") < body.index("We tested")
    assert body.index("ad libitum") < body.index("cryostat")


def test_numbered_headings_get_levels_and_join_across_lines() -> None:
    words = _words("2. Methods", 60, 80, bold=True)
    words += _words("2.1. Behavioural testing of the", 60, 104, bold=True)
    words += _words("offspring", 60, 116, bold=True)
    words += _column(LEFT, 60, 140)
    blocks = _texts([_page(1, words)])
    assert blocks[0] == ("heading", "2. Methods", 1)
    assert blocks[1] == ("heading", "2.1. Behavioural testing of the offspring", 2)


def test_run_in_bold_heading_is_split_from_its_paragraph() -> None:
    words = _words("Methods", 60, 60, bold=True)
    words += _words("Animals.", 60, 80, bold=True)
    words += _words("Male mice were housed four per cage and", 60 + 8 * 5 + 3, 80)
    words += _column(LEFT[1:], 60, 92)
    blocks = _texts([_page(1, words)])
    assert ("heading", "Animals", RUN_IN_LEVEL) in blocks
    paragraph = next(text for kind, text, _ in blocks if text.startswith("Male mice"))
    assert paragraph.startswith("Male mice were housed")


def test_italic_species_name_is_not_a_run_in_heading() -> None:
    words = _words("Methods", 60, 60, bold=True)
    words += _words("E. coli", 60, 80, italic=True)
    words += _words("cultures were grown overnight at the", 100, 80)
    words += _column(LEFT[1:], 60, 92)
    blocks = _texts([_page(1, words)])
    assert not any(kind == "heading" and text.startswith("E") for kind, text, _ in blocks)


def test_running_heads_and_page_numbers_are_removed() -> None:
    pages = []
    for number in range(1, 5):
        words = _words(f"Smith et al. Page {number}", 60, 30, size=8)
        words += _column(LEFT, 60, 100)
        words += _words(str(number), 300, 760, size=8)
        pages.append(_page(number, words))
    text = " ".join(text for _, text, _ in _texts(pages))
    assert "Smith et al" not in text
    assert "Page" not in text


def test_paragraph_continues_across_pages_until_the_sentence_ends() -> None:
    first = _column(["The dams were weighed every", "morning before the dose was"], 60, 700)
    second = _column(["given by gavage to each animal."], 60, 80)
    blocks = _texts([_page(1, first), _page(2, second)])
    assert blocks == [
        (
            "paragraph",
            "The dams were weighed every morning before the dose was given by gavage "
            "to each animal.",
            0,
        )
    ]


def test_small_caps_and_exponents_are_rejoined() -> None:
    capital = Word("I", 60, 67, 100, 112, 12)
    rest = Word("NTRODUCTION", 67, 140, 102.4, 112, 9.6)
    assert _merge_adjacent(capital, rest).text == "INTRODUCTION"  # type: ignore[union-attr]
    base = Word("10", 60, 70, 100, 110, 10)
    exponent = Word("4", 70, 73, 97, 104, 6.5)
    assert _merge_adjacent(base, exponent).text == "10^4"  # type: ignore[union-attr]
    citation = Word("12", 90, 96, 97, 104, 6.5)
    assert _merge_adjacent(Word("mice", 60, 89.9, 100, 110, 10), citation) is None


def test_hyphenation_is_removed_only_between_lowercase_letters() -> None:
    assert _join(["the destruc-", "tion of cells"]) == "the destruction of cells"
    assert _join(["6-", "hydroxydopamine"]) == "6-hydroxydopamine"
    assert _join(["IL-", "6 levels"]) == "IL-6 levels"
    assert _join(["and/", "or"]) == "and/or"


@pytest.mark.parametrize(
    ("fontname", "expected"),
    [
        ("ABCDEF+Helvetica-Bold", (True, False)),
        ("TimesNewRomanPS-BoldItalicMT", (True, True)),
        ("AdvOT5ae7e8e9.B", (True, False)),
        ("MinionPro-It", (False, True)),
        ("CMBX10", (True, False)),
        ("Times-Roman", (False, False)),
    ],
)
def test_font_style_reads_weight_and_slant(fontname: str, expected: tuple[bool, bool]) -> None:
    assert font_style(fontname) == expected


def test_table_cells_do_not_create_columns() -> None:
    words = _words("Results", 60, 60, bold=True)
    words += _column(LEFT, 60, 80)
    for row in range(6):
        top = 170 + row * LEADING
        words += _words("Group", 60, top) + _words("12", 200, top) + _words("3.4", 330, top)
    blocks = reconstruct([_page(1, words)])
    assert not blocks.multi_column_pages


def _kinds(pages: list[PageWords]) -> list[tuple[str, str]]:
    return [(kind, text) for kind, text, _ in _texts(pages)]


def test_caption_between_pages_does_not_split_the_sentence() -> None:
    first = _column(
        [
            "The lesion volume was measured in every",
            "animal and compared across the groups:",
            "it was similar between contusion and dural",
        ],
        60,
        600,
    )
    second = _words("Fig. 6. Lesion volume in each group of the study.", 60, 90, size=8)
    second += _column(["allograft groups and did not differ at all."], 60, 130)
    blocks = _kinds([_page(1, first), _page(2, second)])
    assert blocks == [
        (
            "paragraph",
            "The lesion volume was measured in every animal and compared across the groups: "
            "it was similar between contusion and dural allograft groups and did not differ "
            "at all.",
        ),
        ("caption", "Fig. 6. Lesion volume in each group of the study."),
    ]


def test_figure_reference_opening_a_paragraph_is_not_a_caption() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _column(
        [
            "Figure 3 shows that the lesion volume was",
            "smaller in treated animals than in controls.",
        ],
        60,
        160,
    )
    blocks = _kinds([_page(1, words)])
    assert (
        "paragraph",
        "Figure 3 shows that the lesion volume was smaller in treated animals than in controls.",
    ) in blocks
    assert all(kind != "caption" for kind, _ in blocks)


def test_caption_label_on_its_own_line_joins_the_legend() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("Fig. 1", 60, 200, size=8, bold=True)
    words += _column(
        ["Schematic of the experimental design and", "timeline of the treatment."],
        60,
        230,
        size=8,
    )
    blocks = _kinds([_page(1, words)])
    assert (
        "caption",
        "Fig. 1 Schematic of the experimental design and timeline of the treatment.",
    ) in blocks


def test_legend_paragraphs_in_small_type_stay_together() -> None:
    words = _column(LEFT, 60, 100)
    words += _words("Figure 2. Effect on body weight.", 60, 200, size=8)
    words += _words("(B) Data are mean and SEM of ten litters.", 60, 210, size=8)
    words += _column(RIGHT[:2], 60, 240)
    blocks = _kinds([_page(1, words)])
    assert (
        "caption",
        "Figure 2. Effect on body weight. (B) Data are mean and SEM of ten litters.",
    ) in blocks


def test_caption_does_not_swallow_the_text_of_the_next_page() -> None:
    first = _column(LEFT, 60, 100)
    first += _words("Fig. 2. Thrombus weight in each group; *P < 0.05 and", 60, 600, size=7.5)
    second = _column(
        ["Plasma samples were collected at the end", "of the study for analysis."], 60, 90, size=8
    )
    second += _column(RIGHT, 60, 130)
    captions = [
        text for kind, text in _kinds([_page(1, first), _page(2, second)]) if kind == "caption"
    ]
    assert captions == ["Fig. 2. Thrombus weight in each group; *P < 0.05 and"]


def test_superscript_rows_rejoin_their_line_but_running_heads_do_not() -> None:
    above = _words("supplies has led to a better understanding", 60, 88)
    line = _words("reducing the severity of stroke.", 60, 100)
    start = line[-1].x1 + 0.1
    citation = Word("15,16,18", start, start + 26.0, 98.2, 104.8, 6.6)
    line += _words("Kucinski et al. reported", citation.x1 + 3, 100)
    head = _words("Research Article", 400, 60, size=7)
    rows = _attach_scripts([head, above, [citation], line])
    assert len(rows) == 3
    assert citation in rows[2]
    assert rows[0] == head


def test_running_heads_differing_in_digits_and_punctuation_are_removed() -> None:
    pages = []
    for number in range(1, 5):
        head = (
            f"{290 + number} R.F. Schinazi / Antiviral Research 28 (1995)"
            if number % 2 == 0
            else f"R,F. Schinazi / Antiviral Research 28 (1995) {290 + number}"
        )
        words = _words(head, 60, 70, size=8)
        words += _column(LEFT, 60, 100)
        pages.append(_page(number, words))
    text = " ".join(text for _, text in _kinds(pages))
    assert "Schinazi" not in text


def test_first_page_copyright_footer_does_not_split_the_sentence() -> None:
    first = _column(["The dams were weighed every", "morning before the dose was"], 60, 690)
    first += _words("\N{COPYRIGHT SIGN} 2016 American Chemical Society 3432", 60, 740, size=7)
    second = _column(["given by gavage to each animal."], 60, 90)
    blocks = _kinds([_page(1, first), _page(2, second)])
    assert blocks == [
        (
            "paragraph",
            "The dams were weighed every morning before the dose was given by gavage "
            "to each animal.",
        )
    ]


def test_statistics_run_in_heading_without_bold_is_recognised() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _column(
        [
            "Statistical Analysis. Data were analyzed with",
            "one-way ANOVA and Tukey post hoc tests.",
        ],
        60,
        160,
    )
    blocks = _texts([_page(1, words)])
    assert ("heading", "Statistical Analysis", RUN_IN_LEVEL) in blocks
    assert any(text.startswith("Data were analyzed") for _, text, _ in blocks)


def test_run_in_heading_at_the_top_of_a_column_opens_a_new_paragraph() -> None:
    left = _column(LEFT, 60, 100)
    right = _words("Statistical analysis.", 320, 100, bold=True)
    right += _words("Group means were compared", 320 + 21 * 5 + 6, 100)
    right += _column(RIGHT[1:], 320, 112)
    blocks = _texts([_page(1, left + right)])
    assert ("heading", "Statistical analysis", RUN_IN_LEVEL) in blocks


def test_italic_journal_name_in_references_is_not_a_run_in_heading() -> None:
    words = _words("References", 60, 60, bold=True)
    words += _words("Drug Des. Dev. Ther.", 60, 80, italic=True)
    words += _words("2015, 9, 2089 to 2100 and more", 60 + 20 * 5 + 6, 80)
    words += _column(LEFT[1:], 60, 92)
    blocks = _texts([_page(1, words)])
    assert not any(kind == "heading" and text.startswith("Drug") for kind, text, _ in blocks)


def test_outdented_bold_heading_survives_the_margin_filter() -> None:
    # Manoscritti degli autori: "Results" a sinistra del blocco di testo.
    words = _column(LEFT * 4, 150, 80)
    words += _words("Results", 90, 400, size=12, bold=True)
    words += _column(RIGHT * 2, 150, 420)
    blocks = _texts([_page(1, words)])
    assert ("heading", "Results", 1) in blocks


def test_sentence_tail_and_codes_are_not_headings() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("CA, USA).", 60, 160)
    words += _column(RIGHT[:2], 60, 190)
    words += _words("1385/ENDO:29:2:217", 60, 230, bold=True)
    words += _column(RIGHT[2:], 60, 250)
    blocks = _texts([_page(1, words)])
    assert not any(kind == "heading" for kind, _, _ in blocks)


def test_major_section_in_smaller_type_stays_at_level_one() -> None:
    words = _words("Discussion", 60, 60, size=12, bold=True)
    words += _column(LEFT, 60, 80)
    words += _words("Materials and Methods", 60, 170, size=10, bold=True)
    words += _column(RIGHT, 60, 190)
    blocks = _texts([_page(1, words)])
    assert ("heading", "Materials and Methods", 1) in blocks


def test_section_heading_does_not_absorb_the_subheading_below() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("Results", 60, 170, size=11)
    words += _words("ICH model preparation", 60, 183, size=11)
    words += _column(RIGHT, 60, 210)
    headings = [text for kind, text, _ in _texts([_page(1, words)]) if kind == "heading"]
    assert headings == ["Results", "ICH model preparation"]


def test_abbreviations_note_in_a_legend_is_not_a_run_in_heading() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("Abbreviations:", 60, 160, bold=True)
    words += _words("TEM, transmission electron microscopy", 60 + 14 * 5 + 6, 160)
    blocks = _texts([_page(1, words)])
    assert not any(kind == "heading" for kind, _, _ in blocks)


def test_publisher_line_is_not_a_heading() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("2010 WILEY-LISS, INC.", 60, 170, bold=True)
    words += _column(RIGHT, 60, 200)
    assert not any(kind == "heading" for kind, _, _ in _texts([_page(1, words)]))


def test_side_by_side_headings_are_split_when_the_first_is_a_section() -> None:
    words = _column(LEFT[:4], 60, 60)
    words += _words("ABSTRACT", 60, 120, bold=True) + _words("ARTICLE HISTORY", 420, 120, bold=True)
    words += _column(RIGHT, 60, 140)
    headings = [text for kind, text, _ in _texts([_page(1, words)]) if kind == "heading"]
    assert headings[0] == "ABSTRACT"


def test_plain_numbered_section_heading_alone_in_its_band_is_a_heading() -> None:
    # Elsevier: "1. Introduction" in tondo, nella stessa banda solo con se stesso.
    words = _column(LEFT, 60, 100)
    words += _words("1. Introduction", 60, 200)
    words += _column(RIGHT, 60, 220)
    assert ("heading", "1. Introduction", 1) in _texts([_page(1, words)])


@pytest.mark.parametrize(
    ("first_line", "heading"),
    [
        ("2.10. Statistical Analysis. All data were analyzed with", "2.10. Statistical Analysis"),
        ("Statistical analysis The investigators were blind to", "Statistical analysis"),
    ],
)
def test_statistics_run_in_variants(first_line: str, heading: str) -> None:
    words = _column(LEFT[:4], 60, 100)
    label_words = len(heading.split())
    tokens = first_line.split()
    cursor = 60.0
    for index, token in enumerate(tokens):
        bold = index < label_words and "The" in first_line
        width = 0.5 * BODY * len(token)
        words.append(Word(token, cursor, cursor + width, 160, 160 + BODY, BODY, bold=bold))
        cursor += width + 0.3 * BODY
    words += _column(["Tukey post hoc tests were used for all groups."], 60, 172)
    blocks = _texts([_page(1, words)])
    assert ("heading", heading, RUN_IN_LEVEL) in blocks


def test_statistics_run_in_separated_by_a_wide_space() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("Statistical Analysis", 60, 160)
    # Spazio piu largo di quello fra parole ma senza colonne: 12 punti.
    words += _words("Results are presented as means and SEM.", 170, 160)
    blocks = _texts([_page(1, words)])
    assert ("heading", "Statistical Analysis", RUN_IN_LEVEL) in blocks


def test_lowercase_section_heading_in_bold_is_a_heading() -> None:
    words = _column(LEFT[:4], 60, 100)
    words += _words("data analyses", 60, 170, bold=True)
    words += _column(RIGHT, 60, 190)
    assert any(
        kind == "heading" and text == "data analyses" for kind, text, _ in _texts([_page(1, words)])
    )


def test_repeated_manuscript_footer_above_the_margin_is_removed() -> None:
    pages = []
    for number in range(1, 5):
        words = _column(LEFT, 60, 100)
        words += _words(
            "Neurosci Lett. Author manuscript; available in PMC 2009 November 21.", 60, 716, size=8
        )
        pages.append(_page(number, words))
    text = " ".join(text for _, text, _ in _texts(pages))
    assert "Author manuscript" not in text


def test_doi_only_line_does_not_split_the_text() -> None:
    first = _column(["The dams were weighed every", "morning before the dose was"], 60, 100)
    first += _words("doi:10.1371/journal.pone.0012272.g001", 60, 124, size=8)
    first += _column(["given by gavage to each animal."], 60, 136)
    assert _texts([_page(1, first)]) == [
        (
            "paragraph",
            "The dams were weighed every morning before the dose was given by gavage "
            "to each animal.",
            0,
        )
    ]


def _pdf(content: str) -> bytes:
    encoded = content.encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        b"<< /Length " + str(len(encoded)).encode() + b" >>\nstream\n" + encoded + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\n"
        b"startxref\n" + str(xref).encode() + b"\n%%EOF\n"
    )
    return bytes(out)


def _line(font: str, x: float, y: float, text: str) -> str:
    return f"BT /{font} 10 Tf {x} {y} Td ({text}) Tj ET\n"


def test_real_pdf_sections_come_from_headings_not_from_fallback(tmp_path: Path) -> None:
    if _load_pdfplumber() is None:  # pragma: no cover - dipendenza del core
        pytest.skip("pdfplumber non installato")
    content = _line("F2", 72, 740, "Introduction")
    for index, text in enumerate(
        [
            "Earlier work gave the compound to dams at a high dose.",
            "We asked whether a lower dose changes maternal care.",
        ]
    ):
        content += _line("F1", 72, 722 - 12 * index, text)
    content += _line("F2", 72, 680, "Methods")
    for index, text in enumerate(
        [
            "Twenty dams were allocated to vehicle or compound.",
            "Each dam was one experimental unit in the analysis.",
        ]
    ):
        content += _line("F1", 72, 662 - 12 * index, text)
    content += _line("F2", 72, 620, "Results")
    content += _line("F1", 72, 602, "Maternal care did not differ between the groups.")
    path = tmp_path / "paper.pdf"
    path.write_bytes(_pdf(content))
    doc = PdfParser().parse(path)
    headings = [block.text for block in doc.blocks if block.kind == "heading"]
    assert headings == ["Introduction", "Methods", "Results"]
    after_methods = doc.blocks[[block.text for block in doc.blocks].index("Methods") + 1]
    assert after_methods.text.startswith("Twenty dams were allocated")
    assert "Earlier work" not in after_methods.text
    assert not any("pdfplumber" in warning for warning in doc.warnings)


def test_blocks_carry_the_page_where_they_begin() -> None:
    # Pagina 1: titolo, titolo in linea e paragrafo aperto a fine pagina; pagina 2:
    # la fine della frase e un paragrafo nuovo, poi una didascalia.
    first = _words("Methods", 60, 600, bold=True)
    first += _words("Animals.", 60, 640, bold=True)
    first += _words("Male mice were housed four per cage and", 60 + 8 * 5 + 3, 640)
    first += _column(["The dams were weighed every", "morning before the dose was"], 60, 700)
    second = _column(["given by gavage to each animal."], 60, 80)
    second += _column(["Pups were weaned at three weeks of age.", "All were genotyped."], 60, 120)
    second += _words("Fig. 1. Body weight of the dams.", 60, 400, size=8)
    blocks = reconstruct([_page(1, first), _page(2, second)]).blocks
    pages = {block.text.split()[0]: block.page for block in blocks}
    assert pages["Methods"] == 1
    assert pages["Animals"] == 1
    # Il paragrafo che continua sulla pagina 2 resta sulla pagina in cui comincia.
    assert pages["The"] == 1
    assert pages["Pups"] == 2
    assert pages["Fig."] == 2
    assert all(block.page is not None for block in blocks)


def test_non_pdf_blocks_have_no_page(tmp_path: Path) -> None:
    from ntruth.parsers.text import TextParser

    source = tmp_path / "methods.md"
    source.write_text("# Methods\n\nMice were housed four per cage.\n", encoding="utf-8")
    doc = TextParser().parse(source)
    assert doc.blocks
    assert all(block.page is None for block in doc.blocks)
