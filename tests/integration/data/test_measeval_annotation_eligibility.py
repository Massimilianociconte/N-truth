"""A local synthetic archive exercises the installer without downloading a corpus."""

from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from ntruth.data.config import MEASEVAL_VERSION
from ntruth.data.datasets.measeval import install_measeval
from ntruth.data.schemas import CommonEnvelope, NativeAnnotationTier, SpanRelationPayload


@pytest.mark.parametrize("with_declared_text_only", [False, True])
def test_missing_annotations_are_not_negative_reference_labels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_declared_text_only: bool
) -> None:
    text_only = {"synthetic-train-0-1"} if with_declared_text_only else set()
    monkeypatch.setattr("ntruth.data.datasets.measeval.TEXT_ONLY_TRAIN_STEMS", text_only)
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    with ZipFile(downloads / f"measeval-{MEASEVAL_VERSION}.zip", "w") as archive:
        # Two segments per article: same split, but only one has a TSV.
        for partition, articles in (("train", 10), ("eval", 1), ("trial", 1)):
            for i in range(articles):
                article = f"synthetic-{partition}-{i}"
                for segment in (1, 2):
                    stem = f"{article}-{segment}"
                    base = f"fixture/data/{partition}"
                    archive.writestr(f"{base}/text/{stem}.txt", "alpha beta")
                    if segment == 1:
                        archive.writestr(
                            f"{base}/tsv/{stem}.tsv",
                            f"{stem}\t1\tLabel\t0\t5\ta1\talpha\n",
                        )

    with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network call")):
        report = install_measeval(tmp_path)
    assert report["transform_version"] == "1.0.1"
    assert report["training_ready_status"] == "BLOCKED_BY_UPSTREAM_GROUP_OVERLAP"
    assert report["training_ready_present"] is False
    assert not (tmp_path / "training_ready").exists()

    for split, expected_articles in (("test", 1), ("trial", 1), ("validation", 1), ("train", 9)):
        path = Path(report["processed_path"]) / split / "records.jsonl"
        records = [
            CommonEnvelope.model_validate_json(line) for line in path.read_text().splitlines()
        ]
        assert len(records) == 2 * expected_articles == report["split_counts"][split]
        for record in records:
            assert record.provenance.transform_version == report["transform_version"]
            assert record.split.name == split
            assert isinstance(record.payload, SpanRelationPayload)
            assert record.payload.text == "alpha beta"
            annotated = (
                record.source.segment_id.endswith("-1")
                and record.source.segment_id not in text_only
            )
            if not annotated:
                assert record.native_annotation_tier == NativeAnnotationTier.MISSING_ANNOTATION
                assert record.annotation_status == "missing_annotation_file"
                assert record.eligibility.requires_review
                assert not record.eligibility.evaluation_eligible
                assert not record.eligibility.training_eligible
                assert not record.payload.spans
            else:
                assert [span.text for span in record.payload.spans] == ["alpha"]
                assert record.eligibility.training_eligible == (split == "train")
                assert record.eligibility.evaluation_eligible == (split in {"validation", "test"})
                assert not record.eligibility.requires_review
                if split == "trial":
                    assert (
                        record.native_annotation_tier == NativeAnnotationTier.HUMAN_CURATED_PARTIAL
                    )
                    assert record.annotation_status == "format_smoke_test"
                else:
                    assert record.native_annotation_tier == NativeAnnotationTier.HUMAN_CURATED_GOLD
                    assert record.annotation_status == "annotated"
