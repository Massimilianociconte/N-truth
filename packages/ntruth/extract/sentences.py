"""Divisione in frasi che rispetta abbreviazioni, sigle e decimali.

Un punto chiude la frase solo se e seguito da spazio (o dalla fine del testo) e
la parola dopo non comincia in minuscolo. Non chiudono la frase:

- i decimali e le sigle senza spazio ("0.5", "S.r.l", "i.p");
- le abbreviazioni di uso corrente nei Metodi: "e.g.", "i.e.", "et al.",
  "Fig."/"Figs.", "approx.", "ca.", "vs.", "cf.", "No. 12";
- le forme societarie: "Inc.", "Ltd.", "Co.", "Corp.", "S.r.l.", "S.p.A.";
- le sigle puntate ("U.S.A.", "i.p.", "s.c.") e le iniziali di una lettera
  ("J. Smith", "S. Pietro", "S. r. l." con gli spazi).

Scelta documentata: una di queste forme alla vera fine di una frase la unisce
alla successiva ("... from Envigo Ltd. All mice ..."). Una citazione un po'
piu lunga costa meno di una citazione troncata a meta del nome di un fornitore,
e le stesse forme in mezzo alla frase sono molto piu frequenti. Per la stessa
ragione "group A. Next" resta una frase sola.

Gli intervalli restituiti sono contigui e coprono tutto il testo: lo spazio
dopo il punto appartiene alla frase successiva, come nella divisione
precedente dell'estrattore.
"""

from __future__ import annotations

import re

__all__ = ["sentence_spans", "split_sentences"]

#: Abbreviazioni che non chiudono mai la frase (minuscolo, senza punto finale).
_ABBREVIATIONS = frozenset(
    {
        # latino e rimandi
        "e.g",
        "eg",
        "i.e",
        "ie",
        "et al",
        "al",
        "cf",
        "viz",
        "vs",
        "approx",
        "ca",
        "fig",
        "figs",
        "eq",
        "eqs",
        "ref",
        "refs",
        "suppl",
        "resp",
        # forme societarie e titoli
        "inc",
        "ltd",
        "co",
        "corp",
        "llc",
        "plc",
        "pty",
        "ltda",
        "dr",
        "prof",
        "mr",
        "mrs",
        "ms",
        "st",
        "dept",
        "univ",
        # tassonomia
        "sp",
        "spp",
        "subsp",
        "var",
        "cv",
        # cataloghi: "Cat. No. 1234", "Cat. #5"
        "cat",
    }
)
#: Abbreviazioni che valgono solo davanti a un numero: "No. 1234", "Cat. No. 5".
_NUMBERED_ABBREVIATIONS = frozenset({"no", "nos", "nr", "vol", "pp"})
#: Sigle puntate: lettere separate da punti ("S.r.l", "S.p.A", "i.p", "U.S.A").
_DOTTED = re.compile(r"(?:[A-Za-z]{1,4}\.)+[A-Za-z]{1,4}")
#: Candidati: punto, punto esclamativo o interrogativo (anche ripetuti) seguiti
#: da eventuali virgolette e da spazio o fine del testo; oppure il punto e virgola.
_CANDIDATE = re.compile(r"[.!?]+[\"'\u201d\u2019]?(?=\s|$)|;")
#: Primo carattere dopo il candidato, oltre gli spazi (letto senza copiare il resto
#: del testo: un paragrafo di soli numeri puo superare gli 80 000 caratteri).
_NEXT = re.compile(r"\s*(\S)")
#: Parola che precede il punto, cercata in una finestra corta.
_TOKEN = re.compile(r"\S*$")
_OPENING = "([{\"'\u201c\u2018"


def _abbreviation(token: str, following: str) -> bool:
    """Vero se il punto dopo ``token`` appartiene a un'abbreviazione."""

    word = token.lstrip(_OPENING)
    if not word:
        return False
    lowered = word.casefold()
    if lowered in _ABBREVIATIONS:
        return True
    if lowered in _NUMBERED_ABBREVIATIONS:
        return following[:1].isdigit() or following[:1] == "#"
    if len(word) == 1 and word.isalpha():
        # Iniziale: "J. Smith", "S. Pietro", "S. r. l.".
        return True
    return _DOTTED.fullmatch(word) is not None


def sentence_spans(text: str, *, semicolon: bool = False) -> list[tuple[int, int]]:
    """Intervalli ``(inizio, fine)`` delle frasi, contigui e senza buchi.

    Con ``semicolon`` anche il punto e virgola chiude la frase: l'estrattore
    legge le proposizioni coordinate ("vehicle; n = 10") come unita separate.
    """

    spans: list[tuple[int, int]] = []
    start = 0
    for match in _CANDIDATE.finditer(text):
        end = match.end()
        if match.group(0) == ";":
            if not semicolon:
                continue
        else:
            following = _NEXT.match(text, end)
            first = following.group(1) if following else ""
            # Dopo il punto la frase nuova non comincia in minuscolo ne con
            # punteggiatura che continua la precedente ("... et al., 2010").
            if first and (first.islower() or first in ",;:"):
                continue
            if match.group(0) == ".":
                window = text[max(0, match.start() - 40) : match.start()]
                token = _TOKEN.search(window)
                if token is not None and _abbreviation(token.group(0), first):
                    continue
        if end > start:
            spans.append((start, end))
            start = end
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def split_sentences(text: str) -> list[str]:
    """Frasi del testo, con spazi normalizzati e senza frasi vuote."""

    out: list[str] = []
    for start, end in sentence_spans(text):
        sentence = " ".join(text[start:end].split())
        if sentence:
            out.append(sentence)
    return out
