"""Errori fail-closed del power planner, modulo dedicato anti-ciclo."""

from __future__ import annotations


class PowerComputationError(ValueError):
    """Errore fail-closed del calcolatore di potenza.

    Copre anche gli input fuori dal dominio numerico delle distribuzioni
    (quantili non rappresentabili in doppia precisione, code non convergenti):
    l'API li restituisce come errore di input, mai come errore interno.
    """


class PowerBlockedError(ValueError):
    """Piano non emesso: gate negato o input insufficiente (fail-closed)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


__all__ = ["PowerBlockedError", "PowerComputationError"]
