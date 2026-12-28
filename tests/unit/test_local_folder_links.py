"""A link inside a watched folder does not widen what the folder hands over."""

from __future__ import annotations

import os

import pytest

from src.connectors.base import DocumentSource
from src.connectors.local_folder import LocalFolderConnector

pytestmark = pytest.mark.unit


@pytest.fixture
def folder(tmp_path):
    watched = tmp_path / "watched"
    watched.mkdir()
    (tmp_path / "secret.txt").write_text("not for this folder")
    (watched / "own.txt").write_text("ours")
    try:
        os.symlink(tmp_path / "secret.txt", watched / "out.txt")
    except OSError:
        pytest.skip("this system does not allow symbolic links")
    os.symlink(watched / "own.txt", watched / "in.txt")
    return watched


def test_a_link_out_of_the_folder_is_not_reported(folder):
    events = LocalFolderConnector({"path": str(folder)}).poll()
    assert sorted(event.source.filename for event in events) == ["in.txt", "own.txt"]


def test_a_file_that_became_a_link_after_the_scan_is_not_read(folder):
    connector = LocalFolderConnector({"path": str(folder)})
    with pytest.raises(PermissionError):
        connector.fetch(DocumentSource(source_id=str(folder / "out.txt"), filename="out.txt"))
    assert connector.fetch(DocumentSource(source_id=str(folder / "in.txt"), filename="in.txt")) == b"ours"
