"""Route HTTP dello strumento di pianificazione in vivo (hand-off, non ancora cablate).

``register_in_vivo_tools(api)`` aggiunge ``POST /v1/prospective/in-vivo/plan`` a
un'app FastAPI esistente. Il piano resta fuori dalla pipeline di derivazione:
nessun dato in vivo viene inviato a ``/v1/prospective/d0/compile``.
"""

from __future__ import annotations

from typing import Any

from ntruth.prospective.in_vivo import (
    InVivoPlanError,
    InVivoPlanRequest,
    build_in_vivo_plan,
)

IN_VIVO_PLAN_ROUTE = "/v1/prospective/in-vivo/plan"


def register_in_vivo_tools(api: Any) -> None:
    """Register the in-vivo planning aid on a FastAPI app (fastapi imported lazily)."""

    from fastapi import HTTPException

    @api.post(IN_VIVO_PLAN_ROUTE)
    def plan_in_vivo(payload: InVivoPlanRequest) -> dict[str, Any]:
        """Piano in vivo dichiarato: unita, sample sheet, randomizzazione, Methods.

        Candidate-only e HANDOFF_ONLY: nessuna unita sperimentale derivata, nessun
        test raccomandato, scientific_validation_status = not_performed.
        """

        try:
            result = build_in_vivo_plan(payload)
        except InVivoPlanError as exc:
            raise HTTPException(status_code=422, detail=exc.detail()) from exc
        return result.model_dump(mode="json")


__all__ = ["IN_VIVO_PLAN_ROUTE", "register_in_vivo_tools"]
