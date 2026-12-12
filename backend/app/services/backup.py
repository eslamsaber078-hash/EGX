"""Source-tree backups that never contain secrets.

The database dump is separate and holds no credentials.  This archive keeps a
copy of the source for recovery while excluding ``.env`` and every build/cache
artifact that may embed the API token (``--dart-define`` output, dill caches,
virtualenvs, compiled apps).  Run with ``python -m app.services.backup``.
"""
from __future__ import annotations

import argparse
import hashlib
import tarfile
from datetime import datetime
from pathlib import Path

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    ".dart_tool",
    ".pytest_cache",
    "__pycache__",
    "build",
    "node_modules",
    "test_cache",
}
EXCLUDED_NAMES = {".env"}
EXCLUDED_SUFFIXES = (".dill", ".apk", ".aab", ".pyc", ".log")


def _is_excluded(relative: Path) -> bool:
    if any(part in EXCLUDED_DIRS for part in relative.parts):
        return True
    if relative.name in EXCLUDED_NAMES:
        return True
    return relative.name.endswith(EXCLUDED_SUFFIXES)


def build_source_archive(root: Path, out_dir: Path) -> dict:
    root = Path(root).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_path = out_dir / f"{root.name}_src_{stamp}_nosecrets.tar.gz"

    files = 0
    skipped = 0
    with tarfile.open(archive_path, "w:gz") as tar:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if _is_excluded(relative):
                skipped += 1
                continue
            if not path.is_file() or path.resolve() == archive_path:
                continue
            tar.add(path, arcname=str(Path(root.name) / relative))
            files += 1

    digest = hashlib.sha256()
    with archive_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    checksum_path = archive_path.with_name(archive_path.name + ".sha256")
    checksum_path.write_text(f"{digest.hexdigest()}  {archive_path.name}\n", encoding="ascii")

    return {
        "archive": str(archive_path),
        "checksum": str(checksum_path),
        "files": files,
        "skipped": skipped,
        "excluded_names": sorted(EXCLUDED_NAMES),
        "excluded_dirs": sorted(EXCLUDED_DIRS),
    }


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description="Create a secret-free source backup.")
    parser.add_argument("--root", default=str(project_root))
    parser.add_argument("--out-dir", default=str(project_root.parent / "boot_backups"))
    args = parser.parse_args(argv)

    result = build_source_archive(Path(args.root), Path(args.out_dir))
    print(f"Source backup: {result['archive']}")
    print(f"Checksum:      {result['checksum']}")
    print(f"Files: {result['files']} (skipped {result['skipped']} excluded entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
