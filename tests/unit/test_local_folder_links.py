"""A link inside a watched folder does not widen what the folder hands over."""

from __future__ import annotations

import os

import pytest

from src import config
from src.connectors.base import DocumentSource
from src.connectors.local_folder import LocalFolderConnector

pytestmark = pytest.mark.unit


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONNECTOR_LOCAL_ROOTS", [str(tmp_path / "root")])
    watched = tmp_path / "root" / "watched"
    watched.mkdir(parents=True)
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


def test_a_watched_folder_that_became_a_link_elsewhere_is_not_read(folder, tmp_path):
    connector = LocalFolderConnector({"path": str(folder)})
    connector.poll()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "own.txt").write_text("not for this folder")
    folder.rename(folder.with_name("moved"))
    os.symlink(elsewhere, folder)
    with pytest.raises(PermissionError):
        connector.poll()
    with pytest.raises(PermissionError):
        connector.fetch(DocumentSource(source_id=str(folder / "own.txt"), filename="own.txt"))


def test_a_link_turned_between_the_check_and_the_read_is_not_followed(folder, tmp_path, monkeypatch):
    connector = LocalFolderConnector({"path": str(folder)})
    link = folder / "in.txt"
    link.unlink()
    os.symlink(tmp_path / "secret.txt", link)
    resolve = os.path.realpath
    # The link points out while the file is opened and back in when its path is resolved.
    monkeypatch.setattr(os.path, "realpath",
                        lambda path: resolve(folder / "own.txt" if str(path) == str(link) else path))
    with pytest.raises(PermissionError):
        connector.fetch(DocumentSource(source_id=str(link), filename="in.txt"))
