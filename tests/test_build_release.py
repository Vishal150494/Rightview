import importlib.util
import shutil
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
    public = tmp_path / "frontend" / "public"
    public.mkdir()
    (public / "asset.txt").write_text("committed asset")
    (tmp_path / ".gitignore").write_text(
        "/release/\n/frontend/dist/\n/frontend/node_modules/\n/.env\n/data/\n*.log\n*.local\n"
    )
    (tmp_path / "README.md").write_text("tracked")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def builds(repo, monkeypatch):
    checkouts = []

    def build(checkout):
        checkouts.append(checkout)
        frontend = checkout / "frontend"
        (frontend / "node_modules").mkdir()
        dist = frontend / "dist"
        shutil.copytree(frontend / "public", dist)
        (dist / "index.html").write_text("built")

    monkeypatch.setattr(build_release, "build_frontend", build)
    return checkouts


def test_archive_contains_only_tracked_files_and_build(repo):
    (repo / ".env").write_text("")
    (repo / "data").mkdir()
    (repo / "data" / "private").write_text("")
    public = repo / "frontend" / "public"
    (public / "debug.log").write_text("ignored log marker")
    (public / ".env.local").write_text("ignored local marker")
    build_release.main(["v1.2.3"])
    with zipfile.ZipFile(repo / "release" / "Rightview-v1.2.3.zip") as archive:
        assert set(archive.namelist()) == {
            "Rightview-v1.2.3/.gitignore", "Rightview-v1.2.3/README.md",
            "Rightview-v1.2.3/frontend/package.json", "Rightview-v1.2.3/frontend/public/asset.txt",
            "Rightview-v1.2.3/frontend/dist/index.html", "Rightview-v1.2.3/frontend/dist/asset.txt",
        }
        assert archive.read("Rightview-v1.2.3/frontend/dist/asset.txt") == b"committed asset"


def test_build_uses_committed_content_even_when_git_status_hides_an_edit(repo):
    git(repo, "update-index", "--assume-unchanged", "frontend/public/asset.txt")
    (repo / "frontend" / "public" / "asset.txt").write_text("local edit")
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""

    build_release.main(["v1.2.3"])

    with zipfile.ZipFile(repo / "release" / "Rightview-v1.2.3.zip") as archive:
        assert archive.read("Rightview-v1.2.3/frontend/public/asset.txt") == b"committed asset"
        assert archive.read("Rightview-v1.2.3/frontend/dist/asset.txt") == b"committed asset"


def test_success_removes_temporary_checkout(repo, builds):
    build_release.main(["v1.2.3"])

    checkout, = builds
    assert not checkout.is_relative_to(repo)
    assert not checkout.exists()
    assert not (repo / "frontend" / "node_modules").exists()
    assert not (repo / "frontend" / "dist").exists()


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


def test_failed_build_removes_temporary_checkout_without_creating_archive(repo, builds, monkeypatch):
    build = build_release.build_frontend

    def fail(checkout):
        build(checkout)
        raise subprocess.CalledProcessError(1, "npm")

    monkeypatch.setattr(build_release, "build_frontend", fail)
    with pytest.raises(subprocess.CalledProcessError):
        build_release.main(["v1.2.3"])
    assert not (repo / "release" / "Rightview-v1.2.3.zip").exists()
    checkout, = builds
    assert not checkout.is_relative_to(repo)
    assert not checkout.exists()
    assert not (repo / "frontend" / "node_modules").exists()
    assert not (repo / "frontend" / "dist").exists()


def test_repository_path_can_contain_ampersand(repo, monkeypatch):
    checkout = repo.rename(repo.with_name(f"{repo.name} & checkout"))
    monkeypatch.setattr(build_release, "ROOT", checkout)

    build_release.main(["v1.2.3"])

    assert (checkout / "release" / "Rightview-v1.2.3.zip").is_file()
