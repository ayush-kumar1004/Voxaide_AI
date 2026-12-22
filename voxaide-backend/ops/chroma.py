"""Offline archive transport and synthetic probes. The writer must be stopped."""
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile


def backup(root, stream):
    if root.is_symlink() or not (root / "chroma.sqlite3").is_file():
        raise ValueError("Expected an initialized Chroma directory")
    with tarfile.open(fileobj=stream, mode="w|gz") as archive:
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError("Refusing special file")
            archive.add(path, arcname=path.relative_to(root).as_posix(), recursive=False)


def restore(root, stream):
    if root.exists() or root.is_symlink():
        raise FileExistsError("Restore only into a fresh volume")
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        target = Path(scratch) / "index"
        target.mkdir(mode=0o700)
        with tarfile.open(fileobj=stream, mode="r|gz") as archive:
            for item in archive:
                parts = item.name.split("/")
                if ("\\" in item.name or ":" in item.name or
                        any(p in ("", ".", "..") for p in parts) or
                        not (item.isfile() or item.isdir())):
                    raise ValueError("Invalid archive entry")
                dest = target.joinpath(*parts)
                if item.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(item) as src, dest.open("xb") as out:
                        shutil.copyfileobj(src, out)
        if not (target / "chroma.sqlite3").is_file():
            raise ValueError("Missing index database")
        target.rename(root)


def probe(mode):
    if os.environ.get("APP_ENV") != "testing" or os.environ.get("VOXAIDE_LAB") != "synthetic":
        raise RuntimeError("Synthetic test volumes only")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import app
    from app.providers.chroma_vector_store import ChromaVectorStore
    store = ChromaVectorStore(collection_name="voxaide_lab")
    if mode == "seed":
        for tenant in ("alpha", "beta"):
            store.add_documents(tenant, [{"id": tenant, "text": "hours for " + tenant}])
    for tenant in ("alpha", "beta"):
        hits = store.similarity_search(tenant, "hours for " + tenant)
        if [row["id"] for row in hits] != [tenant]:
            raise RuntimeError("Wrong tenant or missing persistent record")
    client = app.test_client()
    for path, code in [("/health", 200), ("/ready", 503), ("/api/companies/alpha/appointments", 401)]:
        if client.get(path).status_code != code:
            raise RuntimeError("Unexpected response from " + path)
    print("PASS", mode, "tenant retrieval, health, offline readiness and auth")


if __name__ == "__main__":
    os.umask(0o077)
    root = Path(os.environ["CHROMA_DIRECTORY"])
    action, = sys.argv[1:]
    if action == "backup":
        backup(root, sys.stdout.buffer)
    elif action == "restore":
        restore(root, sys.stdin.buffer)
    elif action in ("seed", "verify"):
        probe(action)
    else:
        raise SystemExit("Unknown operation")
