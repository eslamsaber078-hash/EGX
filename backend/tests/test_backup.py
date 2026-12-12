import tarfile
from pathlib import Path

from app.services.backup import build_source_archive


def _tree(root: Path) -> None:
    (root / "backend").mkdir(parents=True)
    (root / "backend" / ".env").write_text("API_AUTH_TOKEN=supersecret", encoding="utf-8")
    (root / "backend" / ".env.example").write_text("API_AUTH_TOKEN=", encoding="utf-8")
    (root / "backend" / "main.py").write_text("print('ok')", encoding="utf-8")
    (root / "backend" / ".venv").mkdir()
    (root / "backend" / ".venv" / "lib.py").write_text("x", encoding="utf-8")
    (root / "frontend" / "build").mkdir(parents=True)
    (root / "frontend" / "build" / "x.cache.dill.track.dill").write_text("token", encoding="utf-8")
    (root / "frontend" / "lib").mkdir()
    (root / "frontend" / "lib" / "app.dart").write_text("void main() {}", encoding="utf-8")


def test_source_backup_excludes_secrets_and_caches(tmp_path):
    root = tmp_path / "boot"
    _tree(root)
    out = tmp_path / "out"

    result = build_source_archive(root, out)

    with tarfile.open(result["archive"]) as tar:
        names = tar.getnames()
        contents = b"".join(
            tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()
        )
    assert "boot/backend/.env" not in names
    assert "boot/backend/.env.example" in names
    assert "boot/backend/main.py" in names
    assert "boot/frontend/lib/app.dart" in names
    assert not any(
        ".venv" in n or "/build/" in n or n.endswith(".dill") for n in names
    )
    assert b"supersecret" not in contents
    assert Path(result["checksum"]).exists()
