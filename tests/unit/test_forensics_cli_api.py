"""Comando ``check-stats`` esteso ed endpoint ``/v1/forensics/*`` su un'app di prova.

Il collegamento a ``cli/main.py`` e ``api/app.py`` resta da fare a mano: qui i
moduli si registrano su un'app Typer vuota e su ``create_app()``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from ntruth.cli.forensics_tools import register

PM = "\N{PLUS-MINUS SIGN}"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _app() -> typer.Typer:
    app = typer.Typer()

    @app.callback()
    def main() -> None:
        """App di prova."""

    register(app)
    return app


def _paper(path: Path, p_value: str = ".024") -> Path:
    # 2 * scipy.stats.t.sf(2.47, 18) = 0.023740726661290824.
    target = path / "synthetic.txt"
    target.write_text(
        "Statistical analysis\n\n"
        f"Data are mean {PM} SD. Groups were compared by unpaired t-test.\n\n"
        f"Results\n\nThe effect was t(18) = 2.47, p = {p_value}.\n",
        encoding="utf-8",
    )
    return target


def _run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(_app(), ["check-stats", *args])
    return result.exit_code, ANSI.sub("", result.output)


def test_cli_consistent_document_exits_zero(tmp_path: Path) -> None:
    code, output = _run(str(_paper(tmp_path)))
    assert code == 0, output
    assert "1 statistiche lette" in output


def test_cli_conclusion_change_exits_one_without_accusatory_wording(tmp_path: Path) -> None:
    code, output = _run(str(_paper(tmp_path, ".20")), "--lang", "en")
    assert code == 1, output
    assert "INCONSISTENCY TO CHECK" in output
    assert "error" not in output.lower()
    code_it, output_it = _run(str(_paper(tmp_path, ".20")))
    assert code_it == 1
    assert "INCOERENZA DA VERIFICARE" in output_it
    assert "errore" not in output_it.lower()


def test_cli_arrive_and_json(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    code, output = _run(str(_paper(tmp_path)), "--arrive", "--json", str(out), "--no-tables")
    assert code == 0, output
    assert "ARRIVE 2.0 Essential 10" in output
    assert "not_performed" in output
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["options"]["tables"] is False
    assert payload["arrive"]["compliance_verdict"] is None


def test_cli_means_based_conclusion_change_does_not_set_exit_code(tmp_path: Path) -> None:
    # scipy.stats.ttest_ind_from_stats(10.0, 2.0, 10, 12.5, 2.5, 10): p = 0.0237739866457965,
    # riportato 0.20: incoerenza da verificare che cambierebbe la conclusione.
    source = tmp_path / "synthetic.txt"
    source.write_text(
        "Statistical analysis\n\n"
        f"Data are mean {PM} SD. Groups were compared by unpaired t-test.\n\n"
        f"Figure 1. Weight. Control: 10.0 {PM} 2.0 Treated: 12.5 {PM} 2.5 (p = 0.20). "
        "n = 10 per group.\n",
        encoding="utf-8",
    )
    code, output = _run(str(source))
    assert code == 0, output
    assert "1 ricalcoli da medie cambierebbero la conclusione" in output
    assert "INCOERENZA DA VERIFICARE" in output


def test_cli_missing_file(tmp_path: Path) -> None:
    code, _ = _run(str(tmp_path / "absent.pdf"))
    assert code == 2


# ------------------------------------------------------------------ API


@pytest.fixture
def client() -> object:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from ntruth.api.app import create_app
    from ntruth.forensics.api_routes import register_forensics_tools

    app = create_app()
    register_forensics_tools(app)
    return TestClient(app, base_url="http://127.0.0.1")


def test_api_document_by_local_path(client: object, tmp_path: Path) -> None:
    response = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document", json={"source": str(_paper(tmp_path)), "arrive": True}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["input_mode"] == "LOCAL_PATH"
    assert body["scientific_validation_status"] == "not_performed"
    assert body["document_forensics"]["counts"]["statistics_total"] == 1
    assert body["document_forensics"]["arrive"]["compliance_verdict"] is None


def test_api_document_upload(client: object, tmp_path: Path) -> None:
    content = _paper(tmp_path).read_bytes()
    response = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document/upload?filename=paper.txt",
        content=content,
        headers={"content-type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["input_mode"] == "UPLOAD"
    assert body["document_forensics"]["source"] == "paper.txt"


def test_api_rejects_bad_input(client: object, tmp_path: Path) -> None:
    missing = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document", json={"source": str(tmp_path / "absent.pdf")}
    )
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "forensics_source_missing"
    macro = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document/upload?filename=paper.docm", content=b"x"
    )
    assert macro.status_code == 422
    empty = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document/upload?filename=paper.txt", content=b""
    )
    assert empty.status_code == 422
    bad_n = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/document/upload?filename=paper.txt&n_per_group=1",
        content=_paper(tmp_path).read_bytes(),
    )
    assert bad_n.status_code == 422


def test_api_rejects_non_loopback_host(client: object) -> None:
    response = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/grim",
        json={"mean": "5.19", "n": 28, "integer_data": True},
        headers={"host": "example.org"},
    )
    assert response.status_code == 400


def test_api_pure_checks(client: object) -> None:
    grim = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/grim", json={"mean": "5.19", "n": 28, "integer_data": True}
    )
    assert grim.json()["check"]["verdict"] == "INCONSISTENT"
    percentage = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/percentage", json={"percent": "42.9", "n": 7, "count": 3}
    )
    assert percentage.json()["check"]["verdict"] == "CONSISTENT"
    # scipy.stats.ttest_ind_from_stats(10.0, 2.0, 10, 12.5, 2.5, 10): p = 0.0237739866457965
    summary = client.post(  # type: ignore[attr-defined]
        "/v1/forensics/summary-statistics",
        json={
            "groups": [
                {"label": "Control", "mean": "10.0", "spread": "2.0", "n": 10},
                {"label": "Treated", "mean": "12.5", "spread": "2.5", "n": 10},
            ],
            "dispersion": "SD",
            "p_value": ".024",
        },
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["check"]["verdict"] == "CONSISTENT"
    assert "n_origin:user" in summary.json()["check"]["flags"]
