import importlib.util
import os
import subprocess
import zipfile
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_release.py"
spec = importlib.util.spec_from_file_location("build_release", SCRIPT)
build_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_release)


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text("{}")
    (tmp_path / ".gitignore").write_text("/release/\n/frontend/dist/\n/.env\n/data/\n")
    (tmp_path / "README.md").write_text("tracked")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    def build():
        dist = tmp_path / "frontend" / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("built")
    monkeypatch.setattr(build_release, "build_frontend", build)
    return tmp_path


def test_archive_contains_only_tracked_files_and_build(repo):
    (repo / ".env").write_text("")
    (repo / "data").mkdir()
    (repo / "data" / "private").write_text("")
    build_release.main(["v1.2.3"])
    with zipfile.ZipFile(repo / "release" / "Rightview-v1.2.3.zip") as archive:
        assert set(archive.namelist()) == {
            "Rightview-v1.2.3/.gitignore", "Rightview-v1.2.3/README.md",
            "Rightview-v1.2.3/frontend/package.json", "Rightview-v1.2.3/frontend/dist/index.html",
        }


@pytest.mark.parametrize("version", ["1.2.3", "v1.2", "v1.2.3-rc1", "v1.2.3/../x"])
def test_invalid_version_is_refused(repo, version):
    with pytest.raises(SystemExit):
        build_release.main([version])


@pytest.mark.parametrize("dirty", ["changed", "untracked"])
def test_dirty_tree_is_refused(repo, dirty):
    (repo / ("README.md" if dirty == "changed" else "new.txt")).write_text("changed")
    with pytest.raises(SystemExit):
        build_release.main(["v1.2.3"])


def test_existing_archive_is_refused(repo):
    (repo / "release").mkdir()
    (repo / "release" / "Rightview-v1.2.3.zip").write_bytes(b"existing")
    with pytest.raises(SystemExit):
        build_release.main(["v1.2.3"])


def test_failed_build_does_not_create_archive(repo, monkeypatch):
    def fail():
        raise subprocess.CalledProcessError(1, "npm")

    monkeypatch.setattr(build_release, "build_frontend", fail)
    with pytest.raises(subprocess.CalledProcessError):
        build_release.main(["v1.2.3"])
    assert not (repo / "release" / "Rightview-v1.2.3.zip").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows npm path restriction")
def test_windows_ampersand_path_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(build_release, "ROOT", tmp_path / "folder & name")
    with pytest.raises(SystemExit, match="&"):
        build_release.main(["v1.2.3"])
