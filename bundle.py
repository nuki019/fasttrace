"""Build a portable zipapp and a separate source archive from an explicit input list."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
PACKAGE = ["__init__", "__main__", "analysis", "bridge", "logs", "ui", "wait"]
EXTRA = [
    ".gitignore",
    "README.md",
    "pyproject.toml",
    "bundle.py",
    "tests/test_fasttrace.py",
    "tests/live_fastsh.py",
]
LAUNCH = b"from fasttrace.__main__ import main\nraise SystemExit(main())\n"


def add(z, name, data):
    info = ZipInfo(name)
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    z.writestr(info, data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    archive = args.out / "fasttrace.pyz"
    source = args.out / "fasttrace-source.zip"
    modules = [f"fasttrace/{stem}.py" for stem in PACKAGE]
    files = {file: (ROOT / file).read_bytes() for file in modules + EXTRA}
    with ZipFile(archive, "w") as z:
        add(z, "__main__.py", LAUNCH)
        for file in modules:
            add(z, file, files[file])
    with ZipFile(source, "w") as z:
        for file, data in files.items():
            add(z, "fasttrace/" + file, data)
    print("Created", archive, source)


if __name__ == "__main__":
    main()
