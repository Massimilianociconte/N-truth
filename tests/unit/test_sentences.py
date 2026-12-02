"""Divisione in frasi: abbreviazioni, forme societarie, iniziali e decimali.

Le frasi sono sintetiche. Ogni abbreviazione ha un controcaso: la frase vera
che finisce con un numero, una parentesi o una parola si divide ancora.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest

from ntruth.extract.sentences import sentence_spans, split_sentences
from ntruth.forensics.arrive import check_arrive
from ntruth.forensics.reading import parse_document


@pytest.mark.parametrize(
    "sentence",
    [
        "Rats were obtained from Acme Breeding S.r.l. (Milan, Italy) and housed in pairs.",
        "Rats were obtained from Acme Breeding, S. r. l., Milan, Italy, and housed in pairs.",
        "Diets were supplied by Mangimi Example S.p.A. (Rome) and stored at 4 °C.",
        "Mice came from Example Labs Inc. (Boston, MA) and were acclimated for a week.",
        "Mice came from Example Labs Ltd. (Oxford, UK) and were acclimated for a week.",
        "Reagents were from Example Chemical Co. (St. Louis, MO) unless stated otherwise.",
        "The model was described by Rossi et al. (2010) and later refined.",
        "Behaviour was scored as described by Rossi et al. In brief, rats were filmed.",
        "Several drugs (e.g. Diazepam) and solvents (i.e. DMSO) were tested.",
        "Samples are shown in Fig. 2 and in Figs. 3-4 of the supplement.",
        "Pups weighed approx. 6 g at birth and ca. 20 g at weaning.",
        "Treated vs. Control dams were compared with a t-test.",
        "The antibody (Cat. No. 1234, lot No. 56) was diluted 1:500.",
        "Results were compared (cf. Table 1) with the previous cohort.",
        "Rats were kindly provided by J. Smith and housed in pairs.",
        "Animals were supplied by a breeder in S. Pietro, Italy, and housed in pairs.",
        "The dose was 0.5 mg/kg given i.p. Daily for five days.",
        "The study was run in the U.S.A. Under an approved protocol.",
    ],
)
def test_abbreviations_do_not_end_the_sentence(sentence: str) -> None:
    assert split_sentences(sentence) == [sentence]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Twenty dams were used. Pups were weaned at day 21.",
            ["Twenty dams were used.", "Pups were weaned at day 21."],
        ),
        (
            "Each group had n = 10. 5 dams were excluded.",
            ["Each group had n = 10.", "5 dams were excluded."],
        ),
        (
            "Doses were 1 mg/kg (Fig. 1). The vehicle was saline!  Was it blinded? Yes.",
            ["Doses were 1 mg/kg (Fig. 1).", "The vehicle was saline!", "Was it blinded?", "Yes."],
        ),
        (
            "Mice were bought from Example Labs Inc. They were housed in pairs.",
            # Scelta documentata: la forma societaria non chiude la frase.
            ["Mice were bought from Example Labs Inc. They were housed in pairs."],
        ),
        (
            "Dams were assigned to group A. The rest were controls.",
            # Iniziale di una lettera: la frase non si chiude (scelta documentata).
            ["Dams were assigned to group A. The rest were controls."],
        ),
        (
            "The answer is no. Then the count was repeated.",
            ["The answer is no.", "Then the count was repeated."],
        ),
    ],
)
def test_real_sentence_ends_still_split(text: str, expected: list[str]) -> None:
    assert split_sentences(text) == expected


def test_lowercase_after_a_period_does_not_open_a_sentence() -> None:
    assert len(split_sentences("Dams received 2.5 mg/kg/day p.o. and pups were weighed.")) == 1


def test_spans_are_contiguous_and_cover_the_text() -> None:
    text = "Dams (n = 10; vehicle) were treated. Pups were weighed; litters culled. Done"
    spans = sentence_spans(text, semicolon=True)
    assert spans[0][0] == 0
    assert spans[-1][1] == len(text)
    assert all(left[1] == right[0] for left, right in pairwise(spans))
    pieces = [text[start:end].strip() for start, end in spans]
    assert pieces == [
        "Dams (n = 10;",
        "vehicle) were treated.",
        "Pups were weighed;",
        "litters culled.",
        "Done",
    ]
    assert len(sentence_spans(text)) == 3


def test_long_unpunctuated_text_is_one_span() -> None:
    text = " ".join(f"{value}.5" for value in range(20000))
    assert sentence_spans(text) == [(0, len(text))]


def test_arrive_quote_is_not_cut_at_a_company_abbreviation(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.md"
    source.write_text(
        "# Methods\n\n## Animals\n\n"
        "Forty male C57BL/6J mice (8 weeks old, 22-25 g) were obtained from Example "
        "Breeding, S.r.l. (S. Pietro, Italy) and housed four per cage. The primary "
        "outcome was body weight.\n",
        encoding="utf-8",
    )
    report = check_arrive(parse_document(source))
    animals = next(item for item in report.items if item.key == "experimental_animals")
    quotes = [quote.text for quote in animals.quotes]
    assert any("S.r.l. (S. Pietro, Italy) and housed four per cage." in text for text in quotes)
    assert not any(text.rstrip().endswith(", S.") for text in quotes)
