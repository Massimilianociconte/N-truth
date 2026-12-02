"""Rotte HTTP degli strumenti di potenza (calcolo semplice, effect size, curve, testo).

``register_power_tools(api)`` aggiunge a un'app FastAPI esistente:

- ``POST /v1/power/calculate``: richiesta semplice (a priori, post hoc,
  sensibilita, compromesso) con numeri principali in evidenza;
- ``POST /v1/power/effect-size``: calcolo di un effect size con formula e avvisi;
- ``POST /v1/power/curve``: serie (N, potenza) o (effetto, potenza);
- ``POST /v1/power/justification``: giustificazione IT/EN in Markdown e testo.

I blocchi dei gate (EU, endpoint, SESOI, applicability) rispondono 409; input
mancanti o non validi e calcoli non eseguibili rispondono 422. Il dettaglio
contiene il codice e il messaggio semplice in italiano e inglese. FastAPI si
importa solo alla registrazione: il resto del pacchetto resta senza dipendenze.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn

from pydantic import Field

from ntruth.power.effect_sizes import EffectSizeRequest, compute_effect_size
from ntruth.power.errors import PowerBlockedError, PowerComputationError
from ntruth.power.justification import PilotNote, build_justification
from ntruth.power.messages import blocked_message
from ntruth.power.simple import (
    BlockedReason,
    SimpleCurveRequest,
    SimplePowerRequest,
    run_curve,
    run_simple,
)
from ntruth.schemas.core import FrozenModel

if TYPE_CHECKING:
    from fastapi import FastAPI

#: Codici che indicano un gate scientifico (409); gli altri sono input/calcolo (422).
GATE_CODES: frozenset[str] = frozenset(
    {
        "eu_gate_denied",
        "endpoint_mismatch",
        "sesoi_mismatch",
        "applicability_blocked",
        "simulation_required",
        "family_not_simulated_v1",
    }
)


class JustificationRequest(FrozenModel):
    """Richiesta di giustificazione: la stessa richiesta semplice piu domanda e pilota."""

    request: SimplePowerRequest
    question: str | None = Field(default=None, max_length=2000)
    pilot: PilotNote | None = None


def status_for(code: str) -> int:
    """Stato HTTP per un codice di blocco."""

    return 409 if code in GATE_CODES else 422


def _detail(blocked: BlockedReason) -> dict[str, Any]:
    return {
        "code": blocked.code,
        "message_it": blocked.message.it,
        "message_en": blocked.message.en,
        "missing_fields": list(blocked.missing_fields),
    }


def _raise(code: str, missing: tuple[str, ...] = ()) -> NoReturn:
    from fastapi import HTTPException

    message = blocked_message(code)
    blocked = BlockedReason(code=code, message=message, missing_fields=missing)
    raise HTTPException(status_code=status_for(code), detail=_detail(blocked))


def register_power_tools(api: FastAPI) -> None:
    """Registra le quattro rotte sull'app passata."""

    @api.post("/v1/power/calculate")
    def power_calculate(payload: SimplePowerRequest) -> dict[str, Any]:
        """Calcolo semplice candidate-only (HANDOFF_ONLY); a priori via build_power_plan."""

        result = run_simple(payload)
        if not result.ok:
            assert result.blocked is not None
            _raise(result.blocked.code, result.blocked.missing_fields)
        return {
            "required_total_eu": result.required_total_eu,
            "required_per_group": list(result.required_per_group),
            "required_total_with_dropout": result.required_total_with_dropout,
            "power_result": result.model_dump(mode="json"),
            "strategy": "HANDOFF_ONLY",
            "input_mode": "HUMAN_DECLARED_SIMPLE",
        }

    @api.post("/v1/power/effect-size")
    def power_effect_size(payload: EffectSizeRequest) -> dict[str, Any]:
        """Effect size con formula, metodo e avvisi (incluso il bias di pubblicazione)."""

        try:
            result = compute_effect_size(payload)
        except PowerComputationError:
            _raise("invalid_input")
        return {
            "effect_size": result.model_dump(mode="json"),
            "strategy": "HANDOFF_ONLY",
            "input_mode": "HUMAN_DECLARED_SIMPLE",
        }

    @api.post("/v1/power/curve")
    def power_curve(payload: SimpleCurveRequest) -> dict[str, Any]:
        """Curva di potenza deterministica e limitata, dopo gli stessi gate."""

        result = run_curve(payload)
        if not result.ok:
            assert result.blocked is not None
            _raise(result.blocked.code, result.blocked.missing_fields)
        return {
            "power_curve": result.model_dump(mode="json"),
            "strategy": "HANDOFF_ONLY",
            "input_mode": "HUMAN_DECLARED_SIMPLE",
        }

    @api.post("/v1/power/justification")
    def power_justification(payload: JustificationRequest) -> dict[str, Any]:
        """Giustificazione della numerosita in italiano e inglese."""

        result = run_simple(payload.request)
        if not result.ok:
            assert result.blocked is not None
            _raise(result.blocked.code, result.blocked.missing_fields)
        try:
            text = build_justification(
                payload.request, result, question=payload.question, pilot=payload.pilot
            )
        except PowerBlockedError as exc:
            _raise(exc.code)
        return {
            "justification": text.model_dump(mode="json"),
            "required_total_eu": result.required_total_eu,
            "required_total_with_dropout": result.required_total_with_dropout,
            "strategy": "HANDOFF_ONLY",
            "input_mode": "HUMAN_DECLARED_SIMPLE",
        }


__all__ = ["GATE_CODES", "JustificationRequest", "register_power_tools", "status_for"]
