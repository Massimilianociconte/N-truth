"""Decodifica vincolata dell'estrattore rapido: JSON dello schema del task, stringhe copiate.

Il modello base produce JSON valido nel 99.6% dei casi, ma il 6.9% delle menzioni
non si trova nel passaggio (parafrasi, simboli cambiati, "μm" al posto di "µm").
Qui la generazione resta greedy, ma a ogni passo si scarta ogni token che
porterebbe l'uscita fuori da:

- la **forma** del task (array, oggetti con le chiavi nell'ordine del prompt,
  tuple della lunghezza giusta, interi o ``null``);
- i **vocabolari chiusi** (tipi, quantificatori, fasi, relazioni);
- il **testo**: ogni stringa che il task dichiara copiata deve restare una
  sottostringa del passaggio, con la stessa normalizzazione della metrica
  (spazi compressi, maiuscole ignorate: ``fast_extract.mention_in_text``).

A JSON chiuso resta solo la fine della sequenza. Il vincolo non inventa nulla:
sceglie, fra i token che il modello preferisce, il primo compatibile. Un blocco
Markdown attorno al JSON (tre backtick, "json" facoltativo) resta ammesso: il
modello base apre cosi quasi ogni risposta, e vietarlo gli cambiava la traiettoria
(conteggi che diventavano ``[]``). ``parse_output`` lo ignora comunque.

Il parser e un automa a pila incrementale sui caratteri; i token (BPE a livello
di byte) diventano byte con la tabella inversa di GPT-2 e i caratteri UTF-8 spezzati
fra due token restano in attesa.

Il task ``general`` (istruzioni native di SciRIFF) non ha schema e non e vincolato.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ntruth.training.fast_extract import (
    COUNT_QUANTIFIERS,
    COUNT_STAGES,
    EVENT_TYPES,
    FastTask,
    TaskSpec,
)

# ---------------------------------------------------------------------------
# Schemi
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Copy:
    """Stringa copiata dal passaggio (anche vuota)."""


@dataclass(frozen=True, slots=True)
class Enum:
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IntOrNull:
    pass


@dataclass(frozen=True, slots=True)
class Array:
    item: Schema


@dataclass(frozen=True, slots=True)
class Tuple:
    items: tuple[Schema, ...]


@dataclass(frozen=True, slots=True)
class Object:
    fields: tuple[tuple[str, Schema], ...]


Schema = Copy | Enum | IntOrNull | Array | Tuple | Object

_EVENT_LIST_FIELDS = {"objects", "using", "settings", "products"}


def schema_for(spec: TaskSpec, unit_types: Sequence[str]) -> Schema | None:
    """Lo schema dell'uscita per il task; None per ``general`` (non vincolato)."""

    if spec.task is FastTask.ENTITIES:
        items: tuple[Schema, ...] = (Copy(), Enum(tuple(spec.entity_types)))
        if spec.with_roles:
            items = (*items, Enum(("C", "M", "")))
        return Array(Tuple(items))
    if spec.task is FastTask.COUNTS:
        fields: tuple[tuple[str, Schema], ...] = (
            ("quote", Copy()),
            ("n", IntOrNull()),
            ("low", IntOrNull()),
            ("high", IntOrNull()),
            ("quantifier", Enum(COUNT_QUANTIFIERS)),
            (
                "unit",
                Enum((*unit_types, "") if spec.count_unit_optional else tuple(unit_types)),
            ),
        )
        if spec.count_stages:
            fields = (*fields, ("stage", Enum(("", *COUNT_STAGES))))
        return Array(Object(fields))
    if spec.task is FastTask.QUANTITIES:
        return Array(
            Object(tuple((key, Copy()) for key in ("quantity", "unit", "entity", "property")))
        )
    if spec.task is FastTask.EVENTS:
        event: list[tuple[str, Schema]] = [("action", Copy())]
        if spec.event_typed:
            event.append(("type", Enum(tuple(EVENT_TYPES))))
        for name in spec.event_fields:
            event.append((name, Array(Copy()) if name in _EVENT_LIST_FIELDS else Copy()))
        return Array(Object(tuple(event)))
    if spec.task is FastTask.RELATIONS:
        return Array(Tuple((Enum(tuple(spec.relation_types)), Copy(), Copy())))
    return None


# ---------------------------------------------------------------------------
# Parser incrementale
# ---------------------------------------------------------------------------

_WS = re.compile(r"\s+")
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_MAX_DIGITS = 9

# Frame della pila (tuple immutabili: copiare lo stato costa una copia della lista).
#   ("V", schema)                      atteso un valore
#   ("A", item, state, seen)           array: 0 aperto, 1 dopo un valore, 2 dopo la virgola,
#                                      3 elemento ripetuto troppe volte (solo chiusura);
#                                      seen = chiavi degli elementi gia chiusi
#   ("T", items, index, state, values) tupla: come l'array, index = valori iniziati,
#                                      values = stringhe gia chiuse
#   ("O", fields, index, state, values) oggetto: 0 aperto, 1 dopo un valore, 2 dopo la
#                                      virgola, 4 dopo la chiave (attesi i due punti)
#   ("K", key, buffer, escape)         chiave in lettura
#   ("S", schema, buffer, escape)      stringa in lettura (Copy o Enum)
#   ("N", digits)                      intero in lettura
#   ("L", literal, position)           letterale in lettura ("null")
#   ("FO", buffer)                     blocco Markdown di apertura, facoltativo
#   ("FE", fenced, buffer)             dopo il valore: chiusura del blocco se aperto
Frame = tuple[Any, ...]

_FENCES = ("```json", "```")


class JsonPrefix:
    """Automa a pila: accetta solo prefissi di un'uscita valida per lo schema e il testo."""

    __slots__ = ("_folded", "stack")

    def __init__(self, schema: Schema, text: str, *, _folded: str | None = None) -> None:
        self._folded = _folded if _folded is not None else _fold(text)
        self.stack: list[Frame] = [("FE", False, ""), ("V", schema), ("FO", "")]

    def clone(self) -> JsonPrefix:
        other = JsonPrefix.__new__(JsonPrefix)
        other._folded = self._folded
        other.stack = list(self.stack)
        return other

    @property
    def complete(self) -> bool:
        return not self.stack or self.stack == [("FE", False, "")]

    def feed(self, chars: str) -> bool:
        return all(self._char(c) for c in chars)

    # -- caratteri -----------------------------------------------------------

    def _char(self, c: str) -> bool:
        while True:
            if not self.stack:
                return c.isspace()
            top = self.stack[-1]
            kind = top[0]
            if kind == "FO":
                return self._fence_open(top[1], c)
            if kind == "FE":
                return self._fence_close(top, c)
            if kind == "V":
                return self._start_value(top[1], c)
            if kind == "N":
                if c.isdigit() and len(top[1]) < _MAX_DIGITS and top[1] != "0":
                    self.stack[-1] = ("N", top[1] + c)
                    return True
                self.stack.pop()  # il numero finisce qui: il carattere va al contenitore
                continue
            if kind == "L":
                literal, position = top[1], top[2]
                if literal[position] != c:
                    return False
                if position + 1 == len(literal):
                    self.stack.pop()
                else:
                    self.stack[-1] = ("L", literal, position + 1)
                return True
            if kind in ("S", "K"):
                return self._string_char(top, c)
            if kind == "A":
                return self._array_char(top, c)
            if kind == "T":
                return self._tuple_char(top, c)
            return self._object_char(top, c)

    def _fence_open(self, buffer: str, c: str) -> bool:
        if not buffer and c.isspace():
            return True
        if any(f.startswith(buffer + c) for f in _FENCES):
            self.stack[-1] = ("FO", buffer + c)
            return True
        if buffer in _FENCES and c.isspace():
            self.stack.pop()
            self.stack[0] = ("FE", True, "")
            return True
        if buffer:
            return False
        self.stack.pop()  # nessun blocco: il carattere apre il valore
        return self._char(c)

    def _fence_close(self, top: Frame, c: str) -> bool:
        _, fenced, buffer = top
        if not fenced:
            return c.isspace()
        if not buffer and c.isspace():
            return True
        if "```".startswith(buffer + c):
            if buffer + c == "```":
                self.stack.pop()
            else:
                self.stack[-1] = ("FE", True, buffer + c)
            return True
        return False

    def _start_value(self, schema: Schema, c: str) -> bool:
        if c.isspace():
            return True
        if isinstance(schema, Array):
            if c != "[":
                return False
            self.stack[-1] = ("A", schema.item, 0, ())
        elif isinstance(schema, Tuple):
            if c != "[":
                return False
            self.stack[-1] = ("T", schema.items, 0, 0, ())
        elif isinstance(schema, Object):
            if c != "{":
                return False
            self.stack[-1] = ("O", schema.fields, 0, 0, ())
        elif isinstance(schema, Copy | Enum):
            if c != '"':
                return False
            self.stack[-1] = ("S", schema, "", "")
        else:
            if c.isdigit():
                self.stack[-1] = ("N", c)
            elif c == "n":
                self.stack[-1] = ("L", "null", 1)
            else:
                return False
        return True

    def _array_char(self, top: Frame, c: str) -> bool:
        _, item, state, seen = top
        if c.isspace():
            return True
        if state in (1, 3):
            if c == "," and state == 1:
                self.stack[-1] = ("A", item, 2, seen)
                return True
            if c == "]":
                self.stack.pop()
                return True
            return False
        if state == 0 and c == "]":
            self.stack.pop()
            return True
        self.stack[-1] = ("A", item, 1, seen)
        self.stack.append(("V", item))
        return self._char(c)

    def _tuple_char(self, top: Frame, c: str) -> bool:
        _, items, index, state, values = top
        if c.isspace():
            return True
        if state == 1:
            if c == "," and index < len(items):
                self.stack[-1] = ("T", items, index, 2, values)
                return True
            if c == "]" and index == len(items):
                self.stack.pop()
                self._item_done(items[0] if items else None, values)
                return True
            return False
        if state == 0 and c == "]" and not items:
            self.stack.pop()
            self._item_done(None, values)
            return True
        if index >= len(items):
            return False
        self.stack[-1] = ("T", items, index + 1, 1, values)
        self.stack.append(("V", items[index]))
        return self._char(c)

    def _object_char(self, top: Frame, c: str) -> bool:
        _, fields, index, state, values = top
        if c.isspace():
            return True
        if state == 1:
            if c == "," and index < len(fields):
                self.stack[-1] = ("O", fields, index, 2, values)
                return True
            if c == "}" and index == len(fields):
                self.stack.pop()
                self._item_done(fields[0][1] if fields else None, values)
                return True
            return False
        if state == 4:
            if c != ":":
                return False
            self.stack[-1] = ("O", fields, index + 1, 1, values)
            self.stack.append(("V", fields[index][1]))
            return True
        if state == 0 and c == "}" and not fields:
            self.stack.pop()
            self._item_done(None, values)
            return True
        if c != '"' or index >= len(fields):
            return False
        self.stack[-1] = ("O", fields, index, 4, values)
        self.stack.append(("K", fields[index][0], "", ""))
        return True

    def _item_done(self, first: Schema | None, values: tuple[str, ...]) -> None:
        """Un elemento chiuso: ripetuto oltre il consentito, la lista si puo solo chiudere.

        Fra le scelte vincolate il modello base puo entrare in un ciclo (lo stesso
        elemento fino al limite di token). Un elemento identico non puo comparire
        piu volte delle occorrenze nel passaggio della sua prima stringa copiata; se
        il primo campo e un vocabolario chiuso (relazioni) una volta sola.
        """

        if not self.stack or self.stack[-1][0] != "A":
            return
        _, item, state, seen = self.stack[-1]
        key = tuple(_copy_prefix(value).strip() for value in values)
        seen = (*seen, key)
        if isinstance(first, Copy) and key:
            limit = max(1, self._folded.count(key[0])) if key[0] else len(seen)
        else:
            limit = 1
        state = 3 if seen.count(key) > limit else state
        self.stack[-1] = ("A", item, state, seen)

    def _string_char(self, top: Frame, c: str) -> bool:
        kind, target, buffer, escape = top
        if escape:
            if escape == "\\":
                if c == "u":
                    self.stack[-1] = (kind, target, buffer, "u")
                    return True
                if c not in _ESCAPES:
                    return False
                return self._string_extend(kind, target, buffer + _ESCAPES[c])
            if c not in "0123456789abcdefABCDEF":
                return False
            digits = escape[1:] + c
            if len(digits) < 4:
                self.stack[-1] = (kind, target, buffer, "u" + digits)
                return True
            return self._string_extend(kind, target, buffer + chr(int(digits, 16)))
        if c == "\\":
            self.stack[-1] = (kind, target, buffer, "\\")
            return True
        if c == '"':
            if kind == "K":
                ok = buffer == target
            elif isinstance(target, Enum):
                ok = buffer in target.values
            else:
                ok = True
            if ok:
                self.stack.pop()
                parent = self.stack[-1] if self.stack else None
                if kind == "S" and parent is not None and parent[0] in ("T", "O"):
                    self.stack[-1] = (*parent[:4], (*parent[4], buffer))
            return ok
        if ord(c) < 0x20:
            return False
        return self._string_extend(kind, target, buffer + c)

    def _string_extend(self, kind: str, target: Any, buffer: str) -> bool:
        if kind == "K":
            ok = target.startswith(buffer)
        elif isinstance(target, Enum):
            ok = any(value.startswith(buffer) for value in target.values)
        else:
            ok = _copy_prefix(buffer) in self._folded
        if ok:
            self.stack[-1] = (kind, target, buffer, "")
        return ok


def _fold(text: str) -> str:
    return _WS.sub(" ", text).strip().casefold()


def _copy_prefix(buffer: str) -> str:
    """Una stringa copiata a meta: spazi compressi, senza quelli iniziali, minuscola."""

    return _WS.sub(" ", buffer).lstrip().casefold()


# ---------------------------------------------------------------------------
# Token
# ---------------------------------------------------------------------------


def _byte_decoder() -> dict[str, int]:
    """Inversa della tabella byte -> carattere di GPT-2 (BPE a livello di byte)."""

    printable = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    codes = printable[:]
    extra = 0
    for byte in range(256):
        if byte not in printable:
            printable.append(byte)
            codes.append(256 + extra)
            extra += 1
    return {chr(code): byte for byte, code in zip(printable, codes, strict=True)}


def token_bytes(tokenizer_json: Path, vocab_size: int) -> list[bytes | None]:
    """Byte di ogni token; None per i token speciali o aggiunti e gli id oltre il vocabolario."""

    payload = json.loads(tokenizer_json.read_text(encoding="utf-8"))
    decoder = _byte_decoder()
    table: list[bytes | None] = [None] * vocab_size
    special = {int(item["id"]) for item in payload.get("added_tokens", [])}
    for piece, token_id in payload["model"]["vocab"].items():
        if token_id >= vocab_size or token_id in special:
            continue
        try:
            table[token_id] = bytes(decoder[ch] for ch in piece)
        except KeyError:
            table[token_id] = None
    return table


def _split_utf8(data: bytes) -> tuple[str, bytes] | None:
    """Caratteri completi e byte di un carattere ancora a meta; None se non e UTF-8."""

    try:
        return data.decode("utf-8"), b""
    except UnicodeDecodeError as error:
        if error.reason != "unexpected end of data" or len(data) - error.start > 3:
            return None
        try:
            return data[: error.start].decode("utf-8"), data[error.start :]
        except UnicodeDecodeError:
            return None


class ConstrainedDecoder:
    """Processore dei logit per una sequenza (interfaccia ``logits_processors`` di mlx-lm).

    Riceve i token del contesto (prompt piu generati) e i logit del passo; lascia
    passare un solo token: il piu probabile fra quelli che mantengono l'uscita
    valida (decodifica greedy). A JSON completo resta solo la fine della sequenza.
    """

    def __init__(
        self,
        schema: Schema,
        text: str,
        table: Sequence[bytes | None],
        eos_ids: Iterable[int],
        *,
        top_k: int = 16,
    ) -> None:
        self.parser = JsonPrefix(schema, text)
        self.table = table
        self.eos = sorted(set(eos_ids))
        self.top_k = top_k
        self.pending = b""
        self._seen: int | None = None
        self.forced = 0  # passi in cui il primo token del modello e stato scartato

    def _accepts(self, token: int) -> bool:
        if token in self.eos:
            return self.parser.complete
        piece = self.table[token] if token < len(self.table) else None
        if not piece or self.parser.complete:
            return False
        split = _split_utf8(self.pending + piece)
        if split is None:
            return False
        return self.parser.clone().feed(split[0])

    def advance(self, token: int) -> None:
        piece = self.table[token] if token < len(self.table) else None
        if not piece:
            return
        split = _split_utf8(self.pending + piece)
        if split is None:
            return
        self.parser.feed(split[0])
        self.pending = split[1]

    def choose(self, ranked: Callable[[int], list[int]]) -> int:
        """Il primo token accettabile nell'ordine del modello (top-k crescente)."""

        k = self.top_k
        tried: set[int] = set()
        while True:
            candidates = ranked(k)
            for position, token in enumerate(candidates):
                if token in tried:
                    continue
                tried.add(token)
                if self._accepts(token):
                    self.forced += position > 0
                    return token
            if k >= len(self.table):
                return self.eos[0]
            k = min(len(self.table), k * 16)

    def __call__(self, tokens: Any, logits: Any) -> Any:
        import mlx.core as mx

        length = int(tokens.shape[0]) if hasattr(tokens, "shape") else len(tokens)
        if self._seen is not None and length > self._seen:
            for token in tokens[self._seen :].tolist():
                self.advance(int(token))
        self._seen = length
        row = logits[0] if logits.ndim == 2 else logits

        def ranked(k: int) -> list[int]:
            size = row.shape[-1]
            if k >= size:
                return [int(i) for i in mx.argsort(-row).tolist()]
            top = mx.argpartition(-row, kth=k - 1)[:k]
            values = row[top].tolist()
            order = sorted(range(k), key=lambda i: -values[i])
            ids = top.tolist()
            return [int(ids[i]) for i in order]

        chosen = self.choose(ranked)
        mask = mx.where(mx.arange(row.shape[-1]) == chosen, 0.0, -mx.inf)
        return (row + mask).reshape(logits.shape).astype(logits.dtype)


class DecoderFactory:
    """Un ``ConstrainedDecoder`` per record (``spec`` e ``text`` del build); None se libero."""

    def __init__(self, model_dir: Path, eos_ids: Iterable[int], unit_types: Sequence[str]) -> None:
        config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        self.table = token_bytes(model_dir / "tokenizer.json", int(config["vocab_size"]))
        self.eos_ids = list(eos_ids)
        self.unit_types = tuple(unit_types)
        self.created: list[ConstrainedDecoder] = []

    def __call__(self, spec: TaskSpec, text: str) -> ConstrainedDecoder | None:
        schema = schema_for(spec, self.unit_types)
        if schema is None:
            return None
        decoder = ConstrainedDecoder(schema, text, self.table, self.eos_ids)
        self.created.append(decoder)
        return decoder

    def stats(self) -> dict[str, int]:
        return {
            "sequences": len(self.created),
            "forced_steps": sum(d.forced for d in self.created),
            "sequences_with_forced_steps": sum(1 for d in self.created if d.forced),
        }
