"""Exercise the real embedded store across independent process lifetimes."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

from ops.chroma import backup, restore


def contents(folder):
    hashes = {}
    for path in folder.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(folder)] = hashlib.file_digest(stream, "sha256").digest()
    return hashes


def test_cold_recovery(tmp_path):
    src, dst = tmp_path / "source", tmp_path / "fresh"
    def run(path, mode, **streams):
        env = dict(os.environ, CHROMA_DIRECTORY=str(path), APP_ENV="testing",
                   VOXAIDE_LAB="synthetic", ANONYMIZED_TELEMETRY="False")
        subprocess.run([sys.executable, "ops/chroma.py", mode], check=True, timeout=120,
                       env=env, cwd=Path(__file__).resolve().parents[1], **streams)

    run(src, "seed")
    run(src, "verify")
    archive = tmp_path / "snapshot.tar.gz"
    with archive.open("xb") as output:
        run(src, "backup", stdout=output)
    with archive.open("rb") as source:
        run(dst, "restore", stdin=source)
    assert contents(src) == contents(dst)
    run(dst, "verify")
    with pytest.raises(FileExistsError):
        restore(src, io.BytesIO())
    with pytest.raises(ValueError):
        backup(tmp_path / "missing", io.BytesIO())


@pytest.mark.parametrize("entry", ["../escape", "/absolute", "C:/file", "dir\\file", "symlink"])
def test_unsafe_archive(tmp_path, entry):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        archive.addfile(tarfile.TarInfo("chroma.sqlite3"))
        info = tarfile.TarInfo(entry)
        if entry == "symlink":
            info.type = tarfile.SYMTYPE
            info.linkname = "../escape"
        archive.addfile(info)
    stream.seek(0)
    with pytest.raises(ValueError):
        restore(tmp_path / "fresh", stream)
    assert not list(tmp_path.iterdir())
