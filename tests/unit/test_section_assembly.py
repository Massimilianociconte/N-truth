"""Sezioni dal flusso di blocchi: didascalie, sommari strutturati e senza titolo.

I casi riproducono gli errori misurati su 444 PDF preclinici di sviluppo
(`docs/pdf-layout.md`): legende perse dentro Discussione e Bibliografia,
"Methods:" del sommario trattato come sezione Metodi, sommario senza titolo
confuso con il blocco di titolo e autori.
"""

from __future__ import annotations

from ntruth.parsers.base import RawBlock, RawDocument
from ntruth.parsers.registry import _assemble_text, caption_label, caption_role
from ntruth.schemas.document import Section, SectionRole

ABSTRACT_TEXT = (
    "Maternal exposure to the compound during gestation changed the behaviour of the "
    "offspring in adulthood. We treated pregnant dams with vehicle or compound from "
    "gestational day ten to birth and tested one male and one female pup per litter. "
    "Treated offspring spent less time in the open arms and made more errors in the maze. "
    "The effect persisted after cross-fostering and was absent when the compound was "
    "given after birth. These results suggest a prenatal window of vulnerability that "
    "should be considered in the design of future studies on this class of compounds."
)
METHODS_TEXT = " ".join(["Dams were housed singly and weighed every morning."] * 40)


def _blocks(*items: tuple[str, str] | tuple[str, str, int]) -> RawDocument:
    raw = RawDocument(parser="pdf")
    for item in items:
        kind, text, *level = item
        raw.blocks.append(RawBlock(kind=kind, text=text, level=level[0] if level else 0))  # type: ignore[arg-type]
    return raw


def _sections(raw: RawDocument) -> tuple[list[Section], str]:
    sections, _, text = _assemble_text("f", raw, [])
    return sections, text


def _roles(sections: list[Section]) -> list[tuple[str, SectionRole, str]]:
    return [(section.title, section.role, section.role_origin) for section in sections]


def test_caption_in_discussion_becomes_a_legend_and_the_discussion_resumes() -> None:
    raw = _blocks(
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Discussion", 1),
        ("paragraph", "The effect was larger in females than in males."),
        ("caption", "Fig. 3. Open arm time in each group (n = 10 litters per group)."),
        ("paragraph", "Previous studies reported similar effects in rats."),
    )
    sections, text = _sections(raw)
    assert _roles(sections)[1:] == [
        ("Discussion", SectionRole.DISCUSSION, "heading_match"),
        ("Fig. 3", SectionRole.FIGURE_LEGEND, "caption_block"),
        ("Discussion", SectionRole.DISCUSSION, "heading_match"),
    ]
    legend = sections[2]
    assert text[legend.start : legend.end].startswith("Fig. 3. Open arm time")
    # Titoli di didascalia e di ripresa non sono ripetuti nel testo.
    assert text.count("Discussion") == 1
    assert text.count("Fig. 3") == 1


def test_label_heading_keeps_its_legend_in_one_section() -> None:
    # JATS: etichetta "Figure 1" come titolo, legenda come didascalia.
    raw = _blocks(
        ("heading", "Results", 1),
        ("paragraph", "Open arm time decreased."),
        ("heading", "Figure 1", 3),
        ("caption", "Figure 1 Open arm time per litter."),
    )
    sections, _ = _sections(raw)
    assert [section.role for section in sections] == [
        SectionRole.RESULTS,
        SectionRole.FIGURE_LEGEND,
    ]


def test_captions_alone_do_not_prevent_the_declared_fallback() -> None:
    raw = _blocks(
        ("paragraph", METHODS_TEXT),
        ("caption", "Table 1. Body weight per group."),
    )
    warnings: list[str] = []
    sections, _, _ = _assemble_text("f", raw, warnings)
    assert sections[0].role is SectionRole.METHODS
    assert sections[0].role_origin == "fallback_no_headings"
    assert sections[1].role is SectionRole.TABLE_CAPTION
    assert warnings


def test_caption_label_and_role() -> None:
    assert caption_label("FIGURE 3 | Perioperative treatment") == "FIGURE 3"
    assert caption_label("Supplementary Table S1. Primers") == "Supplementary Table S1"
    assert caption_role("Supplementary Table S1") is SectionRole.TABLE_CAPTION
    assert caption_role("Fig. 2") is SectionRole.FIGURE_LEGEND


def test_structured_abstract_parts_are_not_article_sections() -> None:
    raw = _blocks(
        ("heading", "Abstract", 1),
        ("heading", "Background", 6),
        ("paragraph", "Prenatal exposure may change behaviour."),
        ("heading", "Methods", 6),
        ("paragraph", "Forty dams were treated with vehicle or compound."),
        ("heading", "Results", 6),
        ("paragraph", "Offspring of treated dams spent less time in open arms."),
        ("heading", "Conclusions", 6),
        ("paragraph", "There is a prenatal window of vulnerability."),
        ("heading", "Introduction", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Results", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Discussion", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    roles = [(section.title, section.role) for section in sections]
    assert roles[:5] == [
        ("Abstract", SectionRole.ABSTRACT),
        ("Background", SectionRole.ABSTRACT),
        ("Methods", SectionRole.ABSTRACT),
        ("Results", SectionRole.ABSTRACT),
        ("Conclusions", SectionRole.ABSTRACT),
    ]
    assert roles[5:] == [
        ("Introduction", SectionRole.INTRODUCTION),
        ("Methods", SectionRole.METHODS),
        ("Results", SectionRole.RESULTS),
        ("Discussion", SectionRole.DISCUSSION),
    ]


def test_short_introduction_is_not_mistaken_for_an_abstract_part() -> None:
    raw = _blocks(
        ("heading", "Introduction", 1),
        ("paragraph", "Prenatal exposure may change behaviour."),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Results", 1),
        ("paragraph", "Short results."),
        ("heading", "Discussion", 1),
        ("paragraph", "Short discussion."),
    )
    sections, _ = _sections(raw)
    assert [section.role for section in sections] == [
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
        SectionRole.RESULTS,
        SectionRole.DISCUSSION,
    ]


def test_untitled_abstract_is_found_in_the_front_matter() -> None:
    raw = _blocks(
        ("paragraph", "Prenatal exposure and offspring behaviour"),
        ("paragraph", "Ada Rossi, Carlo Bianchi, Department of Neuroscience, University of Pisa"),
        ("paragraph", ABSTRACT_TEXT),
        ("paragraph", "Keywords: prenatal, dams, litters"),
        ("heading", "Introduction", 1),
        ("paragraph", METHODS_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, text = _sections(raw)
    abstract = next(section for section in sections if section.role is SectionRole.ABSTRACT)
    assert abstract.role_origin == "front_matter_paragraph"
    assert text[abstract.start : abstract.end] == ABSTRACT_TEXT
    assert "Abstract" not in text
    assert [section.role for section in sections][-2:] == [
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
    ]


def test_affiliations_are_not_an_abstract() -> None:
    affiliations = " ".join(
        ["Department of Neuroscience, University of Pisa, Pisa, Italy. Institute of Biology."] * 10
    )
    raw = _blocks(
        ("paragraph", affiliations),
        ("heading", "Introduction", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    assert all(section.role is not SectionRole.ABSTRACT for section in sections)


def test_methods_subsection_in_the_abstract_does_not_open_the_methods() -> None:
    raw = _blocks(
        ("paragraph", "Objective: to test prenatal exposure."),
        ("heading", "Subjects", 6),
        ("paragraph", "Eighteen piglets of either sex."),
        ("heading", "Materials and Methods", 1),
        ("heading", "Animals", 2),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    subjects = next(section for section in sections if section.title == "Subjects")
    assert subjects.role is SectionRole.OTHER
    animals = next(section for section in sections if section.title == "Animals")
    assert animals.role is SectionRole.SAMPLE_DESCRIPTION


def test_reference_list_without_heading_becomes_references() -> None:
    raw = _blocks(
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
        ("paragraph", "1. Smith JA, Jones B. Maternal exposure. J Neurosci 2001;21:100-9."),
        ("paragraph", "2. Rossi A, Bianchi C. Litter effects. Behav Brain Res 2010;5:1-8."),
        ("paragraph", "3. Lazic SE, Essioux L. Improving design. BMC Neurosci 2013;14:37."),
        ("paragraph", "Supplementary text continues here."),
    )
    sections, _ = _sections(raw)
    assert [(s.role, s.role_origin) for s in sections] == [
        (SectionRole.METHODS, "heading_match"),
        (SectionRole.REFERENCES, "reference_list"),
        (SectionRole.METHODS, "heading_match"),
    ]


def test_two_citation_like_paragraphs_are_not_a_reference_list() -> None:
    raw = _blocks(
        ("heading", "Methods", 1),
        ("paragraph", "Smith JA, Jones B. described the model in 2001 and we followed it."),
        ("paragraph", "Rossi A, Bianchi C. refined it in 2010."),
    )
    sections, _ = _sections(raw)
    assert [s.role for s in sections] == [SectionRole.METHODS]


def test_long_front_matter_title_with_methods_words_is_not_a_subsection() -> None:
    raw = _blocks(
        ("heading", "Experimental Model of Cryptococcal Meningitis Treated with a New Agent", 1),
        ("paragraph", "Ada Rossi, Carlo Bianchi"),
        ("heading", "Abstract", 1),
        ("paragraph", ABSTRACT_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    assert sections[0].role is SectionRole.OTHER


INTRO_TEXT = " ".join(["Prenatal stress changes the developing brain in many ways."] * 40)


def test_titled_abstract_does_not_swallow_an_untitled_introduction() -> None:
    raw = _blocks(
        ("heading", "Abstract", 1),
        ("paragraph", ABSTRACT_TEXT),
        ("paragraph", INTRO_TEXT),
        ("paragraph", INTRO_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, text = _sections(raw)
    assert [(s.role, s.role_origin) for s in sections] == [
        (SectionRole.ABSTRACT, "heading_match"),
        (SectionRole.OTHER, "after_abstract"),
        (SectionRole.METHODS, "heading_match"),
    ]
    assert text[sections[0].start : sections[0].end].endswith(ABSTRACT_TEXT)


def test_long_abstract_split_across_columns_stays_whole() -> None:
    # Il secondo pezzo comincia in minuscolo: continua il paragrafo del sommario.
    raw = _blocks(
        ("heading", "Abstract", 1),
        ("paragraph", ABSTRACT_TEXT + " " + ABSTRACT_TEXT),
        ("paragraph", "and " + ABSTRACT_TEXT + " " + ABSTRACT_TEXT),
        ("heading", "Introduction", 1),
        ("paragraph", INTRO_TEXT),
    )
    sections, _ = _sections(raw)
    assert [s.role for s in sections] == [SectionRole.ABSTRACT, SectionRole.INTRODUCTION]


def test_text_under_abstract_and_keywords_side_by_side_is_the_abstract() -> None:
    raw = _blocks(
        ("heading", "Abstract", 1),
        ("heading", "Keywords", 1),
        ("paragraph", ABSTRACT_TEXT),
        ("heading", "Introduction", 1),
        ("paragraph", INTRO_TEXT),
    )
    sections, _ = _sections(raw)
    assert [(s.role, s.role_origin) for s in sections][1] == (
        SectionRole.ABSTRACT,
        "beside_abstract_heading",
    )


def test_methods_subsection_words_inside_references_stay_references() -> None:
    raw = _blocks(
        ("heading", "References", 1),
        ("paragraph", "Turner PV, Brabb T, Pekow C. Administration of substances to laboratory"),
        ("heading", "Animals", 6),
        ("paragraph", "Routes of administration and factors to consider. JAALAS 2011;50:600-13."),
    )
    sections, _ = _sections(raw)
    assert [s.role for s in sections] == [SectionRole.REFERENCES, SectionRole.REFERENCES]


def test_journal_specific_abstract_parts_are_the_abstract() -> None:
    raw = _blocks(
        ("heading", "BACKGROUND AND PURPOSE", 2),
        ("paragraph", "Dual inhibitors may reduce neuropathic pain."),
        ("heading", "EXPERIMENTAL APPROACH", 2),
        ("paragraph", "Mice with nerve injury received the inhibitor."),
        ("heading", "KEY RESULTS", 2),
        ("paragraph", "Allodynia was reduced."),
        ("heading", "Introduction", 1),
        ("paragraph", INTRO_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    assert [s.role for s in sections][:3] == [SectionRole.ABSTRACT] * 3
    assert sections[-1].role is SectionRole.METHODS


def test_background_right_before_introduction_is_the_abstract() -> None:
    raw = _blocks(
        ("heading", "Background", 1),
        ("paragraph", ABSTRACT_TEXT),
        ("heading", "Introduction", 1),
        ("paragraph", INTRO_TEXT),
        ("heading", "Methods", 1),
        ("paragraph", METHODS_TEXT),
    )
    sections, _ = _sections(raw)
    assert [s.role for s in sections] == [
        SectionRole.ABSTRACT,
        SectionRole.INTRODUCTION,
        SectionRole.METHODS,
    ]


def test_significance_box_is_not_taken_as_the_untitled_abstract() -> None:
    significance = " ".join(["This study shows why prenatal exposure matters for design."] * 10)
    raw = _blocks(
        ("paragraph", "Prenatal exposure and offspring behaviour"),
        ("heading", "Significance", 2),
        ("paragraph", significance),
        ("paragraph", "Ada Rossi, Carlo Bianchi"),
        ("paragraph", ABSTRACT_TEXT),
        ("heading", "Introduction", 1),
        ("paragraph", INTRO_TEXT),
    )
    sections, text = _sections(raw)
    abstract = next(s for s in sections if s.role is SectionRole.ABSTRACT)
    assert text[abstract.start : abstract.end] == ABSTRACT_TEXT
