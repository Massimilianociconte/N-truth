"""Pubblicazione dei file su volumi senza collegamenti fisici (exFAT, FAT32).

Su macOS un volume exFAT risponde a ``os.link`` con ENOTSUP: prima della
correzione importare un file in un progetto su una chiavetta falliva. Qui il
file system e simulato forzando l'errore di ``os.link``.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from ntruth import fs_portable
from ntruth.fs_portable import publish_exclusive, replace_file
from ntruth.ingest.project import Project
from ntruth.ingest.safety import discover_ingest_candidates, is_system_metadata
from ntruth.storage.blobs import BlobStore


@pytest.fixture
def no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(fs_portable.os, "link", refuse)


def test_publish_exclusive_without_hard_links(tmp_path: Path, no_hard_links: None) -> None:
    source = tmp_path / "part.tmp"
    source.write_bytes(b"payload")
    target = tmp_path / "final.bin"
    publish_exclusive(source, target)
    assert target.read_bytes() == b"payload"
    assert not source.exists()


def test_publish_exclusive_never_overwrites(tmp_path: Path, no_hard_links: None) -> None:
    source = tmp_path / "part.tmp"
    source.write_bytes(b"new")
    target = tmp_path / "final.bin"
    target.write_bytes(b"old")
    with pytest.raises(FileExistsError):
        publish_exclusive(source, target)
    assert target.read_bytes() == b"old"


def test_publish_exclusive_removes_placeholder_when_replace_fails(
    tmp_path: Path, no_hard_links: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_replace(*_: object) -> None:
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(fs_portable, "replace_file", broken_replace)
    source = tmp_path / "part.tmp"
    source.write_bytes(b"new")
    target = tmp_path / "final.bin"
    with pytest.raises(OSError):
        publish_exclusive(source, target)
    assert not target.exists()


def test_replace_retries_only_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real_replace = os.replace

    def flaky(source: Path, target: Path) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(errno.EACCES, "in uso")
        real_replace(source, target)

    monkeypatch.setattr(fs_portable.os, "replace", flaky)
    monkeypatch.setattr(fs_portable.time, "sleep", lambda _: None)
    source = tmp_path / "a"
    source.write_text("x", encoding="utf-8")
    target = tmp_path / "b"

    monkeypatch.setattr(fs_portable.sys, "platform", "darwin")
    with pytest.raises(PermissionError):
        replace_file(source, target)

    calls.clear()
    monkeypatch.setattr(fs_portable.sys, "platform", "win32")
    replace_file(source, target)
    assert target.read_text(encoding="utf-8") == "x"
    assert len(calls) == 3


def test_project_import_works_without_hard_links(tmp_path: Path, no_hard_links: None) -> None:
    source = tmp_path / "methods.md"
    source.write_text("# Methods\n\nCells were treated.\n", encoding="utf-8")
    project = Project.create(tmp_path / "workspace")
    result = project.add(source)
    assert not result.has_rejections, result.summary()
    project.save()
    reopened = Project.open(tmp_path / "workspace")
    assert reopened.verify_integrity() == []
    assert reopened.manifest.files[0].relative_path == "sources/methods.md"


def test_blob_store_works_without_hard_links(tmp_path: Path, no_hard_links: None) -> None:
    store = BlobStore(tmp_path / "blobs")
    source = tmp_path / "data.bin"
    source.write_bytes(b"abc" * 100)
    first = store.put_file(source)
    second = store.put_file(source)
    assert not first.deduplicated
    assert second.deduplicated
    assert second.record.sha256 == first.record.sha256


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("._paper.pdf", True),
        ("~$methods.docx", True),
        (".~lock.table.xlsx#", True),
        (".DS_Store", True),
        ("Thumbs.db", True),
        ("desktop.ini", True),
        ("paper.pdf", False),
        ("_notes.md", False),
    ],
)
def test_system_metadata_names(name: str, expected: bool) -> None:
    assert is_system_metadata(name) is expected


def test_folder_import_skips_apple_double_and_office_locks(tmp_path: Path) -> None:
    folder = tmp_path / "sources"
    (folder / "__MACOSX").mkdir(parents=True)
    (folder / "paper.md").write_text("# Methods\n", encoding="utf-8")
    (folder / "._paper.md").write_bytes(b"\x00\x05\x16\x07AppleDouble")
    (folder / "~$draft.docx").write_bytes(b"lock")
    (folder / "__MACOSX" / "._paper.md").write_bytes(b"\x00\x05\x16\x07")
    accepted, rejected = discover_ingest_candidates(folder)
    assert [path.name for path in accepted] == ["paper.md"]
    assert {report.path.name for report in rejected} == {"._paper.md", "~$draft.docx"}
    assert all("file di sistema" in report.reason for report in rejected)
