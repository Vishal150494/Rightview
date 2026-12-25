import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def build_frontend():
    frontend = ROOT / "frontend"
    shutil.rmtree(frontend / "dist", ignore_errors=True)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "ci"], cwd=frontend, check=True)
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True)


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if len(args) != 1 or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args[0]):
        raise SystemExit("Version must look like v1.2.3")
    if os.name == "nt" and "&" in str(ROOT):
        raise SystemExit("On Windows, build from a repository path without &")
    version = args[0]
    if git("status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("Git working tree has changed or untracked files")
    archive = ROOT / "release" / f"Rightview-{version}.zip"
    if archive.exists():
        raise SystemExit(f"Release already exists: {archive}")
    commit = git("rev-parse", "HEAD").decode().strip()
    files = [Path(os.fsdecode(path)) for path in git("ls-files", "-z").split(b"\0") if path]
    forbidden = {".env", "data", ".venv", "node_modules", ".git"}
    if any(forbidden.intersection(path.parts) for path in files):
        raise SystemExit("Tracked files include a prohibited path")
    build_frontend()
    if git("status", "--porcelain", "--untracked-files=all") or git("rev-parse", "HEAD").decode().strip() != commit:
        raise SystemExit("Git working tree or commit changed during the build")
    dist = ROOT / "frontend" / "dist"
    if not dist.is_dir():
        raise SystemExit("Frontend build did not create dist")
    archive.parent.mkdir(exist_ok=True)
    output = archive.open("xb")
    try:
        with output, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zipped:
            for path in files:
                zipped.writestr(f"Rightview-{version}/{path.as_posix()}", git("show", f"{commit}:{path.as_posix()}"))
            for path in sorted(dist.rglob("*")):
                if path.is_symlink():
                    raise SystemExit("Frontend build contains a symbolic link")
                if forbidden.intersection(path.relative_to(dist).parts):
                    raise SystemExit("Frontend build contains a prohibited path")
                if path.is_file():
                    zipped.write(path, f"Rightview-{version}/{path.relative_to(ROOT).as_posix()}")
    except BaseException:
        archive.unlink(missing_ok=True)
        raise
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    print(f"{archive}\nSize: {archive.stat().st_size} bytes\nSHA-256: {digest}\nCommit: {commit}")


if __name__ == "__main__":
    main()
