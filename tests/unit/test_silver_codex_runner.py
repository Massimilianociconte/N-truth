"""Offline runner tests: invented passages and an injected, non-network Codex process."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "Il runner Codex del silver usa fcntl per il lock (solo POSIX): strumento di "
        "sviluppo, non del prodotto."
    ),
)

SCRIPT = Path(__file__).resolve().parents[2] / "training/silver/annotate_codex.py"


@pytest.fixture
def runner_module():
    assert SCRIPT.exists(), "The resumable annotation runner has not been implemented"
    spec = importlib.util.spec_from_file_location("silver_codex_runner", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def dataset(tmp_path):
    passages = [
        {"passage_id": f"p{i}", "text": "Two mice were measured.", "split": "train"}
        for i in range(3)
    ]
    write_rows(tmp_path / "passages.jsonl", passages)
    write_rows(tmp_path / "batches/batch-001.jsonl", passages)
    return tmp_path


def annotation(pid):
    return {
        "passage_id": pid,
        "units": [],
        "counts": [],
        "relations": [],
        "quantities": [],
        "skip": {},
    }


class FakeCodex:
    def __init__(self, module, mode="ok"):
        self.module = module
        self.mode = mode
        self.prompts = []

    def __call__(self, prompt, call_dir, timeout):
        self.prompts.append(prompt)
        payload = json.loads(prompt.split("INPUT_JSON\n", 1)[1])
        rows = [annotation(row["passage_id"]) for row in payload["passages"]]
        if self.mode == "disagree" and payload["role"] == "pass-b":
            for row in rows:
                row["units"] = [["mice", "Animal"]]
        if payload["role"] == "adjudication":
            rows = [{"passage_id": row["passage_id"], "units": [], "skip": {}} for row in rows]
        output = json.dumps({"annotations": rows})
        if self.mode == "incomplete":
            output = json.dumps({"annotations": rows[:-1]})
        if self.mode == "malformed":
            output = "I could not finish."
        stderr = "model: inherited-test-model\n"
        code = 0
        if self.mode == "rate":
            code, stderr = 1, "ERROR: usage limit reached (429), retry later"
        return self.module.CallResult(code, output, "", stderr)


def make_runner(module, dataset, fake, **kwargs):
    return module.Runner(
        dataset, workers=1, chunk_size=2, retries=0, invoke=fake, cli_version="fake 1.0", **kwargs
    )


def test_chunk_resume_never_repeats_completed_calls(runner_module, dataset):
    fake = FakeCodex(runner_module)
    first = make_runner(runner_module, dataset, fake, max_jobs=1).run()
    assert first["complete"] is False
    assert not (dataset / "annotations/pass-a/batch-001.jsonl").exists()
    assert len(fake.prompts) == 1
    result = make_runner(runner_module, dataset, fake).run()
    assert result["complete"] is True
    assert len(fake.prompts) == 4  # two chunks, two independent passes
    final = (dataset / "final.jsonl").read_bytes()
    assert make_runner(runner_module, dataset, fake).run()["complete"] is True
    assert len(fake.prompts) == 4
    assert (dataset / "final.jsonl").read_bytes() == final
    calls = list((dataset / "workflow-codex").glob("jobs/*/*/*/calls/*/provenance.json"))
    assert len(calls) == 4
    provenance = json.loads(calls[0].read_text())
    assert provenance["model"] == "inherited-test-model"
    assert provenance["validation_ok"] is True
    assert provenance["guidelines_sha256"] and provenance["input_sha256"]


@pytest.mark.parametrize("mode", ["malformed", "incomplete"])
def test_invalid_output_never_promoted(runner_module, dataset, mode):
    fake = FakeCodex(runner_module, mode)
    result = make_runner(runner_module, dataset, fake).run()
    assert result["complete"] is False
    assert result["halt_reason"]
    assert not (dataset / "annotations/pass-a/batch-001.jsonl").exists()
    assert not (dataset / "final.jsonl").exists()


def test_resume_reuses_own_validation_error_for_bounded_repair(runner_module, dataset):
    fake = FakeCodex(runner_module, "malformed")
    runner_module.Runner(
        dataset, workers=1, chunk_size=2, retries=1, max_jobs=1, invoke=fake, cli_version="fake 1.0"
    ).run()
    fake.mode = "ok"
    assert runner_module.Runner(
        dataset, workers=1, chunk_size=2, retries=1, invoke=fake, cli_version="fake 1.0"
    ).run()["complete"]
    assert "Previous response:" in fake.prompts[1]


def test_validator_fix_revalidates_saved_candidate_without_new_call(
    runner_module, dataset, monkeypatch
):
    fake = FakeCodex(runner_module)
    original = runner_module.validate_output

    def rejects(*args, **kwargs):
        raise runner_module.WorkflowError("validator defect")

    monkeypatch.setattr(runner_module, "validate_output", rejects)
    make_runner(runner_module, dataset, fake).run()
    assert len(fake.prompts) == 1
    monkeypatch.setattr(runner_module, "validate_output", original)
    assert make_runner(runner_module, dataset, fake).run()["complete"]
    assert len(fake.prompts) == 4
    assert list((dataset / "workflow-codex/jobs").glob("*/*/*/revalidation.json"))


def test_revalidation_never_steps_back_across_a_later_refusal(runner_module, dataset, monkeypatch):
    fake = FakeCodex(runner_module)
    original = runner_module.validate_output

    def rejects(*args, **kwargs):
        raise runner_module.WorkflowError("validator defect")

    monkeypatch.setattr(runner_module, "validate_output", rejects)
    make_runner(runner_module, dataset, fake).run()
    first = next((dataset / "workflow-codex/jobs").glob("*/*/*/calls/*/provenance.json"))
    later = first.parent.parent / "99999999-later"
    later.mkdir()
    (later / "provenance.json").write_text(json.dumps({"returncode": 1, "provider_refusal": True}))
    for name, value in {
        "response.txt": "I cannot help with this content.",
        "events.jsonl": "",
        "stderr.log": "",
    }.items():
        (later / name).write_text(value)
    monkeypatch.setattr(runner_module, "validate_output", original)
    outcome = make_runner(runner_module, dataset, fake).run()
    assert not outcome["complete"]
    assert outcome["halt_reason"] == "provider_failure"
    assert len(fake.prompts) == 1
    assert not list((dataset / "workflow-codex/jobs").glob("*/*/*/revalidation.json"))


def test_independent_prompts_and_immutable_disputes(runner_module, dataset):
    fake = FakeCodex(runner_module, "disagree")
    assert make_runner(runner_module, dataset, fake).run()["complete"] is True
    for prompt in fake.prompts:
        payload = json.loads(prompt.split("INPUT_JSON\n", 1)[1])
        if payload["role"] in ("pass-a", "pass-b"):
            assert "disputes" not in payload
            assert all(set(p) == {"passage_id", "text"} for p in payload["passages"])
        else:
            assert all(d["pass-a"] != d["pass-b"] for d in payload["disputes"])
    original = (dataset / "disputes/batch-001.jsonl").read_bytes()
    assert original
    assert make_runner(runner_module, dataset, fake).run()["complete"] is True
    assert (dataset / "disputes/batch-001.jsonl").read_bytes() == original
    import subprocess

    checked = subprocess.run(
        [
            sys.executable,
            str(SCRIPT.with_name("check_batch.py")),
            "--dir",
            str(dataset),
            "--pass",
            "adjudication",
            "--batch",
            "batch-001",
            "--partial",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_provider_failure_stops_dispatching(runner_module, dataset):
    fake = FakeCodex(runner_module, "rate")
    result = make_runner(runner_module, dataset, fake).run()
    assert result["halt_reason"] == "provider_failure"
    assert len(fake.prompts) == 1


def test_zero_disputes_does_not_call_adjudicator(runner_module, dataset):
    fake = FakeCodex(runner_module)
    assert make_runner(runner_module, dataset, fake).run()["complete"] is True
    assert all('"role": "adjudication"' not in prompt for prompt in fake.prompts)
    assert (dataset / "annotations/adjudication/batch-001.jsonl").read_text() == ""


def test_unmanaged_disputes_are_preserved(runner_module, dataset):
    fake = FakeCodex(runner_module)
    original = dataset / "disputes/batch-001.jsonl"
    write_rows(original, [{"sentinel": "original adjudication input"}])
    before = original.read_bytes()
    with pytest.raises(runner_module.WorkflowError, match="Unmanaged"):
        make_runner(runner_module, dataset, fake).run()
    assert original.read_bytes() == before


def test_worker_exception_halts_queued_peer(runner_module, dataset):
    class BrokenCodex(FakeCodex):
        def __call__(self, prompt, call_dir, timeout):
            self.prompts.append(prompt)
            raise OSError("provider executable unavailable")

    fake = BrokenCodex(runner_module)
    with pytest.raises(OSError):
        make_runner(runner_module, dataset, fake).run()
    assert len(fake.prompts) == 1


def test_error_like_words_in_valid_annotation_are_not_provider_errors(runner_module, dataset):
    class WithSkip(FakeCodex):
        def __call__(self, prompt, call_dir, timeout):
            result = super().__call__(prompt, call_dir, timeout)
            data = json.loads(result.output)
            for row in data["annotations"]:
                row["skip"] = {"counts": "The quota 429 does not identify a unit."}
            result.output = json.dumps(data)
            return result

    fake = WithSkip(runner_module)
    assert make_runner(runner_module, dataset, fake).run()["complete"] is True


def test_json_safety_refusal_stops_without_retry_or_promotion(runner_module, dataset):
    class RefusingCodex(FakeCodex):
        def __call__(self, prompt, call_dir, timeout):
            result = super().__call__(prompt, call_dir, timeout)
            data = json.loads(result.output)
            for row in data["annotations"]:
                row["skip"] = {
                    task: "I cannot help with this content because it violates policy."
                    for task in ("units", "counts", "relations", "quantities")
                }
            result.output = json.dumps(data)
            return result

    fake = RefusingCodex(runner_module)
    outcome = runner_module.Runner(
        dataset, workers=1, chunk_size=2, retries=1, invoke=fake, cli_version="fake 1.0"
    ).run()
    assert outcome["complete"] is False
    assert outcome["halt_reason"] == "provider_failure"
    assert len(fake.prompts) == 1
    assert not (dataset / "final.jsonl").exists()


@pytest.mark.parametrize("event_type", ["error", "turn.failed"])
def test_fatal_event_is_failure_even_with_valid_output(runner_module, event_type):
    result = runner_module.CallResult(
        0,
        json.dumps({"annotations": [annotation("p0")]}),
        json.dumps({"type": event_type, "message": "stream disconnected before completion"}),
        "",
    )
    assert runner_module.provider_failed(result)


def test_refusal_in_error_event_is_retained_for_future_resumption(runner_module):
    result = runner_module.CallResult(
        1,
        "",
        json.dumps(
            {"type": "error", "message": "Invalid prompt: access limited for safety reasons"}
        ),
        "",
    )
    assert runner_module.provider_refused(result)


def test_status_rejects_stale_input_and_retains_halt_reason(runner_module, dataset):
    fake = FakeCodex(runner_module, "rate")
    make_runner(runner_module, dataset, fake).run()
    assert make_runner(runner_module, dataset, fake).status()["halt_reason"] == "provider_failure"
    (dataset / "passages.jsonl").write_text("changed\n")
    with pytest.raises(runner_module.WorkflowError, match="changed"):
        make_runner(runner_module, dataset, fake).status()


def test_changed_inputs_and_corrupt_outputs_fail_closed(runner_module, dataset):
    fake = FakeCodex(runner_module)
    make_runner(runner_module, dataset, fake, max_jobs=1).run()
    checkpoint_output = next((dataset / "workflow-codex/jobs").glob("*/*/*/output.jsonl"))
    checkpoint_output.write_text("", encoding="utf-8")
    with pytest.raises(runner_module.WorkflowError, match="hash"):
        make_runner(runner_module, dataset, fake).run()
    assert len(fake.prompts) == 1
    with (dataset / "batches/batch-001.jsonl").open("a") as stream:
        stream.write("\n")
    with pytest.raises(runner_module.WorkflowError, match="changed"):
        make_runner(runner_module, dataset, fake).run()


def test_status_is_read_only_and_stop_file_prevents_calls(runner_module, dataset):
    fake = FakeCodex(runner_module)
    status = make_runner(runner_module, dataset, fake).status()
    assert status["complete"] is False
    assert not (dataset / "workflow-codex").exists()
    (dataset / "workflow-codex").mkdir()
    (dataset / "workflow-codex/STOP").touch()
    assert make_runner(runner_module, dataset, fake).run()["halt_reason"] == "stop_file"
    assert fake.prompts == []


@pytest.mark.parametrize(
    "bad",
    [
        {"annotations": [annotation("p0"), annotation("p0")]},
        {"annotations": [{"passage_id": "p0", "units": []}]},
        {"annotations": [{**annotation("p0"), "units": [["rats", "Animal"]]}]},
        {"annotations": [{**annotation("p0"), "skip": {"counts": ""}}]},
    ],
)
def test_coverage_duplicates_schema_and_validator(runner_module, bad):
    with pytest.raises(runner_module.WorkflowError):
        runner_module.validate_output(json.dumps(bad), [{"passage_id": "p0", "text": "mice"}])
