"""Audit deterministico dei dati di training: qualita, ridondanza, leakage, contaminazione.

Lavora su viste minime dei record canonici (``AuditRow``), cosi da poter
scorrere centinaia di migliaia di esempi in memoria. Nessuna funzione modifica
le fonti. I controlli vanno oltre l'uguaglianza di stringa:

- duplicati esatti su testo normalizzato (NFKC, minuscole, spazi);
- quasi-duplicati con MinHash e LSH su 5-grammi di parole (Jaccard stimato);
- firme di template: numeri, numeri in lettere e termini di unita sostituiti da
  segnaposto, per scoprire rese diverse dello stesso modello di frase;
- leakage di famiglia: la stessa famiglia (studio, lignaggio, generatore,
  template, bundle) presente in split diversi;
- contaminazione: 13-grammi di parole condivisi con i testi di valutazione;
- etichette incoerenti: stesso testo con target diversi.

La vicinanza semantica senza sovrapposizione lessicale (parafrasi profonde)
richiede un modello di embedding: non e coperta qui ed e dichiarata come limite.
"""

from __future__ import annotations

import hashlib
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ntruth.extract.lexicon import lookup_entity

__all__ = [
    "AuditRow",
    "cross_split_group_leakage",
    "exact_duplicates",
    "guess_language",
    "inconsistent_labels",
    "length_profile",
    "minhash_signatures",
    "near_duplicate_pairs",
    "ngram_contamination",
    "normalize_for_dedup",
    "template_signature",
]


@dataclass(frozen=True, slots=True)
class AuditRow:
    sample_id: str
    source: str
    split: str
    text: str
    target_hash: str
    groups: Mapping[str, str] = field(default_factory=dict)


_WS = re.compile(r"\s+")
_WORD = re.compile(r"[\wÀ-ɏ]+(?:[-'][\wÀ-ɏ]+)*")
_NUMBER_WORDS = frozenset(
    [
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "hundred",
    ]
)
_EN = frozenset(
    [
        "the",
        "and",
        "of",
        "in",
        "to",
        "was",
        "were",
        "with",
        "for",
        "by",
        "from",
        "each",
        "on",
        "at",
        "as",
        "that",
        "is",
        "are",
        "this",
    ]
)
_IT = frozenset(
    [
        "il",
        "la",
        "di",
        "e",
        "che",
        "per",
        "con",
        "del",
        "della",
        "sono",
        "stato",
        "stati",
        "ogni",
        "nel",
        "nella",
        "dei",
    ]
)


def normalize_for_dedup(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def text_hash(text: str) -> str:
    return hashlib.sha256(normalize_for_dedup(text).encode("utf-8")).hexdigest()


def guess_language(text: str) -> str:
    """Lingua dominante per conteggio di parole funzionali (en, it o und)."""

    words = [word.casefold() for word in _WORD.findall(text[:4000])]
    english = sum(word in _EN for word in words)
    italian = sum(word in _IT for word in words)
    if english == italian:
        return "und"
    return "en" if english > italian else "it"


def length_profile(lengths: Sequence[int]) -> dict[str, float | int]:
    """Quantili di lunghezza; ``lengths`` in caratteri o token stimati."""

    if not lengths:
        return {"n": 0}
    ordered = sorted(lengths)

    def quantile(q: float) -> int:
        return ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1)))]

    return {
        "n": len(ordered),
        "min": ordered[0],
        "p50": quantile(0.5),
        "p90": quantile(0.9),
        "p99": quantile(0.99),
        "max": ordered[-1],
        "mean": round(statistics.fmean(ordered), 1),
    }


def estimated_tokens(text: str) -> int:
    """Stima grezza (circa 3.8 caratteri per token nei testi biomedici inglesi).

    Va sostituita dal conteggio con il tokenizer ufficiale del checkpoint scelto.
    """

    return max(1, round(len(text) / 3.8))


def template_signature(text: str) -> str:
    """Scheletro della frase: numeri e termini di unita diventano segnaposto."""

    tokens: list[str] = []
    for word in _WORD.findall(text.casefold()):
        if any(char.isdigit() for char in word) or word in _NUMBER_WORDS:
            tokens.append("#")
        elif lookup_entity(word) is not None:
            tokens.append("U")
        else:
            tokens.append(word)
    return " ".join(tokens)


def exact_duplicates(rows: Iterable[AuditRow]) -> dict[str, list[str]]:
    """Gruppi di record con lo stesso testo normalizzato (solo gruppi con piu record)."""

    groups: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        groups[text_hash(row.text)].append(row.sample_id)
    return {key: ids for key, ids in groups.items() if len(ids) > 1}


def inconsistent_labels(rows: Iterable[AuditRow]) -> dict[str, set[str]]:
    """Testi identici con target diversi: etichette incoerenti o task diversi."""

    targets: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        targets[text_hash(row.text)].add(row.target_hash)
    return {key: values for key, values in targets.items() if len(values) > 1}


# ------------------------------------------------------------------ MinHash

_MERSENNE = (1 << 31) - 1


def _shingles(text: str, size: int = 5) -> set[str]:
    words = [word.casefold() for word in _WORD.findall(text)]
    if len(words) >= size:
        return {" ".join(words[index : index + size]) for index in range(len(words) - size + 1)}
    compact = normalize_for_dedup(text)
    return {compact[index : index + size] for index in range(max(1, len(compact) - size + 1))}


def _shingle_hashes(text: str) -> np.ndarray:
    values = [
        int.from_bytes(hashlib.blake2b(item.encode("utf-8"), digest_size=8).digest(), "little")
        & 0x7FFFFFFF
        for item in _shingles(text)
    ]
    return np.asarray(values or [0], dtype=np.uint64)


def minhash_signatures(
    texts: Sequence[str], permutations: int = 64, seed: int = 20260927
) -> np.ndarray:
    """Firme MinHash (permutazioni affini modulo 2^31-1), deterministiche."""

    generator = np.random.default_rng(seed)
    slopes = generator.integers(1, _MERSENNE, size=permutations, dtype=np.uint64)
    offsets = generator.integers(0, _MERSENNE, size=permutations, dtype=np.uint64)
    signatures = np.empty((len(texts), permutations), dtype=np.uint64)
    for index, text in enumerate(texts):
        hashes = _shingle_hashes(text)
        mixed = (np.outer(hashes, slopes) + offsets) % np.uint64(_MERSENNE)
        signatures[index] = mixed.min(axis=0)
    return signatures


def near_duplicate_pairs(
    signatures: np.ndarray,
    *,
    bands: int = 16,
    threshold: float = 0.8,
    max_bucket: int = 400,
) -> tuple[list[tuple[int, int, float]], int]:
    """Coppie con Jaccard stimato >= soglia e numero di bucket troppo grandi.

    I bucket oltre ``max_bucket`` (tipici dei template ripetuti) non vengono
    espansi in coppie: il loro conteggio e riportato a parte.
    """

    rows_per_band = signatures.shape[1] // bands
    seen: set[tuple[int, int]] = set()
    pairs: list[tuple[int, int, float]] = []
    oversized = 0
    for band in range(bands):
        buckets: dict[bytes, list[int]] = defaultdict(list)
        chunk = signatures[:, band * rows_per_band : (band + 1) * rows_per_band]
        for index in range(signatures.shape[0]):
            buckets[chunk[index].tobytes()].append(index)
        for members in buckets.values():
            if len(members) < 2:
                continue
            if len(members) > max_bucket:
                oversized += 1
                continue
            for left_index, left in enumerate(members):
                for right in members[left_index + 1 :]:
                    key = (left, right)
                    if key in seen:
                        continue
                    seen.add(key)
                    similarity = float(np.mean(signatures[left] == signatures[right]))
                    if similarity >= threshold:
                        pairs.append((left, right, similarity))
    return pairs, oversized


# ----------------------------------------------------------- leakage e contaminazione


def cross_split_group_leakage(rows: Iterable[AuditRow]) -> dict[str, dict[str, Any]]:
    """Per ogni chiave di raggruppamento, le famiglie presenti in piu split."""

    splits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    sizes: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        for key, value in row.groups.items():
            splits[key][value].add(row.split)
            sizes[key][value] += 1
    report: dict[str, dict[str, Any]] = {}
    for key, families in splits.items():
        leaking = {value: sorted(found) for value, found in families.items() if len(found) > 1}
        report[key] = {
            "families": len(families),
            "families_in_multiple_splits": len(leaking),
            "records_in_leaking_families": sum(sizes[key][value] for value in leaking),
            "largest_family": max(sizes[key].values()) if sizes[key] else 0,
            "examples": dict(list(leaking.items())[:5]),
        }
    return report


def ngrams(text: str, size: int = 13) -> set[tuple[str, ...]]:
    words = [word.casefold() for word in _WORD.findall(text)]
    return {tuple(words[index : index + size]) for index in range(len(words) - size + 1)}


def ngram_contamination(
    rows: Iterable[AuditRow], references: Mapping[str, str], size: int = 13
) -> dict[str, list[str]]:
    """Record che condividono almeno un ``size``-gramma con un testo di riferimento.

    ``references`` mappa l'identificativo di un testo di valutazione al testo.
    """

    index: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for reference_id, text in references.items():
        for gram in ngrams(text, size):
            index[gram].add(reference_id)
    hits: dict[str, list[str]] = {}
    for row in rows:
        matched: set[str] = set()
        for gram in ngrams(row.text, size):
            matched |= index.get(gram, set())
        if matched:
            hits[row.sample_id] = sorted(matched)
    return hits
