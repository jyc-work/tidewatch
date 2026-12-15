"""Validate a Git-only source package without importing local runtime files."""

from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def check():
    root = Path(__file__).resolve().parents[1]
    output = root / "data" / "release-check"
    output.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()
    folder = Path(tempfile.mkdtemp(prefix=revision[:8] + "-", dir=output))
    source = folder / "source.zip"
    subprocess.run(
        [
            "git",
            "archive",
            "--format=zip",
            "-o",
            str(source),
            revision,
            "pyproject.toml",
            "src",
            "tests",
        ],
        cwd=root,
        check=True,
    )
    with zipfile.ZipFile(source) as package:
        package.extractall(folder)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-build-isolation",
            "--no-deps",
            "--disable-pip-version-check",
            ".",
        ],
        cwd=folder,
        check=True,
    )
    wheel = next(folder.glob("*.whl"))
    with zipfile.ZipFile(wheel) as package:
        names = set(package.namelist())
        for path in (folder / "src" / "tidewatch").rglob("*"):
            if path.is_file() and path.suffix in {
                ".py",
                ".json",
                ".html",
                ".css",
                ".js",
                ".yaml",
            }:
                key = path.relative_to(folder / "src").as_posix()
                if key not in names:
                    raise ValueError("Missing wheel resource " + key)
        if any("sync-conflict" in k for k in names):
            raise ValueError("Conflict copy in wheel")
        package.extractall(folder / "installed")
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys;sys.path.insert(0,'installed');import tidewatch.cli,tidewatch.lab_page,tidewatch.sync_close",
        ],
        cwd=folder,
        check=True,
    )
    print(revision, wheel.name, "OK")


if __name__ == "__main__":
    check()
