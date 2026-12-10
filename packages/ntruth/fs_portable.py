"""Pubblicazione di file portabile fra macOS, Linux e Windows.

Il workspace pubblica ogni file scritto in un temporaneo della stessa cartella:
nessun lettore vede mai un file a meta. Due primitive dipendono dal file system:

- il collegamento fisico (``os.link``), che pubblica senza poter sovrascrivere,
  non esiste su exFAT e FAT32. Sono i formati tipici di chiavette e dischi
  esterni condivisi fra Mac e Windows: importare un file in un progetto su quei
  volumi falliva con "Operation not supported";
- la sostituzione (``os.replace``) su Windows fallisce con ``PermissionError``
  finche un altro processo (antivirus, indicizzatore, anteprima di Esplora
  risorse) tiene aperta la destinazione per un istante.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

#: Tentativi di sostituzione su Windows; attesa totale massima circa 1,5 s.
_REPLACE_ATTEMPTS = 6


def replace_file(source: Path, target: Path) -> None:
    """``os.replace`` atomico; su Windows ritenta se la destinazione e occupata."""

    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if sys.platform != "win32" or attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.05 * 2**attempt)


def publish_exclusive(source: Path, target: Path) -> None:
    """Pubblica ``source`` come ``target`` senza mai sovrascrivere un file esistente.

    Con il collegamento fisico la pubblicazione e atomica e ``source`` resta al
    chiamante, che lo rimuove. Dove il file system non ha collegamenti fisici il
    nome viene riservato con una creazione esclusiva e poi sostituito dal
    contenuto completo: un file gia presente produce ``FileExistsError`` in
    entrambi i casi, e ``source`` non esiste piu dopo la sostituzione.
    """

    try:
        os.link(source, target)
        return
    except FileExistsError:
        raise
    except OSError:
        pass
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(descriptor)
    try:
        replace_file(source, target)
    except BaseException:
        # Il segnaposto vuoto non deve restare pubblicato al posto del file.
        target.unlink(missing_ok=True)
        raise


__all__ = ["publish_exclusive", "replace_file"]
