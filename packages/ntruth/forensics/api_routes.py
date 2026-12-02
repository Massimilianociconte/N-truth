"""Endpoint locali dei controlli forensi, da registrare su ``create_app()``.

Collegamento (in ``api/app.py``, prima di ``return api``)::

    from ntruth.forensics.api_routes import register_forensics_tools
    register_forensics_tools(api)

Convenzioni dell'API esistente:

- l'app e solo locale: ``TrustedHostMiddleware`` (127.0.0.1, localhost) e
  uvicorn legato al loopback in ``api/main.py``; questi endpoint ne ereditano i
  vincoli e non aprono altri ascolti;
- i documenti arrivano come percorso locale (come ``/v7/analyze``) oppure come
  corpo grezzo ``application/octet-stream`` (niente multipart: python-multipart
  non e una dipendenza). In entrambi i casi il file passa da
  ``ingest.safety.check_file`` (dimensione, symlink, macro, sniffing del tipo,
  zip bomb) con il profilo ``extended_experimental``;
- il caricamento e letto a blocchi con tetto ``MAX_FILE_BYTES``, scritto in una
  cartella temporanea privata e cancellato alla fine;
- errori: 422 per input rifiutato o non leggibile, 413 oltre il tetto.

Questo modulo non usa ``from __future__ import annotations``: FastAPI deve
risolvere ``Request`` e i modelli quando le funzioni sono definite dentro
``register_forensics_tools``.
"""

import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from ntruth.forensics.descriptives import (
    GroupSummary,
    grim,
    parse_reported,
    percentage_vs_n,
    summary_statistics_test,
)
from ntruth.forensics.document import check_document
from ntruth.forensics.reading import DocumentReadError
from ntruth.ingest.safety import MAX_FILE_BYTES, SUPPORTED_EXTENSIONS, check_file
from ntruth.schemas.manifest import ReleaseProfile

_PROFILE = ReleaseProfile.EXTENDED_EXPERIMENTAL
_UPLOAD_SUFFIXES = frozenset({".pdf", ".docx", ".txt", ".md", ".xml", ".nxml", ".jats"})


class DocumentCheckOptions(BaseModel):
    tables: bool = True
    integer_data: bool = False
    n_per_group: int | None = Field(default=None, ge=2, le=100_000)
    arrive: bool = False


class DocumentCheckRequest(DocumentCheckOptions):
    """Documento indicato con un percorso locale."""

    source: str = Field(min_length=1, max_length=4000)


class GrimRequest(BaseModel):
    mean: str = Field(min_length=1, max_length=40)
    n: int = Field(ge=1, le=1_000_000)
    items: int = Field(default=1, ge=1, le=1000)
    integer_data: bool = False


class PercentageRequest(BaseModel):
    percent: str = Field(min_length=1, max_length=40)
    n: int = Field(ge=1, le=1_000_000)
    count: int | None = Field(default=None, ge=0)


class GroupSummaryInput(BaseModel):
    label: str = Field(default="", max_length=200)
    mean: str = Field(min_length=1, max_length=40)
    spread: str = Field(min_length=1, max_length=40)
    n: int = Field(ge=2, le=1_000_000)


class SummaryStatisticsRequest(BaseModel):
    groups: list[GroupSummaryInput] = Field(min_length=2, max_length=12)
    dispersion: Literal["SD", "SEM"] | None = None
    p_value: str | None = Field(default=None, max_length=40)
    p_relation: Literal["=", "<", "<=", ">", ">="] = "="
    statistic: str | None = Field(default=None, max_length=40)
    statistic_kind: Literal["t", "F"] | None = None
    one_tailed_context: bool = False


def register_forensics_tools(api: Any) -> None:
    """Aggiunge gli endpoint ``/v1/forensics/*`` all'app FastAPI esistente."""

    try:
        from fastapi import HTTPException, Query, Request
        from starlette.concurrency import run_in_threadpool
    except ModuleNotFoundError as exc:  # pragma: no cover - dipende dall'extra installato
        raise RuntimeError("FastAPI non installato: usare `pip install 'ntruth[api]'`") from exc

    def _run(path: Path, options: DocumentCheckOptions, input_mode: str) -> dict[str, Any]:
        safety = check_file(path, release_profile=_PROFILE)
        if not safety.accepted:
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_input_rejected", "message": safety.reason},
            )
        try:
            report = check_document(
                path,
                tables=options.tables,
                integer_data=options.integer_data,
                n_per_group=options.n_per_group,
                arrive=options.arrive,
                release_profile=_PROFILE,
            )
        except DocumentReadError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_document_unreadable", "message": str(exc)},
            ) from exc
        payload = report.to_dict()
        payload["safety_warnings"] = list(safety.warnings)
        return {
            "document_forensics": payload,
            "input_mode": input_mode,
            "scientific_validation_status": "not_performed",
            "wording": "inconsistencies are 'to check', never errors or misconduct",
        }

    @api.post("/v1/forensics/document")
    def forensics_document(payload: DocumentCheckRequest) -> dict[str, Any]:
        """Controlli su un documento locale: testo, didascalie, tabelle, ARRIVE opzionale."""

        path = Path(payload.source).expanduser()
        if not path.is_file():
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_source_missing", "message": f"file inesistente: {path}"},
            )
        return _run(path, payload, "LOCAL_PATH")

    @api.post("/v1/forensics/document/upload")
    async def forensics_upload(
        request: Request,
        filename: str,
        tables: bool = True,
        integer_data: bool = False,
        n_per_group: Annotated[int | None, Query(ge=2, le=100_000)] = None,
        arrive: bool = False,
    ) -> dict[str, Any]:
        """Documento nel corpo della richiesta (``application/octet-stream``)."""

        suffix = Path(filename).suffix.lower()
        if suffix not in _UPLOAD_SUFFIXES or suffix not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_unsupported_format", "message": suffix or filename},
            )
        try:
            options = DocumentCheckOptions(
                tables=tables, integer_data=integer_data, n_per_group=n_per_group, arrive=arrive
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_invalid_options", "message": str(exc)},
            ) from exc
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > MAX_FILE_BYTES:
            raise HTTPException(
                status_code=413,
                detail={"code": "forensics_payload_too_large", "max_body_bytes": MAX_FILE_BYTES},
            )
        with tempfile.TemporaryDirectory(prefix="ntruth-forensics-") as folder:
            # Nome fisso: il nome del client non diventa mai un percorso.
            target = Path(folder) / f"document{suffix}"
            size = 0
            with target.open("wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail={
                                "code": "forensics_payload_too_large",
                                "max_body_bytes": MAX_FILE_BYTES,
                            },
                        )
                    handle.write(chunk)
            if size == 0:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "forensics_empty_upload", "message": "corpo vuoto"},
                )
            result: dict[str, Any] = await run_in_threadpool(_run, target, options, "UPLOAD")
        result["document_forensics"]["source"] = Path(filename).name
        return result

    @api.post("/v1/forensics/grim")
    def forensics_grim(payload: GrimRequest) -> dict[str, Any]:
        """GRIM su una media: applicabile solo con ``integer_data=true``."""

        return {
            "check": grim(
                payload.mean, payload.n, items=payload.items, integer_data=payload.integer_data
            ).to_dict()
        }

    @api.post("/v1/forensics/percentage")
    def forensics_percentage(payload: PercentageRequest) -> dict[str, Any]:
        """Percentuale contro n (e conteggio, se riportato)."""

        return {"check": percentage_vs_n(payload.percent, payload.n, count=payload.count).to_dict()}

    @api.post("/v1/forensics/summary-statistics")
    def forensics_summary(payload: SummaryStatisticsRequest) -> dict[str, Any]:
        """Ricalcolo di t (Student/Welch) o ANOVA a una via da medie, dispersioni e n."""

        try:
            groups = [
                GroupSummary(
                    item.label or f"gruppo {index + 1}",
                    parse_reported(item.mean),
                    parse_reported(item.spread),
                    item.n,
                )
                for index, item in enumerate(payload.groups)
            ]
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "forensics_unreadable_number", "message": str(exc)},
            ) from exc
        result = summary_statistics_test(
            groups,
            dispersion=payload.dispersion,
            p_value=payload.p_value,
            p_relation=payload.p_relation,
            statistic=payload.statistic,
            statistic_kind=payload.statistic_kind,
            one_tailed_context=payload.one_tailed_context,
            n_origin="user",
        )
        return {"check": result.to_dict()}


__all__ = [
    "DocumentCheckOptions",
    "DocumentCheckRequest",
    "GrimRequest",
    "PercentageRequest",
    "SummaryStatisticsRequest",
    "register_forensics_tools",
]
